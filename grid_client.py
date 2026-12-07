"""Minimal GRID Open Access GraphQL client (stdlib only).

The API key is read from the GRID_API_KEY environment variable or from a
`.env` file next to this script (line: GRID_API_KEY=...). Never commit .env.
"""
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

CENTRAL = "https://api-op.grid.gg/central-data/graphql"
SERIES_STATE = "https://api-op.grid.gg/live-data-feed/series-state/graphql"
ROOT = Path(__file__).resolve().parent


def api_key() -> str:
    key = os.environ.get("GRID_API_KEY")
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("GRID_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key or key == "PASTE_YOUR_KEY_HERE":
        raise SystemExit(f"Missing GRID_API_KEY: paste your key into {env}")
    return key


def gql(endpoint: str, query: str, variables: dict | None = None, retries: int = 5) -> dict:
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    for attempt in range(retries):
        req = urllib.request.Request(
            endpoint, data=body, method="POST",
            headers={"Content-Type": "application/json", "x-api-key": api_key()},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and attempt < retries - 1:
                time.sleep(min(60, 2 ** attempt * 5))
                continue
            raise SystemExit(f"HTTP {e.code}: {e.read()[:500]!r}")
        if out.get("errors"):
            msg = json.dumps(out["errors"])[:800]
            if "rate" in msg.lower() and attempt < retries - 1:
                time.sleep(min(60, 2 ** attempt * 5))
                continue
            if not out.get("data"):
                raise RuntimeError(msg)
        return out.get("data") or {}
    raise RuntimeError("retries exhausted")
