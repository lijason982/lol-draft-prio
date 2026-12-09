"""Scout a team's solo-queue champion pools from an op.gg multi-search link, via the official Riot API.

The op.gg link is only parsed for Riot IDs and region (nothing is fetched from op.gg). Stats come from
Riot's API: recent ranked matches (match-v5) and champion mastery (champion-mastery-v4).

Setup:  add RIOT_API_KEY=... to .env (free key: https://developer.riotgames.com — dev keys expire daily)
Usage:  python scout.py "https://op.gg/lol/multisearch/kr?summoners=Faker%23KR1,..." --team "T1"
        python scout.py "<link>" --team "Scrim opp" --count 40 --queues 420,440
        python scout.py --list            # show scouted teams
        python scout.py --remove "T1"
Then:   python build.py   (and python build_site.py for the website), or import data/scout.json in the Drafter tab.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from itertools import zip_longest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
SCOUT = DATA / "scout.json"
CACHE = DATA / "riot_matches"

# op.gg region -> (platform host, regional host for match-v5, regional host for account-v1)
REGIONS = {
    "na": ("na1", "americas", "americas"), "br": ("br1", "americas", "americas"), "lan": ("la1", "americas", "americas"),
    "las": ("la2", "americas", "americas"), "euw": ("euw1", "europe", "europe"), "eune": ("eun1", "europe", "europe"),
    "tr": ("tr1", "europe", "europe"), "ru": ("ru", "europe", "europe"), "me": ("me1", "europe", "europe"),
    "kr": ("kr", "asia", "asia"), "jp": ("jp1", "asia", "asia"), "oce": ("oc1", "sea", "asia"),
    "ph": ("ph2", "sea", "asia"), "sg": ("sg2", "sea", "asia"), "th": ("th2", "sea", "asia"),
    "tw": ("tw2", "sea", "asia"), "vn": ("vn2", "sea", "asia"),
}
POS = {"TOP": "TOP", "JUNGLE": "JNG", "MIDDLE": "MID", "BOTTOM": "BOT", "UTILITY": "SUP"}


def api_key() -> str:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith("RIOT_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"')
                if key and key != "PASTE_YOUR_KEY_HERE":
                    return key
    import os
    if os.environ.get("RIOT_API_KEY"):
        return os.environ["RIOT_API_KEY"]
    sys.exit(f"Missing RIOT_API_KEY: add a line RIOT_API_KEY=<your key> to {env}")


def riot(host: str, path: str, key: str, tries: int = 6):
    url = f"https://{host}.api.riotgames.com{path}"
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"X-Riot-Token": key, "User-Agent": "lol-draft-prio-scout"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                wait = int(e.headers.get("Retry-After") or 2 ** attempt)
                print(f"    rate limited, waiting {wait}s...", flush=True)
                time.sleep(wait)
                continue
            if e.code == 404:
                return None
            if e.code in (401, 403):
                sys.exit("Riot API rejected the key (401/403). Dev keys expire every 24h: regenerate it at developer.riotgames.com")
            raise
    raise RuntimeError(f"gave up on {path}")


def parse_link(link: str) -> tuple[str, list[str]]:
    """Region and Riot IDs from an op.gg multi-search URL, a single-player op.gg URL
    (op.gg/lol/summoners/na/Name-TAG), or a plain 'Name#TAG, ...' list."""
    u = urllib.parse.urlparse(link.strip())
    region = None
    m = re.search(r"/summoners/([a-z]+)/([^/?#]+)", u.path, re.I)
    if m and "-" in m.group(2):
        nm, tag = urllib.parse.unquote(m.group(2)).rsplit("-", 1)
        return m.group(1).lower(), [f"{nm.strip()}#{tag.strip()}"]
    m = re.search(r"/multisearch/([a-z]+)", u.path, re.I)
    if m:
        region = m.group(1).lower()
    q = urllib.parse.parse_qs(u.query).get("summoners", [""])[0] if u.query else link
    q = urllib.parse.unquote(q)
    names = [n.strip() for n in re.split(r"[,\n]|\s{2,}|joined the lobby", q) if n.strip()]
    names = [re.sub(r"\s*#\s*", "#", n) for n in names]
    return region, names


def champ_names() -> tuple[dict, dict]:
    """Data Dragon: champion id ('MonkeyKing') -> name ('Wukong'), numeric key -> name."""
    def get(url):
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "lol-draft-prio-scout"}), timeout=60) as r:
            return json.loads(r.read())
    v = get("https://ddragon.leagueoflegends.com/api/versions.json")[0]
    data = get(f"https://ddragon.leagueoflegends.com/cdn/{v}/data/en_US/champion.json")["data"]
    return {c["id"]: c["name"] for c in data.values()}, {int(c["key"]): c["name"] for c in data.values()}


def match_ids(regional: str, puuid: str, key: str, queue: int, count: int, since: int | None) -> list[str]:
    """Most recent match ids for one queue, paging past the API's 100-per-request limit."""
    ids, start = [], 0
    while len(ids) < count:
        n = min(100, count - len(ids))
        q = f"queue={queue}&start={start}&count={n}" + (f"&startTime={since}" if since else "")
        page = riot(regional, f"/lol/match/v5/matches/by-puuid/{puuid}/ids?{q}", key) or []
        ids += page
        if len(page) < n:
            break
        start += n
    return ids


def scout_player(riot_id: str, reg: tuple, key: str, count: int, queues: list[int], by_id: dict, by_key: dict,
                 since: int | None = None, progress=None, alts: list[str] | None = None, note=None) -> dict:
    """One player's pool. `alts` are more accounts of the same player (smurfs): their games are merged in,
    taking up to `count` matches per queue in total, spread evenly across the accounts."""
    platform, regional, acct = reg
    note = note or (lambda m: print(f"  {m}"))
    accounts, seen = [], set()
    for rid in [riot_id, *(alts or [])]:
        k = re.sub(r"\s+", "", rid).lower()
        if k and k not in seen:
            seen.add(k); accounts.append(rid.strip())
    puuids = []
    for rid in accounts:
        if "#" not in rid:
            note(f"{rid}: no #tag, skipped (op.gg links need Name#TAG)"); continue
        name, tag = rid.rsplit("#", 1)
        acc = riot(acct, f"/riot/account/v1/accounts/by-riot-id/{urllib.parse.quote(name.strip())}/{urllib.parse.quote(tag.strip())}", key)
        if acc:
            puuids.append(acc["puuid"])
        else:
            note(f"{rid}: Riot ID not found")
    if not puuids:
        return None
    ids, owner = [], {}
    for q in queues:
        per = [match_ids(regional, pu, key, q, count, since) for pu in puuids]
        merged = [m for row in zip_longest(*per) for m in row if m]   # newest of each account first, interleaved
        for pu, lst in zip(puuids, per):
            for m in lst:
                owner.setdefault(m, set()).add(pu)
        ids += list(dict.fromkeys(merged))[:count]
    champs, roles = {}, Counter()
    CACHE.mkdir(parents=True, exist_ok=True)
    for i, mid in enumerate(ids, 1):
        f = CACHE / f"{mid}.json"
        if f.exists():
            m = json.loads(f.read_text())
        else:
            m = riot(regional, f"/lol/match/v5/matches/{mid}", key)
            if not m:
                continue
            # keep only what we use, to keep the cache small
            m = {"info": {"gameCreation": m["info"].get("gameCreation"), "gameVersion": m["info"].get("gameVersion"),
                          "participants": [{k: p.get(k) for k in ("puuid", "championName", "teamPosition", "win", "kills", "deaths", "assists")}
                                           for p in m["info"]["participants"]]}}
            f.write_text(json.dumps(m))
        me = next((p for p in m["info"]["participants"] if p["puuid"] in owner.get(mid, ())), None)
        if not me:
            continue
        champ = by_id.get(me["championName"], me["championName"])
        role = POS.get(me.get("teamPosition") or "", "")
        e = champs.setdefault(champ, {"n": 0, "w": 0, "k": 0, "d": 0, "a": 0, "roles": {}})
        e["n"] += 1; e["w"] += 1 if me["win"] else 0
        e["k"] += me["kills"] or 0; e["d"] += me["deaths"] or 0; e["a"] += me["assists"] or 0
        if role:
            e["roles"][role] = e["roles"].get(role, 0) + 1; roles[role] += 1
        if i % 10 == 0:
            print(f"    {riot_id}: {i}/{len(ids)} matches", flush=True)
        if progress:
            progress(i, len(ids))
    mastery = {}
    for pu in puuids:   # mastery adds up across accounts
        for mm in riot(platform, f"/lol/champion-mastery/v4/champion-masteries/by-puuid/{pu}/top?count=20", key) or []:
            c = by_key.get(mm["championId"], str(mm["championId"]))
            mastery[c] = mastery.get(c, 0) + mm["championPoints"]
    games = sum(e["n"] for e in champs.values())
    main = roles.most_common(1)[0][0] if roles else ""
    print(f"  {riot_id}: {games} ranked games on {len(puuids)} account{'s' * (len(puuids) > 1)}, {len(champs)} champions, main role {main or '?'}")
    out = {"riotId": riot_id, "role": main, "games": games, "champs": champs, "mastery": mastery}
    if len(accounts) > 1:
        out["accounts"] = accounts
    return out


def load_store() -> dict:
    return json.loads(SCOUT.read_text(encoding="utf-8")) if SCOUT.exists() else {"teams": {}}


def run_scout(link: str, team: str | None = None, region: str | None = None, count: int = 30, queues=(420,),
              since: str | None = None, on_player=None, on_match=None, on_note=None) -> str:
    """Scout every player in an op.gg multi-search link and save the team to data/scout.json.
    Used by the command line and by scout_server.py (the dashboard's paste box). Returns the team name.
    Raises ValueError for a bad link; SystemExit (with a message) for key problems."""
    note = on_note or (lambda m: print(m, flush=True))
    rg, names = parse_link(link)
    region = (region or rg or "").lower()
    if not region:
        raise ValueError("That doesn't look like an op.gg multi-search link. It should look like op.gg/lol/multisearch/na?summoners=Name%23TAG,...")
    if region not in REGIONS:
        raise ValueError(f"Unknown region '{region}' in the link. Supported: {', '.join(REGIONS)}")
    if not names:
        raise ValueError("No summoner names found in the link")
    key = api_key()
    by_id, by_key = champ_names()
    since_ts = int(time.mktime(time.strptime(since, "%Y-%m-%d"))) if since else None
    note(f"Scouting {len(names)} players on {region.upper()} (up to {count} matches per queue"
         f"{f', since {since}' if since else ''})...")
    players = []
    for k, n in enumerate(names, 1):
        if on_player:
            on_player(k, len(names), n)
        p = scout_player(n, REGIONS[region], key, count, list(queues), by_id, by_key, since_ts, progress=on_match, note=note)
        if p:
            players.append(p)
    if not players:
        raise ValueError("None of the players in the link were found")
    return save_team(team, region, players)


def save_team(team: str | None, region: str, players: list[dict]) -> str:
    team = (team or "").strip() or players[0]["riotId"].split("#")[0] + "'s team"
    store = load_store()   # re-read so a scout that finished meanwhile isn't overwritten
    store["teams"][team] = {"region": region, "fetched": time.strftime("%Y-%m-%d"), "players": players}
    DATA.mkdir(exist_ok=True)
    SCOUT.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    return team


LANES = ("TOP", "JNG", "MID", "BOT", "SUP")


def run_scout_roster(roster: list[dict], team: str | None = None, count: int = 30, queues=(420,), since: str | None = None,
                     on_player=None, on_match=None, on_note=None) -> str:
    """Scout players picked from a pasted roster sheet. Each entry: {"name": main Riot ID, "links": [op.gg links
    with all their accounts], "lanes": ["TOP", ...]}. A player's accounts are merged into one pool, and their lanes
    (from the sheet) are saved with them, so the drafter uses those instead of guessing from solo queue."""
    note = on_note or (lambda m: print(m, flush=True))
    region, todo = None, []
    for r in roster:
        accts, main = [], str(r.get("name") or "").strip()
        for link in r.get("links") or []:
            rg, names = parse_link(str(link))
            region = region or rg
            accts += names
        main = main if "#" in main else (accts[0] if accts else main)
        if not main:
            continue
        todo.append((main, accts, [x for x in LANES if x in (r.get("lanes") or [])]))
    region = (region or "na").lower()
    if region not in REGIONS:
        raise ValueError(f"Unknown region '{region}' in the links. Supported: {', '.join(REGIONS)}")
    if not todo:
        raise ValueError("No players with a Riot ID were picked")
    key = api_key()
    by_id, by_key = champ_names()
    since_ts = int(time.mktime(time.strptime(since, "%Y-%m-%d"))) if since else None
    note(f"Scouting {len(todo)} players on {region.upper()} (up to {count} games each across their accounts)...")
    players = []
    for k, (main, accts, lanes) in enumerate(todo, 1):
        if on_player:
            on_player(k, len(todo), main)
        p = scout_player(main, REGIONS[region], key, count, list(queues), by_id, by_key, since_ts, progress=on_match,
                         alts=accts, note=note)
        if p:
            if lanes:
                p["lanes"] = lanes
            players.append(p)
    if not players:
        raise ValueError("None of the picked players' accounts were found")
    return save_team(team, region, players)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("link", nargs="?", help="op.gg multi-search URL")
    ap.add_argument("--team", help="name for this team in the drafter (default: first player's name)")
    ap.add_argument("--region", help="override region (na, euw, kr, ...) if the link has none")
    ap.add_argument("--count", type=int, default=30, help="recent matches per queue per player (default 30; any number, paged 100 at a time)")
    ap.add_argument("--since", help="only matches on/after this date, YYYY-MM-DD (e.g. the season start); use with a large --count for a full season")
    ap.add_argument("--ids-only", action="store_true", help="just report how many matches each player has (cheap: no match downloads)")
    ap.add_argument("--queues", default="420", help="queue ids: 420 ranked solo, 440 ranked flex (default 420)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--remove")
    a = ap.parse_args()

    store = load_store()
    if a.list or a.remove:
        if a.remove:
            store["teams"].pop(a.remove, None)
            SCOUT.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
        for t, d in store["teams"].items():
            print(f"{t}  ({d['region']}, {d['fetched']}): " + ", ".join(f"{p['riotId']} {p['role']}" for p in d["players"]))
        return
    if not a.link:
        ap.error("give an op.gg multi-search link")

    queues = [int(q) for q in a.queues.split(",")]
    if a.ids_only:
        region, names = parse_link(a.link)
        region = (a.region or region or "").lower()
        if region not in REGIONS:
            sys.exit(f"Unknown region '{region}'. Use --region with one of: {', '.join(REGIONS)}")
        key = api_key()
        since = int(time.mktime(time.strptime(a.since, "%Y-%m-%d"))) if a.since else None
        for n in names:
            if "#" not in n:
                continue
            nm, tag = n.rsplit("#", 1)
            acc = riot(REGIONS[region][2], f"/riot/account/v1/accounts/by-riot-id/{urllib.parse.quote(nm)}/{urllib.parse.quote(tag)}", key)
            if acc:
                total = sum(len(match_ids(REGIONS[region][1], acc["puuid"], key, q, a.count, since)) for q in queues)
                print(f"  {n}: {total} matches{f' since {a.since}' if a.since else ''} (queues {a.queues}, capped at {a.count})", flush=True)
        return
    try:
        team = run_scout(a.link, a.team, a.region, a.count, queues, a.since)
    except ValueError as e:
        sys.exit(str(e))
    print(f"Saved '{team}' to {SCOUT}. Rebuild with: python build.py  (website: python build_site.py)")


if __name__ == "__main__":
    main()
