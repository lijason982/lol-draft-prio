"""Build a self-contained website in site/ (for hosting, e.g. as a claude.ai artifact or any static host).

Usage:  python build_site.py                # scouted player pools are NOT included
        python build_site.py --with-scout   # also bundle data/scout.json into the site

site/index.html   the dashboard (loads the files below by relative path)
site/data.json    games, item table, flex overrides
site/dd.json      champion/item icon positions + item tags from Riot Data Dragon
site/img/champ/   128px champion icons; site/img/splash/  champion splash art; site/img/item*.png  item sprite sheets
"""
import json
import struct
import sys
import urllib.error
import urllib.request
from pathlib import Path

import build

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
DD = "https://ddragon.leagueoflegends.com"


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "lol-draft-prio-site-builder"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def png_size(data: bytes) -> tuple[int, int]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    return struct.unpack(">II", data[16:24])


def main():
    build.main()  # refresh data/games.json and the item table
    games = json.loads((build.DATA / "games.json").read_text())
    SITE.mkdir(exist_ok=True)
    (SITE / "img").mkdir(exist_ok=True)

    v = json.loads(get(f"{DD}/api/versions.json"))[0]
    champs = json.loads(get(f"{DD}/cdn/{v}/data/en_US/champion.json"))["data"]
    items = json.loads(get(f"{DD}/cdn/{v}/data/en_US/item.json"))["data"]

    sheets: dict[str, tuple[int, int]] = {}

    def sheet(name: str) -> tuple[int, int]:
        if name not in sheets:
            data = get(f"{DD}/cdn/{v}/img/sprite/{name}")
            sheets[name] = png_size(data)
            (SITE / "img" / name).write_bytes(data)
        return sheets[name]

    def sp(img: dict) -> list:
        w, h = sheet(img["sprite"])
        return [img["sprite"], img["x"], img["y"], w, h]

    norm = lambda s: "".join(ch for ch in s.lower() if "a" <= ch <= "z")
    used_items = {norm(name) for name, _ in build.ITEM_TABLE}
    # Champions: full 120px square icons (sharp at 64px on high-DPI screens), one file each, cached per patch.
    cdir = SITE / "img" / "champ"
    cdir.mkdir(parents=True, exist_ok=True)
    stamp = cdir / ".version"
    if not stamp.exists() or stamp.read_text() != v:
        for f in cdir.glob("*.png"):
            f.unlink()
    champ_map = {}
    for i, c in enumerate(champs.values(), 1):
        f = cdir / c["image"]["full"]
        if not f.exists():
            data = get(f"{DD}/cdn/{v}/img/champion/{c['image']['full']}")
            png_size(data)  # sanity check: it's a PNG
            f.write_bytes(data)
            if i % 25 == 0:
                print(f"  champion icons {i}/{len(champs)}", flush=True)
        champ_map[norm(c["name"])] = champ_map[norm(c["id"])] = "champ/" + c["image"]["full"]
    stamp.write_text(v)
    # Riot's lane (position) icons for the drafter's lane filter, from the client files mirrored by CommunityDragon.
    pdir = SITE / "img" / "pos"
    pdir.mkdir(parents=True, exist_ok=True)
    for pos in ("top", "jungle", "middle", "bottom", "utility"):
        f = pdir / f"{pos}.png"
        if not f.exists():
            data = get("https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/"
                       f"position-selector/positions/icon-position-{pos}.png")
            png_size(data)
            f.write_bytes(data)
    # Splash art (wide 1280x720 'centered' crops) for the drafter's broadcast-style pick slots. Not versioned
    # by patch on Riot's CDN, so kept across rebuilds; only new champions are downloaded.
    sdir = SITE / "img" / "splash"
    sdir.mkdir(parents=True, exist_ok=True)
    new = 0
    for c in champs.values():
        f = sdir / f"{c['id']}.jpg"
        if f.exists():
            continue
        try:
            data = get(f"{DD}/cdn/img/champion/centered/{c['id']}_0.jpg")
        except urllib.error.HTTPError:
            try:
                data = get(f"{DD}/cdn/img/champion/splash/{c['id']}_0.jpg")
            except urllib.error.HTTPError:
                print(f"  no splash art for {c['id']} on Data Dragon; the drafter shows its icon instead"); continue
        if data[:2] != bytes([0xFF, 0xD8]):  # JPEG magic
            print(f"  splash for {c['id']}: not a JPEG, skipped"); continue
        f.write_bytes(data); new += 1
        if new % 25 == 0:
            print(f"  splash art {new} new", flush=True)
    for old in (SITE / "img").glob("champion*.png"):   # old 48px sprite sheets
        old.unlink()
    item_map = {}
    for iid, it in items.items():
        key = norm(it["name"])
        if key not in used_items or (it.get("maps") or {}).get("11") is False:
            continue
        item_map[key] = {"id": iid, "tags": it.get("tags", []), "into": it.get("into", []),
                         "gold": {"total": (it.get("gold") or {}).get("total", 0)}, "sp": sp(it["image"])}

    # Rune + summoner spell icons for the Matchups & Items runes card (rune pages come from Leaguepedia via build.py).
    rdir, sdir2 = SITE / "img" / "rune", SITE / "img" / "spell"
    rdir.mkdir(parents=True, exist_ok=True); sdir2.mkdir(parents=True, exist_ok=True)
    rune_map, spell_map = {}, {}
    for tree in json.loads(get(f"{DD}/cdn/{v}/data/en_US/runesReforged.json")):
        for si, slot in enumerate(tree["slots"]):
            for r in slot["runes"]:
                f = rdir / f"{norm(r['name'])}.png"
                if not f.exists():
                    data = get(f"{DD}/cdn/img/{r['icon']}"); png_size(data); f.write_bytes(data)
                rune_map[norm(r["name"])] = {"img": f"rune/{f.name}", "tree": tree["name"], "key": si == 0}
    for sp in json.loads(get(f"{DD}/cdn/{v}/data/en_US/summoner.json"))["data"].values():
        if "CLASSIC" not in sp.get("modes", []):
            continue
        f = sdir2 / sp["image"]["full"]
        if not f.exists():
            data = get(f"{DD}/cdn/{v}/img/spell/{sp['image']['full']}"); png_size(data); f.write_bytes(data)
        spell_map[norm(sp["name"])] = f"spell/{f.name}"

    # Team logos (from fetch_teams.py) go into ONE sprite sheet (img/teams.webp, 96px cells): an artifact holds
    # at most 512 files, and one small sheet loads faster than 100 separate logos. Needs Pillow; without it the
    # site shows team short names instead.
    teams = build.load_teams()
    for r in teams.values():
        r.pop("url", None)
    try:
        from PIL import Image
        names = [n for n, r in sorted(teams.items()) if r.get("logo") and (build.DATA / "team_logos" / r["logo"]).is_file()]
        cols, cell = 10, 96
        rows = max(1, -(-len(names) // cols))
        sheet = Image.new("RGBA", (cols * cell, rows * cell), (0, 0, 0, 0))
        for i, n in enumerate(names):
            im = Image.open(build.DATA / "team_logos" / teams[n]["logo"]).convert("RGBA")
            im.thumbnail((cell, cell), Image.LANCZOS)
            sheet.paste(im, ((i % cols) * cell + (cell - im.width) // 2, (i // cols) * cell + (cell - im.height) // 2), im)
            teams[n]["sp"] = [i % cols, i // cols, cols, rows]
        sheet.save(SITE / "img" / "teams.webp", "WEBP", quality=88, method=6)
    except ImportError:
        print("  Pillow not installed: team logos skipped on the site (pip install pillow)")
    for r in teams.values():
        r.pop("logo", None)
    (SITE / "data.json").write_text(json.dumps({"games": games, "items": build.ITEM_TABLE, "runes": build.RUNE_TABLE, "teams": teams, "flex": build.load_flex(),
                                               "scout": build.load_scout() if "--with-scout" in sys.argv else None}, ensure_ascii=False, separators=(",", ":")),
                                   encoding="utf-8")
    (SITE / "dd.json").write_text(json.dumps({"v": v, "champ": champ_map, "item": item_map, "rune": rune_map, "spell": spell_map}, separators=(",", ":")))
    tpl = (ROOT / "dashboard_template.html").read_text(encoding="utf-8")
    (SITE / "index.html").write_text(tpl.replace("/*__SITE__*/false", "true"), encoding="utf-8")
    print(f"site/: index.html, data.json ({len(games)} games), dd.json (Data Dragon {v}), {len(sheets)} sprite sheets")


if __name__ == "__main__":
    main()
