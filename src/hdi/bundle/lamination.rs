//! Change the stack under a frozen, freshly compiled controller design.
//! Candidate screening reuses only copper topology. Every rail response and
//! the final editable package are regenerated against the new deck key.
use super::*;
use assembly::number;
mod modules;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Search {
    op: String,
    package: Value,
    choices: Vec<Stock>,
    #[serde(default)]
    stress_core_ma: Vec<f64>,
    #[serde(default)]
    point_stress: bool,
    #[serde(default)]
    nominal_point: bool,
    #[serde(default)]
    detail: bool,
}

#[derive(Serialize, Deserialize, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
#[serde(deny_unknown_fields)]
struct Stock {
    outer_um: i32,
    inner_um: i32,
    face_dielectric_um: i32,
}

impl Stock {
    fn dimensions(self, total: i32) -> Res<([i32; 4], [i32; 3])> {
        let Self {
            outer_um: a,
            inner_um: b,
            face_dielectric_um: h,
        } = self;
        require(
            matches!(a, 18 | 35 | 70)
                && matches!(b, 18 | 35 | 70)
                && (65..=350).contains(&h)
                && (800..=2400).contains(&total),
            "four-layer stock range",
        )?;
        let core = total - 2 * (a + b + h);
        require((300..=1800).contains(&core), "insufficient core budget")?;
        Ok(([a, b, b, a], [h, core, h]))
    }
    fn apply(self, source: &Value) -> V {
        let mut b = source.clone();
        let c: [i32; 4] = parse(&b["copper"])?;
        let h: [i32; 3] = parse(&b["dielectric"])?;
        let total = c
            .iter()
            .chain(&h)
            .try_fold(0i32, |v, t| v.checked_add(*t))
            .ok_or("E_STACK total")?;
        let (cu, di) = self.dimensions(total)?;
        b["copper"] = json!(cu);
        b["dielectric"] = json!(di);
        Ok(b)
    }
}

fn stresses(r: &Search, full: &Value, live: &mut Value) -> Res<Vec<Value>> {
    let mut cases = vec![];
    if full["engine"] == "mcu_carrier" {
        let original = live["physical"]["cases"]
            .as_array_mut()
            .ok_or("E_STACK MCU cases")?;
        let hard = original.last().ok_or("E_STACK high corner")?["conditions"].clone();
        cases.push(hard.clone());
        if r.point_stress || r.nominal_point {
            let mut point = hard;
            point["heat_model"] = json!("point");
            original.push(json!({"conditions":point}));
            cases.push(point);
        }
        if !r.stress_core_ma.is_empty() {
            let source = &full["design"]["source"];
            for c in carrier::extra_loads(source, &r.stress_core_ma)? {
                original.push(json!({"conditions":c}));
                if r.point_stress {
                    let mut point = c.clone();
                    point["heat_model"] = json!("point");
                    original.push(json!({"conditions":point}));
                    cases.push(point);
                }
                cases.push(c);
            }
        }
    } else {
        require(
            !r.point_stress
                && !r.nominal_point
                && r.stress_core_ma.is_empty()
                && full["engine"] == "mixed_capture",
            "extra loads require a controller-only package",
        )?;
        let rows = live["mixed_cases"]["cases"]
            .as_array()
            .ok_or("E_STACK SAR cases")?;
        for item in rows {
            if item["corner"] == 1 {
                cases.push(item["conditions"].clone());
            }
        }
        require(cases.len() == 2, "missing shared high corners")?;
    }
    Ok(cases)
}

fn trial(live: &Value, board: &Value, runs: &[Run], cases: &[Value], lib: &Value) -> V {
    let b = Board::compile(parse(board)?, lib)?;
    require(b.verify(runs)?.is_empty(), "stack creates open")?;
    fabrication::terminals(&live["schematic"], &b)?;
    carrier::check_links(&b, runs, &live["bypass"])?;
    let mut checks = vec![];
    let mut peak = 0_f64;
    let mut good = true;
    for cond in cases {
        let mut coarse = cond.clone();
        coarse["plane_refinement"] = json!(1);
        let audit = physics::rail::audit(&b, runs, &json!({"conditions":coarse}))?;
        require(
            audit["board"] == b.key && audit["converged"] == true,
            "stack rail convergence",
        )?;
        let rise = number(&audit, "max_rise_k")?;
        let copper = number(&audit, "copper_w")?;
        let margin = audit["terminals"]
            .as_array()
            .ok_or("E_STACK terminals")?
            .iter()
            .map(|v| number(v, "drop_margin_mv"))
            .collect::<Res<Vec<_>>>()?
            .into_iter()
            .reduce(f64::min)
            .ok_or("E_STACK empty audit")?;
        let valid = audit["ok"] == true;
        let test = if let Some(s) = live.get("mixed_cases") {
            carrier::mixed::power::check(&s["limits"], &coarse, &audit)?
        } else {
            let t = &live["regulation"];
            let mut v = carrier::check_rail(t, &t["limits"], coarse.clone(), audit)?;
            v.as_object_mut().unwrap().remove("conditions");
            v.as_object_mut().unwrap().remove("result");
            v
        };
        let ok = valid && test["ok"] == true;
        peak = peak.max(rise);
        good &= ok;
        checks.push(
            json!({"ok":ok,"rise_k":rise,"margin_k":number(cond,"max_rise_c")?-rise,
         "loss_w":copper,"drop_margin_mv":margin,"power":test,"case":hash(&coarse.to_string())}),
        );
    }
    let copper: i32 = b.d.copper.iter().sum();
    Ok(
        json!({"coarse_ok":good,"key":b.key,"peak_k":peak,"checks":checks,"copper_sum_um":copper,
      "copper":b.d.copper,"dielectric":b.d.dielectric}),
    )
}

fn rank(rows: &[Value]) -> Vec<usize> {
    let mut ids: Vec<_> = (0..rows.len())
        .filter(|i| rows[*i]["coarse_ok"] == true)
        .collect();
    ids.sort_by(|&a, &b| {
        rows[a]["copper_sum_um"]
            .as_u64()
            .cmp(&rows[b]["copper_sum_um"].as_u64())
            .then_with(|| {
                rows[a]["peak_k"]
                    .as_f64()
                    .unwrap()
                    .total_cmp(&rows[b]["peak_k"].as_f64().unwrap())
            })
    });
    ids
}
fn frontier(rows: &[Value]) -> Vec<usize> {
    let mut best = f64::INFINITY;
    rank(rows)
        .into_iter()
        .filter(|i| {
            let v = rows[*i]["peak_k"].as_f64().unwrap();
            if v >= best {
                return false;
            }
            best = v;
            true
        })
        .collect()
}

fn validate(r: &Search) -> Res<()> {
    require(
        r.op == "stack_search"
            && r.package["op"] == "review_package"
            && r.package["brief"]["op"] == "hardware_brief"
            && r.package["brief"]["layers"] == 4
            && (1..=8).contains(&r.choices.len())
            && r.choices.iter().copied().collect::<Set<_>>().len() == r.choices.len()
            && r.stress_core_ma.len() <= if r.point_stress { 2 } else { 3 }
            && !(r.nominal_point && r.point_stress)
            && r.stress_core_ma.iter().all(|v| (0.1..=200.).contains(v))
            && r.stress_core_ma.windows(2).all(|x| x[0] < x[1]),
        "stack search choices or increasing load range",
    )?;
    for x in &r.choices {
        x.dimensions(1600)?;
    }
    Ok(())
}

pub(super) struct Proposal {
    pub req: Request,
    pub full: Value,
}
pub(super) fn search(q: &Value) -> Res<(Value, Option<Proposal>)> {
    if q["package"]["op"] == "hardware_project" {
        return modules::search(q);
    }
    let r: Search = parse(q)?;
    validate(&r)?;
    let mut req: Request = parse(&r.package)?;
    let mut brief = req.brief.clone();
    brief["stage"] = json!("compile");
    brief
        .as_object_mut()
        .ok_or("E_STACK invalid brief")?
        .remove("recover");
    let op = brief::run(&brief, None)?["engine"].clone();
    require(
        op == "mixed_capture" || op == "mcu_brief",
        "stack search supports MCU and shared acquisition",
    )?;
    let mut full = prepare(&req)?;
    if full["ok"] != true || full["review"]["artifact"]["status"] != "ready" {
        return Ok((
            json!({"ok":false,"status":"upstream_blocked","holds":full["holds"],"reason":full["status"],
        "written":false,"qualified":false,"measured":false,"production":false}),
            None,
        ));
    }
    let (mut live, base, runs) = bind(&full["design"], &full["review"])?;
    require(
        base.n() == 4
            && base.d.process == "ML23"
            && base.d.pairs.is_empty()
            && base.d.coupled.is_empty(),
        "requires uncoupled ML23 geometry",
    )?;
    let cases = stresses(&r, &full, &mut live)?;
    let lib = library()?;
    let mut boards = vec![live["board"].clone()];
    for s in &r.choices {
        let b = s.apply(&live["board"])?;
        require(b != live["board"], "default stock included automatically")?;
        boards.push(b);
    }
    let mut rows = vec![];
    for (id, b) in boards.iter().enumerate() {
        let mut row=trial(&live,b,&runs,&cases,&lib).unwrap_or_else(|e|json!({"coarse_ok":false,"error":e,"copper":b["copper"],"dielectric":b["dielectric"]}));
        row["index"] = json!(id);
        rows.push(row);
    }
    let pareto = frontier(&rows);
    let mut pick = None;
    let mut order = rank(&rows);
    // Preserve a passing original. Later candidates are ordered by copper
    // usage and peak rise, but only the complete check may select them.
    if let Some(pos) = order.iter().position(|i| *i == 0) {
        order[..=pos].rotate_right(1);
    }
    for i in order {
        let mut d = live.clone();
        d["board"] = boards[i].clone();
        d["key"] = rows[i]["key"].clone();
        d["base_key"] = rows[i]["key"].clone();
        let solved = fabrication::run(
            &json!({"op":"fabrication_review","design":d,"detail":true}),
            None,
        );
        let review = match solved {
            Ok(x) => x,
            Err(err) => {
                rows[i]["review_error"] = json!(err);
                continue;
            }
        };
        require(
            review["board"] == d["key"] && review["candidate"]["routes"] == live["routes"],
            "trial copper changed",
        )?;
        rows[i]["review_ok"] = review["ok"].clone();
        rows[i]["holds"] = review["holds"].clone();
        rows[i]["final_rise_k"] = json!(
            review["power"]["cases"]
                .as_array()
                .ok_or("E_STACK missing final cases")?
                .iter()
                .map(|v| v["rise_k"].clone())
                .collect::<Vec<_>>()
        );
        if review["ok"] == true
            && review["power"]["ok"] == true
            && review["artifact"]["status"] == "ready"
        {
            full["design"] = d;
            full["power"] = review["power"].clone();
            full["access"] = review["access"].clone();
            full["holds"] = review["holds"].clone();
            full["review"] = review;
            full["key"] = rows[i]["key"].clone();
            pick = Some(i);
            break;
        }
    }
    let evidence = json!({"source":base.key,"stress_core_ma":r.stress_core_ma,"nominal_point":r.nominal_point,"point_stress":r.point_stress,"fixed_routes":hash(&live["routes"].to_string()),
     "scope":"Constrained four layer lamination sweep. Same terminals, routing, supply limits and board thickness. Plane refinement 1 for high-corner screening, original refinement for every final case. No field convergence, material tolerance, process, signal integrity, or clock guarantee.",
     "policy":"Keep passing original, then minimize total foil thickness, then peak temperature. No pass by screening alone.",
     "conditions":cases,"trials":rows,"screen_frontier":pareto,"selected":pick,"qualified":false,"measured":false});
    let mut ans = json!({"ok":pick.is_some(),"original":base.key,"trials":rows.len(),"frontier":pareto,"baseline_peak_k":rows[0]["peak_k"],
     "engine":full["engine"],"status":"no_validated_stack","selected":pick,"written":false,"qualified":false,"measured":false,"production":false,
     "scope":"Offline candidate only. Coarse temperature ranking. Review independent SI, material availability, process and thermal convergence."});
    if let Some(i) = pick {
        if i != 0 {
            let mut gaps = full["evidence_gaps"]
                .as_array()
                .cloned()
                .unwrap_or_default();
            gaps.extend([
                json!("clock_external_stray_not_recomputed"),
                json!("foil_and_drill_process_limits_unverified"),
                json!("return_and_impedance_require_new_stack_review"),
            ]);
            full["evidence_gaps"] = json!(gaps);
        }
        ans["evidence_gaps"] = full["evidence_gaps"].clone();
        req.brief = q.clone();
        req.brief.as_object_mut().unwrap().remove("detail");
        full["execution"] = req.brief.clone();
        full["source_sha256"] = json!(hash(&req.brief.to_string()));
        ans["status"] = json!(if i == 0 {
            "original_retained"
        } else {
            "conditional_repair"
        });
        ans["board"] = rows[i]["key"].clone();
        ans["screen_peak_k"] = rows[i]["peak_k"].clone();
        ans["final_rise_k"] = rows[i]["final_rise_k"].clone();
        ans["copper"] = rows[i]["copper"].clone();
        ans["dielectric"] = rows[i]["dielectric"].clone();
        full["stack_search"] = evidence.clone();
    }
    if r.detail {
        ans["evidence"] = evidence;
    }
    Ok((ans, pick.map(|_| Proposal { req, full })))
}

pub(in crate::hdi) fn run(q: &Value, out: Option<&Path>) -> V {
    let start = Instant::now();
    if let Some(path) = out {
        require(
            !path.exists(),
            "new stack search package directory required",
        )?;
    }
    let (mut ans, proposal) = search(q)?;
    if let Some(Proposal { req, mut full }) = proposal {
        let (receipt, files, artwork, _) = compose(&req, &full)?;
        require(receipt["board"] == ans["board"], "stack package key")?;
        ans["revision"] = receipt["revision"].clone();
        if req.op == "hardware_project" {
            delivery(&mut ans, out.is_some(), out);
            if out.is_some() {
                ans["artifacts"]
                    .as_array_mut()
                    .unwrap()
                    .push(json!("stack.json"));
            }
        }
        if let Some(folder) = out {
            cam::write(folder, files)?;
            cam::write(&folder.join("cam"), artwork)?;
            fs::write(folder.join("receipt.json"), receipt.to_string())
                .map_err(|e| format!("E_PACKAGE {e}"))?;
            ans["written"] = json!(true);
        }
        if q["detail"] == true {
            ans["design"] = full["design"].take();
            ans["review"] = full["review"].take();
        }
    }
    ans["elapsed_us"] = json!(start.elapsed().as_micros());
    Ok(ans)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn laminate_budget_and_symmetric_pairing() {
        let stock = Stock {
            outer_um: 35,
            inner_um: 70,
            face_dielectric_um: 80,
        };
        let deck = json!({"copper":[35,35,35,35],"dielectric":[180,1100,180],"planes":{"2":"GND"}});
        let d = stock.apply(&deck).unwrap();
        assert_eq!(d["dielectric"], json!([80, 1230, 80]));
        assert_eq!(d["planes"], deck["planes"]);
        assert!(
            Stock {
                outer_um: 100,
                ..stock
            }
            .apply(&deck)
            .is_err()
        );
        assert!(
            Stock {
                face_dielectric_um: i32::MAX,
                ..stock
            }
            .dimensions(1600)
            .is_err()
        );
        assert!(
            Stock {
                face_dielectric_um: 300,
                ..stock
            }
            .dimensions(800)
            .is_err()
        );
    }
    #[test]
    fn disqualify_cheaper_but_hot_stock() {
        let x = |c, t, ok| json!({"coarse_ok":ok,"copper_sum_um":c,"peak_k":t});
        let a = [
            x(140, 34., false),
            x(210, 28., true),
            x(210, 27., true),
            x(280, 26., true),
            x(300, 27., true),
        ];
        assert_eq!(rank(&a), vec![2, 1, 3, 4]);
        assert_eq!(frontier(&a), vec![2, 3]);
    }
}
