"""Local PCB observer. Only reads completed snapshots in one dedicated spool."""

import argparse
import json
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parents[1]
PAGE = Path(__file__).with_suffix(".html")
SPOOL = ROOT / "build/pcb-live"


class Frames:
    def __init__(self, path):
        self.path = path
        self.seen = {}
        self.lock = threading.Lock()

    def after(self, cursor):
        with self.lock:
            for f in self.path.glob("aieda-frame-???.json"):
                if (
                    not re.fullmatch(r"aieda-frame-\d{3}\.json", f.name)
                    or f.is_symlink()
                ):
                    continue
                try:
                    st = f.stat()
                    key = st.st_mtime_ns, st.st_size
                    if st.st_size > 16_000_000 or self.seen.get(f, [None])[0] == key:
                        continue
                    item = json.loads(f.read_bytes())
                    if isinstance(item, dict) and type(item.get("time")) is int:
                        self.seen[f] = key, item["time"]
                except (ValueError, OSError):
                    continue
            frames = []
            total = 0
            for time, f in sorted(
                (t, f) for f, (_, t) in self.seen.items() if t > cursor
            ):
                try:
                    if f.is_symlink():
                        continue
                    raw = f.read_bytes()
                    if json.loads(raw)["time"] != time:
                        continue
                    frames.append(raw)
                    total += len(raw)
                    if total > 3_000_000 or len(frames) >= 12:
                        break
                except (OSError, ValueError, TypeError, KeyError):
                    continue
            return b"[" + b",".join(frames) + b"]"


def serve(directory, port):
    directory.mkdir(parents=True, exist_ok=True)
    frames = Frames(directory)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            host = "127.0.0.1:" + str(self.server.server_port)
            if (
                self.headers.get("Host") != host
                or self.headers.get("Sec-Fetch-Site") == "cross-site"
            ):
                return self.send_error(403)
            target = urlsplit(self.path)
            if target.path == "/":
                body = PAGE.read_bytes()
                mime = "text/html; charset=utf-8"
            elif target.path == "/frames":
                try:
                    cursor = int(parse_qs(target.query).get("after", ["0"])[0])
                except ValueError:
                    return self.send_error(400)
                body = frames.after(cursor)
                mime = "application/json"
            else:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def export(target, directory, design=None):
    if design:
        rows = [json.loads(design.read_bytes())]
    else:
        frames = Frames(directory)
        rows = []
        while chunk := json.loads(frames.after(rows[-1]["time"] if rows else 0)):
            rows.extend(chunk)
            if len(rows) >= 160:
                break
    if not rows:
        raise ValueError("No preview frames. Specify --design path/to/design.json")
    # Exclude the source declaration and unrelated electrical reports.
    data = [
        {
            k: r[k]
            for k in ("board", "routes", "phase", "time", "revision", "key")
            if k in r
        }
        for r in rows
    ]
    literal = json.dumps(data, separators=(",", ":"), allow_nan=False).replace(
        "<", "\\u003c"
    )
    html = PAGE.read_text(encoding="utf-8").replace(
        'type="application/json">[]', 'type="application/json">' + literal, 1
    )
    with target.open("x", encoding="utf-8") as file:
        file.write(html)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SPOOL)
    parser.add_argument("--port", type=int, default=8774)
    parser.add_argument("--open", action="store_true")
    parser.add_argument(
        "--export", type=Path, help="Save a standalone replay to a new HTML file"
    )
    parser.add_argument(
        "--design", type=Path, help="With --export, animate a completed design.json"
    )
    args = parser.parse_args()
    if args.export:
        export(args.export, args.dir, args.design)
        raise SystemExit
    if args.design:
        parser.error("--design requires --export")
    with serve(args.dir.resolve(), args.port) as http:
        url = f"http://127.0.0.1:{http.server_port}/"
        print(
            url, f'$env:AIEDA_PREVIEW_DIR="{args.dir.resolve()}"', sep="\n", flush=True
        )
        if args.open:
            webbrowser.open(url)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
