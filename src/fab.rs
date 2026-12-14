use crate::{model::*, readback, view};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, fmt::Write, fs, path::Path};

pub const CAM: [&str; 7] = [
    "F_Cu.gbr",
    "B_Cu.gbr",
    "F_Mask.gbr",
    "B_Mask.gbr",
    "F_Paste.gbr",
    "Edge_Cuts.gbr",
    "PTH.drl",
];
pub const AUX: [&str; 4] = ["source.board", "bom.csv", "placement.csv", "routes.json"];
pub type Files = BTreeMap<String, String>;

pub(crate) struct Film {
    function: String,
    negative: bool,
    apertures: Vec<String>,
    body: String,
}

impl Film {
    pub(crate) fn new(function: impl Into<String>, negative: bool) -> Self {
        Self {
            function: function.into(),
            negative,
            apertures: vec![],
            body: String::new(),
        }
    }
    fn tool(&mut self, ap: String) {
        let idx = self
            .apertures
            .iter()
            .position(|n| n == &ap)
            .unwrap_or_else(|| {
                self.apertures.push(ap);
                self.apertures.len() - 1
            });
        writeln!(self.body, "D{}*", 10 + idx).unwrap();
    }
    fn xy(&mut self, p: Pt, d: u8) {
        writeln!(self.body, "X{}Y{}D{d:02}*", p.0 * 1000, p.1 * 1000).unwrap();
    }
    pub(crate) fn flash(&mut self, at: Pt, round: bool, size: Pt) {
        let ap = if round {
            format!("C,{}", mm(size.0))
        } else {
            format!("R,{}X{}", mm(size.0), mm(size.1))
        };
        self.tool(ap);
        self.xy(at, 3);
    }
    pub(crate) fn line(&mut self, a: Pt, b: Pt, w: i32) {
        self.tool(format!("C,{}", mm(w)));
        self.xy(a, 2);
        self.xy(b, 1)
    }
    pub(crate) fn finish(self) -> String {
        let mut s = format!(
            "G04 AI-EDA experimental output - review required*\n%TF.FileFunction,{}*%\n%TF.FilePolarity,{}*%\n%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n",
            self.function,
            if self.negative {
                "Negative"
            } else {
                "Positive"
            }
        );
        for (i, ap) in self.apertures.iter().enumerate() {
            writeln!(s, "%ADD{}{ap}*%", i + 10).unwrap()
        }
        s.push_str("G01*\n");
        s.push_str(&self.body);
        s.push_str("M02*\n");
        s
    }
}

pub fn copper_name(l: Layer, count: usize) -> String {
    if l == 1 {
        CAM[0].into()
    } else if l == count {
        CAM[1].into()
    } else {
        format!("In{}_Cu.gbr", l - 1)
    }
}
pub(crate) fn film(d: &Design, k: usize, mask: Layer) -> String {
    let b = &d.board;
    let func = match k {
        0 | 1 => format!(
            "Copper,L{mask},{}",
            if mask == 1 {
                "Top"
            } else if mask == b.stack.count() {
                "Bot"
            } else {
                "Inr"
            }
        ),
        2 => "Soldermask,Top".into(),
        3 => "Soldermask,Bot".into(),
        4 => "Paste,Top".into(),
        _ => "Profile,NP".into(),
    };
    let mut f = Film::new(func, k == 2 || k == 3);
    if k == 5 {
        let Pt(w, h) = b.size;
        for pair in [Pt(0, 0), Pt(w, 0), Pt(w, h), Pt(0, h), Pt(0, 0)].windows(2) {
            f.line(pair[0], pair[1], 100)
        }
    } else {
        for p in &b.pads {
            if !overlaps(p.layers(), mask) || k == 4 && p.round {
                continue;
            }
            for (at, size) in p.openings(k) {
                f.flash(at, p.round, size)
            }
        }
        if k <= 1 {
            for (net, route) in &d.routes {
                for &(a, z, l) in &route.lines {
                    if l == mask {
                        f.line(a, z, b.width_on(net, l))
                    }
                }
                for &at in &route.vias {
                    f.flash(at, true, Pt(b.rules.via, b.rules.via))
                }
            }
            for (i, region) in d
                .regions
                .iter()
                .enumerate()
                .filter(|(_, q)| q.spec.layer == mask)
            {
                writeln!(f.body, "G04 AI-EDA zone {i}*").unwrap();
                for s in &region.rects {
                    let Pt(x, y) = s.lo.plus(s.hi);
                    f.flash(Pt(x / 2, y / 2), false, s.hi.minus(s.lo));
                }
            }
            if b.pour.as_ref().is_some_and(|(_, layer)| *layer == mask) {
                f.body.push_str("G04 AI-EDA pour*\n");
                for &(a, z) in &d.fill {
                    f.line(a, z, b.rules.width);
                }
            }
        }
    }
    f.finish()
}

// Top legend: the courtyard and pin-one marker are clipped away
// from exposed lands. Internal coordinates always use the top view.
pub fn legend(b: &Board) -> Vec<(Pt, Pt, i32)> {
    let mut lines = vec![];
    for part in &b.parts {
        let (_, s) = crate::footprint::geometry(part);
        let (a, z) = (s.lo, s.hi);
        let corners = [a, Pt(z.0, a.1), z, Pt(a.0, z.1), a];
        let clear =
            |s: Shape| s.inside(b.size, 200) && !b.pads.iter().any(|p| p.shape().too_close(s, 200));
        for pair in corners.windows(2) {
            if clear(Shape::stroke(pair[0], pair[1], 120)) {
                lines.push((pair[0], pair[1], 120))
            }
        }
        let pin = b.pad(&format!("{}.1", part.id)).unwrap();
        for offset in [Pt(-1, 0), Pt(0, 1), Pt(1, 0), Pt(0, -1)] {
            let start = pin.at.plus(Pt(
                offset.0 * (pin.size.0 / 2 + 400),
                offset.1 * (pin.size.1 / 2 + 400),
            ));
            let end = start.plus(Pt(offset.0 * 200, offset.1 * 200));
            if clear(Shape::stroke(start, end, 220)) {
                lines.push((start, end, 220));
                break;
            }
        }
    }
    lines
}
fn silk(b: &Board) -> String {
    let mut f = Film::new("Legend,Top", false);
    for (a, z, w) in legend(b) {
        f.line(a, z, w)
    }
    f.finish()
}
fn drill(d: &Design) -> String {
    let mut hits = BTreeMap::<i32, Vec<Pt>>::new();
    for p in &d.board.pads {
        if p.drill > 0 {
            hits.entry(p.drill).or_default().push(p.at)
        }
    }
    for route in d.routes.values() {
        for &at in &route.vias {
            hits.entry(d.board.rules.drill).or_default().push(at)
        }
    }
    let mut s = String::from("M48\nMETRIC\n");
    for (i, &diam) in hits.keys().enumerate() {
        writeln!(s, "T{:02}C{}", i + 1, mm(diam)).unwrap()
    }
    s.push_str("%\nG05\n");
    for (i, points) in hits.values().enumerate() {
        writeln!(s, "T{:02}", i + 1).unwrap();
        for &Pt(x, y) in points {
            writeln!(s, "X{}Y{}", mm(x), mm(y)).unwrap()
        }
    }
    s.push_str("M30\n");
    s
}

pub(crate) fn assembly(b: &Board) -> (String, String) {
    let mut bom = String::from("Ref,Footprint,Value,Qty,MPN\r\n");
    let mut pos = String::from("Ref,X_mm,Y_mm,Angle_ccw,Side,Mount\r\n");
    for p in &b.parts {
        if p.kind == "TP" {
            continue;
        }
        writeln!(
            bom,
            "{},{},{},1,{}\r",
            p.id,
            p.kind,
            p.value,
            b.electrical.devices.get(&p.id).map_or("", String::as_str)
        )
        .unwrap();
        if !p.kind.starts_with("HDR") {
            writeln!(
                pos,
                "{},{},{},{},Top,{}\r",
                p.id,
                mm(p.center.0),
                mm(p.center.1),
                p.rot,
                if p.pattern.as_ref().is_some_and(|s| s.drilled()) {
                    "THT"
                } else {
                    "SMT"
                }
            )
            .unwrap()
        }
    }
    (bom, pos)
}

pub(crate) fn routes(d: &Design) -> String {
    let mut all = BTreeMap::new();
    for (n, r) in &d.routes {
        let mut ordered = r.lines.clone();
        ordered.sort_by_key(|v| v.2);
        let lines: Vec<_> = ordered
            .iter()
            .map(|(a, b, l)| [a.0, a.1, b.0, b.1, *l as i32])
            .collect();
        let vias: Vec<_> = r.vias.iter().map(|at| [at.0, at.1]).collect();
        all.insert(n, json!({"segments":lines,"widths_um":ordered.iter().map(|v|d.board.width_on(n,v.2)).collect::<Vec<_>>(),"vias":vias,"width_um":d.board.width(n),"gap_um":d.board.gap(n)}));
    }
    let count = d.board.stack.count();
    let layers = (1..=count)
        .map(|l| {
            (
                l.to_string(),
                if l == 1 {
                    "top"
                } else if l == count {
                    "bottom"
                } else {
                    "inner"
                },
            )
        })
        .collect::<BTreeMap<_, _>>();
    let zones=d.regions.iter().map(|q|json!({"net":q.spec.net,"layer":q.spec.layer,"neck_um":q.spec.neck,"rects":q.rects.iter().map(|s|[s.lo.0,s.lo.1,s.hi.0,s.hi.1]).collect::<Vec<_>>()})).collect::<Vec<_>>();
    let mut out = json!({"unit":"um","layers":layers,"routes":all,"zones":zones});
    if let Some((net, layer)) = &d.board.pour {
        out["pour"] = json!({"net":net,"layer":layer,"width_um":d.board.rules.width,
            "strokes":d.fill.iter().map(|(a,z)|[a.0,a.1,z.0,z.1]).collect::<Vec<_>>()});
    }
    out.to_string()
}

fn drc_report(b: &Board) -> String {
    json!({"status":"pass","scope":"physical_copper","layers":b.stack.count(),"nets":b.nets.len(),"violations":[]}).to_string()
}
pub(crate) fn compare_physical(d: &Design, files: &Files) -> Res<()> {
    if files["routes.json"] != routes(d)
        || serde_json::from_str::<Value>(&files["quality.json"]).ok()
            != Some(crate::quality::report(d))
        || files["drc.json"] != drc_report(&d.board)
    {
        return Err("E_REPORT physical reports differ from recovered copper".into());
    }
    let (bom, pos) = assembly(&d.board);
    if files["bom.csv"] != bom || files["placement.csv"] != pos {
        return Err("E_DIGEST BOM or placement differs from the source design".into());
    }
    Ok(())
}
fn cam_report(b: &Board) -> Value {
    let count = b.stack.count();
    json!({"status":"pass","scope":"gerber_xnc_subset","layers":(1..=count).map(|l|copper_name(l,count)).collect::<Vec<_>>(),"checks":["annulus_all_layers","connectivity","layer_order","zones","mask","paste","legend","outline"],"electrical_simulation":false,"factory_dfm":false,"physical_tests":false})
}
pub(crate) fn models(b: &Board) -> Value {
    let entries = b
        .electrical
        .models
        .iter()
        .map(|(name, d)| {
            (
                name,
                json!({"revision":d.raw["revision"],"sha256":d.digest}),
            )
        })
        .collect::<BTreeMap<_, _>>();
    json!(entries)
}
pub fn hash(s: &str) -> String {
    format!("{:x}", Sha256::digest(s.as_bytes()))
}

fn copper_files(d: &Design) -> Files {
    let mut files = Files::new();
    let count = d.board.stack.count();
    for (i, name) in CAM.iter().enumerate() {
        files.insert(
            name.to_string(),
            if i == 6 {
                drill(d)
            } else {
                film(d, i, if i % 2 == 0 { 1 } else { count })
            },
        );
    }
    for l in 2..count {
        files.insert(copper_name(l, count), film(d, 0, l));
    }
    files
}
pub(crate) fn audit(d: &Design) -> Res<()> {
    let lengths = readback::verify(&d.board, &copper_files(d))?;
    if d.board.electrical.active() && lengths != crate::erc::measure_design(d)? {
        return Err("E_BYPASS_ROUTE readback mismatch".into());
    }
    Ok(())
}

// All outputs are built and checked before writing. Refuse to overlay any
// existing directory and write the manifest last so interrupted jobs fail closed.
pub(crate) fn render(d: &Design, source: &str, views: bool) -> Res<Files> {
    if !d.board.mech.spec.is_null() {
        return Err(
            "E_MANUFACTURING use manufacture FILE JSON --out DIR for process-aware CAM".into(),
        );
    }
    let replay;
    let source = if matches!(d.work.mode, "local" | "logic" | "global_reroute") {
        replay = crate::edit::replay(source, &d.board)?;
        &replay
    } else {
        source
    };
    let mut files = copper_files(d);
    let count = d.board.stack.count();
    files.insert("F_Silk.gbr".into(), silk(&d.board));
    files.insert(
        "stackup.json".into(),
        serde_json::to_string_pretty(&d.board.stack.report()).unwrap(),
    );
    files.insert("quality.json".into(), crate::quality::report(d).to_string());
    files.insert("drc.json".into(), drc_report(&d.board));
    let (bom, pos) = assembly(&d.board);
    for (k, s) in AUX.into_iter().zip([source.into(), bom, pos, routes(d)]) {
        files.insert(k.into(), s);
    }
    if views {
        files.insert("board.svg".into(), view::pcb(d));
        for l in 1..=count {
            files.insert(format!("L{l}.svg"), view::layer(d, l));
        }
        files.insert("schematic.svg".into(), view::schematic(&d.board));
    }
    let lengths = readback::verify(&d.board, &files)?;
    files.insert("cam-check.json".into(), cam_report(&d.board).to_string());
    if d.board.electrical.active() {
        if lengths != crate::erc::measure_design(d)? {
            return Err("E_BYPASS_ROUTE readback mismatch".into());
        }
        let report = d.board.electrical.report(&d.board, Some(&lengths));
        files.insert(
            "erc.json".into(),
            serde_json::to_string_pretty(&report).unwrap(),
        );
    } else {
        files.insert("erc.json".into(), json!({"status":"unmodeled"}).to_string());
    }
    let hashes: BTreeMap<_, _> = files.iter().map(|(k, v)| (k, hash(v))).collect();
    let mut manifest = json!({"format":2,"engine":env!("CARGO_PKG_VERSION"),"board":d.board.name,
        "status":"candidate","checks":["terminal_connectivity","copper_gap","copper_edge","plated_holes","rectangular_profile","mask_and_paste"],
        "unchecked":["electrical_function","bom_and_footprints","thermal","signal_integrity","factory_dfm","physical_tests"],
        "views":views,"sha256":hashes});
    manifest["models"] = models(&d.board);
    manifest["checks"]
        .as_array_mut()
        .unwrap()
        .push(json!("net_rules"));
    if d.board.electrical.active() {
        manifest["erc"] = json!(d.board.electrical.status());
        if !lengths.is_empty() {
            manifest["checks"]
                .as_array_mut()
                .unwrap()
                .push(json!("bypass_top_path"));
        }
    }
    files.insert(
        "manifest.json".into(),
        serde_json::to_string_pretty(&manifest).unwrap(),
    );
    Ok(files)
}
pub fn export(d: &Design, source: &str, dir: &Path, views: bool) -> Res<Value> {
    if dir.exists() {
        return Err("E_EXISTS choose a new output directory".into());
    }
    let files = render(d, source, views)?;
    if let Some(p) = dir.parent() {
        fs::create_dir_all(p).map_err(ioerr)?
    }
    fs::create_dir(dir).map_err(ioerr)?;
    for (k, v) in &files {
        if k != "manifest.json" {
            fs::write(dir.join(k), v).map_err(ioerr)?
        }
    }
    fs::write(dir.join("manifest.json"), &files["manifest.json"]).map_err(ioerr)?;
    let result = verify_dir(dir)?;
    Ok(json!({"status":"candidate","dir":dir,"files":files.len(),"readback":result["status"]}))
}
fn ioerr(e: std::io::Error) -> String {
    format!("E_IO {e}")
}
pub fn verify_dir(dir: &Path) -> Res<Value> {
    let load = |n: &str| -> Res<String> {
        let p = dir.join(n);
        if fs::metadata(&p).map_err(ioerr)?.len() > 4_194_304 {
            return Err("E_LIMIT artwork size".into());
        }
        fs::read_to_string(p).map_err(ioerr)
    };
    let m: Value =
        serde_json::from_str(&load("manifest.json")?).map_err(|e| format!("E_MANIFEST {e}"))?;
    if (m["format"] != 1 && m["format"] != 2) || !m["views"].is_boolean() {
        return Err("E_MANIFEST format".into());
    }
    let mut files = Files::new();
    for k in CAM.into_iter().chain(AUX).chain(
        ["board.svg", "schematic.svg"]
            .into_iter()
            .filter(|_| m["views"] == true),
    ) {
        files.insert(k.into(), load(k)?);
    }
    let b = if m["format"] == 1 {
        crate::lang::archived(&files["source.board"])?
    } else if m["engine"] == "0.5.0" {
        crate::lang::regional(&files["source.board"])?
    } else {
        crate::lang::parse(&files["source.board"])?
    };
    let count = b.stack.count();
    if m["format"] == 2 {
        for l in 2..count {
            let file = copper_name(l, count);
            files.insert(file.clone(), load(&file)?);
        }
        for file in [
            "stackup.json",
            "F_Silk.gbr",
            "drc.json",
            "quality.json",
            "cam-check.json",
        ] {
            files.insert(file.into(), load(file)?);
        }
        if m["views"] == true {
            for l in 1..=count {
                let file = format!("L{l}.svg");
                files.insert(file.clone(), load(&file)?);
            }
        }
        if serde_json::from_str::<Value>(&files["stackup.json"]).ok() != Some(b.stack.report())
            || serde_json::from_str::<Value>(&files["cam-check.json"]).ok() != Some(cam_report(&b))
        {
            return Err("E_STACK layer order or parameters differ".into());
        }
    } else if count != 2 || !b.stack.zones.is_empty() || m["engine"] == env!("CARGO_PKG_VERSION") {
        return Err("E_MANIFEST incompatible legacy format".into());
    }
    if (m["engine"] == env!("CARGO_PKG_VERSION") || m.get("models").is_some())
        && m["models"] != models(&b)
    {
        return Err("E_DIGEST referenced models changed".into());
    }
    let lengths = readback::verify(&b, &files)?;
    if b.electrical.active() {
        let report = load("erc.json")?;
        let actual: Value =
            serde_json::from_str(&report).map_err(|_| "E_ERC_REPORT invalid JSON")?;
        if m["erc"] != b.electrical.status() || actual != b.electrical.report(&b, Some(&lengths)) {
            return Err("E_ERC_REPORT evidence mismatch".into());
        }
        files.insert("erc.json".into(), report);
    } else if m.get("erc").is_some() {
        return Err("E_ERC_REPORT no electrical model".into());
    } else if m["format"] == 2 {
        let report = load("erc.json")?;
        if serde_json::from_str::<Value>(&report).ok() != Some(json!({"status":"unmodeled"})) {
            return Err("E_ERC_REPORT unmodeled".into());
        }
        files.insert("erc.json".into(), report);
    }
    for (k, v) in &files {
        if m["sha256"][k] != hash(v) {
            return Err(format!("E_DIGEST {k} changed"));
        }
    }
    if m.get("models").is_some() {
        let (bom, pos) = assembly(&b);
        if bom != files["bom.csv"] || pos != files["placement.csv"] {
            return Err("E_ASSEMBLY reconstructed BOM or coordinates differ".into());
        }
    }
    if m["sha256"].as_object().map(|o| o.len()) != Some(files.len()) || m["board"] != b.name {
        return Err("E_MANIFEST mismatch".into());
    }
    Ok(
        json!({"status":"pass","scope":"cam_subset","erc":b.electrical.status(),"board":b.name,"nets":b.nets.len(),"pads":b.pads.len(),"release":false}),
    )
}
