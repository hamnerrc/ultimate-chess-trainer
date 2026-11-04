#!/usr/bin/env python3
"""
Local server for the trainer: serves web/ and, for the Best Move tab,
new positions from the pool as they are generated.

  python3 serve.py              # http://localhost:8765
  python3 serve.py --generate   # also keep generating positions in the background

Note: browsers keep localStorage per address. Progress saved when you
opened web/index.html as a file is NOT visible at http://localhost:8765.
Use Back up on the old page and Restore here once.
"""

import argparse
import json
import subprocess
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from bm.common import connect_pool  # noqa: E402
from bm.export import make_row  # noqa: E402


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT / "web"), **kw)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/api/pool":
            q = parse_qs(url.query)
            after = int(q.get("after", ["0"])[0])
            limit = min(1000, int(q.get("limit", ["500"])[0]))
            conn = connect_pool()
            rows = conn.execute(
                "SELECT rowid, key, band, source, ply, played, result FROM candidates "
                "WHERE status=1 AND rowid>? ORDER BY rowid LIMIT ?",
                (after, limit),
            ).fetchall()
            conn.close()
            body = json.dumps({"rows": [make_row(*r) for r in rows]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def end_headers(self):
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, *args):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--threads", type=int, default=1, help="Stockfish threads for generation")
    args = ap.parse_args()
    proc = None
    if args.generate:
        # nice: the browser and the rest of the machine come first
        proc = subprocess.Popen(
            ["nice", "-n", "15", sys.executable, "-m", "bm.generate", "--threads", str(args.threads)],
            cwd=ROOT,
        )
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Trainer at http://localhost:{args.port}" + (" (generating positions)" if proc else ""), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if proc:
            proc.terminate()


if __name__ == "__main__":
    main()
