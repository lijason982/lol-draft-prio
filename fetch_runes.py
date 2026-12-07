"""Download pro rune pages + summoner spells from Leaguepedia (lol.fandom.com, Cargo API; content CC BY-SA 3.0).

GRID's feed has no runes, so build.py matches these rows to GRID games by date (±1 day) and the 10 champions.
Usage:  python fetch_runes.py          # covers the date range of data/games.json; cached per month
        python fetch_runes.py --refresh  # re-download every month (otherwise only the newest month is refreshed)
Writes data/leaguepedia/runes_YYYY-MM.json: [[gameId, "YYYY-MM-DD HH:MM", champion, runes, spells, win], ...]
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "data" / "leaguepedia"
API = "https://lol.fandom.com/api.php"
UA = "lol-draft-prio/1.0 (personal pro-draft stats tool)"
FIELDS = "GameId,DateTime_UTC,Champion,Runes,SummonerSpells,PlayerWin"
# Only the competitions GRID's Open Access data covers (Leaguepedia page prefixes); everything else is skipped.
LEAGUES = ["LPL/%", "LCK/%", "LEC/%", "CBLOL/%", "LCP/%", "LCS/%", "LJL/%",
           "%World Championship%", "%Mid-Season Invitational%", "%First Stand%"]


def cargo(where: str, offset: int, tries: int = 8) -> list[dict]:
    q = urllib.parse.urlencode({"action": "cargoquery", "format": "json", "tables": "ScoreboardPlayers", "fields": FIELDS,
                                "where": where, "order_by": "DateTime_UTC,GameId", "limit": 500, "offset": offset})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{API}?{q}", headers={"User-Agent": UA}), timeout=60) as r:
                d = json.loads(r.read())
        except (urllib.error.URLError, TimeoutError) as e:
            wait = 5 * (attempt + 1)
            print(f"    network error ({e}); retrying in {wait}s", flush=True)
            time.sleep(wait)
            continue
        if "error" in d:   # e.g. ratelimited
            wait = 10 * (attempt + 1)
            print(f"    Leaguepedia says: {d['error'].get('code')}; waiting {wait}s", flush=True)
            time.sleep(wait)
            continue
        return [row["title"] for row in d.get("cargoquery", [])]
    raise RuntimeError("Leaguepedia kept refusing; try again later")


def month_starts(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= last[:7]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    games = json.loads((ROOT / "data" / "games.json").read_text())
    dates = sorted(g["d"] for g in games if g.get("d"))
    if not dates:
        sys.exit("data/games.json has no games; run fetch.py and build.py first")
    OUT.mkdir(parents=True, exist_ok=True)
    months = month_starts(dates[0], dates[-1])
    for i, ym in enumerate(months):
        f = OUT / f"runes_{ym}.json"
        newest = i == len(months) - 1
        if f.exists() and not newest and "--refresh" not in sys.argv:
            continue
        y, m = int(ym[:4]), int(ym[5:7])
        nxt = f"{y + (m == 12):04d}-{1 if m == 12 else m + 1:02d}"
        leagues = " OR ".join(f"OverviewPage LIKE '{x}'" for x in LEAGUES)
        where = (f"DateTime_UTC >= '{ym}-01' AND DateTime_UTC < '{nxt}-01' AND Runes IS NOT NULL AND Runes != '' AND ({leagues})")
        rows, off = [], 0
        while True:
            page = cargo(where, off)
            rows += [[r.get("GameId"), (r.get("DateTime UTC") or "")[:16], r.get("Champion"), r.get("Runes"),
                      r.get("SummonerSpells"), 1 if r.get("PlayerWin") == "Yes" else 0] for r in page]
            print(f"  {ym}: {len(rows)} rows", flush=True)
            if len(page) < 500:
                break
            off += 500
            time.sleep(4.0)   # Leaguepedia rate-limits bursts
        f.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        time.sleep(4.0)
    total = sum(len(json.loads(p.read_text(encoding="utf-8"))) for p in OUT.glob("runes_*.json"))
    print(f"Leaguepedia rune rows cached: {total} in {OUT}")


if __name__ == "__main__":
    main()
