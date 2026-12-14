//! Allocate node domains and compile one global six-layer board. Through-hole
//! supply ports join the continuous input plane. Regulators never parallel.
use super::*;
use crate::{engine::Snapshot, model::mm};
use std::fmt::Write;
pub fn run(q: &V) -> Res<V> {
    let start = std::time::Instant::now();
    let p = &q["product"];
    let count = q["nodes"]
        .as_u64()
        .filter(|n| (2..=4).contains(n))
        .ok_or("E_CLUSTER node count")? as usize;
    let r = super::run(&json!({"op":"solve","product":p,"view":"full"}))?;
    ensure(r["status"] == "candidate", "node electrical/geometry")?;
    let n = &r["net"];
    let source = s(&n["source"]);
    let b = crate::lang::parse(source)?;
    let w = b.size.0;
    let h = b.size.1;
    let cols = 2;
    let rows = count.div_ceil(cols);
    ensure(
        w * cols as i32 <= 200000 && h * rows as i32 <= 200000,
        "plane polygon envelope",
    )?;
    let fraction = num(&r["analysis"]["link"]["fraction"]);
    let options=[1,count.div_ceil(2),count].map(|links|{
    let usage=count.div_ceil(links) as f64*fraction;
    json!({"links":links,"peak_fraction":usage,"feasible_bandwidth":usage<=num(&p["limits"]["bus_fraction"])})
 });
    let mut children = vec![];
    let mut wires = Map::<String, Vec<String>>::new();
    let mut nc = vec![];
    let mut config = String::new();
    let mut body = String::new();
    let mut rails = vec!["VIN".to_string(), "GND".to_string()];
    let mut holes = vec![];
    let mut tests = vec![];
    let mut domains = vec![];
    let devices = n["bom"].as_object().unwrap();
    for i in 0..count {
        let (x, y) = ((i % cols) as i32 * w, (i / cols) as i32 * h);
        let prefix = format!("N{i}_");
        let name = |k: &str| {
            if matches!(k, "GND" | "VIN") {
                k.into()
            } else {
                format!("{prefix}{k}")
            }
        };
        let map = b.nets.keys().map(|k| (k, name(k))).collect::<Map<_, _>>();
        children.push(json!({"at":[x,y],"nets":map}));
        domains.push(
            json!({"id":prefix,"fw":r["fw"],"link":i,"nodes":map,"receiver_only_power_port":i!=0}),
        );
        let rail = name("VCC");
        rails.push(rail.clone());
        let (a, c, u, v) = (mm(x), mm(y), mm(x + w), mm(y + h));
        writeln!(
            config,
            "zone {rail} L5 neck=0.200mm polygon={a}mm,{c}mm;{u}mm,{c}mm;{u}mm,{v}mm;{a}mm,{v}mm"
        )
        .unwrap();
        for z in list(&n["holes"]) {
            let mut e = z.clone();
            e["id"] = json!(format!("{prefix}{}", s(&z["id"])));
            e["at"] = json!([num(&z["at"][0]) as i32 + x, num(&z["at"][1]) as i32 + y]);
            holes.push(e);
        }
        let offset = tests.len();
        tests.extend(list(&n["test"]).iter().map(|k| name(s(k))));
        for part in &b.parts {
            let id = &part.id;
            let new = if let Some(d) = devices.get(id) {
                let new = format!("{prefix}{id}");
                writeln!(body, "{new} = device(\"{}\") | auto()", s(&d["mpn"])).unwrap();
                new
            } else {
                let t = id
                    .strip_prefix("TPM")
                    .ok_or("E_CLUSTER unknown part")?
                    .parse::<usize>()
                    .map_err(err)?;
                format!("TPM{}", offset + t)
            };
            writeln!(
                body,
                "pose {new} = {}mm,{}mm,{}",
                mm(part.center.0 + x),
                mm(part.center.1 + y),
                part.rot
            )
            .unwrap();
        }
        for line in source.lines() {
            if let Some(r) = line.strip_prefix("bypass ") {
                let (a, z) = r.split_once(" = ").ok_or("E_CLUSTER bypass")?;
                writeln!(body, "bypass {prefix}{a} = {prefix}{z}").unwrap()
            } else if let Some(r) = line.strip_prefix("pin ") {
                if i == 0 || !r.contains("source(") {
                    writeln!(body, "pin {prefix}{r}").unwrap()
                }
            } else if line.starts_with("path ") || line.starts_with("hard ") {
                let mut fields = line
                    .split_whitespace()
                    .map(String::from)
                    .collect::<Vec<_>>();
                let idx = if line.starts_with("path ") { 1 } else { 2 };
                fields[idx] = fields[idx]
                    .split(',')
                    .map(name)
                    .collect::<Vec<_>>()
                    .join(",");
                writeln!(config, "{}", fields.join(" ")).unwrap();
            }
        }
        for (k, v) in n["nets"].as_object().unwrap() {
            wires
                .entry(name(k))
                .or_default()
                .extend(list(v).iter().map(|x| format!("{prefix}{}", s(x))));
        }
        nc.extend(list(&n["nc"]).iter().map(|x| format!("{prefix}{}", s(x))));
    }
    for (k, pins) in &wires {
        writeln!(body, "net {k} = [{}]", pins.join(",")).unwrap()
    }
    if !nc.is_empty() {
        writeln!(body, "nc = [{}]", nc.join(",")).unwrap()
    }
    let plan = json!({"children":children,"source":source});
    let scan = tests.iter().collect::<Set<_>>();
    let mech = json!({"holes":holes,"test":{"mode":"bed","face":"top","nets":scan,"add":tests}});
    let rule = source
        .lines()
        .find(|l| l.starts_with("rules "))
        .ok_or("E_CLUSTER rules")?;
    let code = format!(
        "board cluster = rect({}mm,{}mm) | layers(6)\nmanufacture {mech}\nlayer L1 signal ref=L2\nlayer L2 ground net=GND\nlayer L3 power net=VIN\nlayer L4 ground net=GND\nlayer L5 power net=N0_VCC\nlayer L6 signal ref=L5\ndielectric L1 thickness=0.18mm er=4.2\ndielectric L2 thickness=0.25mm er=4.2\ndielectric L3 thickness=0.50mm er=4.2\ndielectric L4 thickness=0.25mm er=4.2\ndielectric L5 thickness=0.18mm er=4.2\n{rule}\nvariant = {}\nclass rail power width=0.250mm gap=0.200mm = {}\n{config}{body}partition {plan}\n",
        mm(w * cols as i32),
        mm(h * rows as i32),
        b.variant,
        rails.join(",")
    );
    let peak = num(&r["analysis"]["power"]["modes"]["peak"]["input_w"]) * count as f64;
    let mut report = json!({"schema":"domains/1","nodes":count,"channels":count*num(&p["channels"]) as usize,"assembled":count*devices.len(),"cross":{"VIN":wires["VIN"].len(),"GND":wires["GND"].len()},"shared_w":peak,"input_a":peak/num(&p["vin_v"]),"per_domain":r["analysis"]["power"],"bus":options,"selected":"independent","baud":r["analysis"]["link"]["baud"],"sps":p["sps"],"domains":domains,"node_trials":r["trials"],"lock":n["hierarchy"]["lock"],"unverified":["shared rail dynamic response and thermal margins","node transients","external bus, firmware, EMC","assembly and production"],"hardware_verified":false});
    if q["field"] == "/source" {
        return Ok(json!(code));
    }
    let snap = std::rc::Rc::new(Snapshot::build(code, None)?);
    report["return_path"] =
        crate::physics::Cache::default().request(Some(&snap), &json!({"op":"return_path"}))?;
    report["fw"] = json!({"domains":domains,"independent_links":count});
    report["test"] = json!(tests);
    let mut history = vec![];
    let loads=(0..count).map(|i|json!({"pin":format!("N{i}_U2.IN"),"return":format!("N{i}_U2.GND"),"amps":peak/count as f64/num(&p["vin_v"])})).collect::<Vec<_>>();
    let mut cache = crate::physics::Cache::default();
    for pitch in [350, 250, 200, 180, 150] {
        let boundary = json!({"op":"power","adaptive":true,"pitch_um":pitch,"temp_c":40.,"plating_um":20,"rails":[{"source":"N0_J1.1","return":"N0_J1.2","volts":p["vin_v"],"loads":loads}]});
        match cache.request(Some(&snap), &boundary) {
            Ok(v) => {
                report["pi"] = json!({"conditions":boundary,"results":v,"scope":"VIN + GND, all domain loads lumped at LDO inputs"});
                break;
            }
            Err(e) => history.push(json!([pitch, e])),
        }
    }
    ensure(report["pi"].is_object(), "supply mesh exhausted")?;
    report["mesh_failures"] = json!(history);
    report["geometry"] = snap.summary();
    report["solve_ms"] = json!(start.elapsed().as_millis());
    if q["out"].is_string() {
        family::export(q, &snap, &mut report)?
    }
    Ok(
        json!({"status":"review_required","nodes":count,"parts":report["assembled"],"geometry":report["geometry"],"bus":options,"input_w":peak,"loop_drop_v":report["pi"]["results"]["metrics"]["max_drop_v"],"cam":report["cam"],"hardware_verified":false}),
    )
}
