use super::*;
pub(super) struct Dut {
    pub id: Value,
    pub project: Value,
    pub design: Value,
    pub dft: Value,
    pub ir: Value,
    pub desc: Value,
}
pub(super) fn bind(q: &Value) -> Res<Dut> {
    let desc = object(&q["dut"])?;
    let design = object(&desc["assembly"])?;
    let cam = local(&design["board"])?;
    let mut base = json!({"cam":cam});
    if let Some(job) = desc.get("job") {
        base["job"] = json!(local(job)?)
    }
    let project = review::laboratory(&base)?;
    let mut dft = read(&cam.join("dft.json"))?;
    let cfg = read(&cam.join("settings.json"))?;
    if let Some(unplaced) = cfg["dnp"].as_array().filter(|v| !v.is_empty()) {
        let mut excluded = vec![];
        if let Some(points) = dft["points"].as_array_mut() {
            points.retain(|pt| {
                let skip = s(&pt["pin"])
                    .split('.')
                    .next()
                    .is_some_and(|id| unplaced.iter().any(|p| p == id));
                if skip {
                    excluded.push(pt.clone())
                }
                !skip
            });
        }
        dft["unpopulated_contacts"] = json!(excluded);
    }
    let src = text(&project["input"]["source"])?;
    let ir = electric::cli(src, &json!({"op":"ir"}))?["ir"].take();
    let id = json!({"revision":project["revision"],"job":project["version"]["state"],"cam":project["version"]["cam"]["digest"],"source":fab::hash(src),"bom":hash(&ir["devices"]),"assembly":hash(&design),"dft":hash(&dft),"serial":text(&desc["serial"])?,"lot":text(&desc["lot"])?,"variant":text(&desc["variant"])?});
    if let Some(k) = desc.get("revision") {
        check(*k == id["revision"], "stale DUT")?
    }
    Ok(Dut {
        id,
        project,
        design,
        dft,
        ir,
        desc,
    })
}
impl Dut {
    fn points(&self) -> &[Value] {
        list(&self.dft["points"])
    }
    pub fn origin(&self) -> Value {
        json!({"dut":self.id,"version":self.project["version"],"descriptor":self.desc})
    }
    fn fixture(&self, q: &Value) -> Res<Value> {
        let mut d = self.design.clone();
        if let Some(probe) = q.get("probe") {
            d["probe"] = probe.clone()
        }
        if d["probe"].is_null() {
            d["probe"] =
                json!({"diameter":400,"gap":100,"length":7200,"travel":6000,"before_cover":true})
        }
        check(d["probe"].is_object(), "probe descriptor")?;
        let tip = positive(&d["probe"]["diameter"])?;
        let gap = n(&d["probe"], "gap", 0.)?;
        let free = n(q, "free_um", positive(&d["probe"]["length"])? * 0.65)?;
        check(
            gap >= 0. && !self.points().is_empty(),
            "no qualified fixture targets or invalid clearance",
        )?;
        let mut trials = vec![];
        let mut best = None;
        let widths = if q.get("barrels_um").is_none() {
            vec![2000., 1400., tip]
        } else {
            list(&q["barrels_um"])
                .iter()
                .map(positive)
                .collect::<Res<Vec<_>>>()?
        };
        check((1..=16).contains(&widths.len()), "barrel search budget")?;
        let points = self.points();
        let g = points.iter().find(|p| p["net"] == "GND");
        let mut wires = vec![];
        let mut table = String::from("probe,pin,net,x_um,y_um,face,reference,loop_lower_um\n");
        let distance =
            |a: &Value, b: &Value| -> Res<f64> {
                Ok((num(&a["at"][0])? - num(&b["at"][0])?)
                    .hypot(num(&a["at"][1])? - num(&b["at"][1])?))
            };
        for (i, p) in points.iter().enumerate() {
            let reference = g.map(|v| s(&v["pin"])).unwrap_or("");
            let lower = g.map(|v| distance(p, v)).transpose()?;
            let pin = text(&p["pin"])?;
            let net = text(&p["net"])?;
            check(
                [pin, net].iter().all(|x| {
                    !x.contains([',', '\r', '\n', '"']) && !x.starts_with(['=', '+', '-', '@'])
                }),
                "unsafe wiring label",
            )?;
            let id = format!("P{}", i + 1);
            table.push_str(&format!(
                "{id},{pin},{net},{},{},{},{reference},{}\n",
                p["at"][0],
                p["at"][1],
                p["face"],
                lower.map(|x| x.to_string()).unwrap_or_default()
            ));
            wires.push(
                json!({"id":id,"point":p,"return":reference,"loop_lower_um":lower,"channel":net}),
            );
        }
        for width in widths {
            d["probe"]["barrel"] = json!({"diameter":width,"free":free});
            let r = assembly::Session::default()
                .run(&json!({"op":"check","view":"full","design":d}))?;
            let mut pairs = vec![];
            let mut min = f64::INFINITY;
            let mut access = json!({});
            for (i, p) in points.iter().enumerate() {
                let pin = text(&p["pin"])?;
                let a = &r["motions"][format!("probe/{pin}")];
                let b = &r["motions"][format!("barrel/{pin}")];
                access[text(&p["net"])?] = json!({"pin":pin,"tip":a["status"],"holder":b["status"],"clear":a["status"]=="pass"&&b["status"]=="pass"});
                for other in &points[..i] {
                    // Same rigid translation for all parallel axes. Opposite faces recede from the board.
                    if p["face"] != other["face"] {
                        continue;
                    }
                    let margin = distance(p, other)? - width - gap;
                    min = min.min(margin);
                    if margin < 0. {
                        pairs.push(json!([pin, other["pin"], margin]))
                    }
                }
            }
            let failed = entries(&access).filter(|(_, v)| v["clear"] != true).count() + pairs.len();
            let rank = (failed, !pairs.is_empty(), trials.len());
            if best.is_none_or(|x| rank < x) {
                best = Some(rank)
            }
            trials.push(json!({"diameter_um":width,"blocked":failed,"pair_conflicts":pairs,"min_margin_um":min,"access":access,"scene":r["revision"],"assembly":r["status"],"unknown_models":r["unknown_models"]}));
        }
        let (bad, _, i) = best.unwrap();
        let winner = &trials[i];
        let mut r = json!({"kind":"fixture","status":if bad==0{"clear"}else{"blocked"},"probe_count":points.len(),"selected":i,"barrel_um":winner["diameter_um"],"margin_um":winner["min_margin_um"],"assembly":winner["assembly"],"contact":"unknown","measurement":"unknown","physical_fixture":"unknown","validation_scope":"rigid synchronous axial tips and coaxial barrels, declared lid state; no cable, force, flex or fixture backplane","provenance":self.origin(),"access":winner["access"],"trials":trials,"wiring":wires,"missing":self.dft["missing"],"probe":d["probe"]});
        r["probe"]["barrel"]["diameter"] = winner["diameter_um"].clone();
        if let Some(o) = q.get("out") {
            d["probe"] = r["probe"].clone();
            let dst = local(o)?;
            let tmp = review::stage3(dst)?;
            assembly::Session::default()
                .run(&json!({"op":"export","design":d,"out":tmp.join("fixture")}))?;
            fs::write(tmp.join("wiring.csv"), &table).map_err(err)?;
            r["wiring_sha256"] = json!(fab::hash(&table));
            r["record"] = json!(finish(&tmp, dst, &mut r)?);
        }
        Ok(compact(r, q, &["access", "trials", "wiring", "provenance"]))
    }
    fn plan(&self, q: &Value) -> Res<Value> {
        let req = &self.project["input"]["requirements"];
        let target = &self.project["input"]["intent"];
        let mcu =
            target["function"] == "mcu" || s(&self.project["input"]["source"]).contains("NRST");
        let mut f = json!({"view":"full"});
        for k in ["probe", "barrels_um", "free_um"] {
            if let Some(v) = q.get(k) {
                f[k] = v.clone()
            }
        }
        let fixture = if self.points().is_empty() {
            json!({"status":"blocked"})
        } else {
            self.fixture(&f)?
        };
        let mut steps = vec![];
        let mut groups = BTreeMap::new();
        let nets = self
            .points()
            .iter()
            .map(|p| s(&p["net"]))
            .collect::<Vec<_>>();
        let rail = if nets.contains(&"V33") { "V33" } else { "VCC" };
        let u = n(q, "sigma_v", 0.001)?;
        check(u > 0., "positive assumed uncertainty")?;
        let mut add = |test: &str,
                       names: Vec<&str>,
                       instrument: &str,
                       stim: &str,
                       range: &Value,
                       diag: &str,
                       cost: u32| {
            let mut needs = names;
            if !needs.contains(&"GND") {
                needs.push("GND")
            }
            let pins = needs
                .iter()
                .map(|name| &fixture["access"][*name]["pin"])
                .collect::<Vec<_>>();
            let missing = needs
                .iter()
                .filter(|name| fixture["access"][**name]["clear"] != true)
                .copied()
                .collect::<Vec<_>>();
            let block = if mcu && stim != "dc" {
                Some("missing firmware, timing and operating mode")
            } else if !missing.is_empty() || fixture["status"] != "clear" {
                Some("missing or blocked contact")
            } else {
                None
            };
            let group = format!("{stim}/{instrument}");
            groups
                .entry(group.clone())
                .and_modify(|x: &mut u32| *x = (*x).max(cost))
                .or_insert(cost);
            steps.push(json!({"purpose":test,"nets":needs,"pins":pins,"preconditions":["verify identity, isolation, contact, reference and calibration","review limits before any hardware work"],"capability":instrument,"stimulus":stim,"capture":group,"method":test,"expected":range,"uncertainty":{"assumed_channel_sigma_v":u,"derived":"propagate before decision"},"rule":if range.is_array(){"interval plus/minus 2 sigma wholly inside; overlap inconclusive"}else{"characterize only"},"if_failed":diag,"required_evidence":"calibrated_measurement","missing":missing,"blocked":block}));
        };
        for net in &nets {
            add(
                "dc",
                vec![net],
                "dmm",
                "dc",
                &Value::Null,
                "rail, ground or assembly",
                2,
            )
        }
        add(
            "rail",
            vec!["VIN", rail],
            "dmm",
            "dc",
            &target["rail"],
            "supply or load",
            2,
        );
        add(
            "ripple",
            vec![rail],
            "scope",
            "idle",
            &Value::Null,
            "decoupling or alias",
            4,
        );
        add(
            "quiescent_power",
            vec!["VIN"],
            "power_meter",
            "idle",
            &Value::Null,
            "current path requires external sensor",
            5,
        );
        if mcu {
            for net in ["NRST", "OSC_IN", "OSC_OUT", "SCL"] {
                let clock = &q["contract"]["clock"]["sys"];
                if (net.starts_with("OSC")
                    && (clock == "HSI" || q["contract"]["resources"]["clock"] == "HSI"))
                    || (!nets.contains(&net)
                        && !s(&self.project["input"]["source"])
                            .lines()
                            .any(|l| l.starts_with(&format!("net {net} = "))))
                {
                    continue;
                }
                add(
                    "timing",
                    vec![net],
                    "scope",
                    "boot",
                    &Value::Null,
                    "clock, reset or firmware",
                    8,
                )
            }
        } else {
            add(
                "reference",
                vec!["VREF"],
                "dmm",
                "dc",
                &Value::Null,
                "reference or loading",
                2,
            );
            let outputs = nets
                .iter()
                .copied()
                .filter(|x| x.ends_with("OUT"))
                .collect::<Vec<_>>();
            for &out in &outputs {
                let input = out.replace("OUT", "IN");
                for (test, stim, refkey, reason) in [
                    ("bias", "dc", "bias", "reference or offset"),
                    ("gain", "transfer", "gain", "feedback ratio"),
                    ("io", "transfer", "", "source or clipping"),
                    ("response", "sweep", "", "pole or load"),
                    ("cutoff", "sweep", "cutoff", "feedback RC"),
                    ("rise", "step", "", "bandwidth"),
                    ("fall", "step", "", "slew"),
                    ("settling", "step", "", "phase margin"),
                    ("load", "load", "", "output drive"),
                    ("temperature", "ambient", "", "temperature coefficient"),
                    ("tolerance", "population", "", "BOM and lot"),
                ] {
                    add(
                        test,
                        vec![&input, out],
                        match stim {
                            "load" => "load+scope",
                            "ambient" => "temperature+scope",
                            "dc" => "dmm",
                            _ => "generator+scope",
                        },
                        stim,
                        &target["output"][refkey],
                        reason,
                        if stim == "dc" { 2 } else { 10 },
                    )
                }
            }
            if outputs.len() > 1 {
                add(
                    "channel_match",
                    outputs,
                    "generator+scope",
                    "transfer",
                    &Value::Null,
                    "shared reference vs local",
                    10,
                )
            }
        }
        if mcu {
            for step in &mut steps {
                step["phase"] = json!(if step["stimulus"] == "dc" {
                    "assembled"
                } else {
                    "functional"
                });
                step["state"] = json!(if !list(&step["missing"]).is_empty()
                    || fixture["status"] != "clear"
                {
                    "missing_conditions"
                } else if step["stimulus"] == "dc" {
                    "executable"
                } else {
                    "missing_firmware"
                });
            }
        }
        let blocked = steps.iter().filter(|x| !x["blocked"].is_null()).count();
        let mut r = json!({"kind":"plan","status":if blocked>0{"partial"}else{"planned"},"provenance":self.origin(),"target":target,"requirements":req,"environment":q["conditions"],"evidence_source":"design_target","validation_scope":"offline plan; all physical prerequisites pending","nets":nets,"count":steps.len(),"blocked":blocked,"capture_groups":groups.len(),"cost_units":groups.values().sum::<u32>(),"groups":groups,"steps":steps,"fixture":fixture,"model_gaps":self.ir["missing"],"bare_board_only":self.dft["unpopulated_contacts"],"bindings":self.dft["tests"],"functional":"unverified","revision":self.id["revision"]});
        save(q, &mut r)?;
        Ok(compact(
            r,
            q,
            &[
                "groups",
                "steps",
                "fixture",
                "target",
                "requirements",
                "bindings",
                "provenance",
                "model_gaps",
            ],
        ))
    }
}

pub(super) fn part<'a>(ir: &'a Value, id: &str) -> Res<&'a Value> {
    list(&ir["parts"])
        .iter()
        .find(|p| p["id"] == id)
        .ok_or_else(|| err(format!("missing {id}")))
}
pub(super) fn value(ir: &Value, id: &str, unit: &str) -> Res<f64> {
    electric::ir::num(&part(ir, id)?["value"], unit)
}
fn predict(d: &Dut, q: &Value) -> Res<Value> {
    let c = &q["conditions"];
    let mut ir = d.ir.clone();
    let temp = n(c, "temp_c", 25.)?;
    if let Some(ground) = c.get("reference") {
        check(
            *ground == ir["ground"] || *ground == "GND" && ir["ground"].is_null(),
            "reference node differs from electrical ground",
        )?
    }
    if c.get("probe_load").is_some() && c["probe_load"] != "ideal" {
        check(c.get("probe_ohm").is_some(), "specify probe impedance")?
    }
    ir["temp_c"] = json!(temp);
    let mut changes = json!({});
    if let Some(assumed) = c.get("assumed_tc_per_k") {
        check(assumed.is_object(), "temperature coefficients")?;
        for (id, v) in entries(assumed) {
            let p = ir["parts"]
                .as_array_mut()
                .ok_or("E_LAB IR")?
                .iter_mut()
                .find(|p| p["id"] == *id && p["type"] == "R")
                .ok_or("E_LAB resistor")?;
            let tc = num(v)?;
            check(tc.abs() <= positive(&p["tcr_bound"])?, "outside TCR bound")?;
            p["tc"] = json!(tc);
        }
    }
    for (id, k) in [
        ("Load", "load_ohm"),
        ("Stimulus", "bias_v"),
        ("SourceR", "source_ohm"),
        ("supply/VIN", "supply_v"),
    ] {
        if let Some(v) = c.get(k) {
            changes[id] = json!(if k == "bias_v" { num(v)? } else { positive(v)? })
        }
    }
    if let Some(ov) = q.get("overlay") {
        let (digest, r) = record(local(ov)?)?;
        check(
            r["kind"] == "overlay"
                && r["status"] == "validated"
                && r["provenance"]["dut"] == d.id
                && q["overlay_sha256"] == digest,
            "overlay scope or digest",
        )?;
        for (k, v) in entries(&r["eir"]) {
            changes[k] = v.clone()
        }
    }
    for (k, v) in entries(&changes) {
        let x = ir["parts"]
            .as_array_mut()
            .ok_or("E_LAB missing parts")?
            .iter_mut()
            .find(|p| p["id"] == *k)
            .ok_or("E_LAB stimulus or model missing")?;
        x["value"] = v.clone()
    }
    if let Some(p) = c.get("probe_ohm") {
        let net = text(&c["probe_net"])?;
        check(
            d.points().iter().any(|x| x["net"] == net) && net != "GND",
            "probe node",
        )?;
        let parts = ir["parts"].as_array_mut().ok_or("E_LAB parts")?;
        parts.push(json!({"type":"R","id":"LabProbeR","p":net,"n":"GND","value":positive(p)?}));
        if let Some(cf) = c.get("probe_f") {
            parts.push(json!({"type":"C","id":"LabProbeC","p":net,"n":"GND","value":positive(cf)?}))
        }
    } else {
        check(c.get("probe_f").is_none(), "probe resistance required")?
    }
    let mut r = json!({"status":"predicted","kind":"prediction","conditions":c,"evidence_source":"numerical_simulation","validation_scope":"electrical IR including declared load. No inferred tempco, firmware or instrument accuracy","provenance":d.origin(),"ir_sha256":hash(&ir),"changes":changes,"uncertainty":null});
    if let Some(x) = q.get("physics") {
        check(
            changes == json!({}) && c.get("probe_ohm").is_none(),
            "separate PCB excitation from electrical overrides",
        )?;
        let board =
            crate::engine::Snapshot::build(text(&d.project["input"]["source"])?.into(), None)?;
        r["field"] = crate::physics::Cache::default().request(Some(&board), x)?;
        r["physics_input"] = x.clone();
        r["field_scope"] = json!("independent physical excitation from physics_input");
    }
    if let Some(a) = q.get("analysis") {
        r["result"] = electric::run(&ir, a)?;
        r["metrics"] = r["result"]["metrics"].clone();
    } else if part(&ir, "Stimulus").is_ok() {
        let dc = electric::run(&ir, &json!({"op":"dc","detail":true}))?;
        let ac = electric::run(
            &ir,
            &json!({"op":"ac","out":"OUT","start":0.001,"stop":20000.,"points":241,"waveform":true}),
        )?;
        let mut metrics = json!({"bias":dc["metrics"]["v:OUT"],"gain":ac["waveform"][0][3],"fc":ac["metrics"]["high_3db_hz"]});
        for p in d.points() {
            let net = text(&p["net"])?;
            metrics[net] = dc["metrics"][format!("v:{net}")].clone()
        }
        if let Ok(v) = value(&ir, "supply/VIN", "V") {
            metrics["supply_w"] = json!(v * num(&dc["metrics"]["supply_a:supply/VIN"])?)
        }
        r["metrics"] = metrics;
        r["result"] = json!({"dc":dc,"ac":ac});
    } else if q.get("physics").is_none() {
        r["status"] = json!("blocked");
        r["reason"] = json!("missing excitation, firmware or electrical model")
    }
    save(q, &mut r)?;
    Ok(compact(
        r,
        q,
        &["provenance", "result", "field", "physics_input"],
    ))
}
fn mechanical(d: &Dut, q: &Value) -> Res<Value> {
    let file = local(&q["table"])?;
    let a = read(file)?;
    check(
        a["dut"] == d.id && !list(&a["rows"]).is_empty(),
        "mechanical DUT or rows",
    )?;
    let mut overlay = json!({});
    let mut worst = 0f64;
    for x in list(&a["rows"]) {
        let id = text(&x["object"])?;
        let axis = text(&x["dimension"])?;
        check(
            matches!(
                axis,
                "height"
                    | "pin_projection"
                    | "warp"
                    | "width"
                    | "length"
                    | "contact"
                    | "mating"
                    | "clearance"
            ) && ["pcb", "case", "fixture"].contains(&id)
                || matches!(
                    axis,
                    "height"
                        | "pin_projection"
                        | "width"
                        | "length"
                        | "contact"
                        | "mating"
                        | "clearance"
                ) && d.ir["devices"].get(id).is_some(),
            "measurement object or dimension",
        )?;
        let measured = num(&x["um"])?;
        let sigma = positive(&x["sigma_um"])?;
        let delta = x
            .get("nominal_um")
            .map(num)
            .transpose()?
            .map(|v| measured - v);
        if let Some(v) = delta {
            worst = worst.max(v.abs() / sigma)
        }
        check(
            overlay[id].get(axis).is_none(),
            "duplicate mechanical reading",
        )?;
        overlay[id][axis] =
            json!({"row":x,"delta_um":delta,"two_sigma_um":[measured-2.*sigma,measured+2.*sigma]});
    }
    let mut r = json!({"kind":"mechanical","provenance":d.origin(),"table_sha256":wave::digest(file)?,"source_claim":a["source"],"evidence_source":"manual_input","validation_scope":"sample dimensional deltas vs declared nominal only","uncertainty":"row sigma_um","status":"unknown","overlay":overlay,"worst_sigma":worst,"applied":false,"conditions":a["conditions"]});
    save(q, &mut r)?;
    Ok(compact(r, q, &["overlay", "provenance"]))
}
fn feedback(d: &Dut, q: &Value) -> Res<Value> {
    let (key, ob) = record(local(&q["evidence"])?)?;
    check(
        key == q["evidence_sha256"] && ob["provenance"]["dut"] == d.id,
        "feedback lineage",
    )?;
    check(
        (ob["kind"] == "mechanical" && num(&ob["worst_sigma"])? > 2.)
            || (ob["kind"] == "comparison" && ob["status"] == "deviation"),
        "no deviation",
    )?;
    check(
        matches!(s(&q["classification"]), "design" | "fixture"),
        "check instrumentation, assembly and model before design ECO",
    )?;
    let mut scene = assembly::Session::default();
    let a = scene.run(&json!({"op":"check","design":d.design,"view":"full"}))?;
    let mut req = json!({"op":"pcb_eco","base":d.design,"job":d.desc["job"],"revision":a["revision"],"view":"full"});
    for k in ["search", "orders"] {
        if let Some(v) = q.get(k) {
            req[k] = v.clone()
        }
    }
    if req.get("search").is_none() && req.get("orders").is_none() {
        check(
            ob["kind"] == "mechanical",
            "provide scoped ECO order or placement search",
        )?;
        let id = text(&q["ref"])?;
        let dim = &ob["overlay"][id]["clearance"];
        let row = &dim["row"];
        let normal = list(&row["away"]);
        check(
            normal.len() == 2,
            "cardinal unit direction away from fixture required",
        )?;
        let (dx, dy) = (num(&normal[0])?, num(&normal[1])?);
        check(
            dx.abs() + dy.abs() == 1. && dx * dy == 0.,
            "cardinal direction required",
        )?;
        let margin = num(&dim["two_sigma_um"][0])?;
        let shortage = positive(&row["nominal_um"])? - margin;
        let grid = positive(&q["grid_um"])?;
        check(shortage > 0. && grid.fract() == 0., "clearance or grid")?;
        let step = (shortage / grid).ceil() * grid;
        let key = review::api(&json!({"op":"snapshot","base":d.desc["job"]}))?;
        let path = format!("/board/pose~1{id}");
        let pose = text(&d.project["board"][format!("pose/{id}")])?;
        let angle = pose
            .rsplit(',')
            .next()
            .ok_or("E_LAB pose")?
            .parse::<i32>()
            .map_err(err)?;
        req["search"] = json!({"ref":id,"offsets":[[dx*step,dy*step],[dx*(step+grid),dy*(step+grid)]],"rotations":[angle],"order":{"id":"LAB-CLEAR","base":key["revision"],"goal":"restore declared fixture clearance","reason":format!("evidence {key:?}",key=ob["table_sha256"]),"allow":[path,"/goals_by_metric/accessible"],"preconditions":{(path):pose},"verify":["dfm","dfa","required_probes","stress"],"acceptance":[{"metric":"accessible","min":d.points().len()}]}});
    }
    let orders = if req.get("search").is_some() {
        vec![&req["search"]["order"]]
    } else {
        list(&req["orders"]).iter().collect()
    };
    for order in orders {
        check(
            !list(&order["allow"]).is_empty(),
            "explicit ECO scope required",
        )?;
        for path in list(&order["allow"]) {
            let name = text(path)?;
            check(
                name.starts_with("/board/pose~1")
                    || name.starts_with("/board/part~1")
                    || name.starts_with("/board/net~1")
                    || name.starts_with("/board/rule")
                    || name.starts_with("/board/manufacture/test/add")
                    || name == "/goals_by_metric/accessible"
                        && list(&order["acceptance"]).iter().any(|x| {
                            x["metric"] == "accessible"
                                && x["min"]
                                    .as_u64()
                                    .is_some_and(|n| n >= d.points().len() as u64)
                        }),
                "may not edit design intent or tests",
            )?;
        }
    }
    let dst = local(&q["out"])?;
    let tmp = review::stage3(dst)?;
    req["out"] = json!(tmp.join("branches"));
    let mut result = assembly::board_change(&req, Some(&dst.join("branches")))?;
    result["out"] = json!("branches");
    let mut r = json!({"status":"review_required","kind":"feedback","provenance":d.origin(),"evidence":key,"classification":q["classification"],"branches":result,"selected":result["selected"],"review_first":result["review_first"],"retest":["DFM/DFA","ERC/DRC","electrical and stress","fixture","all altered channels and controls"],"applied":false,"physical_retest":"unknown"});
    r["record"] = json!(finish(&tmp, dst, &mut r)?);
    Ok(compact(r, q, &["branches", "provenance"]))
}
pub(super) fn run(q: &Value) -> Res<Value> {
    let d = bind(q)?;
    match s(&q["op"]) {
        "plan" => d.plan(q),
        "assess" => assess(&d, q),
        "fixture" => d.fixture(q),
        "simulate" => predict(&d, q),
        "mechanical" => mechanical(&d, q),
        "repair" => feedback(&d, q),
        _ => {
            let key = review::api(&json!({"op":"snapshot","base":d.desc["job"]}))?;
            let r = review::api(
                &json!({"op":"revalidate","base":d.desc["job"],"revision":key["revision"],"out":local(&q["out"])?,"view":"full"}),
            )?;
            Ok(
                json!({"accepted":r["accepted"],"metrics":r["solver"]["metrics"],"replay":r["replay"]["status"],"revision":d.id["revision"]}),
            )
        }
    }
}

/// Evaluate only metrics with locked numeric target intervals. Missing rows cannot pass.
fn assess(d: &Dut, q: &Value) -> Res<Value> {
    let target = &d.project["input"]["intent"]["output"];
    let mut decisions = json!({});
    let mut failed = 0;
    let mut unknown = 0;
    check(
        q.get("results").is_none_or(Value::is_object),
        "measurement map required",
    )?;
    let mut results = q["results"].clone();
    let mut origin = d.origin();
    if let Some(path) = q.get("capture") {
        let (key, r) = wave::open(local(path)?)?;
        check(
            r["provenance"]["dut"] == d.id
                && r["conditions"] == q["conditions"]
                && r["conditions"].is_object()
                && results.get("bias").is_none(),
            "DUT, conditions or duplicate bias",
        )?;
        let ch = list(&r["channels"])
            .iter()
            .find(|x| x["net"] == "OUT" && x["unit"] == "V")
            .ok_or("E_LAB OUT in volts")?;
        let stats = &r["index"]["metrics"][text(&ch["id"])?];
        check(
            r["index"]["gaps"] == 0 && stats["clipped_samples"] == 0,
            "bad capture",
        )?;
        results["bias"] = json!({"value":stats["mean"],"sigma":ch["sigma"]});
        origin["capture"] = json!(key);
    }
    for (k, u) in [("bias", "V"), ("gain", ""), ("cutoff", "Hz")] {
        let bounds = &target[k];
        if !bounds.is_array() {
            continue;
        }
        let lo = electric::ir::num(&bounds[0], u)?;
        let hi = electric::ir::num(&bounds[1], u)?;
        let Some(v) = results.get(k) else {
            unknown += 1;
            decisions[k] = json!({"status":"missing","bounds":[lo,hi]});
            continue;
        };
        let y = num(&v["value"])?;
        let half = 2. * positive(&v["sigma"])?;
        let margin = (y - lo).min(hi - y) - half;
        let status = if margin >= 0. {
            "inside"
        } else if y + half < lo || y - half > hi {
            failed += 1;
            "outside"
        } else {
            unknown += 1;
            "overlap"
        };
        decisions[k] = json!({"status":status,"bounds":[lo,hi],"interval":[y-half,y+half],"guarded_margin":margin})
    }
    let mut r = json!({"kind":"assessment","provenance":origin,"results":results,"decisions":decisions,"conditions":q["conditions"],"status":if failed>0{"outside"}else if unknown>0||decisions==json!({}){"inconclusive"}else{"inside"},"uncertainty":"2 times supplied standard uncertainty","validation_scope":"range screen for supplied conditions only; no instrument validation","evidence_source":"analytic"});
    save(q, &mut r)?;
    Ok(compact(r, q, &["results", "provenance", "conditions"]))
}
