"""Local dashboard with a paste box for op.gg multi-search links.

Usage:  python scout_server.py            -> opens http://127.0.0.1:8777 in your browser
        python scout_server.py --port 9000 --no-build --no-open

The page is the normal dashboard plus a "Scout from op.gg" box in the Drafter. Pasting a link runs the same
scouting as scout.py (official Riot API, key read from .env) and the team appears in the player-pool menus.
Only listens on 127.0.0.1, so nothing outside this computer can reach it. Stop it with Ctrl+C.
"""
import argparse
import json
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import build
import scout

ROOT = build.ROOT
JOB = {"state": "idle"}           # the one scouting job that can run at a time
LOCK = threading.Lock()


def run_job(link: str, team: str, count: int, since: str | None, roster: list | None = None) -> None:
    def on_player(k, n, name):
        with LOCK:
            JOB.update(player=name, playerNo=k, players=n, done=0, total=0)

    def on_match(i, n):
        with LOCK:
            JOB.update(done=i, total=n)

    def on_note(msg):
        with LOCK:
            JOB.setdefault("notes", []).append(msg)

    try:
        if roster:
            name = scout.run_scout_roster(roster, team or None, count, (420,), since, on_player, on_match, on_note)
        else:
            name = scout.run_scout(link, team or None, None, count, (420,), since, on_player, on_match, on_note)
        with LOCK:
            JOB.update(state="done", team=name)
    except SystemExit as e:          # api_key()/riot() exit with a message for key problems
        with LOCK:
            JOB.update(state="error", error=str(e.code))
    except ValueError as e:
        with LOCK:
            JOB.update(state="error", error=str(e))
    except Exception as e:
        traceback.print_exc()
        with LOCK:
            JOB.update(state="error", error=f"{type(e).__name__}: {e}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):   # keep the console quiet except for errors
        pass

    def _local(self) -> bool:
        # Reject requests addressed to another host name (DNS rebinding) or sent by other web pages.
        host = (self.headers.get("Host") or "").split(":")[0]
        origin = self.headers.get("Origin")
        ok_origin = origin is None or origin.split("://", 1)[-1].split(":")[0] in ("127.0.0.1", "localhost")
        return host in ("127.0.0.1", "localhost") and ok_origin

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if not self._local():
            return self._json({"error": "forbidden"}, 403)
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            html = (ROOT / "dashboard.html").read_text(encoding="utf-8")
            html = html.replace("/*__LOCALSCOUT__*/false", "true")
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if path == "/api/scout":
            return self._json(scout.load_store())
        if path == "/api/job":
            with LOCK:
                return self._json(dict(JOB))
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._local() or not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._json({"error": "forbidden"}, 403)
        if self.path != "/api/scout":
            return self._json({"error": "not found"}, 404)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            link = str(body.get("link") or "").strip()
            team = str(body.get("team") or "").strip()[:60]
            count = max(1, min(int(body.get("count") or 30), 3000))
            since = body.get("since") or None
            if since is not None and not (isinstance(since, str) and len(since) == 10):
                raise ValueError("bad date")
            roster = None
            if body.get("roster") is not None:   # players picked from a pasted roster sheet
                roster = [{"name": str(r.get("name") or "")[:60],
                           "links": [str(x)[:2000] for x in (r.get("links") or [])][:5],
                           "lanes": [str(x) for x in (r.get("lanes") or [])][:5]} for r in body["roster"][:10]]
        except (ValueError, TypeError, AttributeError):
            return self._json({"error": "Bad request"}, 400)
        if not link and not roster:
            return self._json({"error": "Paste an op.gg multi-search link"}, 400)
        with LOCK:
            if JOB.get("state") == "running":
                return self._json({"error": "A scout is already running"}, 409)
            JOB.clear()
            JOB.update(state="running", team=team, done=0, total=0, notes=[])
        threading.Thread(target=run_job, args=(link, team, count, since, roster), daemon=True).start()
        self._json({"ok": True})


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8777)
    ap.add_argument("--no-build", action="store_true", help="serve the existing dashboard.html without rebuilding")
    ap.add_argument("--no-open", action="store_true", help="don't open a browser tab")
    a = ap.parse_args()
    if not a.no_build or not (ROOT / "dashboard.html").exists():
        print("Building dashboard.html...")
        build.main()
    url = f"http://127.0.0.1:{a.port}/"
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"\nDashboard with op.gg paste box: {url}  (Drafter tab)\nPress Ctrl+C to stop.")
    if not a.no_open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
