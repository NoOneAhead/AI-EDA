//! Corridor constraints and local placement preferences only. The native placer,
//! router, boolean copper check and loop graph determine all geometry.
use super::*;

fn region(x: f64, y: f64, x1: f64, y1: f64) -> String {
    format!("auto({x:.3}mm,{y:.3}mm,{x1:.3}mm,{y1:.3}mm)")
}
fn device(t: &mut Vec<String>, id: &str, mpn: &Value, place: &str) -> Res<()> {
    let name = mpn.as_str().ok_or("E_BUCK_MODEL missing MPN")?;
    t.push(format!("{id} = device(\"{name}\") | {place}"));
    Ok(())
}
fn request(q: &Request, d: &Value, i: usize) -> V {
    let [w, h] = q.size_mm;
    let branches = d["branches"].as_array().ok_or("E_BUCK_MODEL branches")?;
    let pitch = h / branches.len() as f64;
    // Explore adjacency, capacitor orientation, then the output bank.
    // The native variant controls the placer's deterministic search order.
    let mode = ((i / 2) & 1) * 2 + ((i / 4) & 1) + (i / 8) * 4;
    let local = q.return_policy.as_deref() != Some("base");
    let mut t=vec![
        format!("board panel = rect({w:.3}mm,{h:.3}mm) | layers(4)"),
        "layer L1 signal copper=0.035mm ref=L2".into(),
        "layer L2 ground net=GND copper=0.035mm".into(),
        "layer L3 power net=VIN copper=0.035mm".into(),
        "layer L4 signal copper=0.035mm ref=L3".into(),
        "dielectric L1 thickness=0.18mm er=4.2".into(),
        "dielectric L2 thickness=1.10mm er=4.2".into(),
        "dielectric L3 thickness=0.18mm er=4.2".into(),
        "rules cluster=bypass grid=0.125mm width=0.2mm gap=0.2mm edge=0.4mm via=0.6mm drill=0.3mm angles=45 strategy=balanced".into(),
        format!("variant = {}",i%8),
    ];
    fn label(v: &Value) -> Res<&str> {
        v["id"]
            .as_str()
            .ok_or_else(|| "E_BUCK_MODEL branch".to_string())
    }
    let mut rails = "class rail power width=0.5mm gap=0.2mm = VIN,GND".to_string();
    for branch in branches {
        let k = label(branch)?;
        rails.push_str(&format!(",SW{k},OUT{k}"));
    }
    t.push(rails);
    for branch in branches {
        let k = label(branch)?;
        for (net, priority) in [("SW", 180), ("FB", 150), ("BOOT", 170)] {
            t.push(format!("path {net}{k} priority={priority} max_vias=2"));
        }
    }
    let header = &d["interfaces"]["headers"]["power"];
    device(&mut t, "J0", header, &region(0.8, h / 4., 8., 3. * h / 4.))?;
    let mut loops = vec![];
    let mut vin = "J0.1,J0.3".to_string();
    let mut gnd = "J0.2,J0.4".to_string();
    for (j, branch) in branches.iter().enumerate() {
        let k = label(branch)?;
        let band = j as f64 * pitch;
        let zone = |a: f64, b: f64, c: f64, e: f64| {
            region(
                8. + (w - 16.) * a,
                band + pitch * c + 0.75,
                8. + (w - 16.) * b,
                band + pitch * e - 0.75,
            )
        };
        let mut add =
            |id: &str, mpn: &Value, place: &str| device(&mut t, &format!("{id}{k}"), mpn, place);
        add("U", &branch["regulator"], &zone(0.22, 0.50, 0.22, 0.78))?;
        add("C", &branch["input_hf"], "auto()")?;
        let upstream = if local {
            format!("near(U{k}.VIN, max=9mm)")
        } else {
            zone(0., 0.28, 0., 1.)
        };
        for n in 0..2 {
            add(&format!("I{n}"), &branch["input_caps"][n], &upstream)?;
        }
        let rot = if local || mode & 1 == 0 {
            ""
        } else {
            "rotate(180) | "
        };
        add(
            "B",
            &branch["boot"],
            &format!("{rot}near(U{k}.CB, max=6mm)"),
        )?;
        let l = if !local && mode & 2 == 0 {
            zone(0.43, 0.76, 0., 1.)
        } else {
            format!("near(U{k}.SW, max=8mm)")
        };
        let l = if local && i & 8 != 0 {
            format!("rotate(180) | {l}")
        } else {
            l
        };
        add("L", &branch["inductor"], &l)?;
        let bank = if !local && mode & 4 == 0 {
            zone(0.69, 1., 0., 1.)
        } else {
            format!("near(L{k}.2, max=8mm)")
        };
        for n in 0..2 {
            add(&format!("O{n}"), &branch["output_caps"][n], &bank)?;
        }
        for (id, component, bit) in [("T", "top", 2), ("R", "bottom", 4)] {
            let rot = if local && i & bit != 0 {
                "rotate(180) | "
            } else {
                ""
            };
            add(
                id,
                &branch[component],
                &format!("{rot}near(U{k}.FB, max=6mm)"),
            )?;
        }
        add(
            "J",
            header,
            &region(w - 8., band + 1., w - 0.8, band + pitch - 1.),
        )?;
        t.extend([
            format!("bypass C{k}.1 = U{k}.VIN"),
            format!("net SW{k} = [U{k}.SW,B{k}.2,L{k}.1]"),
            format!("net BOOT{k} = [B{k}.1,U{k}.CB]"),
            format!("net FB{k} = [U{k}.FB,T{k}.2,R{k}.1]"),
            format!("net OUT{k} = [L{k}.2,T{k}.1,O0{k}.1,O1{k}.1,J{k}.1,J{k}.3]"),
        ]);
        vin.push_str(&format!(",U{k}.VIN,U{k}.EN,C{k}.1,I0{k}.1,I1{k}.1"));
        gnd.push_str(&format!(
            ",U{k}.GND,C{k}.2,I0{k}.2,I1{k}.2,R{k}.2,O0{k}.2,O1{k}.2,J{k}.2,J{k}.4"
        ));
        let pin = |id: &str, n: usize| format!("{id}{k}.{n}");
        loops.push(json!({"kind":format!("{k}_input"),"paths":[[pin("U",3),pin("C",1)],[pin("C",2),pin("U",1)]]}));
        loops.push(json!({"kind":format!("{k}_bootstrap"),"paths":[[pin("U",6),pin("B",1)],[pin("B",2),pin("U",2)]]}));
        for o in ["O0", "O1"] {
            loops.push(json!({"kind":format!("{k}_freewheel_{o}"),"paths":[[pin("U",2),pin("L",1)],[pin("L",2),pin(o,1)],[pin(o,2),pin("U",1)]]}));
        }
    }
    let nominal = (q.vin_v[0] + q.vin_v[1]) / 2.;
    t.extend([
        format!("pin J0.1 = source({nominal:.3}V)"),
        "pin J0.2 = ground".to_string(),
        format!("net VIN = [{vin}]"),
        format!("net GND = [{gnd}]"),
    ]);
    Ok(
        json!({"op":"power_board","text":t.join("\n")+"\n","plating_um":20,
        "mounting":{"tht_bottom":[]},"loops":loops,"detail":true}),
    )
}

fn local_ground(g: &Value, d: &Value) -> V {
    // Anchor the copper envelope on the solved ground terminals. The Boolean
    // kernel will subtract all other nets at their specified clearances,
    // reject floating islands and recompute the copper connectivity.
    fn rect(x: i32, y: i32, a: i32, b: i32) -> [[i32; 2]; 4] {
        [[x, y], [a, y], [a, b], [x, b]]
    }
    let pads = g["pads"].as_array().ok_or("E_BUCK pads")?;
    let parts = g["parts"].as_array().ok_or("E_BUCK parts")?;
    let [w, h]: [i32; 2] = parse(&g["size_um"])?;
    let branches = d["branches"].as_array().ok_or("E_BUCK branches")?;
    let mut voids = vec![];
    for branch in branches {
        let k = branch["id"].as_str().ok_or("E_BUCK id")?;
        let name = branch["inductor"].as_str().ok_or("E_BUCK inductor")?;
        let mut s: [i32; 2] = parse(&d["parts"][name]["route_keepout_um"])?;
        let p = parts
            .iter()
            .find(|x| x[0] == format!("L{k}"))
            .ok_or("E_BUCK site")?;
        let [x, y]: [i32; 2] = parse(&p[3])?;
        if parse::<i32>(&p[4])? % 180 != 0 {
            s.swap(0, 1);
        }
        let [dx, dy] = s.map(|n| n / 2 + 200);
        voids.push(rect(x - dx, y - dy, x + dx, y + dy));
    }
    let mut patches = vec![];
    for branch in branches {
        let k = branch["id"].as_str().ok_or("E_BUCK id")?;
        let mut min = [w, h];
        let mut max = [0, 0];
        for name in ["U", "C", "I0", "I1", "O0", "O1", "R"] {
            let pin = if name == "U" { 1 } else { 2 };
            let p = pads
                .iter()
                .find(|x| x[0] == format!("{name}{k}.{pin}") && x[1] == "GND" && x[3] == 1)
                .ok_or("E_BUCK pad map")?;
            let xy: [i32; 2] = parse(&p[2])?;
            for i in 0..2 {
                min[i] = min[i].min(xy[i]);
                max[i] = max[i].max(xy[i]);
            }
        }
        let outline = rect(
            (min[0] - 1600).max(500),
            (min[1] - 1600).max(500),
            (max[0] + 1600).min(w - 500),
            (max[1] + 1600).min(h - 500),
        );
        patches.push(json!({"net":"GND","layer":1,"points":outline,"voids":voids}));
    }
    Ok(json!({"patches":patches}))
}
fn solve(job: &mut Value, trial: &mut Value, d: &Value, local: bool) -> V {
    if local {
        let mut first = job.clone();
        first
            .as_object_mut()
            .ok_or("E_BUCK request")?
            .remove("loops");
        let initial = copper::run(&first, None)?;
        require(initial["ok"] == true, "buck before pour")?;
        trial["before_pour_revision"] = initial["revision"].clone();
        job["reinforce"] = local_ground(&initial["ir"], d)?;
        let rebuilt = copper::run(job, None)?;
        // Application of a pour must not silently change the physical anchor.
        for field in ["parts", "pads", "tracks", "drills"] {
            require(
                initial["ir"][field] == rebuilt["ir"][field],
                "buck unstable seed",
            )?;
        }
        Ok(rebuilt)
    } else {
        copper::run(job, None)
    }
}
type Ranking = [f64; 8];
fn rank(r: &Value, expected: usize, local: bool) -> Res<Ranking> {
    let mut score = [0.; 8];
    let drill = r["ir"]["drills"].as_object().ok_or("E_BUCK drills")?;
    for (net, sites) in drill {
        let n = sites.as_array().ok_or("E_BUCK barrel")?.len() as f64;
        if net.starts_with("SW") || net.starts_with("BOOT") {
            score[0] += n;
        }
        if net.starts_with("FB") {
            score[4] += n;
        }
        score[5] += n;
    }
    let rows = r["loops"].as_array().ok_or("E_BUCK loops")?;
    require(rows.len() == 4 * expected, "buck loop coverage")?;
    for row in rows {
        let kind = row["kind"].as_str().ok_or("E_BUCK path")?;
        let area = row["projected_mm2"].as_f64().ok_or("E_BUCK projection")?;
        let len = scalar(row, "copper_path_mm")?;
        if kind.contains("_freewheel_") {
            score[7] = f64::max(score[7], len);
            score[3] = f64::max(score[3], area)
        } else {
            // Signed projections can cancel when a return crosses the forward path.
            // Keep conductor length ahead of area in the deterministic comparison.
            score[6] += row["layer_steps"].as_f64().ok_or("E_BUCK layer count")?;
            score[1] = f64::max(score[1], len);
            score[2] = f64::max(score[2], area)
        }
    }
    if local {
        let [switch, hot, area, output, feedback, all, steps, path] = score;
        Ok([switch, steps, feedback, hot, path, area, output, all])
    } else {
        Ok(score)
    }
}
pub(super) fn search(q: &Request, d: &Value) -> V {
    let local = q.return_policy.as_deref() != Some("base");
    let mut attempts = vec![];
    let mut winner: Option<(Ranking, usize, Value)> = None;
    let mut revisions = Set::new();
    for i in 0..q.variants {
        let mut job = request(q, d, i)?;
        let mut trial = json!({"index":i,"source_sha256":hash(job["text"].as_str().ok_or("E_BUCK missing text")?)});
        let start = Instant::now();
        match solve(&mut job, &mut trial, d, local) {
            Err(e) => {
                trial["error"] = json!(e);
                trial["ok"] = json!(false)
            }
            Ok(mut result) => {
                require(result["ok"] == true, "buck copper verification")?;
                let score = rank(&result, q.outputs.len(), local)?;
                let rev = result["revision"]
                    .as_str()
                    .ok_or("E_BUCK missing revision")?;
                trial["ok"] = json!(true);
                trial["rank"] = json!(score);
                trial["revision"] = json!(rev);
                trial["duplicate"] = json!(!revisions.insert(rev.to_owned()));
                if winner.as_ref().is_none_or(|(prior, _, _)| score < *prior) {
                    job["revision"] = json!(rev);
                    result["request"] = job;
                    winner = Some((score, i, result));
                }
            }
        }
        trial["elapsed_us"] = json!(start.elapsed().as_micros());
        attempts.push(trial)
    }
    let mut v = json!({"attempts":attempts,"distinct_copper":revisions.len(),
       "return_policy":if local{"local"}else{"base"},
       "rank_order":if local{["sw_boot_vias","hot_steps","feedback_vias","max_hot_copper_mm","max_output_copper_mm","max_hot_projection_mm2","max_output_projection_mm2","all_barrels"]}
         else{["sw_boot_vias","max_hot_copper_mm","max_hot_projection_mm2","max_output_projection_mm2","feedback_vias","all_barrels","hot_steps","max_output_copper_mm"]},
       "loop_limit":"geometric graph paths, signed projections may cancel; no field solution or switching certification"});
    if let Some((score, i, g)) = winner {
        v["chosen"] = json!(i);
        v["rank"] = json!(score);
        v["geometry"] = g;
    }
    Ok(v)
}
