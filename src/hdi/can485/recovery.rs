//! Bounded offline alternatives for a dual transceiver card.
//! A point of load efficiency is a scenario, never a lower bound.
use super::*;
mod receiver;
mod stress;
pub(in crate::hdi) use receiver::receiver_stress;

const ETA: f64 = 0.8;
const THIN_OUTER: i32 = 70;
const SWEEP: [f64; 3] = [0.90, 0.85, ETA];

fn intact(base: &Value, alt: &Value) -> Res<()> {
    let original = &base["schematic"];
    let proposed = &alt["schematic"];
    require(
        original["ratings"]["rate_bps"] == proposed["ratings"]["rate_bps"]
            && original["ratings"]["vin_v"] == proposed["ratings"]["vin_v"]
            && original["ratings"]["termination"]["states"]
                == proposed["ratings"]["termination"]["states"],
        "interface specifications changed",
    )?;
    // A conversion can substitute only UP, CIN and COUT and add the choke.
    let fixed = |bom: &Value| -> Res<Map<String, String>> {
        let mut parts: Map<String, String> = parse(bom)?;
        for key in ["UP", "LP", "CIN", "COUT"] {
            parts.remove(key);
        }
        Ok(parts)
    };
    let terminals = |s: &Value| -> Res<Map<String, String>> {
        let mut pins = Map::new();
        let nets: Map<String, Vec<String>> = parse(&s["nets"])?;
        for (name, ids) in nets {
            for id in ids {
                if !id.starts_with("UP.") && !id.starts_with("LP.") {
                    require(
                        pins.insert(id, name.clone()).is_none(),
                        "conflicting carrier pin",
                    )?;
                }
            }
        }
        Ok(pins)
    };
    require(
        fixed(&original["bom"])? == fixed(&proposed["bom"])?
            && terminals(original)? == terminals(proposed)?,
        "converter altered transceiver, termination, I/O or return",
    )
}

fn inspect(b: &Board, runs: &[Run], q: &Value) -> V {
    let audit = physics::rail::audit(b, runs, &json!({"conditions":q}))?;
    require(
        audit["board"] == b.key
            && audit["converged"] == true
            && number(&audit, "balance_w")?.abs() < 1e-7,
        "unresolved electrical/thermal network",
    )?;
    Ok(audit)
}

fn sensitivity(d: &Value, b: &Board, runs: &[Run], eta: f64) -> V {
    // Preserve the previous separate stress bounds, including sharing
    // package heat among ALL lands. A separate stress study excludes NC.
    let mut cond = d["recommended_conditions"].clone();
    let base = number(&d["conversion"], "efficiency_assumed")?;
    require(
        (base - ETA).abs() < 1e-9 && (ETA..1.).contains(&eta),
        "efficiency",
    )?;
    let a = number(&cond["loads"][0], "amps")? * base / eta;
    cond["loads"][0]["amps"] = json!(a);
    let ratio = (1. / eta - 1.) / (1. / base - 1.);
    for (pin, watts) in cond["watts"]
        .as_object_mut()
        .ok_or("E_CONVERSION sources")?
    {
        if pin.starts_with("UP.") {
            *watts = json!(parse::<f64>(watts)? * ratio);
        }
    }
    let audit = inspect(b, runs, &cond)?;
    Ok(json!({"efficiency_assumed":eta,"conditions":cond,"audit":audit}))
}

fn branch(spec: &Value, base: &Value, row: &mut Value, book: &Book) -> V {
    let design = run(spec, None)?;
    if let Some(surface) = design["solution"].get("surface") {
        row["surface"] = surface.clone();
    }
    row["trials"] = design["trials"].clone();
    row["screened_before_probes"] = design["conditional_screen"].clone();
    row["point_before_probes_k"] = design["coupled"]["max_rise_k"].clone();
    row["field_before_probes_k"] = design["rise_c"].clone();
    let sol = &design["solution"];
    require(
        sol["ok"] == true
            && design["local_sense"]["branches"]
                .as_array()
                .is_some_and(|a| a.len() == 4),
        "incomplete routing or missing local converter pickup",
    )?;
    intact(base, &design)?;
    let access = dft::run(
        &json!({"op":"power_access","board":sol["board"],"routes":sol["routes"],"repair":true,"detail":true}),
        None,
    )?;
    row["access"] = access["status"].clone();
    require(access["ok"] == true, "no DFT solution")?;
    let board = Board::compile(parse(&access["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&access["routes"])?;
    require(
        access["key"] == board.key && board.verify(&runs)?.is_empty(),
        "probe replay",
    )?;
    row["key"] = json!(board.key);
    let mut sweep = vec![];
    for eta in SWEEP {
        sweep.push(sensitivity(&design, &board, &runs, eta)?);
    }
    row["sweep"] = json!(
        sweep
            .iter()
            .map(
                |c| json!({"eta":c["efficiency_assumed"],"rise_k":c["audit"]["max_rise_k"],
     "ok":c["audit"]["ok"]})
            )
            .collect::<Vec<_>>()
    );
    if design["conditional_screen"] != true || sweep.iter().any(|s| s["audit"]["ok"] != true) {
        row["failed_sensitivity"] = json!(sweep);
        return Err("E_CONVERSION failed original load after conversion or probes".into());
    }
    let limits = stress::limits(&design, spec, book)?;
    let source = &design["recommended_conditions"];
    let h: i32 = parse(&source["pitch_um"])?;
    require(h % 2 == 0 && h >= 200, "mesh refinement")?;
    let mut cases = vec![];
    for (pitch, kind) in [(h, "point"), (h, "slices"), (h / 2, "point")] {
        let measured = stress::simulate(&design, &board, &runs, pitch, kind, &limits)?;
        let ok = measured["ok"] == true;
        cases.push(measured);
        if !ok {
            row["rejected_stress"] = json!(cases);
            return Err("E_CONVERSION terminal, loss or thermal screen".into());
        }
    }
    row["max_stress_k"] = json!(
        cases
            .iter()
            .filter_map(|c| c["audit"]["max_rise_k"].as_f64())
            .reduce(f64::max)
    );
    row["min_headroom_v"] = json!(
        cases
            .iter()
            .filter_map(|c| c["headroom_margin_v"].as_f64())
            .reduce(f64::min)
    );
    Ok(
        json!({"source":spec,"design":design,"access":access,"sensitivity":sweep,"stress":cases,"limits":limits}),
    )
}

pub(super) fn approved(book: &Book) -> V {
    let mpn = text(&book.interfaces["can"], "mpn")?;
    let lib = library()?;
    let choices = lib["package_revisions"][mpn]
        .as_object()
        .ok_or("E_CONVERSION missing approved package revision")?;
    require(choices.len() == 1, "ambiguous package revision")?;
    let rev = choices
        .keys()
        .next()
        .ok_or("E_CONVERSION unknown package")?;
    revision::info(&lib, mpn, rev)?;
    Ok(json!({mpn:rev}))
}

pub(in crate::hdi) fn recover(spec: &Value, base: &Value, detail: bool) -> V {
    search(spec, base, detail, None)
}

pub(super) fn search(spec: &Value, base: &Value, detail: bool, stocks: Option<&[(i32, u64)]>) -> V {
    require(
        spec["op"] == "can485_design"
            && spec["screening"]["coupled"] == true
            && spec["screening"]["spread_over_leads"] == true
            && spec.get("buck_efficiency").is_none()
            && spec.get("package_revisions").is_none(),
        "expected original coupled carrier",
    )?;
    if base["ok"] == true || base["status"] != "screen_failed" {
        return Ok(
            json!({"accepted":false,"status":"no_thermal_trigger","conditional_screen":false}),
        );
    }
    let started = Instant::now();
    let mut book = Book::read("can485", "Can485Parts/1")?;
    converter::book(&mut book)?;
    let mut q = spec.clone();
    q["package_revisions"] = approved(&book)?;
    q["detail"] = json!(true);
    q["buck_efficiency"] = json!(ETA);
    q["local_pickup"] = json!(true);
    let mut history = vec![];
    let mut result = None;
    let variants = match stocks {
        Some(items) => items
            .iter()
            .flat_map(|&(h, id)| [(h, Some(id), true), (h, Some(id), false)])
            .collect(),
        None => vec![(180, None, false), (THIN_OUTER, None, false)],
    };
    for (h, entry, balance) in variants {
        if let Some(id) = entry {
            q["stock_entry"] = json!(id);
            q["balance_ground"] = json!(balance);
        } else {
            q["converter_outer_um"] = json!(h);
        }
        let now = Instant::now();
        let mut r = json!({"outer_um":h,"source":q});
        match branch(&q, base, &mut r, &book) {
            Ok(v) => {
                result = Some(v);
                r["conditional_screen"] = json!(true);
            }
            Err(e) => {
                r["conditional_screen"] = json!(false);
                r["reason"] = json!(e);
            }
        }
        if stocks.is_none() {
            r["elapsed_us"] = json!(now.elapsed().as_micros());
        }
        history.push(r);
        if result.is_some() {
            break;
        }
    }
    let mut summary = json!({"status":if result.is_some(){"candidate"}else{"no_candidate"},
        "accepted":false,"conditional_screen":result.is_some(),"adopted":false,
        "attempts":history.len(),"acceptance":"unknown",
        "measured":false,"qualified":false,
        "holds":["efficiency_unbounded","dynamic_load_and_regulation","cable_and_shunt","laminate_and_heat_model"]});
    if stocks.is_none() {
        summary["elapsed_us"] = json!(started.elapsed().as_micros());
    }
    if result.is_some() {
        let last = history.last().ok_or("E_CONVERSION no trial")?;
        summary["key"] = last["key"].clone();
        summary["outer_um"] = last["outer_um"].clone();
        summary["max_stress_k"] = last["max_stress_k"].clone();
    }
    if detail {
        summary["history"] = json!(history);
        summary["candidate"] = json!(result);
        summary["scope"] = json!(
            "Static stress and original budgets only. No rated minimum efficiency, loaded VO accuracy, switching ripple, port drive, junction, mechanical or production guarantee. No CAM authorized."
        );
    }
    Ok(summary)
}

#[test]
fn substitution_must_not_change_ports() {
    let base = json!({"schematic":{"ratings":{"rate_bps":{"rs485":500000},"vin_v":[4.8,5.2],
            "termination":{"states":[{"can_shunt":false}]}},
        "nets":{"V33":["UP.5","COUT.1","U.2"],"RS_DIR":["R.1","U.3"]},
        "bom":{"UP":"LDO","COUT":"small","U":"part","R":"pull"}}});
    let mut alt = base.clone();
    alt["schematic"]["nets"]["V33"] = json!(["LP.2", "COUT.1", "U.2", "UP.6"]);
    alt["schematic"]["bom"]["UP"] = json!("converter");
    alt["schematic"]["bom"]["LP"] = json!("choke");
    alt["schematic"]["bom"]["COUT"] = json!("large");
    intact(&base, &alt).unwrap();
    let mut bad = alt.clone();
    bad["schematic"]["nets"]["RS_DIR"] = json!(["U.3"]);
    assert!(intact(&base, &bad).is_err());
    bad = alt.clone();
    bad["schematic"]["nets"]["V33"][1] = json!("U.3");
    assert!(intact(&base, &bad).is_err());
    alt["schematic"]["bom"]["R"] = json!("substituted");
    assert!(intact(&base, &alt).is_err());
}
