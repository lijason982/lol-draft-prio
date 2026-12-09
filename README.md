# LoL Pro Draft Priority

Champion prio and draft-timing stats from GRID's Riot Open Access API.

**Live site:** https://claude.ai/artifact/RuPiREaBkPFtmBPUq7yDcG

## Setup
Create `.env` (git-ignored) with your key from portal.grid.gg → API Keys:
```
GRID_API_KEY=...
```

## Use
```
python introspect.py                               # optional: check the API schema
python fetch.py --from 2025-01-01 --to 2026-12-31  # downloads + caches finished series
python build.py                                    # writes dashboard.html
```
Open `dashboard.html` in a browser. Re-run `fetch.py` then `build.py` to add new games;
cached series aren't re-downloaded.

## Domestic vs international
`build.py` classifies tournaments by name (`INTERNATIONAL` and `PLAYOFFS` regexes at the top).
Worlds, MSI, First Stand, EWC, Asian Games and All-Stars count as international; everything else
(regular splits, playoffs, domestic cups) is domestic. `build.py` prints every tournament name
so you can check the split.

## Metrics
- **Prio score**: average over games of (21 − earliest draft action #)/20 × 100. A first ban scores 1.0, a B1 pick 0.7, an R5 pick 0.05, not drafted 0.
- **Presence / Pick / Ban %**: share of filtered games.
- **Best window**: the pick window (B1, B2–B3, R1–R2, R3, B4–B5, R4, R5) with the highest win rate shrunk toward 50%; needs at least 3 games.
- **Blind vs counter**: whether the enemy laner was already locked in when the champion was picked.

## Player pools (Drafter)

`scout.py` turns an op.gg multi-search link into solo-queue champion pools using the **official Riot API**
(op.gg is only parsed for Riot IDs and region, never fetched).

1. Get a key at https://developer.riotgames.com (dev keys expire every 24h) and put it in `.env` as `RIOT_API_KEY=...`.
2. `python scout.py "https://op.gg/lol/multisearch/na?summoners=Name%23TAG,..." --team "Opponent"`
   (`--count 30` matches per player, `--queues 420,440` to add flex; `--list` / `--remove NAME` to manage teams).
   **Or paste links instead:** run `python scout_server.py`. It opens the dashboard locally with a **Scout from op.gg**
   button in the Drafter: paste the link, name the team, pick how many games, and the team appears in the player-pool
   menus when it's done. It listens only on 127.0.0.1 and uses the same key from `.env`. (Not available on the
   published website, which can't call Riot's API; use Import scout.json there.)
   **Roster sheet:** in the same box, choose *Roster sheet* and paste rows copied from Excel or Google Sheets
   (with a header row: Main Account, Multi, Top, Jungle, Mid, ADC, Support; values Main Role / Secondary Role / No).
   Tick a team's players and scout: every account in a player's op.gg link is merged into one pool, and their lanes
   come from the sheet (Main Role lanes; a lane nobody on the team mains goes to whoever lists it as Secondary).
   The pasted sheet stays in that browser only.
   For a whole season, like op.gg's default view: `--since 2026-01-08 --count 3000`. Check sizes first with `--ids-only`
   (no downloads). A development key allows about 100 matches per 2 minutes; downloaded matches are cached in
   `data/riot_matches/`, so later refreshes only fetch new games.
3. `python build.py` (or `build_site.py`), or use **Import scout.json** in the Drafter tab (saved in that browser only).

In the Drafter, pick a scouted team per side and a weight (Off / Light / Strong). Picks are boosted by the lane
player's ranked games and win rate on the champion, bans lean toward the enemy's comfort picks, pocket picks
(≥3 ranked games) appear even if pros never took them, and counter-picks gain a "Pool" column.
