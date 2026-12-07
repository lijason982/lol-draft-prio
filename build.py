"""Normalize cached series into per-game draft records and build dashboard.html.

Usage:  python build.py           -> writes dashboard.html (open it in a browser)
Scope rules (domestic vs international, regular vs playoffs) live in config below.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

# ---- config -----------------------------------------------------------------
# GRID names look like "LCK - Split 2 2026 (Playoffs: Playoffs)". The part before " - " is the
# league/event; the parenthetical is the stage.
INTERNATIONAL = re.compile(
    r"^(worlds?|msi|mid[- ]season|first stand|esports world cup|ewc|asian games|all[- ]?stars?|rift rivals)\b",
    re.I)
PLAYOFFS = re.compile(r"playoff|final|knockout|bracket|regional|qualif|gauntlet", re.I)
ROLES = ["TOP", "JNG", "MID", "BOT", "SUP"]
# -----------------------------------------------------------------------------


ROLE_ALIASES = {"top": "TOP", "jungle": "JNG", "jungler": "JNG", "jng": "JNG", "jgl": "JNG", "mid": "MID",
                "middle": "MID", "bot": "BOT", "bottom": "BOT", "adc": "BOT", "carry": "BOT",
                "support": "SUP", "sup": "SUP", "supp": "SUP", "utility": "SUP"}


def role_of(p: dict) -> str | None:
    for r in p.get("roles") or []:
        name = str(r.get("name") or r.get("id") or "").strip().lower()
        if name in ROLE_ALIASES:
            return ROLE_ALIASES[name]
    return None


_PLAYERS = json.loads((DATA / "players.json").read_text()) if (DATA / "players.json").exists() else {}


def registered_role(pid: str | None) -> str | None:
    """Player's role from the Central Data directory (fetched by fetch.py)."""
    for name in _PLAYERS.get(pid or "", []):
        if name.strip().lower() in ROLE_ALIASES:
            return ROLE_ALIASES[name.strip().lower()]
    return None


ITEMS: dict[str, int] = {}      # item name -> index into ITEM_TABLE
ITEM_TABLE: list[list] = []     # [name, GRID item id]


def items_of(p: dict) -> list[int] | None:
    """End-of-game inventory as item-table indexes (None when GRID sent no inventory)."""
    inv = p.get("inventory")
    if inv is None:
        return None
    out = []
    for it in inv.get("items") or []:
        name = it.get("name")
        if not name or not (it.get("equipped") or it.get("quantity")):
            continue
        if name not in ITEMS:
            ITEMS[name] = len(ITEM_TABLE)
            ITEM_TABLE.append([name, it.get("id")])
        out.append(ITEMS[name])
    return out


def side_of(team: dict, first_drafter: str | None) -> int:
    s = (team.get("side") or "").lower()
    if s in ("blue", "red"):
        return 0 if s == "blue" else 1
    return 0 if team["id"] == first_drafter else 1  # blue drafts first


def normalize(meta: dict, st: dict) -> list[dict]:
    tname = (meta.get("tournament") or {}).get("name") or "?"
    league = tname.split(" - ")[0].strip()
    stage_part = tname[tname.find("("):] if "(" in tname else tname
    scope = "I" if INTERNATIONAL.search(league) else "D"
    stage = "P" if PLAYOFFS.search(stage_part) else "R"
    games = []
    for g in st.get("games") or []:
        acts = sorted([a for a in (g.get("draftActions") or []) if a.get("draftable")],
                      key=lambda a: int(a["sequenceNumber"]))
        teams = g.get("teams") or []
        if len(teams) != 2 or not acts or not g.get("finished"):
            continue
        first = acts[0]["drafter"]["id"]
        side = {t["id"]: side_of(t, first) for t in teams}
        if sorted(side.values()) != [0, 1]:
            continue
        by_side = {side[t["id"]]: t for t in teams}

        # champion -> (player, role) per side
        who = {0: {}, 1: {}}
        for sd, t in by_side.items():
            players = [p for p in t.get("players") or [] if (p.get("character") or {}).get("name")]
            roles = [role_of(p) or registered_role(p.get("id")) for p in players]
            # One unresolved/duplicate slot and one free role -> that player has it.
            seen = [r for i, r in enumerate(roles) if r and r not in roles[:i]]
            free = [r for r in ROLES if r not in seen]
            bad = [i for i, r in enumerate(roles) if not r or r in roles[:i]]
            if len(bad) == len(free) == 1:
                roles[bad[0]] = free[0]
            for p, role in zip(players, roles):
                who[sd][p["character"]["name"]] = (p.get("name"), role or "?", p.get("kills"),
                                                   p.get("deaths"), p.get("killAssistsGiven"), items_of(p))

        picks, bans, cnt = [], [], {("pick", 0): 0, ("pick", 1): 0, ("ban", 0): 0, ("ban", 1): 0}
        overall = 0
        for seq, a in enumerate(acts, 1):
            sd = side.get(a["drafter"]["id"])
            if sd is None:
                continue
            kind = (a.get("type") or "").lower()
            champ = a["draftable"]["name"]
            if kind not in ("pick", "ban"):
                continue
            cnt[(kind, sd)] += 1
            if kind == "ban":
                bans.append([champ, sd, cnt[(kind, sd)], seq])
            else:
                overall += 1
                pl, role, k, d, ast, items = who[sd].get(champ, (None, "?", None, None, None, None))
                won = 1 if by_side[sd].get("won") else 0
                picks.append([champ, sd, cnt[(kind, sd)], overall, seq, role, pl, won, k, d, ast, None, items])

        games.append({
            "g": g["id"], "s": st["id"], "n": g.get("sequenceNumber"),
            "d": (meta.get("startTimeScheduled") or st.get("startedAt") or "")[:10],
            "t": tname, "lg": league, "sc": scope, "st": stage,
            "v": ".".join(((g.get("titleVersion") or {}).get("name") or "").split(".")[:2]),
            "tm": [by_side[0].get("name"), by_side[1].get("name")],
            "bw": 1 if by_side[0].get("won") else 0,
            "p": picks, "b": bans,
        })
    return games


def fill_roles(games: list[dict]) -> None:
    """Give unresolved picks the free role their champion is most often played in,
    then mark blind (1) / counter (0) picks against the enemy laner."""
    from collections import Counter, defaultdict
    from itertools import permutations
    seen = defaultdict(Counter)
    for g in games:
        for p in g["p"]:
            if p[5] != "?":
                seen[p[0]][p[5]] += 1
    for g in games:
        for sd in (0, 1):
            mine = [p for p in g["p"] if p[1] == sd]
            unknown = [p for p in mine if p[5] == "?"]
            free = [r for r in ROLES if r not in {p[5] for p in mine}]
            if unknown and len(unknown) <= len(free):
                best = max(permutations(free, len(unknown)),
                           key=lambda rs: sum(seen[p[0]][r] for p, r in zip(unknown, rs)))
                for p, r in zip(unknown, best):
                    p[5] = r
        for p in g["p"]:
            enemy = [q for q in g["p"] if q[1] != p[1] and q[5] == p[5] and p[5] != "?"]
            p[11] = (1 if enemy[0][4] > p[4] else 0) if enemy else None


RUNE_TABLE: list[list] = []     # [runes "Keystone,...,shard", spells "A,B"] — picks point here by index (p[13])


def attach_runes(games: list[dict]) -> tuple[int, int]:
    """Match Leaguepedia scoreboards (fetch_runes.py) to GRID games: same 10 champions within ±1 day.
    Sets p[13] = index into RUNE_TABLE for each pick that matched. Returns (games matched, games total)."""
    import datetime as dt
    from collections import defaultdict
    files = sorted((DATA / "leaguepedia").glob("runes_*.json"))
    if not files:
        return 0, len(games)
    norm = lambda s: "".join(ch for ch in (s or "").lower() if ch.isalnum())
    lp = defaultdict(lambda: {"d": "", "c": {}})
    for f in files:
        for gid, when, champ, runes, spells, win in json.loads(f.read_text(encoding="utf-8")):
            g = lp[gid]; g["d"] = when[:10]; g["c"][norm(champ)] = (runes, spells)
    by_key = defaultdict(list)    # (date, frozenset of 10 champs) -> leaguepedia game ids
    for gid, g in lp.items():
        if len(g["c"]) == 10:
            by_key[(g["d"], frozenset(g["c"]))].append(gid)
    idx, matched = {}, 0
    for g in games:
        champs = frozenset(norm(p[0]) for p in g["p"])
        if len(champs) != 10 or not g.get("d"):
            continue
        d0 = dt.date.fromisoformat(g["d"])
        cands = [gid for k in (-1, 0, 1) for gid in by_key.get(((d0 + dt.timedelta(days=k)).isoformat(), champs), [])]
        if len(set(cands)) != 1:
            continue   # no match, or ambiguous (identical drafts the same day)
        lg = lp[cands[0]]["c"]
        for p in g["p"]:
            runes, spells = lg[norm(p[0])]
            key = (runes or "", spells or "")
            if key not in idx:
                idx[key] = len(RUNE_TABLE); RUNE_TABLE.append(list(key))
            while len(p) < 14:
                p.append(None)
            p[13] = idx[key]
        matched += 1
    return matched, len(games)


def load_teams() -> dict:
    """Team short names, colours and logos from fetch_teams.py (GRID)."""
    f = DATA / "teams.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def load_scout() -> dict | None:
    """data/scout.json from scout.py: solo-queue champion pools per scouted team."""
    path = DATA / "scout.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def load_flex() -> dict:
    """flex_roles.json: {"Champion": ["TOP", "JNG", ...]} — extra lanes the drafter should treat as
    real for counter-picks (e.g. solo-queue flexes not yet seen in pro play). Keys starting with _ are notes."""
    path = ROOT / "flex_roles.json"
    if not path.exists():
        return {}
    out = {}
    for champ, lanes in json.loads(path.read_text(encoding="utf-8")).items():
        if champ.startswith("_"):
            continue
        codes = [ROLE_ALIASES.get(str(l).strip().lower(), str(l).strip().upper()) for l in lanes]
        bad = [c for c in codes if c not in ROLES]
        if bad:
            print(f"  flex_roles.json: ignoring unknown lane(s) {bad} for {champ}")
        out[champ] = [c for c in codes if c in ROLES]
    return out


def main():
    import sys
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    index = {s["id"]: s for s in json.loads((DATA / "series_index.json").read_text())}
    games = []
    for f in sorted((DATA / "series").glob("*.json")):
        st = json.loads(f.read_text())
        games += normalize(index.get(st["id"], {}), st)
    games.sort(key=lambda x: (x["d"], x["s"], x["n"] or 0))
    fill_roles(games)
    rm, rt = attach_runes(games)
    (DATA / "games.json").write_text(json.dumps(games))
    tpl = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    flex = load_flex()
    html = (tpl.replace("/*__DATA__*/[]", json.dumps(games, separators=(",", ":")))
               .replace("/*__ITEMS__*/[]", json.dumps(ITEM_TABLE, separators=(",", ":")))
               .replace("/*__TEAMS__*/{}", json.dumps(load_teams(), ensure_ascii=False, separators=(",", ":")))
               .replace("/*__RUNES__*/[]", json.dumps(RUNE_TABLE, ensure_ascii=False, separators=(",", ":")))
               .replace("/*__FLEX__*/{}", json.dumps(flex, separators=(",", ":")))
               .replace("/*__SCOUT__*/null", json.dumps(load_scout(), ensure_ascii=False, separators=(",", ":"))))
    print(f"flex_roles.json: extra lanes for {len(flex)} champions")
    print(f"runes (Leaguepedia): matched {rm} of {rt} games ({100 * rm / max(1, rt):.0f}%), {len(RUNE_TABLE)} distinct rune pages")
    with_items = sum(p[12] is not None for g in games for p in g["p"])
    print(f"{len(ITEM_TABLE)} distinct items; picks with item data: {with_items}")
    (ROOT / "dashboard.html").write_text(html, encoding="utf-8")
    dom = sum(g["sc"] == "D" for g in games)
    print(f"{len(games)} games ({dom} domestic, {len(games) - dom} international) -> dashboard.html")
    unresolved = sum(p[5] == "?" for g in games for p in g["p"])
    print(f"picks without a role: {unresolved}")
    tours = sorted({(g["sc"], g["st"], g["t"]) for g in games})
    print("tournaments (scope, stage):", *(f"{a} {b}  {t}" for a, b, t in tours), sep="\n  ")


if __name__ == "__main__":
    main()
