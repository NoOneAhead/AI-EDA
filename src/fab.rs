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

struct Film {
    function: &'static str,
    negative: bool,
    apertures: Vec<String>,
    body: String,
}

impl Film {
    fn new(function: &'static str, negative: bool) -> Self {
        Self {
            function,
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
    fn flash(&mut self, at: Pt, round: bool, size: Pt) {
        let ap = if round {
            format!("C,{}", mm(size.0))
        } else {
            format!("R,{}X{}", mm(size.0), mm(size.1))
        };
        self.tool(ap);
        self.xy(at, 3);
    }
    fn line(&mut self, a: Pt, b: Pt, w: i32) {
        self.tool(format!("C,{}", mm(w)));
        self.xy(a, 2);
        self.xy(b, 1)
    }
    fn finish(self) -> String {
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

fn film(d: &Design, k: usize) -> String {
    let b = &d.board;
    let func = [
        "Copper,L1,Top",
        "Copper,L2,Bot",
        "Soldermask,Top",
        "Soldermask,Bot",
        "Paste,Top",
        "Profile,NP",
    ][k];
    let mut f = Film::new(func, k == 2 || k == 3);
    if k == 5 {
        let Pt(w, h) = b.size;
        for pair in [Pt(0, 0), Pt(w, 0), Pt(w, h), Pt(0, h), Pt(0, 0)].windows(2) {
            f.line(pair[0], pair[1], 100)
        }
    } else {
        let mask = 1 << (k % 2);
        for p in &b.pads {
            if p.layers() & mask == 0 || k == 4 && p.round {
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
                        f.line(a, z, b.width(net))
                    }
                }
                for &at in &route.vias {
                    f.flash(at, true, Pt(b.rules.via, b.rules.via))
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

fn assembly(b: &Board) -> (String, String) {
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

fn routes(d: &Design) -> String {
    let mut all = BTreeMap::new();
    for (n, r) in &d.routes {
        let lines: Vec<_> = r
            .lines
            .iter()
            .map(|(a, b, l)| [a.0, a.1, b.0, b.1, *l as i32])
            .collect();
        let vias: Vec<_> = r.vias.iter().map(|at| [at.0, at.1]).collect();
        all.insert(n, json!({"segments":lines,"vias":vias,"width_um":d.board.width(n),"gap_um":d.board.gap(n)}));
    }
    let mut out = json!({"unit":"um","layers":{"1":"top","2":"bottom"},"routes":all});
    if let Some((net, layer)) = &d.board.pour {
        out["pour"] = json!({"net":net,"layer":layer,"width_um":d.board.rules.width,
            "strokes":d.fill.iter().map(|(a,z)|[a.0,a.1,z.0,z.1]).collect::<Vec<_>>()});
    }
    out.to_string()
}

fn models(b: &Board) -> Value {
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

// All outputs are built and checked before writing. Refuse to overlay any
// existing directory and write the manifest last so interrupted jobs fail closed.
pub fn export(d: &Design, source: &str, dir: &Path, views: bool) -> Res<Value> {
    if dir.exists() {
        return Err("E_EXISTS choose a new output directory".into());
    }
    let replay;
    let source = if d.work.mode == "local" || d.work.mode == "logic" {
        replay = crate::edit::replay(source, &d.board)?;
        &replay
    } else {
        source
    };
    let mut files = Files::new();
    for (i, name) in CAM.iter().enumerate() {
        files.insert(name.to_string(), if i == 6 { drill(d) } else { film(d, i) });
    }
    let (bom, pos) = assembly(&d.board);
    for (k, s) in AUX.into_iter().zip([source.into(), bom, pos, routes(d)]) {
        files.insert(k.into(), s);
    }
    if views {
        files.insert("board.svg".into(), view::pcb(d));
        files.insert("schematic.svg".into(), view::schematic(&d.board));
    }
    let lengths = readback::verify(&d.board, &files)?;
    if d.board.electrical.active() {
        if lengths != crate::erc::measure_design(d)? {
            return Err("E_BYPASS_ROUTE readback mismatch".into());
        }
        let report = d.board.electrical.report(&d.board, Some(&lengths));
        files.insert(
            "erc.json".into(),
            serde_json::to_string_pretty(&report).unwrap(),
        );
    }
    let hashes: BTreeMap<_, _> = files.iter().map(|(k, v)| (k, hash(v))).collect();
    let mut manifest = json!({"format":1,"engine":env!("CARGO_PKG_VERSION"),"board":d.board.name,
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
    if m["format"] != 1 || !m["views"].is_boolean() {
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
    let b = crate::lang::parse(&files["source.board"])?;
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
