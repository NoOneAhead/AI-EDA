//! Precision ADC sensitivity at the actual assembled copper revision.
//! Only internally synthesized designs may supply the statistical terms.
use super::*;
use assembly::number;
use physics::rail;
mod pulse;

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Conditions {
    extra_leak_na: f64,
    extra_ref_ppm: f64,
    pulse: Option<pulse::Pulse>,
    detail: bool,
    matrices: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    source: Value,
    #[serde(default)]
    conditions: Map<String, Value>,
    #[serde(default)]
    sweep: Vec<Value>,
    #[serde(default)]
    detail: bool,
}

pub(super) fn run(q: &Value) -> V {
    let mut r: Request = parse(q)?;
    require(
        r.op == "precision_review"
            && r.source["op"] == "hardware_brief"
            && r.source["stage"] == "review"
            && r.source.get("recover").is_none(),
        "precision source must be an unrepaired hardware_brief at review",
    )?;
    require(
        !r.conditions.contains_key("detail"),
        "top-level detail only",
    )?;
    r.conditions.insert("detail".to_owned(), json!(r.detail));
    validate(&json!(r.conditions))?;
    require(r.sweep.len() <= 32, "at most 32 additional corners")?;
    let cases = r
        .sweep
        .iter()
        .map(|v| {
            require(
                v.is_object() && v.get("detail").is_none() && v.get("matrices").is_none(),
                "sweep entries are complete operating conditions",
            )?;
            parse_conditions(v)
        })
        .collect::<Res<Vec<_>>>()?;
    r.source["detail"] = json!(true);
    let a = brief::run(&r.source, None)?;
    let mut d = a["design"].clone();
    let c = &a["review"]["candidate"];
    require(
        a["spec"]["op"] == "analog_capture"
            && d["electrical"]["input_v"].is_array()
            && d["key"].is_string()
            && c["base_key"] == d["key"]
            && c["ok"] == true
            && c["key"] == a["review"]["board"],
        "precision DFT revision missing",
    )?;
    d["key"] = c["key"].clone();
    d["solution"] = json!({"board":c["board"],"routes":c["routes"]});
    let mut z = batch(&d, &json!(r.conditions), &cases)?;
    z["schematic_sha256"] = a["review"]["assembly"]["schematic_sha256"].clone();
    if r.detail {
        if !r.sweep.is_empty() {
            z["sweep_conditions"] = Value::Array(r.sweep);
        }
        z["design"] = d;
        z["source"] = r.source;
    }
    Ok(z)
}

fn parse_conditions(conditions: &Value) -> Res<Conditions> {
    let c: Conditions = parse(conditions)?;
    require(
        !conditions.get("pulse").is_some_and(Value::is_null),
        "pulse must be explicit",
    )?;
    require(
        (0.0..=1e5).contains(&c.extra_leak_na)
            && (0.0..=1e5).contains(&c.extra_ref_ppm)
            && (!c.matrices || c.detail),
        "extra leak in nA, reference ppm or detail required",
    )?;
    if let Some(p) = &c.pulse {
        p.validate()?;
    }
    Ok(c)
}
pub(super) fn validate(conditions: &Value) -> Res<()> {
    parse_conditions(conditions).map(|_| ())
}
pub(super) fn assess(d: &Value, conditions: &Value) -> V {
    batch(d, conditions, &[])
}

// Only a successful preview may cross the live confirmation boundary.
// No request, receipt or replay decoder can construct this value.
pub(super) struct Projection {
    key: String,
    result: Value,
}

impl Projection {
    fn matches(&self, key: &str) -> bool {
        self.key == key && self.result["ok"] == true && self.result["status"] == "conditional"
    }
}

pub(super) fn edit(source: &mut Value, d: &Value) -> V {
    Ok(confirm(source, d, &mut None)?.0)
}

/// Evaluate the live post-DFT copper using the same two meshes as
/// precision_review. Keep the terminal voltages needed for replay, without
/// retaining the full field solutions or any non-deterministic timings.
pub(super) fn confirm(
    source: &mut Value,
    d: &Value,
    pending: &mut Option<Projection>,
) -> Res<(Value, bool)> {
    for k in ["schematic", "recommended_conditions", "package_revisions"] {
        require(d[k] == source[k], "precision edit model or binding changed")?;
    }
    require(
        d["board"]["planes"] == source["request"]["board"]["planes"]
            && d["board"]["rules"]["near"] == source["request"]["placement"]["near"],
        "precision edit changed bypass or plane rules",
    )?;
    source["solution"] = json!({"board":d["board"],"routes":d["routes"],"key":d["key"]});
    source["key"] = d["key"].clone();
    // The complete reconstructed input includes the live copper, footprints,
    // library fingerprint, loads, stock and model. Never key on board ID alone.
    let key = hash(&source.to_string());
    let prior = pending.take().filter(|s| s.matches(&key));
    let reused = prior.is_some();
    let mut result = match prior {
        Some(preview) => preview.result,
        None => assess(source, &json!({"detail":true}))?,
    };
    require(
        result["board"] == d["key"] && result["status"] != "unknown",
        "precision edit did not converge",
    )?;
    for row in result["meshes"]
        .as_array_mut()
        .ok_or("E_PRECISION missing meshes")?
    {
        let rail = &mut row["rail"];
        require(
            rail["converged"] == true && rail["board"] == d["key"],
            "precision mesh binding",
        )?;
        rail.as_object_mut().unwrap().retain(|k, _| {
            matches!(
                k.as_str(),
                "board"
                    | "port_volts"
                    | "port_matrix"
                    | "converged"
                    | "max_rise_k"
                    | "ok"
                    | "thermal_margin_k"
            )
        });
    }
    let brief = json!({"status":result["status"],"limit_mv":result["limit_mv"],
        "worst_mv":result["worst_mv"],"margin_uv":result["margin_uv"],"grid_delta_uv":result["estimated_grid_delta_uv"],
        "reference_delta_uv":result["reference_delta_uv"],"ripple_verified":false,"guaranteed":false});
    *pending = Some(Projection {
        key,
        result: result.clone(),
    });
    source["edited_accuracy"] = result;
    Ok((brief, reused))
}

fn batch(d: &Value, conditions: &Value, cases: &[Conditions]) -> V {
    let c = parse_conditions(conditions)?;
    let b = Board::compile(parse(&d["solution"]["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&d["solution"]["routes"])?;
    require(
        b.key == d["key"] && b.verify(&runs)?.is_empty(),
        "ADC cold copper verification",
    )?;
    fabrication::terminals(&d["schematic"], &b)?;
    let mut records = vec![];
    let mut sweeps = vec![Vec::with_capacity(2); cases.len()];
    let mut sweep_time = std::time::Duration::ZERO;
    for factor in [1, 4] {
        let mut load = d["recommended_conditions"].clone();
        load["plane_refinement"] = json!(factor);
        let profile = rail::ports::Profile {
            source: [&["UR.7"], &["UR.3", "UR.4", "UR.5", "UR.8"]],
            ports: &[["U1.30", "U1.29"], ["CRO.1", "CRO.2"], ["CRD.1", "CRD.2"]],
        };
        let rail = rail::audit_with_ports(
            &b,
            &runs,
            &json!({"conditions":load,"detail":true,"electric_matrices":c.matrices}),
            Some(&profile),
        )?;
        if rail["converged"] != true || !rail["port_matrix"].is_object() {
            return Ok(
                json!({"ok":false,"status":"unknown","board":b.key,"reason":"port solve incomplete","factor":factor,"qualified":false}),
            );
        }
        let mut s = screen(d, &c, &b, &runs, &rail)?;
        let start = Instant::now();
        for (case, rows) in cases.iter().zip(&mut sweeps) {
            rows.push(screen(d, case, &b, &runs, &rail)?);
        }
        sweep_time += start.elapsed();
        s["factor"] = json!(factor);
        if c.detail {
            s["rail"] = rail;
        }
        records.push(s);
    }
    let mut primary = summary(d, &c, &records)?;
    if !cases.is_empty() {
        let rows = cases
            .iter()
            .zip(sweeps)
            .map(|(c, values)| {
                let mut r = summary(d, c, &values)?;
                if !c.detail {
                    for k in [
                        "board",
                        "scope",
                        "level",
                        "channel_factor",
                        "channels",
                        "guaranteed",
                        "measured",
                        "qualified",
                        "ripple_verified",
                    ] {
                        r.as_object_mut().unwrap().remove(k);
                    }
                }
                Ok(r)
            })
            .collect::<Res<Vec<_>>>()?;
        let pass = primary["ok"] == true && rows.iter().all(|r| r["ok"] == true);
        primary["primary_ok"] = primary["ok"].clone();
        primary["ok"] = json!(pass);
        if !pass {
            primary["status"] = json!("fail");
        }
        primary["sweep"] = Value::Array(rows);
        primary["cost"] = json!({"board_rebuilds":1,"electrothermal_runs":2,"port_reductions":2,
          "additional_conditions":cases.len(),"incremental_us":sweep_time.as_micros()});
    }
    if c.detail {
        primary["meshes"] = Value::Array(records);
        primary["conditions"] = conditions.clone();
    }
    Ok(primary)
}
fn summary(d: &Value, c: &Conditions, records: &[Value]) -> V {
    let worst = records
        .iter()
        .map(|v| number(v, "worst_mv"))
        .collect::<Res<Vec<_>>>()?
        .into_iter()
        .fold(0., f64::max);
    let remaining = records
        .iter()
        .map(|v| number(v, "remaining_na"))
        .collect::<Res<Vec<_>>>()?
        .into_iter()
        .fold(f64::INFINITY, f64::min);
    let limit = number(&d["electrical"]["budget"], "limit_mv")?;
    let ok = records.iter().all(|s| s["within"] == true);
    let result = json!({"board":d["key"],"level":3,"qualified":false,"guaranteed":false,"measured":false,
          "ok":ok,"status":if ok {"conditional"}else{"fail"},
          "worst_mv":worst,"margin_uv":(limit-worst)*1e3,"remaining_na":remaining,"limit_mv":limit,
          "extra_leak_na":c.extra_leak_na,"extra_ref_ppm":c.extra_ref_ppm,"estimated_grid_delta_uv":(number(&records[0],"worst_mv")?-number(&records[1],"worst_mv")?).abs()*1e3,
          "channels":records[1]["channels"],"reference_delta_uv":records[1]["reference_delta_uv"],
          "ripple_verified":false,"pulse_mv_pp":records[1]["pulse"]["total_pp_mv"],
          "pulse_margin_mv":records[1]["pulse"]["margin_mv"],
          "max_rise_k":records[1]["max_rise_k"],"channel_factor":4,
          "scope":"Extrema over two sheet meshes. DC nominal load. Series R sums all line branches and via spans at hot corner, excluding pad and contact. Input bias typical sensitivity outside guaranteed range. Ripple, ADC common mode, temperature noise, settling and tolerance remain unverified."});
    Ok(result)
}

fn screen(d: &Value, c: &Conditions, b: &Board, runs: &[Run], rail: &Value) -> V {
    let e = &d["electrical"];
    let [lo, hi]: [f64; 2] = parse(&e["input_v"])?;
    let tmax = number(&e["filter"], "total_r_max_ohm")?;
    let cmax = number(&e["filter"], "c_max_f")?;
    let delay = number(&e["schedule"], "min_delay_us")? * 1e-6;
    let v = |p: &str| number(&rail["port_volts"], p);
    let return_v = (v("UR.3")? + v("UR.4")? + v("UR.5")? + v("UR.8")?) * 0.25;
    let delta = (v("U1.30")? - v("UR.6")?) - (v("U1.29")? - return_v);
    let limit = number(&e["budget"], "limit_mv")?;
    let gain = number(&e["converter"], "gain_fraction")?;
    let refv = number(&e["reference"], "v")?;
    let ripple = number(&e["reference"], "required_mv_pp")?;
    let base = number(&e["reference"], "static_ppm")? * 1e-6 + ripple * 1e-3 / refv;
    let dev = base + delta.abs() / refv + c.extra_ref_ppm * 1e-6;
    require(
        dev < 1. && tmax > 0. && cmax > 0. && hi > lo && refv > 0.,
        "reference transfer",
    )?;
    let conv = |k| number(&e["converter"], k);
    let fixed = conv("offset_mv")?
        + conv("psrr_mv")?
        + conv("cmrr_mv")?
        + (conv("inl_mv")? + 0.5 * conv("lsb_mv")?) * (1. + dev) / (1. + base);
    let temp = e["temperature_c"][1].as_f64().ok_or("E_TEMP hot")?;
    let n: usize = parse(&d["channels"])?;
    require((1..=12).contains(&n), "precision input count")?;
    let mut channels = vec![];
    let mut worst = 0f64;
    let mut remaining = f64::INFINITY;
    for i in 1..=n {
        let mut wire = 0.;
        for prefix in ["IN", "AIN"] {
            let name = format!("{prefix}{i}");
            let path = runs
                .iter()
                .find(|r| r.net == name)
                .ok_or("E_TRACE missing input")?;
            wire += rail::series_ohm(b, path, temp);
        }
        let ohm = wire + tmax;
        let settle = (hi - lo) * 1e3 * (-delay / (ohm * cmax)).exp();
        let shift = (v(&format!("J{i}.2"))? - v("U1.1")?) * 1000.;
        let flat = fixed
            + shift.abs()
            + settle
            + conv("bias_mv_typ")? * ohm / tmax
            + c.extra_leak_na * ohm * 1e-6;
        let mv = (hi * 1e3 * (gain + dev) + (1. + gain) * flat) / (1. - dev);
        let na = (limit - mv).max(0.) * (1. - dev) / (1. + gain) / ohm * 1e6;
        worst = worst.max(mv);
        remaining = remaining.min(na);
        channels.push(json!({"channel":i,"ground_uv":shift*1000.,"series_ohm":wire,"rc_mv":settle,"error_mv":mv,"remaining_na":na}));
    }
    let pulse = c
        .pulse
        .as_ref()
        .map(|p| p.screen(&rail["port_matrix"], ripple))
        .transpose()?;
    let within = worst <= limit
        && rail["ok"] == true
        && hi < refv * (1. - dev)
        && pulse
            .as_ref()
            .is_none_or(|p| p["within_pp_assumption"] == true);
    Ok(
        json!({"within":within,"max_rise_k":rail["max_rise_k"],"pulse":pulse,"reference_delta_uv":delta*1e6,
        "worst_mv":worst,"remaining_na":remaining,"channels":channels}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn confirmation_depends_on_live_copper_and_fresh_model() {
        // A tiny stub cannot be solved. Every cache miss must therefore
        // fail, even if the purported board key is unchanged.
        let deck = json!({"key":"same","board":{"planes":{},"rules":{"near":[]}},
            "routes":[{"net":"test","lines":[]}],"recommended_conditions":{"max_rise_c":30}});
        let source = json!({"model_sha256":"A","recommended_conditions":deck["recommended_conditions"],
            "request":{"board":{"planes":{}},"placement":{"near":[]}}});
        let mut initial = source.clone();
        initial["key"] = deck["key"].clone();
        initial["solution"] = json!({"key":"same","board":deck["board"],"routes":deck["routes"]});
        let sample = || Projection {
            key: hash(&initial.to_string()),
            result: json!({"ok":true,"status":"conditional","board":"same",
                "meshes":[{"factor":1,"rail":{"converged":true,"board":"same"}},
                          {"factor":4,"rail":{"converged":true,"board":"same"}}]}),
        };
        let (info, reused) = confirm(&mut source.clone(), &deck, &mut Some(sample())).unwrap();
        assert!(reused && info["status"] == "conditional");
        for variation in 0..5 {
            let mut a = source.clone();
            let mut board = deck.clone();
            let mut saved = sample();
            match variation {
                0 => a["model_sha256"] = json!("B"),
                1 => board["routes"][0]["lines"] = json!([[[0, 0], [1, 0], 1]]),
                2 => {
                    a["recommended_conditions"]["max_rise_c"] = json!(29);
                    board["recommended_conditions"] = a["recommended_conditions"].clone();
                }
                3 => saved.result["status"] = json!("fail"),
                _ => saved.result["ok"] = json!(false),
            }
            let mut pending = Some(saved);
            assert!(confirm(&mut a, &board, &mut pending).is_err());
            assert!(pending.is_none() && a.get("edited_accuracy").is_none());
        }
    }
}
