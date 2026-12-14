use super::*;
use crate::{assembly, engine::Snapshot, experiment, mfg, physics, view};
use std::{path::Path, rc::Rc, time::Instant};

pub(super) fn write(root: &Path, key: &str, data: &V) -> Res<()> {
    fs::write(
        root.join(key),
        serde_json::to_vec_pretty(data).map_err(err)?,
    )
    .map_err(err)
}
pub(super) fn power(snap: &Snapshot, r: &V) -> Res<V> {
    let m = &r["analysis"]["power"]["modes"]["peak"]["loads_a"];
    let mut loads = vec![];
    for (pin, ret) in [
        ("VDD_1", "VSS_1"),
        ("VDD_2", "VSS_2"),
        ("VDD_3", "VSS_3"),
        ("VDDA", "VSSA"),
    ] {
        loads.push(json!({"pin":format!("U1.{pin}"),"return":format!("U1.{ret}"),"amps":num(&m["mcu"])/4.}))
    }
    loads.push(json!({"pin":"U3.VCC","return":"U3.GND","amps":m["rs485"]}));
    loads.push(json!({"pin":"R4.1","return":"D1.1","amps":num(&m["led"])/2.}));
    loads.push(json!({"pin":"R5.1","return":"U1.VSS_1","amps":num(&m["led"])/2.}));
    loads.push(json!({"pin":"R1.1","return":"U1.VSS_2","amps":m["pulls"]}));
    let n = list(&r["fw"]["adc"]).len();
    for i in 0..n {
        loads.push(json!({"pin":format!("X{i}_U.VDD"),"return":format!("X{i}_U.VSS"),"amps":num(&m["front_ends"])/n as f64}))
    }
    let mut cache = physics::Cache::default();
    let mut failures = vec![];
    let mut result = None;
    for pitch in [200, 150, 120, 100] {
        let attempt=cache.request(Some(snap),&json!({"op":"power","pitch_um":pitch,"temp_c":40.,"plating_um":20,"detail":true,"rails":[{"source":"U2.OUT","return":"U2.GND","volts":3.3,"loads":loads}]}));
        match attempt {
            Ok(v) => {
                result = Some(v);
                break;
            }
            Err(e) if e.starts_with("E_MESH") || e.starts_with("E_SINGULAR") => {
                failures.push(json!([pitch, e]))
            }
            Err(e) => return Err(e),
        }
    }
    let mut v = result.ok_or_else(|| err(format!("mesh exhausted {failures:?}")))?;
    v["coarser_failures"] = json!(failures);
    v["scenario"] = json!(
        "Peak on VCC, four equal MCU port allocations, LEDs and passive current assigned to representative return ports"
    );
    Ok(v)
}
fn metrics(snap: &Snapshot, n: usize) -> V {
    let b = &snap.d.board;
    let routes = &snap.d.routes;
    let pos = |id: &str| b.parts.iter().find(|p| p.id == id).map(|p| p.center);
    let dist = |a: &str, b: &str| {
        let x = pos(a)?;
        let y = pos(b)?;
        Some(((x.0 - y.0) as f64).hypot((x.1 - y.1) as f64))
    };
    let adc = (0..n)
        .map(|i| routes[&format!("ADC{i}")].length())
        .collect::<Vec<_>>();
    let spread = adc.iter().max().unwrap() - adc.iter().min().unwrap();
    json!({"adc_um":adc,"spread_um":spread,"worst_um":adc.iter().max(),"reference_um":routes["VREF"].length(),"swd_clock_um":routes["SWCLK"].length(),"supply_um":routes["VIN"].length(),"bus_connector_um":dist("J3","U3"),"heat_to_reference_um":dist("V1","U2"),"pair_um":[routes["A"].length(),routes["B"].length()]})
}
pub(super) fn assembly_input(cam: &Path) -> Res<V> {
    Ok(
        json!({"unit":"um","board":cam,"packages":sealed("envelopes")?,"dimensions":"max","seating":{"default":80},"clearance":100,"placement_tolerance":50,"case":{"bottom":4200,"top":11000,"wall":1500,"side":1600,"insert_board":true,"combine_openings":true,
 "fasteners":{"axis_tolerance":50,"driver":3400,"driver_length":15000,"head":3900,"head_height":1600,"post_diameter":4600,"shaft":2000,"washer":4700,"washer_height":400},
 "plug":{"engagement":3000,"height":9000,"opening_gap":400,"overhang":400,"travel":18000}},
 "probe":{"before_cover":true,"diameter":400,"gap":100,"length":7200,"travel":6000}}),
    )
}
pub fn solve(q: &V, p: &V, r: &mut V, prior: &mut Option<Rc<Snapshot>>) -> Res<()> {
    let n = list(&r["fw"]["adc"]).len();
    let link = s(&r["analysis"]["link"]["device"]).to_owned();
    let first = num(&r["net"]["trial"]) as usize;
    let limit = q
        .get("trials")
        .map(|x| {
            x.as_u64()
                .filter(|n| (1..=32).contains(n))
                .ok_or("E_SYSTEM trials 1..32")
        })
        .transpose()?
        .unwrap_or(8) as usize;
    let mut history = vec![];
    let mut best = None;
    for i in 0..limit {
        let trial = (first + i) % 32;
        let net = if i == 0 {
            r["net"].clone()
        } else {
            board::compose(p, &r["fw"], n, &link, trial)?
        };
        let t = Instant::now();
        let src = s(&net["source"]);
        let attempt = crate::lang::parse(src).and_then(|b| {
            let place = t.elapsed().as_micros() as u64;
            let prev = prior
                .as_ref()
                .filter(|_| q["incremental"] == true && q["op"] == "solve" && i == 0);
            let d = crate::route::solve(b, prev.map(|s| &s.d))?;
            Ok((
                place,
                Rc::new(Snapshot {
                    code: src.into(),
                    d,
                }),
            ))
        });
        match attempt {
            Err(e) => {
                history.push(json!({"trial":trial,"error":e,"us":t.elapsed().as_micros() as u64}))
            }
            Ok((place, snap)) => {
                let route = t.elapsed().as_micros() as u64 - place;
                let m = metrics(&snap, n);
                let check = mfg::request(
                    &snap,
                    &json!({"op":"manufacturing_check","profile":"economy"}),
                    None,
                    &mut mfg::Cache::default(),
                )?;
                let summary = snap.summary();
                let valid = check["status"] == "review_required"
                    && check["dft"]["required"] == check["dft"]["accessible"];
                history.push(json!({"trial":trial,"place_us":place,"route_us":route,"geometry":summary,"paths":m,"check":check,"admitted":valid}));
                if !valid {
                    continue;
                }
                let score = [
                    num(&m["worst_um"]),
                    num(&m["spread_um"]),
                    num(&summary["vias"]),
                    num(&summary["length_um"]),
                ];
                if best
                    .as_ref()
                    .is_none_or(|(before, _, _, _)| score < *before)
                {
                    best = Some((score, snap, net, history.len() - 1));
                }
                if q["op"] != "optimize" && q["optimize"] != true {
                    break;
                }
            }
        }
    }
    r["trials"] = V::Array(history);
    let Some((_, snap, net, idx)) = best else {
        r["status"] = json!("blocked");
        r["delivery"] = json!({"stage":"routing_or_manufacture","trials":limit,"last":r["trials"][limit-1]["error"]});
        return Ok(());
    };
    r["net"] = net;
    let mut pi = power(&snap, r)?;
    let drop = pi["metrics"]["max_drop_v"]
        .as_f64()
        .ok_or("E_SYSTEM no copper result")?;
    r["state"]["shared_drop_v"] = json!(drop.max(num(&r["state"]["shared_drop_v"])));
    r["analysis"] = analyze(
        p,
        &r["fw"],
        &r["architecture"],
        &r["state"],
        &sealed("f103")?,
    )?;
    pi["return_review"] =
        physics::Cache::default().request(Some(&snap), &json!({"op":"return_path"}))?;
    r["verification"] = json!({"selected":idx,"geometry":snap.summary(),"power":pi,"manufacturing":r["trials"][idx]["check"]});
    r["delivery"] = json!({"trial":r["net"]["trial"],"drop_v":drop,"route":"checked","dft":r["trials"][idx]["check"]["dft"]["accessible"]});
    r["verification"]["electrical"] = validate::electrical(&snap.code, p, r)?;
    r["verification"]["coupling"] = validate::coupling(&snap)?;
    if r["verification"]["electrical"]["within_allocation"] != true || r["analysis"]["pass"] != true
    {
        r["status"] = json!("blocked");
        return Ok(());
    }
    *prior = Some(snap.clone());
    if q["op"] != "export" {
        return Ok(());
    }
    let path = Path::new(s(&q["out"]));
    ensure(
        !path.as_os_str().is_empty() && !path.try_exists().map_err(err)?,
        "new output directory required",
    )?;
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(err)?
    }
    fs::create_dir(path).map_err(err)?;
    let cam = path.join("cam");
    let mut cache = mfg::Cache::default();
    let run = mfg::request(
        &snap,
        &json!({"op":"manufacturing_package","profile":"economy","detail":true}),
        Some(&cam),
        &mut cache,
    )?;
    write(path, "manufacturing.json", &run)?;
    let replay = mfg::verify(&cam)?;
    ensure(replay["status"] == "exact_replay", "CAM mismatch")?;
    fs::write(path.join("schematic.svg"), view::schematic(&snap.d.board)).map_err(err)?;
    fs::write(path.join("pcb.svg"), view::pcb(&snap.d)).map_err(err)?;
    fs::write(path.join("system.board"), &snap.code).map_err(err)?;
    let t = Instant::now();
    let d = assembly_input(&cam)?;
    write(path, "assembly.json", &d)?;
    let scene = assembly::Session::default()
        .run(&json!({"op":"export","design":d,"view":"full","out":path.join("case")}))?;
    write(path, "mechanical.json", &scene)?;
    r["verification"]["assembly_us"] = json!(t.elapsed().as_micros() as u64);
    let dut = json!({"assembly":d,"lot":"offline","variant":"as-designed","serial":"virtual-01"});
    let plan = experiment::run(&json!({"op":"plan","dut":dut,"view":"full","contract":r["fw"]}))?;
    let fixture = experiment::run(
        &json!({"op":"fixture","dut":dut,"out":path.join("fixture"),"view":"full"}),
    )?;
    write(path, "scanner.json", &lab::schedule(r, &fixture)?)?;
    write(path, "plan.json", &plan)?;
    write(path, "fixture.json", &fixture)?;
    write(
        path,
        "interfaces.json",
        &resources::contract(&snap.d.board, &r["fw"])?,
    )?;
    write(path, "firmware.json", &r["fw"])?;
    r["verification"]["replay"] = replay;
    r["delivery"]["fixture"] = fixture["status"].clone();
    r["delivery"]["assembly"] = scene["status"].clone();
    r["delivery"]["out"] = json!(path);
    r["status"] = json!(if fixture["status"] == "clear"
        && matches!(s(&scene["status"]), "unknown" | "pass")
    {
        "review_required"
    } else {
        "blocked"
    });
    Ok(())
}

fn inventory(dir: &Path) -> Res<Map<String, String>> {
    use sha2::{Digest, Sha256};
    fn visit(base: &Path, dir: &Path, out: &mut Map<String, String>) -> Res<()> {
        for entry in fs::read_dir(dir).map_err(err)? {
            let entry = entry.map_err(err)?;
            let path = entry.path();
            let kind = entry.file_type().map_err(err)?;
            ensure(!kind.is_symlink(), "no linked evidence")?;
            if kind.is_dir() {
                visit(base, &path, out)?;
                continue;
            }
            let key = path
                .strip_prefix(base)
                .map_err(err)?
                .to_str()
                .ok_or("E_SYSTEM path")?
                .replace('\\', "/");
            if key == "inventory.json" {
                continue;
            }
            ensure(
                kind.is_file()
                    && out.len() < 1024
                    && entry.metadata().map_err(err)?.len() <= 64 << 20,
                "evidence budget",
            )?;
            let mut digest = Sha256::new();
            std::io::copy(&mut fs::File::open(path).map_err(err)?, &mut digest).map_err(err)?;
            out.insert(key, format!("{:x}", digest.finalize()));
        }
        Ok(())
    }
    let mut data = Map::new();
    visit(dir, dir, &mut data)?;
    Ok(data)
}
pub fn seal(dir: &Path, r: &V) -> Res<()> {
    write(dir, "system.json", r)?;
    write(dir, "inventory.json", &json!(inventory(dir)?))
}
pub fn verify(dir: &Path, r: &V) -> Res<V> {
    let read = |name: &str| -> Res<V> {
        serde_json::from_slice(&fs::read(dir.join(name)).map_err(err)?).map_err(err)
    };
    let manifest = read("inventory.json")?;
    ensure(manifest == json!(inventory(dir)?), "artifact changed")?;
    let saved = read("system.json")?;
    ensure(
        saved["product_hash"] == r["product_hash"]
            && saved["fw"] == r["fw"]
            && read("firmware.json")? == r["fw"],
        "product or firmware changed",
    )?;
    if manifest.get("interfaces.json").is_some() {
        let board =
            crate::lang::parse(&fs::read_to_string(dir.join("system.board")).map_err(err)?)?;
        ensure(
            read("interfaces.json")? == resources::contract(&board, &saved["fw"])?,
            "hardware interface changed",
        )?;
    }
    let mut upgraded = saved.clone();
    if saved["ir"]["port_schema"].is_null() {
        upgraded["net"]["identity"] = r["net"]["identity"].clone()
    }
    let restored = graph::migrate(&upgraded)?;
    if saved["ir"]["port_schema"] == "endpoints/2" {
        ensure(
            saved["ir"]["modules"] == restored["modules"],
            "stored module records changed",
        )?;
    }
    // Compare the lossless projection separately from floating-point scenario data.
    ensure(
        restored["owner"] == r["ir"]["owner"]
            && restored["modules"]
                .as_object()
                .unwrap()
                .iter()
                .all(|(k, m)| {
                    m["ports"] == r["ir"]["modules"][k]["ports"]
                        && m["parts"] == r["ir"]["modules"][k]["parts"]
                }),
        "migrated module mismatch",
    )?;
    let replay = mfg::verify(&dir.join("cam"))?;
    let pins = read("cam/pins.json")?;
    let pads = list(&pins)
        .iter()
        .map(|p| (s(&p["id"]), s(&p["net"])))
        .collect::<Map<_, _>>();
    for (part, d) in r["net"]["bom"].as_object().unwrap() {
        for pin in d["pins"].as_object().unwrap().values() {
            if pin["net"] != "-" {
                ensure(
                    pads.get(&format!("{part}.{}", pin["pad"]).as_str()) == Some(&s(&pin["net"])),
                    "pin/net mismatch",
                )?;
            }
        }
    }
    let fixture = read("fixture.json")?;
    for net in list(&r["net"]["test"]) {
        let point = &fixture["access"][s(net)];
        ensure(
            point["clear"] == true && pads.get(s(&point["pin"])) == Some(&s(net)),
            "fixture mismatch",
        )?;
    }
    ensure(
        saved["net"]["nets"] == r["net"]["nets"]
            && saved["net"]["bom"] == r["net"]["bom"]
            && saved["status"] == "review_required",
        "design blocked or changed",
    )?;
    Ok(
        json!({"status":"consistent","files":manifest.as_object().unwrap().len(),"replay":replay,"trust":"integrity only, no external signature"}),
    )
}
