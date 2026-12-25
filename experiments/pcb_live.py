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

# Upgraded WebGL PBR 3D procedural connector classifier & builders injected cleanly
# when serving or exporting HTML (keeps pcb_live.html untouched while giving both
# live preview and standalone HTML exports crisp industrial connectors).
_CLASSIFY_OLD = (
    " if(/MICROSD|TF.?CARD|SD.?SLOT/.test(kind)||/DM3D|MICROSD/.test(mpn))return 'microsd';\n"
    " if(/RPI.?GPIO|GPIO.?40|HAT.?40/.test(kind)||/RPI.?GPIO|GPIO-40P/.test(mpn))return 'hat_40p';\n"
    " if(/TACT.?BTN|PWR.?BTN/.test(kind)||/TACT.?SW|PWR-BTN/.test(mpn))return 'tact_btn';"
)
_CLASSIFY_NEW = (
    " if(/MICROSD|MICRO[_-]?SD|TF[_-]?CARD|SD[_-]?SLOT|DM3AT|DM3D/.test(kind)||/DM3AT|DM3D|MICROSD|104031|503398/.test(mpn))return 'microsd';\n"
    " if(/RPI.?GPIO|GPIO.?40|HAT.?40/.test(kind)||/RPI.?GPIO|GPIO-40P/.test(mpn))return 'hat_40p';\n"
    " if(/TACT|PTS645|PWR.?BTN|SW[_-]?TACT|B3U/.test(kind)||/PTS645|TACT|PWR-BTN|B3U-1000|TL3305/.test(mpn))return 'tact_btn';\n"
    " if(/PHOENIX[_-]?PT|PHOENIX[_-]?MCV|PHOENIX/.test(kind)||/^(?:19846\\d\\d|18436\\d\\d|17256\\d\\d|17257\\d\\d)$/.test(mpn))return 'phoenix_term';\n"
    " if(/JST[_-]?XH/.test(kind)||/^[BS]\\d+B-XH-A/.test(mpn))return 'jst_xh';"
)

_MICROSD_OLD = """ const maxPinV=pins.length?Math.max(...pins.map(q=>mm(q.raw[1]))):bh*0.36;
  const vf=-bh*0.48, vr=Math.min(bh*0.34,maxPinV-0.55);"""

_MICROSD_NEW = """ const maxPinV=pins.length?Math.max(...pins.map(q=>mm(q.raw[1]))):0;
  const vf=-bh*0.48, vr=(pins.length&&maxPinV>bh*0.22)?Math.min(bh*0.44,maxPinV-0.55):bh*0.48;"""

_TACT_OLD = """ // --- 4M. Commercial SMD Tactile Power Switch (Stainless Frame + Plunger + 4 Silver Gull-Wing Leads) ---
 if(cls==='tact_btn'){
  const H=Math.max(2.6,ht), cw=bw*0.72, ch=bh*0.84;
  mesh.bevelBody(xf,cw,ch,0.06,H*0.54,tint([0.11,0.12,0.14]),M_PLASTIC,0.08,0.06);
  mesh.bevelBody(xf,cw*0.96,ch*0.96,H*0.54,H*0.72,C_STEEL,M_STEEL,0.08,0.06);
  mesh.cyl(xf,0,0,H*0.72,H,Math.min(cw,ch)*0.30,Math.min(cw,ch)*0.26,14,tint([0.12,0.13,0.15]),M_PLASTIC);
  for(const pin of pins){
   const u=mm(pin.raw[0]),v=mm(pin.raw[1]);
   const bu=Math.sign(u)*cw*0.48;
   mesh.gullLead(xfp,bu,v,0.45,u,v,0.42,C_TIN,M_TIN);
  }
  return;
 }"""

_TACT_NEW = """ // --- 4M. Commercial Tactile Push-Button Switch (Dark Housing + Silver Metallic Bezel + Corner Bosses + Actuator) ---
 if(cls==='tact_btn'){
  const H=Math.max(2.6,ht), cw=Math.min(bw*0.82,Math.max(bw-1.2,bw*0.72)), ch=Math.min(bh*0.86,Math.max(bh-0.8,bh*0.76));
  const zBase=Math.min(H*0.50,2.2), zBezel=Math.min(H*0.66,zBase+0.62);
  const cBlk=tint([0.09,0.10,0.12]), isWhite=/WHITE|IVORY|WHT/i.test(p.mpn+' '+p.id);
  const cCap=isWhite?tint([0.94,0.92,0.86]):tint([0.11,0.12,0.14]);
  mesh.bevelBody(xf,cw,ch,0.06,zBase,cBlk,M_PLASTIC,0.09,0.07);
  mesh.bevelBody(xf,cw*0.98,ch*0.98,zBase,zBezel,C_STEEL,M_STEEL,0.08,0.06);
  for(const sx of [-1,1]){
   mesh.prism(xf,sx*cw*0.49-0.14,-ch*0.22,sx*cw*0.49+0.14,ch*0.22,0.45,zBezel,C_STEEL,M_STEEL,0.02);
   for(const sy of [-1,1])mesh.cyl(xf,sx*cw*0.37,sy*ch*0.37,zBezel,zBezel+0.16,Math.min(cw,ch)*0.07,Math.min(cw,ch)*0.06,10,cBlk,M_PLASTIC);
  }
  mesh.cyl(xf,0,0,zBezel,H,Math.min(cw,ch)*0.29,Math.min(cw,ch)*0.25,18,cCap,M_PLASTIC);
  for(const pin of pins){
   const u=mm(pin.raw[0]),v=mm(pin.raw[1]);
   const bu=(u>=0?1:-1)*cw*0.48;
   mesh.gullLead(xfp,bu,v,0.45,u,v,0.42,C_TIN,M_TIN);
  }
  return;
 }

 // --- 4N. Phoenix 3.5 mm Pluggable/Screw Terminal Block (#2d7a46 Green + Recessed Wire Ports + Slotted Top Screws) ---
 if(cls==='phoenix_term'){
  const H=Math.max(7.5,ht), cPhx=tint([0.176,0.478,0.275]), cPhxD=tint([0.125,0.365,0.205]), cCav=tint([0.035,0.04,0.05]);
  const pCoords=pins.map(q=>[mm(q.raw[0]),mm(q.raw[1])]).sort((a,b)=>a[0]-b[0]);
  if(!pCoords.length)pCoords.push([-1.75,0],[1.75,0]);
  const us=pCoords.map(q=>q[0]);
  let pitch=3.5;
  for(let i=0;i<us.length-1;i++){const d=us[i+1]-us[i];if(d>0.5&&d<pitch)pitch=d}
  let vScr=pCoords.reduce((s,q)=>s+q[1],0)/pCoords.length;
  vScr=Math.max(-bh*0.12,Math.min(bh*0.18,vScr));
  const vf=-bh/2, vr=bh/2, vCav=-bh*0.16;
  const zPortLo=1.15, zDeck=Math.max(H-1.35,H*0.78), zPortHi=Math.min(H*0.62,zDeck-0.65);
  const bayHalf=Math.min(pitch*0.34,1.15), wellR=Math.min(pitch*0.35,1.20), rScr=Math.min(wellR-0.12,1.02);
  mesh.prism(xf,-bw/2,vf,bw/2,vr,0.05,zPortLo,cPhx,M_PLASTIC,0.04,cPhx,cPhxD);
  mesh.prism(xf,-bw/2,vCav,bw/2,vr,zPortLo,zDeck,cPhx,M_PLASTIC,0.04,cPhx,cPhxD);
  mesh.prism(xf,-bw/2,vf,bw/2,vCav,zPortHi,zDeck,cPhx,M_PLASTIC,0.04,cPhx,cPhxD);
  if(vScr-wellR>vf+0.15)mesh.prism(xf,-bw/2,vf,bw/2,vScr-wellR,zDeck,H,cPhx,M_PLASTIC,0.04,cPhx,cPhxD);
  if(vr>vScr+wellR+0.15)mesh.prism(xf,-bw/2,vScr+wellR,bw/2,vr,zDeck,H,cPhx,M_PLASTIC,0.04,cPhx,cPhxD);
  let curP=-bw/2, curT=-bw/2;
  for(const uPin of us){
   if(uPin-bayHalf>curP+0.08)mesh.prism(xf,curP,vf,uPin-bayHalf,vCav,zPortLo,zPortHi,cPhx,M_PLASTIC,0.03,cPhx,cPhxD);
   curP=uPin+bayHalf;
   if(uPin-wellR>curT+0.08)mesh.prism(xf,curT,vScr-wellR,uPin-wellR,vScr+wellR,zDeck,H,cPhx,M_PLASTIC,0.03,cPhx,cPhxD);
   curT=uPin+wellR;
  }
  if(bw/2>curP+0.08)mesh.prism(xf,curP,vf,bw/2,vCav,zPortLo,zPortHi,cPhx,M_PLASTIC,0.03,cPhx,cPhxD);
  if(bw/2>curT+0.08)mesh.prism(xf,curT,vScr-wellR,bw/2,vScr+wellR,zDeck,H,cPhx,M_PLASTIC,0.03,cPhx,cPhxD);
  for(const [uPin,vPin] of pCoords){
   mesh.prism(xf,uPin-bayHalf,vCav-0.55,uPin+bayHalf,vCav,zPortLo,zPortHi,cCav,[0.92,0,0]);
   mesh.prism(xf,uPin-bayHalf*0.74,vf+0.55,uPin+bayHalf*0.74,vCav-0.55,zPortLo+0.12,zPortLo+0.68,C_TIN,M_TIN);
   mesh.prism(xf,uPin-bayHalf*0.74,vf+0.55,uPin+bayHalf*0.74,vCav-0.55,zPortHi-0.68,zPortHi-0.12,C_TIN,M_TIN);
   const zSlotBot=H-0.62, zScrTop=H-0.22, hw=rScr*0.76, sh=0.17;
   mesh.cyl(xf,uPin,vScr,zDeck-0.05,zSlotBot,rScr,rScr,16,C_STEEL,M_STEEL);
   mesh.prism(xf,uPin-hw,vScr-hw,uPin-sh,vScr+hw,zSlotBot,zScrTop,C_TIN,M_STEEL,0.03);
   mesh.prism(xf,uPin+sh,vScr-hw,uPin+hw,vScr+hw,zSlotBot,zScrTop,C_TIN,M_STEEL,0.03);
   mesh.prism(xf,uPin-sh,vScr-hw*0.92,uPin+sh,vScr+hw*0.92,zSlotBot,zSlotBot+0.10,cCav,[0.90,0,0]);
   mesh.cyl(xfp,uPin,vPin,0.0,0.35,0.45,0.45,10,C_TIN,M_TIN);
  }
  return;
 }

 // --- 4O. JST-XH Shrouded Header (Ivory Nylon Hollow Walls + Front Keying Slot + Gold Vertical Pins) ---
 if(cls==='jst_xh'){
  const H=Math.max(5.8,ht), wall=0.72, pinHalf=0.32, cIv=tint([0.94,0.92,0.85]), cIvS=tint([0.84,0.81,0.74]);
  let maxU=bw*0.35, maxV=0;
  for(const pin of pins){maxU=Math.max(maxU,Math.abs(mm(pin.raw[0])));maxV=Math.max(maxV,Math.abs(mm(pin.raw[1])))}
  const outX=Math.max(bw/2,maxU+pinHalf+0.55+wall), outY=Math.max(bh/2,maxV+pinHalf+0.55+wall);
  const zBase=1.35, zSill=2.25, slotHalf=Math.min(Math.max(1.2,(outX-wall)*0.38),2.35);
  mesh.prism(xf,-outX,-outY,outX,outY,0.05,zBase,cIv,M_PLASTIC,0.04,cIv,cIvS);
  mesh.prism(xf,-outX,-outY,-outX+wall,outY,zBase,H,cIv,M_PLASTIC,0.03,cIv,cIvS);
  mesh.prism(xf,outX-wall,-outY,outX,outY,zBase,H,cIv,M_PLASTIC,0.03,cIv,cIvS);
  mesh.prism(xf,-outX,outY-wall,outX,outY,zBase,H,cIv,M_PLASTIC,0.03,cIv,cIvS);
  mesh.prism(xf,-outX,-outY,outX,-outY+wall,zBase,zSill,cIv,M_PLASTIC,0.03,cIv,cIvS);
  if(-slotHalf>-outX+wall*0.5)mesh.prism(xf,-outX,-outY,-slotHalf,-outY+wall,zSill,H,cIv,M_PLASTIC,0.03,cIv,cIvS);
  if(outX-wall*0.5>slotHalf)mesh.prism(xf,slotHalf,-outY,outX,-outY+wall,zSill,H,cIv,M_PLASTIC,0.03,cIv,cIvS);
  for(const sx of [-1,1]){const rx=sx*outX*0.55;mesh.prism(xf,rx-0.35,outY,rx+0.35,outY+0.32,zBase,H-0.35,cIv,M_PLASTIC,0.02)}
  for(const pin of pins){
   const u=mm(pin.raw[0]),v=mm(pin.raw[1]);
   mesh.prism(xfp,u-pinHalf,v-pinHalf,u+pinHalf,v+pinHalf,0.25,H-0.90,C_GOLD,M_GOLD,0.04);
  }
  return;
 }"""


_DRAM_OLD = "const subLbl=/LPDDR4|MT53E/i.test(p.mpn+' '+(p.package?.kind||''))?'LPDDR4X-4267':'DDR3L-1600';"
_DRAM_NEW = "const _dm=p.mpn+' '+(p.package?.kind||'');const subLbl=/DDR5|MT60B|H5CG|K4RAH/i.test(_dm)?'DDR5-5600':/LPDDR4|MT53E/i.test(_dm)?'LPDDR4X-4267':'DDR3L-1600';"


def _upgrade_viewer_html(html: str) -> str:
    """Inject upgraded industrial connector 3D procedural models into pcb_live HTML."""
    if _CLASSIFY_OLD in html:
        html = html.replace(_CLASSIFY_OLD, _CLASSIFY_NEW, 1)
    if _MICROSD_OLD in html:
        html = html.replace(_MICROSD_OLD, _MICROSD_NEW, 1)
    if _TACT_OLD in html:
        html = html.replace(_TACT_OLD, _TACT_NEW, 1)
    if _DRAM_OLD in html:
        html = html.replace(_DRAM_OLD, _DRAM_NEW, 1)
    return html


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
                body = _upgrade_viewer_html(PAGE.read_text(encoding="utf-8")).encode("utf-8")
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
    html = _upgrade_viewer_html(PAGE.read_text(encoding="utf-8")).replace(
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
