"""Download team logos, short names and colours from GRID for every team in data/games.json.

Usage:  python fetch_teams.py            # only teams not cached yet
        python fetch_teams.py --refresh  # re-download everything
Writes data/teams.json  {name: {"id", "short", "color", "logo": "<file in data/team_logos/>"}}
"""
import json
import sys
import urllib.request
from pathlib import Path

from grid_client import CENTRAL, gql

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
LOGOS = DATA / "team_logos"
Q = "query($id:ID!){ team(id:$id){ id name nameShortened logoUrl colorPrimary } }"


def sniff(b: bytes) -> str | None:
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b[:3] == b"\xff\xd8\xff":
        return "jpg"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    head = b[:400].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in b[:2000].lower()):
        return "svg"
    return None


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    names = {n for g in json.loads((DATA / "games.json").read_text()) for n in g["tm"]}
    ids = {}
    idx = json.loads((DATA / "series_index.json").read_text())
    for s in (idx.values() if isinstance(idx, dict) else idx):
        for t in s.get("teams") or []:
            b = t.get("baseInfo") or {}
            if b.get("name") in names:
                ids[b["name"]] = b["id"]
    for f in (DATA / "series").glob("*.json"):   # series-state names can differ from the schedule's
        for t in json.loads(f.read_text()).get("teams") or []:
            if t.get("name") in names and t.get("id"):
                ids.setdefault(t["name"], t["id"])
    out_f = DATA / "teams.json"
    out = {} if "--refresh" in sys.argv or not out_f.exists() else json.loads(out_f.read_text(encoding="utf-8"))
    LOGOS.mkdir(parents=True, exist_ok=True)
    todo = [n for n in sorted(ids) if n not in out]
    for i, name in enumerate(todo, 1):
        t = gql(CENTRAL, Q, {"id": ids[name]}).get("team") or {}
        rec = {"id": ids[name], "short": t.get("nameShortened") or "", "color": t.get("colorPrimary") or "", "logo": "", "url": t.get("logoUrl") or ""}
        if t.get("logoUrl"):
            try:
                req = urllib.request.Request(t["logoUrl"], headers={"User-Agent": "lol-draft-prio"})
                data = urllib.request.urlopen(req, timeout=60).read()
                ext = sniff(data)
                if ext and ext != "svg":          # raster only; SVGs could carry scripts
                    f = LOGOS / f"{ids[name]}.{ext}"
                    f.write_bytes(data)
                    rec["logo"] = f.name
            except Exception as e:
                print(f"  {name}: logo download failed ({e})")
        out[name] = rec
        print(f"  {i}/{len(todo)} {name}: {'logo' if rec['logo'] else 'no logo'}", flush=True)
    out_f.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"teams.json: {len(out)} teams, {sum(1 for r in out.values() if r['logo'])} with logos; missing ids: {sorted(names - set(ids))}")


if __name__ == "__main__":
    main()
