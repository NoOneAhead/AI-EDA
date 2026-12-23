"""Local PCB observer. Only reads completed snapshots in one dedicated spool."""

import argparse
import hashlib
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


def legend(design):
    """Handle the two round tools and linear draws used by the connector legend.

    Offline previews keep the standard-library-only viewer. The independent
    Gerber and clearance check remains in port_silk.py. Spool frames do not
    imply a manufactured overlay and never fetch paths supplied by a frame.
    """
    folder = design.parent
    plot = folder / "cam/Silk1.gbr"
    receipt = folder / "receipt.json"
    if design.name != "design.json" or not receipt.is_file():
        return []
    entries = json.loads(receipt.read_bytes())["entries"]
    for path in (design, plot):
        name = path.relative_to(folder).as_posix()
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != entries.get(name):
            raise ValueError(f"Preview receipt mismatch for {name}")
    lines = data.decode("ascii").splitlines()
    if (lines[:6] != ["%FSLAX46Y46*%", "%MOMM*%", "%LPD*%", "%ADD11C,0.180*%",
                     "%ADD10C,0.600*%", "G01*"] or lines[-1] != "M02*"):
        raise ValueError("Unsupported port legend header")
    def point(text):
        xy = re.fullmatch(r"X(\d{1,10})Y(\d{1,10})D0([123])\*", text or "")
        if not xy:
            raise ValueError("Unsupported port legend coordinate")
        return int(xy[1]) / 1e6, int(xy[2]) / 1e6, xy[3]
    commands = iter(lines[6:-1])
    ink = []
    for aperture in commands:
        x, y, mode = point(next(commands, None))
        if aperture == "D11*" and mode == "2":
            u, v, op = point(next(commands, None))
            if op != "1":
                raise ValueError("Missing port legend draw")
            ink.append([x, y, False, u, v])
        elif aperture in ("D10*", "D11*") and mode == "3":
            ink.append([x, y, aperture == "D10*"])
        else:
            raise ValueError("Unsupported port legend tool")
    return ink


def module_swd(design):
    """Resolve a single declared module port without guessing a probe or voltage."""
    source = design.get("source") or {}
    ir = (source.get("composition") or {}).get("ir") or {}
    scopes = (ir.get("hierarchy") or {}).get("instances") or {}
    found = []
    for scope, item in scopes.items():
        spec = item.get("constraints") or {}
        if not spec.get("swd") or spec.get("provider"):
            continue
        (ref,) = [key for key, owner in ir["owner"].items() if owner == scope]
        nets = [item["nets"][k] for k in ("VCC", "GND", "SWDIO", "SWCLK")]
        found.append(dict(spec["swd"], id=ref, nets=nets))
    return found[0] if len(found) == 1 else None


def thermal_overlay(design, d, entries):
    """Extract real computed thermal hotspots and widened traces from verified source.json."""
    src_path = design.with_name("source.json")
    expected = entries.get("source.json")
    if not expected or not src_path.is_file():
        return None
    raw = src_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Preview receipt mismatch for source.json")
    source = json.loads(raw)
    sens = source.get("thermal_sensitivity")
    if not isinstance(sens, dict) or sens.get("after_access") != d.get("key"):
        return None
    hotspots = []
    for row in sens.get("rows") or []:
        hs = row.get("hotspot")
        if (
            isinstance(hs, list)
            and len(hs) == 3
            and isinstance(hs[0], list)
            and len(hs[0]) == 2
            and all(isinstance(v, (int, float)) for v in hs[0])
            and isinstance(hs[1], int)
            and isinstance(hs[2], (int, float))
            and isinstance(row.get("max_rise_k"), (int, float))
            and isinstance(row.get("pitch_um"), int)
        ):
            hotspots.append(
                {
                    "at": [int(hs[0][0]), int(hs[0][1])],
                    "layer": hs[1],
                    "temp_c": round(float(hs[2]), 2),
                    "rise_k": round(float(row["max_rise_k"]), 2),
                    "pitch_um": row["pitch_um"],
                    "ok": bool(row.get("ok")),
                }
            )
    if not hotspots:
        return None
    out = {
        "status": sens.get("status"),
        "limit_k": round(float(sens["limit_k"]), 2)
        if isinstance(sens.get("limit_k"), (int, float))
        else None,
        "nominal_k": round(float(sens["nominal_k"]), 2)
        if isinstance(sens.get("nominal_k"), (int, float))
        else None,
        "mesh_qualified": bool(sens.get("mesh_qualified", False)),
        "hotspots": sorted(hotspots, key=lambda h: -h["rise_k"]),
    }
    search = source.get("thermal_search")
    if isinstance(search, dict) and search.get("adopted") is True:
        trials = search.get("trials") or []
        last = trials[-1] if trials and isinstance(trials[-1], dict) else {}
        if last.get("after_access") == d.get("key"):
            widened = {}
            for item in last.get("widths") or []:
                if isinstance(item, dict) and isinstance(item.get("net"), str) and isinstance(item.get("edge"), int):
                    widened.setdefault(item["net"], []).append(item["edge"])
            if widened:
                out["widened"] = widened
            if isinstance(search.get("initial_max_rise_k"), (int, float)):
                out["initial_rise_k"] = round(float(search["initial_max_rise_k"]), 2)
    return out


def service_points(design):
    """Load a compact view from the same immutable design as the artwork."""
    index = design.with_name("receipt.json")
    if design.name != "design.json" or not index.is_file():
        return {}
    entries = json.loads(index.read_bytes())["entries"]
    raw = design.read_bytes()
    if hashlib.sha256(raw).hexdigest() != entries["design.json"]:
        raise ValueError("Preview receipt mismatch for design.json")
    d = json.loads(raw)
    points = [
        {k: row[k] for k in ("net", "at", "layer", "copper_um")}
        for row in (d.get("contacts") or [])
        if isinstance(row, dict)
        and row.get("contact") == "probe"
        and all(k in row for k in ("net", "at", "layer", "copper_um"))
    ]
    result = {"probes": points} if points else {}
    port = d.get("port")
    swd = port.get("swd") if isinstance(port, dict) else None
    swd = swd or module_swd(d)
    if swd:
        (part,) = [p for p in d["board"]["parts"] if p["id"] == swd["id"]]
        if (
            part["mpn"] != swd["mpn"]
            or [part["bind"][site[0]] for site in part["package"]["sites"]]
            != swd["nets"]
            or len(swd["pins"]) != len(swd["nets"])
        ):
            raise ValueError("Debug port and PCB disagree")
        result["debug"] = dict(swd)
        voltage = (d["source"].get("digital") or {}).get("rail_v")
        if voltage is not None:
            result["debug"]["voltage"] = voltage
    thermal = thermal_overlay(design, d, entries)
    if thermal:
        result["thermal"] = thermal
    return result


def export(target, directory, design=None, theme="black"):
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
    if design:
        data[0].update(service_points(design))
    if design and data[0]["board"].get("rules", {}).get("port_labels"):
        data[0]["silk"] = legend(design)
    literal = json.dumps(data, separators=(",", ":"), allow_nan=False).replace(
        "<", "\\u003c"
    )
    html = PAGE.read_text(encoding="utf-8").replace(
        'type="application/json">[]', 'type="application/json">' + literal, 1
    )
    if theme in ("green", "blue", "red"):
        html = html.replace('<option value="black" selected>', '<option value="black">', 1)
        html = html.replace(
            f'<option value="{theme}">', f'<option value="{theme}" selected>', 1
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
    parser.add_argument(
        "--theme", choices=("black", "green", "blue", "red"), default="black"
    )
    args = parser.parse_args()
    if args.export:
        export(args.export, args.dir, args.design, theme=args.theme)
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
