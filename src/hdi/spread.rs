//! Local copper growth on an immutable, routed HDI board.
//! Search, cold electrothermal review and adoption are separate steps.
use super::*;
mod copper;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    board: Deck,
    routes: Vec<Run>,
    conditions: Vec<Value>,
    budget: usize,
    via_limit: usize,
    radius_um: Option<i32>,
    outer_um: Option<i32>,
    plane_case: Option<Plane>,
    #[serde(default)]
    detail: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plane {
    request: Value,
    max_rise_c: f64,
    max_pair_mv: f64,
}
impl Plane {
    fn evaluate(&self, b: &Board, runs: &[Run], basis: &Value) -> V {
        let q = &self.request;
        require(
            self.max_rise_c > 0.
                && self.max_pair_mv > 0.
                && q["pitch"] == basis["pitch_um"]
                && q["ambient_c"] == basis["ambient_c"]
                && q["h_w_m2k"] == basis["h_w_m2k"]
                && q["watts"] == basis["watts"],
            "plane case needs identical pitch, environment and device heat as first coupled case",
        )?;
        let result = physics::field(b, runs, q)?;
        let mut drops = Map::new();
        for sheet in result["rails"].as_array().ok_or("E_HEAT sheets")? {
            let values: Vec<(String, f64)> = parse(&sheet["drop_mv"])?;
            drops.extend(values);
        }
        let mut worst = 0_f64;
        let pairs: Vec<(String, String, f64)> = parse(&q["loads"])?;
        require(!pairs.is_empty(), "plane load required")?;
        for (a, z, _) in pairs {
            let sum = drops.get(&a).ok_or("E_HEAT missing supply")?
                + drops.get(&z).ok_or("E_HEAT missing return")?;
            worst = worst.max(sum.abs());
        }
        let residual = result["heat_balance_w"]
            .as_f64()
            .ok_or("E_HEAT plane balance")?;
        let rise = result["hotspot"][2].as_f64().ok_or("E_HEAT plane peak")?
            - q["ambient_c"].as_f64().ok_or("E_HEAT ambient")?;
        let valid = residual.abs() < 1e-7;
        let ok = valid && rise <= self.max_rise_c && worst <= self.max_pair_mv;
        Ok(
            json!({"id":"plane","ok":ok,"valid":valid,"heat_model":"point","pitch_um":q["pitch"],"hotspot":result["hotspot"],"max_rise_k":rise,"thermal_margin_k":self.max_rise_c-rise,"min_drop_margin_mv":self.max_pair_mv-worst,"worst_plane_pair_mv":worst,"balance_w":residual,"iterations":result["thermal"]["iterations"],"scope":"Legacy nearest plane taps and prescribed load, no signal trace drop"}),
        )
    }
}

fn route_hash(runs: &[Run]) -> Res<String> {
    let data = serde_json::to_string(runs).map_err(|e| e.to_string())?;
    Ok(hash(&data))
}
fn entry(b: &Board, runs: &[Run], cases: &[Value], plane: Option<&Plane>) -> V {
    require(b.verify(runs)?.is_empty(), "thermal candidate open nets")?;
    let mut rows = vec![];
    let mut peak = 0_f64;
    let mut failures = 0;
    for (id, c) in cases.iter().enumerate() {
        let audit = physics::rail::audit(b, runs, &json!({"conditions":c}))?;
        let rise = audit["max_rise_k"].as_f64().ok_or("E_HEAT temperature")?;
        let scale = c["max_rise_c"].as_f64().ok_or("E_HEAT limit")?;
        let residual = audit["balance_w"].as_f64().ok_or("E_HEAT balance")?;
        let electrical = audit["terminals"]
            .as_array()
            .ok_or("E_HEAT terminals")?
            .iter()
            .filter_map(|p| p["drop_margin_mv"].as_f64())
            .reduce(f64::min)
            .ok_or("E_HEAT drop")?;
        let watts = c["watts"]
            .as_object()
            .ok_or("E_HEAT sources")?
            .values()
            .filter_map(Value::as_f64)
            .sum::<f64>();
        let valid = audit["converged"] == true && residual.abs() < 1e-7 * watts.max(1.);
        let ok = valid && audit["ok"] == true;
        failures += usize::from(!ok);
        peak = peak.max(rise / scale);
        rows.push(json!({"id":id,"ok":ok,"valid":valid,"status":audit["status"],"heat_model":c.get("heat_model").cloned().unwrap_or(json!("point")),"pitch_um":audit["pitch_um"],"hotspot":audit["hotspot"],"max_rise_k":rise,"thermal_margin_k":audit["thermal_margin_k"],"min_drop_margin_mv":electrical,"device_w":watts,"copper_w":audit["copper_w"],"balance_w":residual,"iterations":audit["iterations"]}));
    }
    if let Some(case) = plane {
        let extra = case.evaluate(b, runs, &cases[0])?;
        peak = peak.max(extra["max_rise_k"].as_f64().ok_or("E_HEAT peak")? / case.max_rise_c);
        failures += usize::from(extra["ok"] != true);
        rows.push(extra);
    }
    Ok(
        json!({"board":b.key,"ok":failures==0,"failed":failures,"peak_fraction":peak,"dielectric":b.d.dielectric,"cases":rows}),
    )
}

fn candidate_safe(base: &Value, proposal: &Value) -> bool {
    let Some(a) = base["cases"].as_array() else {
        return false;
    };
    let Some(z) = proposal["cases"].as_array() else {
        return false;
    };
    a.len() == z.len()
        && a.iter().zip(z).all(|(before, after)| {
            after["valid"] == true
                && (before["ok"] != true || after["ok"] == true)
                && (before["min_drop_margin_mv"]
                    .as_f64()
                    .is_some_and(|x| x < 0.)
                    || after["min_drop_margin_mv"]
                        .as_f64()
                        .is_some_and(|x| x >= 0.))
        })
}

fn better(prior: &Value, next: &Value) -> bool {
    let count = |r: &Value| r["failed"].as_u64().unwrap_or(u64::MAX);
    let peak = |r: &Value| r["peak_fraction"].as_f64().unwrap_or(f64::INFINITY);
    if count(prior) == 0 {
        return false;
    }
    count(next) < count(prior) || (count(next) == count(prior) && peak(next) + 1e-9 < peak(prior))
}

fn variant(b: &Board, outer: i32, lib: &Value) -> Res<Board> {
    require(
        b.n() >= 4
            && (40..=2000).contains(&outer)
            && b.d.locked.is_empty()
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty(),
        "outer dielectric requires unlocked multilayer board",
    )?;
    let mut d = b.d.clone();
    let n = d.dielectric.len();
    let delta = d.dielectric[0] + d.dielectric[n - 1] - 2 * outer;
    d.dielectric[0] = outer;
    d.dielectric[n - 1] = outer;
    d.dielectric[n / 2] += delta;
    require(d.dielectric != b.d.dielectric, "unchanged outer dielectric")?;
    Board::compile(d, lib)
}

pub(super) fn run(q: &Value) -> V {
    let start = Instant::now();
    let req: Request = parse(q)?;
    let radius = req.radius_um.unwrap_or(2400);
    require(
        req.op == "heat_spread"
            && (1..=12).contains(&req.conditions.len())
            && req.budget <= 100000
            && req.via_limit <= 128
            && (500..=6000).contains(&radius),
        "thermal search limits",
    )?;
    let lib = library()?;
    let b = Board::compile(req.board, &lib)?;
    require(
        b.proc.buildup == 0
            && b.d.rules.power.is_none()
            && req
                .routes
                .iter()
                .flat_map(|r| &r.vias)
                .all(|v| v.drill == Drill::Through && v.nfp.is_empty() && v.backdrill.is_none()),
        "heat spread requires ordinary mechanical routing",
    )?;
    let stack = req.outer_um.map(|h| variant(&b, h, &lib)).transpose()?;
    let input = entry(&b, &req.routes, &req.conditions, req.plane_case.as_ref())?;
    let mut updated = req.routes.clone();
    let changes = copper::grow(
        &b,
        &mut updated,
        &req.conditions,
        req.budget,
        req.via_limit,
        radius,
    )?;
    let mut candidates = vec![];
    let mut best = 0;
    for (mode, board, copper) in [
        ("original", Some(&b), false),
        ("spread", Some(&b), true),
        ("stack", stack.as_ref(), false),
        ("both", stack.as_ref(), true),
    ] {
        let Some(board) = board else {
            continue;
        };
        if copper && updated == req.routes {
            continue;
        }
        let result = if mode == "original" {
            Ok(input.clone())
        } else {
            entry(
                board,
                if copper { &updated } else { &req.routes },
                &req.conditions,
                req.plane_case.as_ref(),
            )
        };
        let mut row = result.unwrap_or_else(|e| json!({"ok":false,"error":e}));
        row["mode"] = json!(mode);
        row["eligible"] = json!(candidate_safe(&input, &row));
        if !candidates.is_empty() && row["eligible"] == true && better(&candidates[best], &row) {
            best = candidates.len();
        }
        candidates.push(row);
    }
    let selected = &candidates[best];
    let mode = selected["mode"].as_str().unwrap();
    let use_stack = matches!(mode, "stack" | "both");
    let use_copper = matches!(mode, "spread" | "both");
    let board = if use_stack {
        stack.as_ref().unwrap()
    } else {
        &b
    };
    let chosen = if use_copper { &updated } else { &req.routes };
    let ok = selected["ok"] == true;
    let mut out = json!({"ok":ok,"geometry_ok":true,"original_routes":route_hash(&req.routes)?,"candidate_routes":route_hash(chosen)?,"status":if ok{"conditional_only"}else{"screen_failed"},"original_key":b.key,"candidate_key":board.key,"selected":mode,"selected_index":best,"changed":best!=0,"candidates":candidates.len(),"expanded":changes["expanded"],"added_vias":if use_copper{changes["added_vias"].as_u64().unwrap()}else{0},"added_segments":if use_copper{changes["added_segments"].as_u64().unwrap()}else{0},"before_peak_fraction":input["peak_fraction"],"after_peak_fraction":selected["peak_fraction"],"stack_change":use_stack,"qualified":false,"measured":false,"release":false,"level":3,"mesh_qualified":false,"elapsed_us":start.elapsed().as_micros(),
        "scope":"Cold rail_audit at supplied cases only. Heat slices or point cells, ideal contacts and DC centerlines. Recheck DFT, signal coupling, stack fabrication and mesh. No package temperature or release."});
    let rows = selected["cases"].as_array().ok_or("E_HEAT missing cases")?;
    let hottest = rows
        .iter()
        .max_by(|a, b| {
            a["max_rise_k"]
                .as_f64()
                .unwrap()
                .total_cmp(&b["max_rise_k"].as_f64().unwrap())
        })
        .ok_or("E_HEAT missing temperature")?;
    out["max_rise_k"] = hottest["max_rise_k"].clone();
    out["hotspot"] = hottest["hotspot"].clone();
    out["max_abs_balance_w"] = json!(
        rows.iter()
            .filter_map(|p| p["balance_w"].as_f64())
            .map(f64::abs)
            .reduce(f64::max)
    );
    out["min_drop_margin_mv"] = json!(
        rows.iter()
            .filter_map(|p| p["min_drop_margin_mv"].as_f64())
            .reduce(f64::min)
    );
    if req.detail {
        out["board"] = json!(board.d);
        out["routes"] = json!(chosen);
        out["search"] = changes;
        out["trials"] = Value::Array(candidates);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn aggregate_gain_cannot_hide_a_broken_corner() {
        let mut a = json!({"cases":[{"ok":true,"valid":true,"min_drop_margin_mv":1.},{"ok":false,"valid":true,"min_drop_margin_mv":1.}]});
        let mut z = a.clone();
        assert!(candidate_safe(&a, &z));
        z["cases"][0]["ok"] = json!(false);
        assert!(!candidate_safe(&a, &z));
        a["cases"][0]["ok"] = json!(false);
        z["cases"][0]["min_drop_margin_mv"] = json!(-0.1);
        assert!(!candidate_safe(&a, &z));
        z["cases"][0]["min_drop_margin_mv"] = json!(0.);
        z["cases"][1]["valid"] = json!(false);
        assert!(!candidate_safe(&a, &z));
        assert!(!candidate_safe(&a, &json!({"error":"budget"})));
    }
    #[test]
    fn retain_first_feasible_geometry_and_ignore_ties() {
        let base = json!({"failed":2,"peak_fraction":2.});
        let z = json!({"failed":2,"peak_fraction":1.1});
        assert!(better(&base, &z));
        assert!(!better(&z, &z));
        let pass = json!({"failed":0,"peak_fraction":0.9});
        assert!(better(&z, &pass));
        assert!(!better(&pass, &json!({"failed":0,"peak_fraction":0.8})));
    }
}
