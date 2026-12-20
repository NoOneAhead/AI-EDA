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

// A long rail may have clearance at the slit but not at the other end.
// Preserve the entire centreline and the original width on the far leg.
// Only try these after the existing single-edge and bend alternatives.
fn widen_ends(b: &Board, r: &Run, i: usize) -> Vec<Run> {
    let (a, z, layer) = r.lines[i];
    let old = b.trace_width(r, i);
    let limit = spread_limit(b, &r.net, old);
    if b.n() != 2 || limit <= old || (a.0 != z.0 && a.1 != z.1) {
        return vec![];
    }
    let mut options = Vec::new();
    for steps in [2, 4, 8] {
        let span = steps * b.d.gap;
        if a.taxicab(z) <= span + b.d.gap {
            continue;
        }
        for (near, far) in [(a, z), (z, a)] {
            let cut = near.plus(Pt(
                (far.0 - near.0).signum() * span,
                (far.1 - near.1).signum() * span,
            ));
            let mut split = r.clone();
            split.lines[i] = (near, cut, layer);
            if let Some(&width) = r.width_um.get(&i) {
                split.width_um.insert(split.lines.len(), width);
            }
            split.lines.push((cut, far, layer));
            for width in ((old + 50)..=limit).step_by(50) {
                split.width_um.insert(i, width);
                options.push(split.clone());
            }
        }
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
    refine(b, runs, links, false)
}

/// The generic assembly path has no carrier clock pair. Only refine the
/// return net after a ground bridge has enabled its width allowance.
pub(in crate::hdi) fn ground(b: &Board, runs: &mut Vec<Run>, links: &Value) -> V {
    require(
        b.n() == 4 && b.d.rules.power.is_some() && b.d.planes.values().any(|n| n == &b.d.ground),
        "ground refinement requires a plane",
    )?;
    refine(b, runs, links, true)
}

fn refine(b: &Board, runs: &mut Vec<Run>, links: &Value, ground_only: bool) -> V {
    let guard = |r: &[Run]| {
        if !ground_only {
            return pocket::safe(b, r, links);
        }
        require(
            b.verify(r)?.is_empty() && route::power_audit(b, r)?["ok"] == true,
            "ground refinement DRC or power",
        )?;
        if !links.as_array().is_some_and(Vec::is_empty) {
            fanout::check_bypass(b, r, links)?;
        }
        Ok(())
    };
    guard(runs)?;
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
            || (ground_only && name != b.d.ground)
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
            for generate in [
                proposals,
                seams::repair::signal_bends,
                widen_ends,
                seams::repair::signal_entries,
            ] {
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
                        let wider = proposal
                            .width_um
                            .get(&i)
                            .filter(|&&width| width > b.trace_width(prior, i))
                            .map(|&width| {
                                let (a, z, layer) = proposal.lines[i];
                                (layer, Shape::stroke(a, z, width))
                            });
                        let split = wider.is_some() && proposal.lines.len() > prior.lines.len();
                        if focus || split {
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
                            && guard(&trial).is_ok()
                        {
                            let mut edit = json!({"net":name,"edge":i,"after":after});
                            if split {
                                edit["widened_end"] = json!({"line":trial[idx].lines[i],"width_um":trial[idx].width_um[&i]});
                            }
                            edits.push(edit);
                            *runs = trial;
                            continue 'next;
                        }
                    }
                }
            }
            let merged = seams::share(b, prior, &issues)
                .into_iter()
                .chain(seams::plane_taps(b, prior, &issues))
                .map(|(q, a, z)| (q, a, z, false));
            let moved = std::iter::once_with(|| seams::repair::stand_off(b, prior, &issues))
                .flatten()
                .map(|(q, a, z)| (q, a, z, true));
            for (proposal, removed, kept, shifted) in merged.chain(moved) {
                if tried >= 384 || screened >= 6_000 {
                    break 'next;
                }
                let mut trial = runs.clone();
                let mut neighbor = None;
                if shifted {
                    screened += 1;
                    if let Some((j, alt)) = seams::repair::make_room(b, runs, &proposal, kept) {
                        neighbor = Some(j);
                        trial[j] = alt;
                    }
                }
                tried += 1;
                trial[idx] = proposal;
                if let Ok(w) = route::replay(b, &trial)
                    && let Ok(after) = slot_guard::survey(&w, &name)
                    && after.improves(&issues)
                    && neighbor.is_none_or(|i: usize| {
                        slot_guard::survey(&w, &trial[i].net).is_ok_and(|m| m.clear())
                    })
                    && guard(&trial).is_ok()
                {
                    edits.push(if shifted {
                        json!({"net":name,"moved_via":removed,"to":kept,"offset_net":neighbor.map(|j|&trial[j].net),"after":after})
                    } else if trial[idx].vias.len() == prior.vias.len() {
                        json!({"net":name,"moved_via":removed,"to":kept,"after":after})
                    } else {
                        json!({"net":name,"removed_via":removed,"shared_via":kept,"after":after})
                    });
                    *runs = trial;
                    continue 'next;
                }
            }
            break;
        }
    }
    let balance = if !ground_only && b.n() == 4 {
        copper_bridge::balance_power(b, runs, links)?
    } else {
        // No inner plane, or an earlier search has already installed the bridge.
        json!({"changed":false,"after":copper_bridge::surface(b,runs)?})
    };
    guard(runs)?;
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
    if focus || screened > 0 {
        report["screened"] = json!(screened);
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn repair_oblique_landing_after_branch_negotiation() {
        let data =
            std::fs::read("output/composition-modules/dual-spi/reconnect/six/package/source.json")
                .unwrap();
        let d: Value = serde_json::from_slice(&data).unwrap();
        let raw = &d["solution"];
        let b = Board::compile(parse(&raw["board"]).unwrap(), &library().unwrap()).unwrap();
        let mut runs: Vec<Run> = parse(&raw["routes"]).unwrap();
        let before = survey(&b, &runs).unwrap();
        assert!(!before.is_empty());
        let res = apply(&b, &mut runs, &d["bypass"]).unwrap();
        assert_eq!(res["after"], json!({}));
        assert!(res["edits"].as_array().is_some_and(|rows| !rows.is_empty()));
        assert!(survey(&b, &runs).unwrap().is_empty());
    }

    #[test]
    fn move_plane_via_along_the_only_incident_leg_before_balancing() {
        let data =
            std::fs::read("output/composition-modules/dual-spi/initial/four/package/source.json")
                .unwrap();
        let d: Value = serde_json::from_slice(&data).unwrap();
        let raw = &d["solution"];
        let b = Board::compile(parse(&raw["board"]).unwrap(), &library().unwrap()).unwrap();
        let mut runs: Vec<Run> = parse(&raw["routes"]).unwrap();
        let before = survey(&b, &runs).unwrap();
        let wire = runs.iter().find(|r| r.net == b.d.ground).unwrap();
        let issues = &before[&b.d.ground];
        let mut fixed = wire.clone();
        fixed.probe = Some((wire.vias[0].at, 1));
        assert!(seams::plane_taps(&b, &fixed, issues).is_empty());
        let trials = seams::plane_taps(&b, wire, issues);
        assert!(!trials.is_empty());
        let n = wire.vias.len();
        let res = apply(&b, &mut runs, &d["bypass"]).unwrap();
        assert!(
            res["edits"]
                .as_array()
                .unwrap()
                .iter()
                .any(|v| v.get("moved_via").is_some())
        );
        assert_eq!(
            runs.iter()
                .find(|r| r.net == b.d.ground)
                .unwrap()
                .vias
                .len(),
            n
        );
        assert!(survey(&b, &runs).unwrap().is_empty());
        assert_eq!(res["balance"]["after"]["all_within_15"], true);
    }

    #[test]
    fn split_rail_repairs_a_slit_without_moving_the_centreline() {
        let data = std::fs::read("output/composition-modules/corner/can/blocked.json").unwrap();
        let report: Value = serde_json::from_slice(&data).unwrap();
        let d = &report["design"];
        let b =
            Board::compile(parse(&d["solution"]["board"]).unwrap(), &library().unwrap()).unwrap();
        let mut runs: Vec<Run> = parse(&d["solution"]["routes"]).unwrap();
        let before = runs.clone();
        let changes = apply(&b, &mut runs, &d["bypass"]).unwrap();
        assert_eq!(changes["after"], json!({}));
        let edit = &changes["edits"][0];
        assert!(edit["widened_end"].is_object());
        let idx = before.iter().position(|r| r.net == edit["net"]).unwrap();
        let i: usize = parse(&edit["edge"]).unwrap();
        let (a, z, layer) = before[idx].lines[i];
        let (near, cut, l) = runs[idx].lines[i];
        let &(tail, far, side) = runs[idx].lines.last().unwrap();
        assert_eq!((layer, cut, layer), (l, tail, side));
        assert!(matches!((near, far), ends if ends == (a, z) || ends == (z, a)));
        assert_eq!(near.taxicab(cut) + cut.taxicab(far), a.taxicab(z));
        assert!(b.trace_width(&runs[idx], i) > b.trace_width(&before[idx], i));
        assert_eq!(
            b.trace_width(&runs[idx], runs[idx].lines.len() - 1),
            b.trace_width(&before[idx], i)
        );
        assert!(
            runs.iter()
                .zip(&before)
                .enumerate()
                .all(|(j, (x, y))| j == idx || x == y)
        );
    }

    #[test]
    fn move_signal_via_away_from_same_net_pad_keeps_two_connected_arms() {
        let data =
            std::fs::read("output/composition-modules/series/before/second/package/source.json")
                .unwrap();
        let d: Value = serde_json::from_slice(&data).unwrap();
        let src = &d["solution"];
        let b = Board::compile(parse(&src["board"]).unwrap(), &library().unwrap()).unwrap();
        let mut runs: Vec<Run> = parse(&src["routes"]).unwrap();
        let original = runs.clone();
        let (index, r) = original
            .iter()
            .enumerate()
            .find(|(_, r)| r.net == "RX")
            .unwrap();
        let first = survey(&b, &runs).unwrap();
        let issue = &first[&r.net];
        assert!(!issue.slits.is_empty());
        let mut fixed = r.clone();
        fixed.probe = Some((fixed.vias[0].at, 1));
        assert!(seams::repair::stand_off(&b, &fixed, issue).is_empty());
        let moves = seams::repair::stand_off(&b, r, issue);
        assert!(!moves.is_empty());
        let report = apply(&b, &mut runs, &d["bypass"]).unwrap();
        assert!(report["after"].as_object().unwrap().is_empty(), "{report}");
        let edit = &report["edits"][0];
        let a: Pt = parse(&edit["moved_via"]).unwrap();
        let z: Pt = parse(&edit["to"]).unwrap();
        assert_ne!(a, z);
        assert_eq!(edit["net"], r.net);
        assert!(moves.contains(&(runs[index].clone(), a, z)));
        assert_eq!(runs[index].vias.len(), r.vias.len());
        let other = edit["offset_net"].as_str().unwrap();
        let j = original.iter().position(|v| v.net == other).unwrap();
        assert_ne!(index, j);
        assert!(runs[j] != original[j]);
        assert!(runs[j].vias == original[j].vias);
        assert!(
            runs.iter()
                .zip(&original)
                .enumerate()
                .all(|(i, (a, b))| i == index || i == j || a == b)
        );
        assert!(b.verify(&runs).unwrap().is_empty());
    }
}
