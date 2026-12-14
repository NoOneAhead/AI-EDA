use super::*;
use crate::fab::Files;
fn drill(file: &str, rows: &[Mark], table: &mut Vec<Value>, settings: &Value) -> String {
    let plated = file.starts_with("PTH");
    let mut s = format!(
        "M48\n;TYPE={}\nMETRIC\n",
        if plated { "PLATED" } else { "NON_PLATED" }
    );
    let mut sizes = BTreeMap::<i32, Vec<&Mark>>::new();
    for x in rows {
        sizes.entry(x.size.0).or_default().push(x)
    }
    for (i, (d, items)) in sizes.iter().enumerate() {
        let t = i + 1;
        writeln!(s, "T{t:02}C{}", mm(*d)).unwrap();
        let plating = if plated {
            settings["plating_um"].as_i64()
        } else {
            Some(0)
        };
        table.push(json!({"file":file,"tool":t,"plated":plated,"count":items.len(),"finished":d,"wall":plating,"estimated_tool":plating.map(|v|i64::from(*d)+2*v),"supplier_compensation":null,"tolerance":null}))
    }
    s.push_str("%\nG05\n");
    for (i, items) in sizes.values().enumerate() {
        writeln!(s, "T{:02}", i + 1).unwrap();
        for x in items {
            let coords = |a: Pt| format!("X{}Y{}", mm(a.0), mm(a.1));
            if x.kind == 'L' {
                writeln!(s, "G00{}\nM15\nG01{}\nM16", coords(x.at), coords(x.end)).unwrap()
            } else {
                writeln!(s, "{}", coords(x.at)).unwrap()
            }
        }
    }
    s.push_str("M30\n");
    s
}
fn function(file: &str, n: usize) -> String {
    for l in 1..=n {
        if file == fab::copper_name(l, n) {
            return format!(
                "Copper,L{l},{}",
                if l == 1 {
                    "Top"
                } else if l == n {
                    "Bot"
                } else {
                    "Inr"
                }
            );
        }
    }
    let side = if file.starts_with("F_") { "Top" } else { "Bot" };
    if file.ends_with("Mask.gbr") {
        format!("Soldermask,{side}")
    } else if file.ends_with("Silk.gbr") {
        format!("Legend,{side}")
    } else if file.ends_with("Paste.gbr") {
        format!("Paste,{side}")
    } else {
        match file {
            "Edge_Cuts.gbr" => "Profile,NP",
            "VScore.gbr" => "Other,VScore",
            _ => "Other,UnitOutlines",
        }
        .to_owned()
    }
}
fn drawing(unit: &[Mark], b: &Board, side: usize, v: &Value) -> String {
    let Pt(w, h) = b.size;
    let view = |a: Pt| Pt(if side == 1 { a.0 } else { w - a.0 }, h - a.1);
    let mut s = format!(
        r##"<svg xmlns="http://www.w3.org/2000/svg" viewBox="-500 -500 {} {}"><rect x="-500" y="-500" width="100%" height="100%" fill="#122133"/><g stroke-linecap="round">"##,
        w + 1000,
        h + 1000
    );
    for x in unit {
        let Pt(a, c) = view(x.at);
        let Pt(y, z) = view(x.end);
        if x.role == "edge" || x.file.ends_with(".drl") {
            let color = if x.role == "edge" {
                "#8fcaba"
            } else {
                "#627891"
            };
            write!(
                s,
                r#"<path d="M{a} {c}L{y} {z}" stroke="{color}" stroke-width="{}"/>"#,
                x.size.0
            )
            .unwrap()
        } else if (x.role == "pad" || x.role == "fiducial")
            && x.file == fab::copper_name(side, b.stack.count())
        {
            write!(
                s,
                r##"<rect x="{}" y="{}" width="{}" height="{}" fill="#d2a766"/>"##,
                a - x.size.0 / 2,
                c - x.size.1 / 2,
                x.size.0,
                x.size.1
            )
            .unwrap()
        }
    }
    for x in &b.parts {
        if x.face != side {
            continue;
        }
        let Pt(a, c) = view(x.center);
        let shape = crate::footprint::geometry(x).1;
        let Pt(dx, dy) = shape.hi.minus(shape.lo);
        let color = if dnp(v, &x.id) { "#ff996c" } else { "#a8eff5" };
        write!(s,r#"<rect x="{}" y="{}" width="{dx}" height="{dy}" fill="none" stroke="{color}" stroke-width="60"/><text x="{a}" y="{c}" font-family="monospace" font-size="650" text-anchor="middle" dominant-baseline="middle" fill="{color}" stroke="black" stroke-width="50" paint-order="stroke">{}</text>"#,a-dx/2,c-dy/2,x.id).unwrap();
        if let Ok(pin) = b.pad(&format!("{}.1", x.id)) {
            let Pt(px, py) = view(pin.at);
            write!(s, r#"<circle cx="{px}" cy="{py}" r="120" fill="{color}"/>"#).unwrap()
        }
    }
    s.push_str("</g></svg>");
    s
}
fn csv(s: &str) -> String {
    format!("\"{}\"", s.replace('"', "\"\""))
}
fn population(files: &mut Files, b: &Board, r: &Run) {
    let settings = &r.settings;
    let header = "unit,ref,side,x_um,y_um,rotation_deg,package,mpn,mount\n";
    let (mut smt, mut tht, mut assembly) =
        (header.to_string(), header.to_string(), header.to_string());
    let mut bom = String::from("ref,mpn,value,package,dnp,mount\n");
    let mut buy = BTreeMap::new();
    for x in &b.parts {
        let mpn = b.electrical.devices.get(&x.id).map_or("", String::as_str);
        let omit = dnp(settings, &x.id);
        let kind = if x.kind == "TP" {
            "probe"
        } else if thru(x) {
            "THT"
        } else {
            "SMT"
        };
        writeln!(
            bom,
            "{},{},{},{},{omit},{kind}",
            x.id,
            csv(mpn),
            csv(&x.value),
            csv(&x.kind)
        )
        .unwrap();
        if omit || x.kind == "TP" {
            continue;
        }
        let key = if mpn.is_empty() {
            format!("UNRESOLVED/{}", x.id)
        } else {
            mpn.to_owned()
        };
        *buy.entry(key).or_insert(0i64) += 1;
        for u in &r.layout.units {
            let Pt(mut a, y) = u.map(x.center);
            let mut angle = (x.rot + u.angle) % 360;
            if x.face != 1 && settings["coordinates"] == "component" {
                a = r.layout.size.0 - a;
                angle = (360 - angle) % 360
            }
            let line = format!(
                "{},{},{},{a},{y},{angle},{},{},{kind}\n",
                u.id,
                x.id,
                face(x.face),
                csv(&x.kind),
                csv(mpn)
            );
            assembly.push_str(&line);
            if thru(x) {
                tht.push_str(&line)
            } else {
                smt.push_str(&line)
            }
        }
    }
    let mut purchase = String::from("mpn,per_unit,production_demand\n");
    for (mpn, count) in buy {
        writeln!(
            purchase,
            "{},{count},{}",
            csv(&mpn),
            count * r.layout.info["production"].as_i64().unwrap()
        )
        .unwrap()
    }
    let mut test = String::from("unit,pin,net,side,x_um,y_um,contact,diameter_um,role\n");
    for u in &r.layout.units {
        for t in r.test["points"].as_array().unwrap() {
            let Pt(x, y) = u.map(pt(&t["at"]).unwrap());
            writeln!(
                test,
                "{},{},{},{},{x},{y},{},{},{}",
                u.id,
                t["pin"].as_str().unwrap(),
                t["net"].as_str().unwrap(),
                face(t["face"].as_u64().unwrap() as usize),
                t["contact"].as_str().unwrap(),
                t["diameter"],
                t["role"].as_str().unwrap()
            )
            .unwrap()
        }
    }
    for (name, data) in [
        ("engineering.csv", bom),
        ("assembly.csv", assembly),
        ("purchase.csv", purchase),
        ("placement.csv", smt),
        ("tht.csv", tht),
        ("fixture.csv", test),
    ] {
        files.insert(name.into(), data);
    }
}
fn gates(s: &Snapshot, r: &Run) -> Value {
    let mut g = json!({});
    let mut record = |k: &str, scope: &str, status: &str, evidence: &str, stats: Value| g[k] = json!({"status":status,"scope":scope,"evidence":evidence,"counts":stats,"profile":r.profile["version"],"source":fab::hash(&s.code)});
    let pass = json!({"success":1,"error":0,"unknown":0,"unsupported":0});
    let hold = json!({"success":0,"error":0,"unknown":1,"unsupported":0});
    record(
        "geometry_checked",
        "design connectivity + clearance",
        "checked",
        "drc.json",
        pass.clone(),
    );
    let active = s.d.board.electrical.active();
    record(
        "electrical_checked",
        "ERC only",
        if active { "checked" } else { "unknown" },
        "erc.json",
        if active { pass } else { hold.clone() },
    );
    for (name, file, x) in [
        ("dfm_checked", "dfm.json", &r.dfm),
        ("dfa_checked", "dfa.json", &r.base.dfa),
    ] {
        let mut counts = json!(x.counts);
        counts["evaluated"] = json!(x.tests);
        counts["success"] = json!(x.tests.saturating_sub(x.errors() as u64));
        record(
            name,
            "modeled subset",
            if x.errors() > 0 { "blocked" } else { "review" },
            file,
            counts,
        )
    }
    let t = &r.test;
    record(
        "dft_planned",
        "nominal accessibility",
        "candidate",
        "dft.json",
        json!({"success":t["summary"]["accessible"],"error":t["missing"].as_array().unwrap().len(),"unknown":1,"unsupported":0}),
    );
    for (k, scope) in [
        ("physical_model_checked", "separate analysis required"),
        ("cam_verified", "require independent verify_011.py"),
        ("factory_review_required", "supplier review"),
        ("prototype_required", "prototype"),
        ("hardware_verified", "no physical evidence"),
    ] {
        record(k, scope, "pending", "external", hold.clone())
    }
    g
}
pub(super) fn render(s: &Snapshot, r: &Run, change: &Value) -> Res<Files> {
    let d = &s.d;
    let b = &d.board;
    crate::check::design(d)?;
    let n = b.stack.count();
    let mut files = Files::new();
    let base = &r.base.art;
    let mut groups: BTreeMap<String, Vec<Mark>> = BTreeMap::new();
    for l in 1..=n {
        groups.entry(fab::copper_name(l, n)).or_default();
    }
    for k in [
        "PTH.drl",
        "NPTH.drl",
        "F_Silk.gbr",
        "B_Silk.gbr",
        "F_Mask.gbr",
        "B_Mask.gbr",
        "F_Paste.gbr",
        "B_Paste.gbr",
    ] {
        groups.entry(k.into()).or_default();
    }
    for x in r
        .layout
        .units
        .iter()
        .flat_map(|u| base.iter().map(|x| u.transform(x)))
        .chain(r.layout.extra.iter().cloned())
    {
        groups.entry(x.file.clone()).or_default().push(x)
    }
    let mut job = vec![];
    let mut table = vec![];
    for (name, rows) in groups {
        if name.ends_with(".drl") {
            files.insert(name.clone(), drill(&name, &rows, &mut table, &r.settings));
            continue;
        }
        let attr = function(&name, n);
        let negative = attr.starts_with("Soldermask");
        let mut f = fab::Film::new(&attr, negative);
        for x in rows {
            if x.kind == 'L' {
                f.line(x.at, x.end, x.size.0)
            } else {
                f.flash(x.at, x.kind == 'C', x.size)
            }
        }
        job.push(json!({"Path":name,"FileFunction":attr,"FilePolarity":if negative{"Negative"}else{"Positive"}}));
        files.insert(name, f.finish());
    }
    population(&mut files, b, r);
    let mut ir = json!({"schema":"ManufacturingIR/1","unit":"um","board":b.name,"size":xy(b.size),"parts":parts(b,&r.settings),"mechanical":b.mech.spec,"base":{},"frame":{},"parameters":r.settings,"stack":"stack.json","rules":"profile.json","transforms":"panel.json","variant":b.variant});
    for (scope, rows) in [("base", base), ("frame", &r.layout.extra)] {
        for x in rows {
            let field = &mut ir[scope][&x.file];
            if field.is_null() {
                *field = json!([])
            }
            field.as_array_mut().unwrap().push(x.row());
        }
    }
    let mut pins = vec![];
    for part in &b.parts {
        let mut local = part.clone();
        local.center = Pt(0, 0);
        local.face = 1;
        local.rot = 0;
        for pad in crate::footprint::geometry(&local).0 {
            pins.push(json!({"id":pad.id,"offset":xy(pad.at),"size":xy(pad.size),"bore":pad.drill,"round":pad.round,"net":b.pad(&pad.id)?.net}))
        }
    }
    let locked = r.settings.clone();
    let erc = if b.electrical.active() {
        b.electrical
            .report(b, Some(&crate::erc::measure_design(d)?))
    } else {
        json!({"status":"unmodeled"})
    };
    let gerber_job = json!({"Header":{"GenerationSoftware":{"Vendor":"AI-EDA","Application":"aieda","Version":env!("CARGO_PKG_VERSION")}},"GeneralSpecs":{"LayerNumber":n,"BoardThickness":b.stack.height() as f64/1000.0},"FilesAttributes":job});
    for (k, value) in [
        ("ir.json", ir),
        ("pins.json", json!(pins)),
        ("profile.json", r.profile.clone()),
        ("settings.json", locked),
        ("job.gbrjob", gerber_job),
        ("tools.json", json!(table)),
        ("stack.json", b.stack.report()),
        ("drc.json", crate::quality::report(d)),
        ("erc.json", erc),
        ("dfm.json", r.dfm.full(&r.profile)),
        ("dfa.json", r.base.dfa.full(&r.profile)),
        ("dft.json", r.test.clone()),
        ("testplan.json", r.test["tests"].clone()),
        ("panel.json", r.layout.info.clone()),
        ("cost.json", r.cost.clone()),
        ("gates.json", gates(s, r)),
        ("repair.json", change.clone()),
    ] {
        files.insert(k.into(), value.to_string());
    }
    for l in [1, n] {
        files.insert(
            format!("{}_Assembly.svg", face(l)),
            drawing(base, b, l, &r.settings),
        );
    }
    files.insert("process.txt".into(),"REVIEW CANDIDATE ONLY. Nominal finished drill/slot sizes in mm. Confirm compensation, stack, tolerances, scoring/tool paths, tabs and all process assumptions. Unit_Outlines denotes nominal contours only. Fixture uses board coordinates. No purchase or machine instructions.\n".into());
    files.insert("source.board".into(), s.code.clone());
    files.insert("routes.json".into(), fab::routes(d));
    let manifest = json!({"engine":env!("CARGO_PKG_VERSION"),"models":fab::models(b),"board":fab::hash(&s.code),"status":"candidate","profile":r.profile["version"],"sha256":files.iter().map(|(k,v)|(k,fab::hash(v))).collect::<BTreeMap<_,_>>()});
    files.insert("manifest.json".into(), manifest.to_string());
    Ok(files)
}
pub(super) fn save(dir: &Path, files: &Files) -> Res<()> {
    ensure(!dir.exists(), "new directory required")?;
    let tmp = dir.with_file_name(format!(
        ".aieda-{}-{}",
        std::process::id(),
        fab::hash(&dir.to_string_lossy())
    ));
    let io = |e: std::io::Error| format!("E_OUTPUT {e}");
    if let Some(parent) = dir.parent() {
        fs::create_dir_all(parent).map_err(io)?
    }
    fs::create_dir(&tmp).map_err(io)?;
    for (k, s) in files {
        fs::write(tmp.join(k), s).map_err(io)?
    }
    fs::rename(tmp, dir).map_err(io)
}
pub fn verify(dir: &Path) -> Res<Value> {
    let read = |k: &str| fs::read_to_string(dir.join(k)).map_err(|_| format!("E_READ {k}"));
    let source = read("source.board")?;
    ensure(source.len() <= crate::lang::SOURCE_BYTES, "source size")?;
    let s = Rc::new(Snapshot::build(source, None)?);
    let params: Value = serde_json::from_str(&read("settings.json")?).map_err(|_| "E_QUERY")?;
    let repair: Value = serde_json::from_str(&read("repair.json")?).map_err(|_| "E_REPAIR")?;
    let mut q = params.clone();
    for k in [
        "outline",
        "cutouts",
        "holes",
        "fiducials",
        "assembly_gap",
        "faces",
        "side_keepout",
        "no_flip",
        "single_side",
        "propagate",
    ] {
        q.as_object_mut().ok_or("E_SETTINGS")?.remove(k);
    }

    let v = settings(&s.d.board, &q)?;
    let r = evaluate(&s, v, &mut Cache::default())?;
    if !repair.is_null() {
        let seed = if repair["result"] == "candidate" {
            repair["settings_before"].clone()
        } else {
            params.clone()
        };
        let prior = evaluate(&s, seed, &mut Cache::default())?;
        let (after, evidence) = super::repair(&s, &prior)?;
        ensure(
            evidence == repair && after.settings == params,
            "repair evidence mismatch",
        )?
    }
    let mut expected = render(&s, &r, &repair)?;
    // Recreate the original version stamps and the affected file digest only.
    let supplied: Value =
        serde_json::from_str(&read("manifest.json")?).map_err(|_| "E_MANIFEST")?;
    if matches!(
        supplied["engine"].as_str(),
        Some(
            "0.11.0"
                | "0.12.0"
                | "0.13.0"
                | "0.14.0"
                | "0.15.0"
                | "0.16.0"
                | "0.17.0"
                | "0.18.0"
                | "0.19.0"
                | "0.20.0"
                | "0.21.0"
                | "0.22.0"
        )
    ) {
        let mut job: Value = serde_json::from_str(&expected["job.gbrjob"]).unwrap();
        let mut manifest: Value = serde_json::from_str(&expected["manifest.json"]).unwrap();
        job["Header"]["GenerationSoftware"]["Version"] = supplied["engine"].clone();
        expected.insert("job.gbrjob".into(), job.to_string());
        manifest["engine"] = supplied["engine"].clone();
        manifest["sha256"]["job.gbrjob"] = json!(fab::hash(&job.to_string()));
        expected.insert("manifest.json".into(), manifest.to_string());
    }
    ensure(
        fs::read_dir(dir).map_err(|_| "E_IO")?.count() == expected.len(),
        "unexpected file set",
    )?;
    for (k, v) in &expected {
        ensure(*v == read(k)?, &format!("replay mismatch {k}"))?
    }
    Ok(
        json!({"status":"exact_replay","files":expected.len(),"independent_cam":false,"factory_review_required":true}),
    )
}
