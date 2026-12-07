"""Download LoL pro series (Central Data) and their final draft/results (Series State).

Usage:
  python fetch.py --from 2026-01-01 --limit 5     # test: list, then download 5 series
  python fetch.py --from 2026-01-01               # everything in the default leagues
  python fetch.py --leagues all                   # include tier-2/3 leagues too

The series list is saved page by page (data/series_index.json), so an interrupted run
resumes. Finished series are cached in data/series/<id>.json and never re-downloaded.
"""
import argparse
import json
import re
import time
from pathlib import Path

from grid_client import CENTRAL, SERIES_STATE, gql

DATA = Path(__file__).resolve().parent / "data"
SERIES_DIR = DATA / "series"
INDEX = DATA / "series_index.json"
LOL_TITLE_ID = "3"
# Tournament-name filter for which series get downloaded (edit freely).
DEFAULT_LEAGUES = (r"\bLCK\b|\bLPL\b|\bLEC\b|\bLTA\b|\bLCP\b|\bCBLOL\b|\bLCS\b|\bPCS\b|\bVCS\b|\bLJL\b"
                   r"|world|\bmsi\b|mid[- ]season|first stand|esports world cup|\bewc\b|asian games")

LIST_Q = """
query($after: String, $gte: String, $lte: String) {
  allSeries(
    first: 50, after: $after,
    filter: { titleId: %s, types: ESPORTS, startTimeScheduled: { gte: $gte, lte: $lte } }
    orderBy: StartTimeScheduled, orderDirection: ASC
  ) {
    totalCount
    pageInfo { hasNextPage endCursor }
    edges { node {
      id startTimeScheduled
      tournament { id name nameShortened }
      teams { baseInfo { id name nameShortened } }
    } }
  }
}""" % LOL_TITLE_ID

STATE_Q = """
query($id: ID!) {
  seriesState(id: $id) {
    id finished startedAt
    teams { id name won }
    games {
      id sequenceNumber finished
      titleVersion { name }
      draftActions { sequenceNumber type drafter { id type } draftable { id type name } }
      teams {
        id name side won
        players {
          id name roles { id } character { id name } kills deaths killAssistsGiven
          inventory { items { id name quantity equipped } }
        }
      }
    }
  }
}"""
QUERY_VERSION = 2  # bump when STATE_Q gains fields; older cached files are re-downloaded


def is_current(path: Path) -> bool:
    """Cached and downloaded with the current query version."""
    if not path.exists():
        return False
    return json.loads(path.read_text()).get("_v", 1) >= QUERY_VERSION


def load_index() -> dict:
    return {s["id"]: s for s in json.loads(INDEX.read_text())} if INDEX.exists() else {}


def list_series(gte: str, lte: str, index: dict) -> None:
    # Resume an interrupted listing of the same window from where it stopped.
    prog_path = DATA / "list_progress.json"
    prog = json.loads(prog_path.read_text()) if prog_path.exists() else {}
    start = prog["reached"] if prog.get("gte") == gte and prog.get("lte") == lte else gte
    if start != gte:
        print(f"  resuming listing from {start[:10]}", flush=True)
    after, page, t0 = None, 0, time.time()
    while True:
        d = gql(CENTRAL, LIST_Q, {"after": after, "gte": start, "lte": lte})["allSeries"]
        page += 1
        for e in d["edges"]:
            index[e["node"]["id"]] = e["node"]
        INDEX.write_text(json.dumps(list(index.values())))
        if d["edges"]:
            prog_path.write_text(json.dumps({"gte": gte, "lte": lte,
                                             "reached": d["edges"][-1]["node"]["startTimeScheduled"]}))
        total = d.get("totalCount") or 0
        last = d["edges"][-1]["node"]["startTimeScheduled"][:10] if d["edges"] else "-"
        print(f"  list page {page}/{-(-total // 50) or '?'}  (up to {last}, {time.time() - t0:.0f}s)", flush=True)
        if not d["pageInfo"]["hasNextPage"]:
            prog_path.unlink(missing_ok=True)  # window fully listed
            return
        after = d["pageInfo"]["endCursor"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="gte", default="2026-01-01")
    ap.add_argument("--to", dest="lte", default=time.strftime("%Y-%m-%d"))
    ap.add_argument("--limit", type=int, default=0, help="only download N new series (testing)")
    ap.add_argument("--leagues", default=DEFAULT_LEAGUES, help="tournament-name regex, or 'all'")
    ap.add_argument("--skip-list", action="store_true", help="reuse the saved series list")
    a = ap.parse_args()

    SERIES_DIR.mkdir(parents=True, exist_ok=True)
    gte, lte = a.gte + "T00:00:00Z", a.lte + "T23:59:59Z"
    index = load_index()
    if not a.skip_list:
        print("Listing series (about 17s per page of 50)...", flush=True)
        list_series(gte, lte, index)

    league = None if a.leagues == "all" else re.compile(a.leagues, re.I)
    window = [s for s in index.values() if gte <= (s.get("startTimeScheduled") or "") <= lte]
    wanted = [s for s in window if not league or league.search((s.get("tournament") or {}).get("name") or "")]
    todo = [s for s in wanted if not is_current(SERIES_DIR / f"{s['id']}.json")]
    todo.sort(key=lambda s: s["startTimeScheduled"])
    print(f"{len(window)} series in window, {len(wanted)} match leagues, {len(todo)} not yet downloaded", flush=True)
    if a.limit:
        todo = todo[: a.limit]

    got = skipped = 0
    t0 = time.time()
    for i, s in enumerate(todo, 1):
        try:
            st = gql(SERIES_STATE, STATE_Q, {"id": s["id"]}).get("seriesState")
        except RuntimeError as e:
            print(f"  {s['id']}: {str(e)[:150]}", flush=True)
            skipped += 1
            continue
        if not st or not st.get("finished"):
            skipped += 1
        else:
            st["_v"] = QUERY_VERSION
            (SERIES_DIR / f"{s['id']}.json").write_text(json.dumps(st))
            got += 1
        print(f"  {i}/{len(todo)} {s['startTimeScheduled'][:10]} {(s.get('tournament') or {}).get('name', '')[:60]}"
              f"  ({time.time() - t0:.0f}s)", flush=True)
    print(f"saved {got} finished series, skipped {skipped} (unfinished/no data)")
    fetch_player_roles()


PLAYERS = DATA / "players.json"


def fetch_player_roles() -> None:
    """Series State leaves roles empty, so look up each player's registered role once."""
    known = json.loads(PLAYERS.read_text()) if PLAYERS.exists() else {}
    ids = set()
    for f in SERIES_DIR.glob("*.json"):
        for g in json.loads(f.read_text()).get("games") or []:
            for t in g.get("teams") or []:
                ids |= {p["id"] for p in t.get("players") or [] if p.get("id")}
    todo = sorted(ids - known.keys())
    if todo:
        print(f"Looking up roles for {len(todo)} new players (~0.6s each)...", flush=True)
    for i, pid in enumerate(todo, 1):
        try:
            p = gql(CENTRAL, "query($id: ID!) { player(id: $id) { nickname roles { name } } }", {"id": pid}).get("player")
        except RuntimeError:
            p = None
        known[pid] = [r["name"] for r in (p or {}).get("roles") or []]
        if i % 25 == 0 or i == len(todo):
            PLAYERS.write_text(json.dumps(known))
            print(f"  players {i}/{len(todo)}", flush=True)


if __name__ == "__main__":
    main()
