//! Thermal retries on complete structured carriers. The unmodified placement,
//! stack, loads and limits also apply to every candidate. Only a fresh
//! fixture, power and manufacturing review can replace the first result.
use super::*;
use crate::model::Shape;

const MAX_PASSES: usize = 3;
const EDGE_BUDGET: usize = 48;

fn peak(review: &Value) -> Res<(usize, f64)> {
    review["power"]["cases"]
        .as_array()
        .ok_or("E_HEAT missing power cases")?
        .iter()
        .enumerate()
        .map(|(i, c)| number(c, "rise_k").map(|rise| (i, rise)))
        .collect::<Res<Vec<_>>>()?
        .into_iter()
        .max_by(|a, b| a.1.total_cmp(&b.1))
        .ok_or_else(|| "E_HEAT missing thermal peak".into())
}

fn hot<'a>(b: &'a Board, condition: &Value, solved: &Value) -> Res<(&'a Pin, Pt, &'a Pin)> {
    let (at, layer, _): (Pt, usize, f64) = parse(&solved["hotspot"])?;
    let pitch: i32 = parse(&condition["pitch_um"])?;
    require(
        solved["board"] == b.key
            && solved["converged"] == true
            && solved["pitch_um"] == pitch
            && solved["basis"] == condition["basis"]
            && number(solved, "balance_w")?.abs() < 1e-7
            && layer == 1
            && (100..=1500).contains(&pitch),
        "thermal evidence or unsupported surface",
    )?;
    let cell = Shape::rect(at, Pt(pitch, pitch));
    let heated =
        |p: &&Pin| p.l == layer && condition["watts"][&p.id].as_f64().is_some_and(|v| v > 0.);
    let mut contacts = b
        .pins
        .iter()
        .filter(heated)
        .filter(|p| p.shape().touches(cell));
    if let Some(pin) = contacts
        .clone()
        .filter(|p| unlocked(b, &p.net))
        .min_by_key(|p| (p.at.d2(at), &p.id))
    {
        return Ok((pin, at, pin));
    }
    // A lead-level loss model can put the peak on a signal. Use the
    // footprint only to nominate supply copper. Keep all heat on the
    // original contacts and require another solve of every load case.
    let source = contacts
        .clone()
        .min_by_key(|p| (p.at.d2(at), &p.id))
        .ok_or("E_HEAT no heated contact")?;
    let owner = source.id.split_once('.').ok_or("E_HEAT component")?.0;
    let same = |p: &Pin| p.id.split_once('.').is_some_and(|(id, _)| id == owner);
    require(
        matches!(b.n(), 2 | 4) && contacts.all(same),
        "ambiguous or unsupported heat source",
    )?;
    let pin = b
        .pins
        .iter()
        .filter(heated)
        .filter(|p| same(p) && unlocked(b, &p.net))
        .min_by_key(|p| (p.at.d2(at), &p.id))
        .ok_or("E_HEAT no heated power contact")?;
    Ok((pin, at, source))
}

fn taps(
    b: &Board,
    runs: &[Run],
    pin: &Pin,
    links: &Value,
    skip: usize,
    row: &mut Value,
) -> Res<Vec<Run>> {
    if b.plane(&pin.net).is_none() {
        return Ok(runs.to_vec());
    }
    let idx = index(runs, &pin.net)?;
    let mut stats = Stats::default();
    let mut seen = Set::new();
    for tap in path::options(b, runs, pin, &mut stats)?.iter().take(200) {
        if stats.checks >= 16 {
            break;
        }
        let Some(next) = tap.build(b, &runs[idx]) else {
            continue;
        };
        let mut proposal = runs.to_vec();
        proposal[idx] = next;
        if !candidate(b, &proposal, links, &mut stats) {
            continue;
        }
        let w = route::replay(b, &proposal)?;
        if !slot_guard::survey(&w, &pin.net)?.clear() {
            continue;
        }
        if !seen.insert(tap.at) || seen.len() <= skip {
            continue;
        }
        row["tap"] = tap.record();
        row["drills"] = json!(stats.drill_trials);
        return Ok(proposal);
    }
    row["tap_search"] = json!(stats);
    Ok(runs.to_vec())
}

// Fit the local supply conductors in order of distance to the updated
// hotspot. The replayed world includes widths already chosen on other nets.
fn fit(b: &Board, runs: &mut [Run], pin: &Pin, at: Pt, c: &Value, refine: bool) -> V {
    let limit =
        b.d.rules
            .power
            .as_ref()
            .and_then(|v| v["spread_max_um"].as_i64())
            .filter(|n| (2..=1600).contains(n))
            .ok_or("E_HEAT no spread allowance")? as i32;
    let owner = pin.id.split_once('.').ok_or("E_HEAT component")?.0;
    let rails: Set<_> = b
        .pins
        .iter()
        .filter(|p| {
            p.id.split_once('.').is_some_and(|(id, _)| id == owner)
                && p.l == 1
                && unlocked(b, &p.net)
                && c["watts"][&p.id].as_f64().is_some_and(|w| w > 0.)
        })
        .map(|p| p.net.as_str())
        .collect();
    // With no planes the spreading path is the surface rail itself. Extend
    // the bounded search along both faces, respecting every existing gap.
    let reach = if b.n() == 2 { 4 } else { 1 };
    let radius = reach * 2 * (path::RADIUS + b.d.gap);
    let mut order = Vec::new();
    for (k, r) in runs.iter().enumerate() {
        if !rails.contains(r.net.as_str()) {
            continue;
        }
        for (i, &(u, v, layer)) in r.lines.iter().enumerate() {
            let dist = u.d2(at).min(v.d2(at));
            if (layer == 1 || b.n() == 2)
                && dist <= i64::from(radius).pow(2)
                && b.trace_width(r, i) < limit
            {
                order.push((dist, k, i));
            }
        }
    }
    order.sort();
    let mut log = vec![];
    for (_, k, i) in order.into_iter().take(EDGE_BUDGET * reach as usize) {
        if refine && log.len() >= EDGE_BUDGET {
            break;
        }
        let run = &runs[k];
        let (u, v, l) = run.lines[i];
        let old = b.trace_width(run, i);
        let w = route::replay(b, runs)?;
        let (trial, edit) = if refine {
            let Some(change) = flare::rail_profile(&w, run, i, limit) else {
                continue;
            };
            change
        } else {
            let mut width = (limit / 50) * 50;
            while width > old && !w.clear(&run.net, Shape::stroke(u, v, width), l) {
                width -= 50;
            }
            if width <= old {
                continue;
            }
            let mut trial = run.clone();
            trial.width_um.insert(i, width);
            (
                trial,
                json!({"net":run.net,"edge":i,"from_um":old,"to_um":width}),
            )
        };
        let mut next = runs.to_vec();
        next[k] = trial;
        if let Ok(world) = route::replay(b, &next)
            && slot_guard::survey(&world, &run.net)?.clear()
        {
            log.push(edit);
            runs[k] = next.swap_remove(k);
        }
    }
    Ok(json!(log))
}

fn screen(
    b: &Board,
    runs: &[Run],
    c: &Value,
    links: &Value,
    pass: usize,
    initial: &Value,
    row: &mut Value,
) -> Res<Vec<Run>> {
    let (lead, _, source) = hot(b, c, initial)?;
    if source.id != lead.id {
        row["heated_contact"] = json!(source.id);
    }
    row["contact"] = json!(lead.id);
    row["initial_pre_dft_k"] = initial["max_rise_k"].clone();
    let mut next = if pass >= MAX_PASSES - 1 {
        runs.to_vec()
    } else {
        let skip = usize::from(pass > 0 && row["retry_first"] != true);
        taps(b, runs, lead, links, skip, row)?
    };
    if next == runs && pass < MAX_PASSES - 1 {
        return Err("E_HEAT no distinct tap".into());
    }
    let after = if next == runs {
        initial.clone()
    } else {
        physics::rail::audit(b, &next, &json!({"conditions":c}))?
    };
    let (mut pin, mut at, _) = hot(b, c, &after)?;
    row["next_contact"] = json!(pin.id);
    row["after_tap_pre_dft_k"] = after["max_rise_k"].clone();
    // A plane connection can move the hot cell to a different supply
    // contact. Try one more path only while that cell is still over limit.
    if pass == 0
        && pin.net != lead.net
        && b.plane(&pin.net).is_some()
        && number(&after, "max_rise_k")? > number(c, "max_rise_c")?
    {
        let mut second = json!({"contact":pin.id,"used":false});
        let attempt = (|| -> Res<_> {
            let pair = taps(b, &next, pin, links, 0, &mut second)?;
            require(pair != next, "no second plane path")?;
            let solved = physics::rail::audit(b, &pair, &json!({"conditions":c}))?;
            second["rise_k"] = solved["max_rise_k"].clone();
            require(
                number(&solved, "max_rise_k")? < number(&after, "max_rise_k")?,
                "no gain from second plane path",
            )?;
            let (new_pin, new_at, _) = hot(b, c, &solved)?;
            Ok((pair, new_pin, new_at))
        })();
        match attempt {
            Ok((pair, new_pin, new_at)) => {
                next = pair;
                pin = new_pin;
                at = new_at;
                second["used"] = json!(true);
                second["next_contact"] = json!(pin.id);
            }
            Err(e) => second["error"] = json!(e),
        }
        row["secondary"] = second;
    }
    let refine = pass == MAX_PASSES;
    let changes = fit(b, &mut next, pin, at, c, refine)?;
    if refine {
        row["profiles"] = changes;
        row["widths"] = json!([]);
    } else {
        row["widths"] = changes;
    }
    require(next != runs, "no eligible change")?;
    check(b, &next, links)?;
    let world = route::replay(b, &next)?;
    for run in &next {
        let issues = slot_guard::survey(&world, &run.net)?;
        if !issues.clear() {
            return Err(format!("E_HEAT unresolved surface on {}", run.net));
        }
    }
    Ok(next)
}

fn digest(runs: &[Run]) -> Value {
    json!(hash(&json!(runs).to_string()))
}

// Retry a failed finer-grid screen using the same board and limits.
// Keep unsuccessful searches with the original failure. Only a cold
// review plus both mesh screens can replace the original candidate.
pub(in crate::hdi) fn retry_probe(
    d: &mut Value,
    review: &mut Value,
    deadline: Instant,
    probe: &mut Value,
) {
    if probe["status"] != "FAIL" {
        return;
    }
    let previous = d.get("thermal_search");
    if let Some(p) = previous
        && (p["adopted"] != true
            || p.get("previous").is_some()
            || !d["solution"]["board"]["copper"]
                .as_array()
                .is_some_and(|v| matches!(v.len(), 2 | 4)))
    {
        return;
    }
    // Keep the nominal success and its complete post-fixture evidence
    // until the same limits pass on both the nominal and finer grids.
    let mut next = d.clone();
    next.as_object_mut().unwrap().remove("thermal_search");
    let mut checked = review.clone();
    match recover(&mut next, &mut checked, deadline, Some(probe)) {
        Ok(()) if next["thermal_search"]["adopted"] == true => {
            *probe = next["thermal_sensitivity"].take();
            if let Some(old) = previous {
                next["thermal_search"]["previous"] = old.clone();
            }
            *d = next;
            *review = checked;
        }
        Ok(()) => {
            if let Some(log) = next
                .as_object_mut()
                .and_then(|m| m.remove("thermal_search"))
            {
                probe["retry"] = log;
            }
        }
        Err(reason) => probe["retry"] = json!({"adopted":false,"error":reason}),
    }
}

fn failed_grid(probe: &Value, idx: usize, limit: f64) -> Res<&Value> {
    require(
        probe["case"] == idx && probe["status"] == "FAIL",
        "thermal corner mismatch",
    )?;
    probe["rows"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|r| r["converged"] == true && r["max_rise_k"].as_f64().is_some_and(|v| v > limit))
        .max_by(|a, b| {
            a["max_rise_k"]
                .as_f64()
                .unwrap()
                .total_cmp(&b["max_rise_k"].as_f64().unwrap())
        })
        .ok_or_else(|| "no failed thermal sample".into())
}

pub(in crate::hdi) fn recover(
    d: &mut Value,
    review: &mut Value,
    deadline: Instant,
    mesh: Option<&Value>,
) -> Res<()> {
    let (peak_case, nominal) = peak(review)?;
    let idx = match mesh {
        Some(probe) => parse(&probe["case"])?,
        None => peak_case,
    };
    let cases = d["mixed_cases"]["cases"]
        .as_array()
        .ok_or("E_HEAT declared cases")?;
    let c = &cases.get(idx).ok_or("E_HEAT unknown corner")?["conditions"];
    let limit = number(c, "max_rise_c")?;
    let mut screening = c.clone();
    let prior = if let Some(failure) = mesh {
        let sample = failed_grid(failure, idx, limit)?;
        screening["pitch_um"] = sample["pitch_um"].clone();
        screening["plane_refinement"] = sample["plane_refinement"].clone();
        number(sample, "max_rise_k")?
    } else {
        nominal
    };
    let c = &screening;
    let b = Board::compile(parse(&d["solution"]["board"])?, &library()?)?;
    let original: Vec<Run> = parse(&d["solution"]["routes"])?;
    if prior <= limit
        || !(b.n() == 4 || (b.n() == 2 && board::two_layer::accepts(b.d.through_um)))
        || !b.d.probes.is_empty()
        || !b.d.locked.is_empty()
        || !b.d.pairs.is_empty()
        || !b.d.coupled.is_empty()
        || b.proc.buildup != 0
        || b.d.through_um.is_none()
        || original.iter().any(|r| r.probe.is_some())
    {
        return Ok(());
    }
    let mut log = json!({"initial_max_rise_k":prior,"limit_k":limit,"case":idx,"original":digest(&original),
        "adopted":false,"trials":[],"scope":"Same loads, limits and placement. Probe insertion and all rail cases recomputed. Independent CAM review required."});
    if let Some(failure) = mesh {
        log["initial_mesh"] = failure.clone();
    }
    require(Instant::now() < deadline, "thermal retry budget")?;
    let initial = physics::rail::audit(&b, &original, &json!({"conditions":c}))?;
    let mut winner = None;
    // Keep the existing center lines. If uniform widening fails, spread
    // only clear subsegments and recheck all nominal cases and mesh limits.
    let first = if b.n() == 2 { MAX_PASSES - 1 } else { 0 };
    for pass in first..=MAX_PASSES {
        if Instant::now() >= deadline {
            break;
        }
        let mut row = json!({"pass":pass,"ok":false});
        if pass == 1 && log["trials"][0]["secondary"]["used"] == true {
            row["retry_first"] = json!(true);
        }
        let attempt = (|| -> Res<(Value, Value)> {
            let trial = screen(&b, &original, c, &d["bypass"], pass, &initial, &mut row)?;
            row["proposed"] = digest(&trial);
            require(Instant::now() < deadline, "thermal retry budget")?;
            let mut candidate = d.clone();
            let links = check_links(&b, &trial, &d["bypass"])?;
            candidate["links"] = links.clone();
            candidate["solution"]["link_check"] = links;
            candidate["solution"]["routes"] = json!(trial);
            let prev = candidate["solution"]["process_search"].take();
            candidate["solution"]["process_search"] = json!({"before_cooling":prev,"after":{},"scope":"Rechecked openings. Balance pending independent CAM."});
            let new_review = fabrication::run(
                &json!({"op":"fabrication_review","design":candidate,"repair":true,"detail":true}),
                None,
            )?;
            let (_, rise) = peak(&new_review)?;
            row["max_rise_k"] = json!(rise);
            row["holds"] = new_review["holds"].clone();
            require(
                new_review["ok"] == true
                    && rise <= limit
                    && rise < prior
                    && new_review["power"]["cases"]
                        .as_array()
                        .is_some_and(|v| v.len() == cases.len()),
                "power, geometry or access still blocked",
            )?;
            let board = Board::compile(parse(&new_review["candidate"]["board"])?, &library()?)?;
            let paths: Vec<Run> = parse(&new_review["candidate"]["routes"])?;
            check(&board, &paths, &d["bypass"])?;
            let world = route::replay(&board, &paths)?;
            for route in &paths {
                require(
                    slot_guard::survey(&world, &route.net)?.clear(),
                    "post-fixture surface opening",
                )?;
            }
            row["after_access"] = digest(&paths);
            if mesh.is_some() || pass == MAX_PASSES {
                let check = sensitivity(&candidate, &new_review, deadline)?;
                row["mesh"] = check.clone();
                require(
                    check["status"] == "screened",
                    "revised thermal mesh still blocked",
                )?;
                // A changed peak case must not conceal the original failing corner.
                if mesh.is_some() && check["case"] != idx {
                    let corner = if let Some(rest) = check["other_cases"].as_array() {
                        rest.iter()
                            .find(|p| p["case"] == idx)
                            .ok_or("E_HEAT missing prior corner")?
                            .clone()
                    } else {
                        probe(
                            &physics::rail::batch::Scope::new(&board, &paths),
                            &cases[idx]["conditions"],
                            idx,
                            number(&new_review["power"]["cases"][idx], "rise_k")?,
                            deadline,
                        )?
                    };
                    row["prior_corner"] = corner.clone();
                    require(
                        corner["status"] == "screened",
                        "original thermal corner still blocked",
                    )?;
                }
                candidate["thermal_sensitivity"] = check;
            }
            Ok((candidate, new_review))
        })();
        match attempt {
            Ok(pair) => {
                winner = Some(pair);
                row["ok"] = json!(true);
            }
            Err(reason) => row["error"] = json!(reason),
        }
        log["trials"].as_array_mut().unwrap().push(row);
        if winner.is_some() {
            break;
        }
    }
    if let Some((next, approved)) = winner {
        log["adopted"] = json!(true);
        *d = next;
        *review = approved;
    }
    d["thermal_search"] = log;
    Ok(())
}

// Preserve the two original probes and try an additional fine grid for
// two-face artwork. Agreement does not certify mesh independence.
fn supported_pitches(size: Pt, layers: usize, base: i32) -> impl Iterator<Item = i32> {
    (100..base).step_by(2).filter(move |h| {
        size.0 % h == 0
            && size.1 % h == 0
            && (size.0 / h) as usize * (size.1 / h) as usize * layers <= 300_000
    })
}

// Keep the original two reference spacings for the fixed-cost laminate
// stress contract. The project sensitivity screen can add one finer check.
pub(in crate::hdi) fn pitches(size: Pt, layers: usize, base: i32) -> Vec<i32> {
    let mut picks = vec![];
    for pct in [60, 70, 40]
        .into_iter()
        .take(if layers == 2 { 3 } else { 2 })
    {
        if let Some(h) = supported_pitches(size, layers, base)
            .filter(|h| !picks.contains(h))
            .min_by_key(|h| (h * 100 - base * pct).abs())
        {
            picks.push(h);
        }
    }
    picks
}

pub(in crate::hdi) fn screen_pitches(size: Pt, layers: usize, base: i32) -> Vec<i32> {
    let mut picks = pitches(size, layers, base);
    if layers == 4
        && let Some(h) = supported_pitches(size, layers, base).next()
        && picks.iter().all(|&old| old > h)
    {
        picks.push(h);
    }
    picks
}

fn assess(rows: &[Value], limit: f64) -> &'static str {
    if rows
        .iter()
        .any(|r| r["max_rise_k"].as_f64().is_some_and(|x| x > limit))
    {
        "FAIL"
    } else if (2..=3).contains(&rows.len())
        && rows
            .iter()
            .all(|r| r["ok"] == true && r["max_rise_k"].is_number())
    {
        "screened"
    } else {
        "UNKNOWN"
    }
}

pub(in crate::hdi) fn sensitivity(d: &Value, review: &Value, deadline: Instant) -> V {
    let (idx, nominal) = peak(review)?;
    let case = &review["candidate"];
    let b = Board::compile(parse(&case["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&case["routes"])?;
    let scope = physics::rail::batch::Scope::new(&b, &runs);
    let cases = &d["mixed_cases"]["cases"];
    let first = probe(&scope, &cases[idx]["conditions"], idx, nominal, deadline)?;
    if b.n() != 2 {
        return Ok(first);
    }
    let declared = cases.as_array().ok_or("E_HEAT cases")?.len();
    let solved = review["power"]["cases"]
        .as_array()
        .ok_or("E_HEAT missing case data")?;
    require(
        solved.len() == declared && idx < declared,
        "thermal case count",
    )?;
    let mut samples = vec![first];
    // Stop on a real limit violation. A successful screen needs every
    // channel at both input corners. Reuse the bounded rail scheduler.
    if samples[0]["status"] != "FAIL" {
        let remaining: Vec<_> = (0..declared).filter(|&i| i != idx).collect();
        physics::rail::batch::ordered(
            &d["source"]["common"]["budget"],
            false,
            &remaining,
            |i| {
                require(solved[i]["index"] == i, "thermal case order")?;
                probe(
                    &scope,
                    &cases[i]["conditions"],
                    i,
                    number(&solved[i], "rise_k")?,
                    deadline,
                )
            },
            |_, result| {
                let record = result?;
                let more = record["status"] != "FAIL";
                samples.push(record);
                Ok(more)
            },
        )?;
    }
    summarize(idx, declared, samples)
}

fn summarize(nominal: usize, count: usize, mut samples: Vec<Value>) -> V {
    // Retain the limiting case at the top level for callers using the
    // original single-case interface. Never let an unknown clear a failure.
    let severity = |v: &Value| match v["status"].as_str() {
        Some("FAIL") => 2,
        Some("screened") => 0,
        _ => 1,
    };
    let rise = |v: &Value| {
        v["rows"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|r| r["max_rise_k"].as_f64())
            .reduce(f64::max)
            .unwrap_or(f64::NEG_INFINITY)
    };
    let i = samples
        .iter()
        .enumerate()
        .max_by(|(_, a), (_, b)| {
            severity(a)
                .cmp(&severity(b))
                .then_with(|| rise(a).total_cmp(&rise(b)))
        })
        .ok_or("E_HEAT missing screens")?
        .0;
    let complete = samples.len() == count;
    let mut out = samples.remove(i);
    require(
        complete || out["status"] == "FAIL",
        "incomplete thermal screen",
    )?;
    out["nominal_case"] = json!(nominal);
    out["declared_cases"] = json!(count);
    out["other_cases"] = Value::Array(samples);
    Ok(out)
}

pub(in crate::hdi) fn probe(
    scope: &physics::rail::batch::Scope<'_>,
    c: &Value,
    idx: usize,
    nominal: f64,
    deadline: Instant,
) -> V {
    let (b, runs) = scope.design();
    let limit = number(c, "max_rise_c")?;
    let mut rows = vec![];
    for h in screen_pitches(b.d.size, b.n(), parse(&c["pitch_um"])?) {
        let mut sample = c.clone();
        sample["pitch_um"] = json!(h);
        sample["plane_refinement"] = json!(2);
        let mut row = json!({"pitch_um":h,"plane_refinement":2});
        let check = (|| -> Res<()> {
            require(Instant::now() < deadline, "sensitivity time budget")?;
            let s = scope.audit(&json!({"conditions":sample}))?;
            require(
                s["converged"] == true
                    && s["board"] == b.key
                    && s["basis"] == c["basis"]
                    && s["pitch_um"] == h
                    && s["plane_refinement"] == 2
                    && number(&s, "balance_w")?.abs() < 1e-7,
                "thermal sensitivity did not converge or balance",
            )?;
            for k in ["max_rise_k", "hotspot", "ok", "balance_w", "converged"] {
                row[k] = s[k].clone();
            }
            Ok(())
        })();
        if let Err(e) = check {
            row["error"] = json!(e);
        }
        rows.push(row);
    }
    let mut probe = json!({"case":idx,"nominal_k":nominal,"limit_k":limit,"after_access":digest(runs),
        "status":assess(&rows,limit),"mesh_qualified":false,"rows":rows});
    if b.n() == 4 && rows.len() == 3 {
        probe["grid_policy"] = json!("reference_plus_finest");
    }
    Ok(probe)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn signal_hotspot_can_only_nominate_a_power_contact_on_the_same_device() {
        let data = std::fs::read("output/composition-modules/corner/can/blocked.json").unwrap();
        let report: Value = serde_json::from_slice(&data).unwrap();
        let review = &report["review"];
        let b = Board::compile(
            parse(&review["candidate"]["board"]).unwrap(),
            &library().unwrap(),
        )
        .unwrap();
        let (idx, _) = peak(review).unwrap();
        let solved = &review["power"]["cases"][idx]["solved"];
        let mut condition = report["design"]["mixed_cases"]["cases"][idx]["conditions"].clone();
        let (pin, _, source) = hot(&b, &condition, solved).unwrap();
        assert!(!unlocked(&b, &source.net) && unlocked(&b, &pin.net));
        let owner = source.id.split_once('.').unwrap().0;
        assert_eq!(pin.id.split_once('.').unwrap().0, owner);
        for p in &b.pins {
            if p.id.split_once('.').unwrap().0 == owner && unlocked(&b, &p.net) {
                condition["watts"][&p.id] = json!(0);
            }
        }
        assert!(hot(&b, &condition, solved).is_err());
    }

    #[test]
    fn include_the_finest_supported_pitch_without_dropping_reference_samples() {
        for (width, height) in [
            (80000, 56000),
            (66000, 60000),
            (90000, 54000),
            (86000, 54000),
            (121000, 128000),
        ] {
            let size = Pt(width, height);
            let rows = screen_pitches(size, 4, 500);
            assert!(rows.starts_with(&pitches(size, 4, 500)) && rows.len() <= 3);
            assert_eq!(rows.iter().collect::<Set<_>>().len(), rows.len());
            let expected = (100..500).step_by(2).find(|&h| {
                width % h == 0
                    && height % h == 0
                    && i64::from(width) * i64::from(height) * 4 <= 300_000 * i64::from(h).pow(2)
            });
            assert_eq!(rows.iter().min().copied(), expected);
        }
        assert_eq!(screen_pitches(Pt(80000, 56000), 4, 500), [320, 400, 250]);
    }

    #[test]
    fn two_distinct_finer_meshes_within_solver_budget() {
        assert_eq!(pitches(Pt(90000, 54000), 4, 500), [300, 360]);
        assert!(pitches(Pt(120000, 120000), 4, 400).is_empty());
        for p in pitches(Pt(88000, 52000), 4, 500) {
            assert!(p < 500 && 88000 % p == 0 && 52000 % p == 0 && p % 2 == 0);
        }
    }
    #[test]
    fn recover_only_the_hottest_converged_failure_on_the_same_case() {
        let mut sample = json!({"status":"FAIL","case":2,"rows":[
            {"converged":true,"max_rise_k":31.2,"pitch_um":250},
            {"converged":true,"max_rise_k":32.5,"pitch_um":300},
            {"converged":false,"max_rise_k":34.5,"pitch_um":200}
        ]});
        assert_eq!(failed_grid(&sample, 2, 30.0).unwrap()["pitch_um"], 300);
        assert!(failed_grid(&sample, 1, 30.0).is_err());
        assert!(failed_grid(&sample, 2, 32.5).is_err());
        sample["status"] = json!("UNKNOWN");
        assert!(failed_grid(&sample, 2, 30.0).is_err());
    }

    #[test]
    fn order_operating_points_by_verdict_then_temperature() {
        let r = |i: usize, rise: f64, status: &str| json!({"case":i,"rows":[{"max_rise_k":rise}],"status":status});
        let a = vec![
            r(2, 16., "screened"),
            r(1, 17., "screened"),
            r(0, 16.3, "screened"),
        ];
        let complete = summarize(2, 3, a.clone()).unwrap();
        assert_eq!(complete["case"], 1);
        assert_eq!(complete["nominal_case"], 2);
        assert_eq!(complete["other_cases"].as_array().unwrap().len(), 2);
        assert!(summarize(2, 4, a.clone()).is_err());
        let mut unknown = a;
        unknown.push(r(3, 0., "UNKNOWN"));
        assert_eq!(
            summarize(2, 4, unknown.clone()).unwrap()["status"],
            "UNKNOWN"
        );
        unknown.push(r(4, 31., "FAIL"));
        assert_eq!(summarize(2, 6, unknown).unwrap()["case"], 4);
        assert_eq!(pitches(Pt(88000, 52000), 2, 500), [250, 400, 200]);
    }
    #[test]
    fn incomplete_screen_cannot_clear_a_limit() {
        let pass = json!({"ok":true,"max_rise_k":29.9});
        let fail = json!({"ok":false,"max_rise_k":30.1});
        assert_eq!(assess(&[], 30.), "UNKNOWN");
        assert_eq!(
            assess(&[pass.clone(), json!({"error":"budget"})], 30.),
            "UNKNOWN"
        );
        assert_eq!(assess(&[pass.clone(), fail], 30.), "FAIL");
        assert_eq!(assess(&[pass.clone(), pass], 30.), "screened");
    }
}
