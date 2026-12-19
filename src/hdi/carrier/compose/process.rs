//! Search alternatives on a complete route, before probes and the cold power
//! review. Neither the surface survey nor the balance estimate is a CAM pass.
use super::*;
use crate::model::Shape;

pub(in crate::hdi) fn surface(b: &Board, runs: &[Run]) -> V {
    Ok(json!({"openings":survey(b,runs)?,"balance":copper_bridge::surface(b,runs)?}))
}

fn survey(b: &Board, runs: &[Run]) -> Res<Map<String, slot_guard::Openings>> {
    let w = route::replay(b, runs)?;
    let mut by_net = Map::new();
    for r in runs {
        let faults = slot_guard::survey(&w, &r.net)?;
        if !faults.clear() {
            by_net.insert(r.net.clone(), faults);
        }
    }
    Ok(by_net)
}

// A slot between a pad and a via can lie beyond the current stroke.
// Use the same bounded reach when finding edges and proposing legal widths.
fn spread_limit(b: &Board, net: &str, width: i32) -> i32 {
    if b.d.rules.width_um.contains_key(net)
        && let Some(limit) =
            b.d.rules
                .power
                .as_ref()
                .and_then(|p| p["spread_max_um"].as_i64())
        && let Ok(limit) = i32::try_from(limit)
    {
        return limit.max(width).min(width + 10 * b.d.gap);
    }
    width
}

fn near(r: &Run, b: &Board, i: usize, issues: &slot_guard::Openings) -> bool {
    let &(x, y, layer) = &r.lines[i];
    let width = r
        .width_um
        .get(&i)
        .copied()
        .unwrap_or_else(|| b.width(&r.net));
    let stroke = Shape::stroke(x, y, spread_limit(b, &r.net, width));
    issues
        .slits
        .iter()
        .chain(&issues.cavities)
        .any(|&(l, p)| layer == l && stroke.too_close(Shape::circle(p, 0), 2 * b.d.gap))
}

fn proposals(b: &Board, r: &Run, i: usize) -> Vec<Run> {
    let mut options = vec![];
    let (x, y, _) = r.lines[i];
    if pocket::movable(b, r, i) {
        for delta in 1..=8 {
            for side in 0..2 {
                if let Some(path) = pocket::offset(x, y, delta * b.d.gap / 4, side) {
                    options.push(pocket::edit(r, i, path));
                }
            }
        }
    }
    let width = r
        .width_um
        .get(&i)
        .copied()
        .unwrap_or_else(|| b.width(&r.net));
    for next in ((width + 50)..=spread_limit(b, &r.net, width)).step_by(50) {
        let mut trial = r.clone();
        trial.width_um.insert(i, next);
        options.push(trial);
    }
    options
}

// The full surface search has a shared trial limit. For competing nets
// discard proposals that cannot reach a witness or violate another net's
// clearance. These are search hints only. A survivor still needs the full
// survey, coverage of removed cavities, physical replay and link checks.
fn relevant(
    world: &World<'_>,
    prior: &Run,
    proposal: &Run,
    i: usize,
    wider: Option<(usize, Shape)>,
    issues: &slot_guard::Openings,
) -> bool {
    let b = world.b;
    let mut points = issues.slits.iter().chain(&issues.cavities);
    if let Some((layer, stroke)) = wider {
        return points.any(|&(l, pt)| layer == l && stroke.touches(Shape::circle(pt, 0)))
            && world.clear(&prior.net, stroke, layer);
    }
    let (a, z, layer) = prior.lines[i];
    let old = Shape::stroke(a, z, b.trace_width(prior, i));
    points.any(|&(l, pt)| layer == l && old.too_close(Shape::circle(pt, 0), 2 * b.d.gap))
        && proposal.lines.iter().enumerate().all(|(j, &(p, q, l))| {
            prior.lines.get(j) == Some(&(p, q, l))
                && b.trace_width(prior, j) == b.trace_width(proposal, j)
                || world.clear(
                    &prior.net,
                    Shape::stroke(p, q, b.trace_width(proposal, j)),
                    l,
                )
        })
}

pub(super) fn apply(b: &Board, runs: &mut Vec<Run>, links: &Value) -> V {
    pocket::safe(b, runs, links)?;
    require(
        (b.n() == 4 || (b.n() == 2 && board::two_layer::accepts(b.d.through_um)))
            && b.d.probes.is_empty()
            && b.d.coupled.is_empty()
            && b.d.pairs.is_empty()
            && b.d.locked.is_empty()
            && runs.iter().all(|r| r.probe.is_none()),
        "surface candidate scope",
    )?;
    let initial = survey(b, runs)?;
    let mut edits = vec![];
    let focus = b.n() == 2 && initial.len() > 1;
    let mut screened = 0;
    let mut tried = 0;
    for idx in 0..runs.len() {
        let name = runs[idx].net.clone();
        if !initial.contains_key(&name)
            || ["OSCIN", "OSCOUT"].contains(&name.as_str())
            || b.d.locked.contains(&name)
        {
            continue;
        }
        'next: loop {
            let prior = &runs[idx];
            let world = route::replay(b, runs)?;
            let issues = slot_guard::survey(&world, &name)?;
            if issues.clear() {
                break;
            }
            // Only spend the remaining trial budget on joint movement
            // after the existing single-stroke proposals are exhausted.
            for generate in [proposals, seams::repair::signal_bends] {
                for i in 0..prior.lines.len() {
                    if !near(prior, b, i, &issues) {
                        continue;
                    }
                    let mut options = generate(b, prior, i);
                    // Small offsets can leave an enclosed sliver beside the
                    // same barrel. Try larger excursions first for signals,
                    // keeping the original clearance and full replay checks.
                    if !issues.cavities.is_empty() && !b.d.rules.width_um.contains_key(&name) {
                        options.reverse();
                    }
                    for proposal in options {
                        if tried >= 384 || screened >= 6_000 {
                            break 'next;
                        }
                        let wider = (proposal.lines == prior.lines).then(|| {
                            let (a, z, layer) = proposal.lines[i];
                            (layer, Shape::stroke(a, z, proposal.width_um[&i]))
                        });
                        if focus {
                            screened += 1;
                            if !relevant(&world, prior, &proposal, i, wider, &issues) {
                                continue;
                            }
                        }
                        tried += 1;
                        let mut trial = runs.clone();
                        trial[idx] = proposal;
                        if let Ok(w) = route::replay(b, &trial)
                            && let Ok(after) = slot_guard::survey(&w, &name)
                            && after.improves(&issues)
                            && wider.is_none_or(|(layer, stroke)| {
                                after.fills_removed(&issues, layer, stroke)
                            })
                            && pocket::safe(b, &trial, links).is_ok()
                        {
                            edits.push(json!({"net":name,"edge":i,"after":after}));
                            *runs = trial;
                            continue 'next;
                        }
                    }
                }
            }
            break;
        }
    }
    let balance = if b.n() == 4 {
        copper_bridge::balance_power(b, runs, links)?
    } else {
        // No inner return plane. Do not add plane-dependent balancing bridges.
        json!({"changed":false,"after":copper_bridge::surface(b,runs)?})
    };
    pocket::safe(b, runs, links)?;
    let after = survey(b, runs)?;
    for (net, opening) in &after {
        require(
            initial
                .get(net)
                .is_some_and(|old| old == opening || opening.improves(old)),
            "surface regression",
        )?;
    }
    let mut report = json!({"before":initial,"after":after,"scope":"Pre-probe surface estimates. Repeat CAM, DFT and load checks on final copper.","edits":edits,"tried":tried,"balance":balance});
    if focus {
        report["screened"] = json!(screened);
    }
    Ok(report)
}
