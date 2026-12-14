use super::*;
use crate::{engine::Snapshot, mfg, view};
use std::{path::Path, rc::Rc};
pub fn export(q: &V, snap: &Rc<Snapshot>, report: &mut V) -> Res<()> {
    let dir = Path::new(s(&q["out"]));
    ensure(
        !dir.as_os_str().is_empty() && !dir.exists(),
        "new output directory",
    )?;
    fs::create_dir_all(dir).map_err(err)?;
    let cam = dir.join("cam");
    let mut cfg = q.get("manufacture").cloned().unwrap_or(json!({}));
    ensure(cfg.is_object(), "manufacture settings")?;
    cfg["op"] = json!("manufacturing_package");
    if cfg.get("profile").is_none() {
        cfg["profile"] = json!("economy")
    }
    let r = mfg::request(snap, &cfg, Some(&cam), &mut mfg::Cache::default())?;
    report["manufacturing"] = r;
    report["cam"] = mfg::verify(&cam)?;
    fs::write(dir.join("schematic.svg"), view::schematic(&snap.d.board)).map_err(err)?;
    fs::write(dir.join("pcb.svg"), view::pcb(&snap.d)).map_err(err)?;
    fs::write(dir.join("system.board"), &snap.code).map_err(err)?;
    if report["test"].is_array() {
        delivery::write(
            dir,
            "plan.json",
            &json!({"nets":report["test"],"hardware_verified":false,"scope":"probe coverage and per-domain functional checks required"}),
        )?
    }
    if report["fw"].is_object() {
        let interfaces = resources::contract(&snap.d.board, &report["fw"])?;
        if !list(&interfaces["domains"]).is_empty() {
            delivery::write(dir, "interfaces.json", &interfaces)?;
        }
        delivery::write(dir, "firmware.json", &report["fw"])?
    }
    if q["assembly"] == true {
        let mut model = delivery::assembly_input(&cam)?;
        if let Some(height) = q["design"]["case_um"].as_u64() {
            model["case"]["top"] = json!(height)
        }
        if let Some(d) = q["design"]["probe_um"].as_u64() {
            model["probe"]["diameter"] = json!(d)
        }
        delivery::write(dir, "assembly.json", &model)?;
        let scene = crate::assembly::Session::default()
            .run(&json!({"op":"export","design":model,"view":"full","out":dir.join("case")}))?;
        report["assembly"] = scene["status"].clone();
        delivery::write(dir, "mechanical.json", &scene)?;
        let dut =
            json!({"assembly":model,"lot":"offline","variant":"as-planned","serial":"virtual-01"});
        let mut plan = crate::experiment::run(
            &json!({"op":"plan","dut":dut,"view":"full","contract":report["fw"]}),
        )?;
        plan["active_test_nets"] = report["net"]["test"].clone();
        plan["excluded_unpopulated"] = report["dnp"].clone();
        if report["fw"]["adc"].is_array() {
            let fixture = crate::experiment::run(
                &json!({"op":"fixture","dut":dut,"out":dir.join("fixture"),"view":"full"}),
            )?;
            delivery::write(dir, "scanner.json", &lab::schedule(report, &fixture)?)?;
            report["fixture"] = fixture["status"].clone();
            if report["fixture"] != "clear" {
                report["status"] = json!("blocked")
            }
        }
        if !matches!(s(&report["assembly"]), "unknown" | "pass") {
            report["status"] = json!("blocked")
        }
        delivery::write(dir, "plan.json", &plan)?;
    }
    delivery::seal(dir, report)
}
fn variant(q: &V) -> Res<V> {
    let base = super::run(&json!({"op":"solve","product":q["pcb"],"view":"full"}))?;
    let mut r = super::run(&json!({"op":"budget","product":q["product"],"view":"full"}))?;
    ensure(
        r["status"] == "candidate" && base["status"] == "candidate",
        "variant design",
    )?;
    let mut omit = vec![];
    let live = r["net"]["bom"].as_object().unwrap();
    let full = base["net"]["bom"].as_object().unwrap();
    for (id, d) in live {
        let parent = full.get(id).ok_or("E_VARIANT missing pads")?;
        ensure(parent["sha256"] == d["sha256"], "variant device mismatch")?;
        for (k, pin) in d["pins"].as_object().unwrap() {
            ensure(
                pin["net"] == "-" || parent["pins"][k] == *pin,
                "variant pin mismatch",
            )?
        }
    }
    for id in full.keys() {
        if !live.contains_key(id) {
            omit.push(id)
        }
    }
    let mut inactive = vec![];
    for row in list(&base["fw"]["adc"]) {
        if r["fw"]["pins"].get(s(&row["net"])).is_none() {
            inactive.push(json!({"pad":row["pin"],"net":row["net"],"mode":"analog, disable digital buffer and exclude from scan","risk":"floating passive stub, firmware configuration unverified"}))
        }
    }
    r["fw"]["inactive"] = json!(inactive);
    r["dnp"] = json!(omit);
    r["physical_product"] = q["pcb"].clone();
    r["physical_source_sha256"] = json!(crate::fab::hash(s(&base["net"]["source"])));
    r["status"] = json!("review_required");
    r["scope"] = json!(
        "DNP projection of one copper board. Budget and mux are for populated parts. Unpopulated input stubs require review. No variant-specific PI claim."
    );
    let snap = Rc::new(Snapshot::build(s(&base["net"]["source"]).into(), None)?);
    let mut test = snap.d.board.mech.spec["test"].clone();
    test["assembled_only"] = json!(true);
    test["nets"] = r["net"]["test"].clone();
    let request = json!({"assembly":true,"out":q["out"],"manufacture":{"dnp":omit,"test":test}});
    export(&request, &snap, &mut r)?;
    Ok(
        json!({"status":r["status"],"assembly":r["assembly"],"dnp":omit.len(),"fixture":r["fixture"],"cam":r["cam"],"pcb":r["physical_source_sha256"],"active":r["fw"]["adc"],"hardware_verified":false}),
    )
}
pub(super) fn elaborate(d: &V) -> Res<V> {
    use std::fmt::Write;
    let c = hierarchy::Circuit::compile(d)?;
    let mut b = c.net();
    if d["size_mm"].is_null() {
        return Ok(b);
    }
    let [w, h]: [f64; 2] = serde_json::from_value(d["size_mm"].clone()).map_err(err)?;
    ensure(
        [w, h].iter().all(|x| (4.0..=500.).contains(x)),
        "board dimensions",
    )?;
    let mut zones = Map::new();
    let area = |v: &V| -> Res<String> {
        let [a, b, u, v]: [f64; 4] = serde_json::from_value(v.clone()).map_err(err)?;
        ensure(
            a >= 0. && b >= 0. && a < u && b < v && u <= 1. && v <= 1.,
            "zone bounds",
        )?;
        Ok(format!(
            "{:.3}mm,{:.3}mm,{:.3}mm,{:.3}mm",
            w * a,
            h * b,
            w * u,
            h * v
        ))
    };
    zones.insert("local".into(), String::new());
    if let Some(m) = d["zones"].as_object() {
        for (k, v) in m {
            zones.insert(k.clone(), area(v)?);
        }
    }
    for (k, v) in &c.instances {
        if !v["region"].is_null() {
            zones.insert(k.clone(), area(&v["region"])?);
        }
    }
    let test = if let Some(x) = d.get("test") {
        x.clone()
    } else {
        json!(c.test)
    };
    let mech = json!({"holes":c.holes,"test":{"mode":"bed","face":"top","nets":test,"add":test}});
    let layers = d["layers"].as_u64().unwrap_or(2);
    ensure(layers == 2 || layers == 4, "two or four layers")?;
    let mut src =
        format!("board design = rect({w:.3}mm,{h:.3}mm) | layers({layers})\nmanufacture {mech}\n");
    if layers == 4 {
        src += "layer L1 signal ref=L2\nlayer L2 ground net=GND\nlayer L3 power net=VCC\nlayer L4 signal ref=L3\ndielectric L1 thickness=0.18mm er=4.2\ndielectric L2 thickness=1.10mm er=4.2\ndielectric L3 thickness=0.18mm er=4.2\n";
    }
    let grid = d["grid_um"].as_u64().unwrap_or(125);
    let gap = d["gap_um"].as_u64().unwrap_or(200);
    let variant = d["trial"].as_u64().unwrap_or(0);
    writeln!(src,"rules cluster=bypass grid={:.3}mm width=0.200mm gap={:.3}mm edge=0.400mm via=0.600mm drill=0.300mm angles=45 strategy=balanced\nvariant = {variant}",grid as f64/1000.,gap as f64/1000.).unwrap();
    for constraint in list(&d["routes"]) {
        let k = s(constraint);
        ensure(
            k.lines().count() == 1
                && matches!(
                    k.split_whitespace().next(),
                    Some("path" | "class" | "hard" | "keepout" | "require")
                ),
            "route declaration",
        )?;
        writeln!(src, "{k}").unwrap()
    }
    c.render(&zones, &mut src)?;
    if let Some(poses) = d["pose"].as_object() {
        for (id, pos) in poses {
            let [x, y, r]: [i32; 3] = serde_json::from_value(pos.clone()).map_err(err)?;
            writeln!(
                src,
                "pose {} = {}mm,{}mm,{r}",
                crate::lang::ident(id)?,
                crate::model::mm(x),
                crate::model::mm(y)
            )
            .unwrap()
        }
    }
    b["source"] = json!(src);
    b["test"] = test;
    Ok(b)
}
fn compat(a: &V, b: &V) -> V {
    let select = |v: &V, key: &str| {
        list(&v["parts"])
            .iter()
            .map(|p| p[key].clone())
            .collect::<Vec<_>>()
    };
    let parts = select(a, "mpn") == select(b, "mpn");
    json!({"logic":a["ports"]==b["ports"] && a["instances"]==b["instances"],"electrical":if parts && a["limits"]==b["limits"] && a["params"]==b["params"] && a["power_w"]==b["power_w"]{Some(true)}else{None},"pins":select(a,"pins")==select(b,"pins") && select(a,"roles")==select(b,"roles"),"package":parts.then_some(true),"mechanical":parts.then_some(a["holes"]==b["holes"] && select(a,"zone")==select(b,"zone")),"firmware":a["firmware"]==b["firmware"],"tests":a["verify"]==b["verify"] && a["test"]==b["test"],"revalidate":a!=b,"scope":"direct definitions only, null requires qualification, transitive locks must be checked separately"})
}
pub fn dispatch(q: &V, session: &mut Session) -> Res<V> {
    match s(&q["op"]) {
        "cluster" => cluster::run(q),
        "variant" => variant(q),
        "migrate" => graph::migrate(&q["record"]),
        "catalog" => {
            hierarchy::library(s(&q["module"]), q["requires"].as_str().unwrap_or("^1.0.0"))
        }
        "compile" => {
            let net = elaborate(q)?;
            if q["view"] == "full" {
                return Ok(net);
            }
            if let Some(k) = q["field"].as_str() {
                return net.pointer(k).cloned().ok_or(err("unknown field"));
            }
            Ok(
                json!({"status":"expanded","parts":net["bom"].as_object().unwrap().len(),"nets":net["nets"].as_object().unwrap().len(),"instances":net["hierarchy"]["instances"].as_object().unwrap().len(),"lock":crate::fab::hash(&net["hierarchy"]["lock"].to_string()),"scope":"structural"}),
            )
        }
        "search" => {
            ensure(q["design"].is_object(), "design")?;
            let mut request = q.clone();
            request["op"] = json!(if q["out"].is_string() {
                "export"
            } else {
                "build"
            });
            let mut failures = vec![];
            let start = q["design"]["trial"].as_u64().unwrap_or(0) % 8;
            for k in 0..8 {
                let trial = (start + k) % 8;
                request["design"]["trial"] = json!(trial);
                match session.revisions.run(&request) {
                    Ok(mut r) => {
                        r["failed_trials"] = json!(failures);
                        r["selected"] = json!(trial);
                        return Ok(r);
                    }
                    Err(e)
                        if [
                            "E_AUTO",
                            "E_CONGESTION",
                            "E_ROUTE",
                            "E_NEAR",
                            "E_VIA",
                            "E_GAP",
                            "E_DIFF",
                            "E_MATCH",
                            "E_REFERENCE",
                        ]
                        .iter()
                        .any(|p| e.starts_with(p)) =>
                    {
                        failures.push(json!([trial, e]))
                    }
                    Err(e) => return Err(e),
                }
            }
            Ok(json!({"status":"blocked","failed_trials":failures}))
        }
        "compare" => {
            ensure(q["a"].is_object() && q["b"].is_object(), "definitions")?;
            Ok(compat(&q["a"], &q["b"]))
        }
        "derive" => {
            let mut products = Map::new();
            ensure(q["base"].is_object(), "base product")?;
            for (k, changes) in q["models"].as_object().ok_or("E_FAMILY models")? {
                let mut p = q["base"].clone();
                revisions::edit(&mut p, changes)?;
                p["id"] = json!(k);
                validate(&p)?;
                products.insert(k, p);
            }
            Ok(json!(products))
        }
        "build" | "export" | "query" | "undo" | "resume" | "diff" | "impact" | "checkpoint" => {
            session.revisions.run(q)
        }
        _ => Err(err("family operation")),
    }
}
