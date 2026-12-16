//! Trace-local repairs for routed power branches. No translation of terminals,
//! holes or the trunk. The independent CAM review operates on the final union.
use super::*;

const LIMIT: usize = 32;

fn expand(b: &Board, r: &Run, i: usize, extra: i32, reason: &str) -> Option<(Run, Value)> {
    let old = b.trace_width(r, i);
    let cap = b.width(&r.net);
    let new = old + 2 * (extra + 2 * b.proc.etch + 1);
    if extra <= 0 || extra > b.d.gap || new >= cap {
        return None;
    }
    let mut trial = r.clone();
    trial.width_um.insert(i, new);
    Some((
        trial,
        json!({"kind":reason,"index":i,"edge":r.lines[i],
                        "from_um":old,"to_um":new,"radial_um":extra}),
    ))
}

// A wider trace may encroach on the opposite capacitor land. Try sliding
// the whole stem closer to its own pad. Preserve every incidence, including
// coincident branches. Forbid changes to trunk, vertical or locked contacts.
fn slide(b: &Board, r: &Run, i: usize, pad: Shape, radial: i32) -> Option<(Run, Value)> {
    let (a, z, l) = r.lines[i];
    let sign = |x, lo, hi| {
        if x < lo {
            1
        } else if x > hi {
            -1
        } else {
            0
        }
    };
    let dist = radial + 2 * b.proc.etch + 1;
    let delta = if a.0 == z.0 {
        Pt(sign(a.0, pad.lo.0, pad.hi.0) * dist, 0)
    } else if a.1 == z.1 {
        Pt(0, sign(a.1, pad.lo.1, pad.hi.1) * dist)
    } else {
        return None;
    };
    if delta == Pt(0, 0) || radial < 1 || radial > b.d.gap {
        return None;
    }
    let mut trial = r.clone();
    let mut changed = vec![i];
    for end in [a, z] {
        if r.vias.iter().any(|v| v.at == end) || b.nets[&r.net].iter().any(|&k| b.pins[k].at == end)
        {
            return None;
        }
        let next = end.plus(delta);
        let mut count = 0;
        for (j, &(u, v, k)) in r.lines.iter().enumerate() {
            if k != l || i == j {
                continue;
            }
            let Some(other) = opposite((u, v, k), end) else {
                if Shape::stroke(u, v, 0).touches(Shape::circle(end, 0)) {
                    return None;
                }
                continue;
            };
            let x = end.minus(other);
            let y = next.minus(other);
            if b.trace_width(r, j) >= b.width(&r.net)
                || changed.contains(&j)
                || x.0 * delta.1 != x.1 * delta.0
                || (x.0.signum(), x.1.signum()) != (y.0.signum(), y.1.signum())
            {
                return None;
            }
            set_end(&mut trial.lines[j], end, next);
            changed.push(j);
            count += 1;
        }
        if count == 0 {
            return None;
        }
        set_end(&mut trial.lines[i], end, next);
    }
    // A net can remain connected through a second feed after losing a
    // branch. Preserve every original copper overlap on all moved legs,
    // including unsplit tees and offset via lands along the stem.
    let old = features(b, r, l);
    let new = features(b, &trial, l);
    for &j in &changed {
        let before = Shape::stroke(r.lines[j].0, r.lines[j].1, b.trace_width(r, j));
        let after = Shape::stroke(trial.lines[j].0, trial.lines[j].1, b.trace_width(r, j));
        if old
            .iter()
            .zip(&new)
            .any(|(x, y)| x.1 != Kind::Trace(j) && before.touches(x.0) && !after.touches(y.0))
        {
            return None;
        }
    }
    Some((
        trial,
        json!({"kind":"slide","index":i,"ids":changed,"edge":r.lines[i],
        "delta_um":delta,"radial_um":radial}),
    ))
}

// Cell centres can underestimate the distance to the triangular tip.
// Intersect the actual 45-degree copper boundary with the pad side,
// accepting only intersections adjacent to an observed enclosed cell.
fn tip(pad: Shape, diag: Shape, stem: Shape, cell: &[Pt], sample: i32) -> Option<i32> {
    let orient = |Pt(x, y): Pt| {
        if stem.lo.1 == stem.hi.1 {
            Pt(x, y)
        } else {
            Pt(y, x)
        }
    };
    let Pt(a, y) = orient(stem.lo);
    let Pt(z, _) = orient(stem.hi);
    let Pt(x0, y0) = orient(diag.ends().0);
    let Pt(x1, y1) = orient(diag.ends().1);
    let Pt(left, low) = orient(pad.lo);
    let Pt(right, high) = orient(pad.hi);
    let slope = f64::from(diag.diagonal);
    let mut found = None;
    for x in [left, right] {
        if x < a || x > z {
            continue;
        }
        for side in [-1., 1.] {
            let v = f64::from(y0)
                + slope * f64::from(x - x0)
                + side * f64::from(diag.radius) * std::f64::consts::SQRT_2;
            let t = (f64::from(x - x0) * f64::from(x1 - x0)
                + (v - f64::from(y0)) * f64::from(y1 - y0))
                / (f64::from(x1 - x0).powi(2) + f64::from(y1 - y0).powi(2));
            let depth = (v - f64::from(y)).abs() - f64::from(stem.radius);
            if !(0.0..=1.0).contains(&t) || v < f64::from(low) || v > f64::from(high) || depth <= 0.
            {
                continue;
            }
            if cell.iter().any(|&p| {
                let Pt(u, w) = orient(p);
                (x - u).abs() <= 12 && (v - f64::from(w)).abs() <= 12.
            }) && depth.ceil() as i32 >= sample
            {
                found = Some(found.unwrap_or(0).max(depth.ceil() as i32));
            }
        }
    }
    found
}

// A narrow branch runs parallel to a rectangular land, often with a
// perpendicular connection at one end. Cover the whole common interval.
fn lands(b: &Board, r: &Run, all: &[Feature], out: &mut Vec<(Run, Value)>) {
    let shapes: Vec<_> = all.iter().map(|x| x.0).collect();
    for &Feature(line, k) in all {
        let Kind::Trace(i) = k else { continue };
        if b.trace_width(r, i) >= b.width(&r.net) {
            continue;
        }
        for &Feature(pad, label) in all {
            if label != Kind::Pin || pad.radius != 0 || !pad.too_close(line, b.d.gap) {
                continue;
            }
            if fill::parallel_slot(line, pad, &shapes, b.d.gap).is_some() {
                let amount = pad.clearance(line).ceil() as i32;
                out.extend(slide(b, r, i, pad, amount));
                out.extend(expand(b, r, i, amount, "land"));
                out.truncate(LIMIT);
                if out.len() >= LIMIT {
                    return;
                }
            }
        }
    }
    // A diagonal can kiss the side of a narrow stem and a rectangular land.
    // Only test mutually touching triples. Require cells outside *every*
    // neighbouring feature, not just the three producing the candidate.
    let mut probes = 0;
    for &Feature(diag, _) in all
        .iter()
        .filter(|x| matches!(x.1, Kind::Trace(_)) && x.0.diagonal != 0)
    {
        for &Feature(pad, label) in all {
            if label != Kind::Pin || pad.radius != 0 || !diag.touches(pad) {
                continue;
            }
            for &Feature(stem, item) in all {
                let Kind::Trace(i) = item else { continue };
                if stem.diagonal != 0
                    || b.trace_width(r, i) >= b.width(&r.net)
                    || !stem.touches(pad)
                    || !stem.touches(diag)
                {
                    continue;
                }
                probes += 1;
                if probes > 64 || out.len() >= LIMIT {
                    return;
                }
                let Ok(cells) = pocket::diagonal::sealed(&[pad, diag, stem]) else {
                    continue;
                };
                for cell in cells {
                    let Some(sample) = cell
                        .iter()
                        .copied()
                        .filter_map(|p| {
                            let dot = Shape::circle(p, 0);
                            if shapes.iter().any(|s| s.touches(dot)) {
                                return None;
                            }
                            Some(stem.clearance(dot).ceil() as i32)
                        })
                        .max()
                    else {
                        continue;
                    };
                    if let Some(need) = tip(pad, diag, stem, &cell, sample)
                        && let Some(change) = expand(b, r, i, need, "pocket")
                    {
                        out.push(change);
                    }
                }
            }
        }
    }
}

// Split both legs where necessary to make the centreline graph explicit.
// The link covers the slit between two through-via ends. A longer slot
// remains unsupported unless one link also overlaps its opposite boundary.
fn strap(b: &Board, r: &Run, i: usize, j: usize) -> Option<(Run, Value)> {
    let (a, z, l) = r.lines[i];
    let (c, d, k) = r.lines[j];
    let w = b.width(&r.net);
    if k != l || r.width_um.contains_key(&i) || r.width_um.contains_key(&j) {
        return None;
    }
    for (x, p) in [(a, z), (z, a)] {
        for (y, q) in [(c, d), (d, c)] {
            let delta = p.minus(x);
            let second = q.minus(y);
            if x == y
                || (x.0 != y.0 && x.1 != y.1)
                || ((x.0 == y.0) != (delta.1 == 0 && second.1 == 0))
                || (x.0 != y.0 && (delta.0 != 0 || second.0 != 0))
                || (delta.0.signum(), delta.1.signum()) != (second.0.signum(), second.1.signum())
                || ![x, y].iter().all(|&t| r.vias.iter().any(|v| v.at == t))
            {
                continue;
            }
            let overlap = x.taxicab(p).min(y.taxicab(q));
            let reach = w / 2 - 2 * b.proc.etch - 1;
            let gap = x.taxicab(y) - w;
            if !(1..b.d.gap).contains(&gap) || reach <= 0 || overlap < 2 || overlap > w + reach {
                continue;
            }
            let advance = if overlap <= reach {
                0
            } else {
                (overlap / 3).min(reach)
            };
            let offset = Pt(advance * delta.0.signum(), advance * delta.1.signum());
            let first = x.plus(offset);
            let last = y.plus(offset);
            let mut trial = r.clone();
            if advance > 0 {
                for (m, end, t) in [(i, x, first), (j, y, last)] {
                    set_end(&mut trial.lines[m], end, t);
                    trial.lines.push((end, t, l));
                }
            }
            trial.lines.push((first, last, l));
            return Some((
                trial,
                json!({"kind":"strap","ids":[i,j],"was":[r.lines[i],r.lines[j]],
            "start":r.lines.len(),"advance_um":advance,"gap_um":gap,"edge":[first,last,l]}),
            ));
        }
    }
    None
}

fn choices(b: &Board, r: &Run) -> Vec<(Run, Value)> {
    let mut out = vec![];
    for l in [1, b.n()] {
        let all = features(b, r, l);
        if all.len() > 512 {
            continue;
        }
        lands(b, r, &all, &mut out);
        for (at, &Feature(x, k)) in all.iter().enumerate() {
            let Kind::Trace(i) = k else {
                continue;
            };
            for &Feature(y, m) in &all[..at] {
                if out.len() >= LIMIT {
                    return out;
                }
                if let Kind::Trace(j) = m
                    && parallel_slot(x, y, &all, b.d.gap)
                    && let Some(change) = strap(b, r, i, j)
                {
                    out.push(change);
                }
            }
        }
    }
    out
}

pub(in crate::hdi) fn repair(b: &Board, runs: &mut [Run], rules: &Value) -> V {
    let guard = |p: &[Run]| -> Res<()> {
        require(
            b.verify(p)?.is_empty() && route::power_audit(b, p)?["ok"] == true,
            "power joint DRC or trunk",
        )?;
        fanout::check_bypass(b, p, rules).map(|_| ())
    };
    guard(runs)?;
    let before = hash(&json!(runs).to_string());
    let mut accepted = vec![];
    let mut rejected = vec![];
    require(
        b.d.rules.power.is_some()
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && b.d.probes.is_empty()
            && b.proc.buildup == 0,
        "power joint scope",
    )?;
    for idx in 0..runs.len() {
        let n = runs[idx].net.clone();
        if !b.d.rules.width_um.contains_key(&n)
            || b.d.locked.contains(&n)
            || b.d.rules.clearance.contains_key(&n)
            || runs[idx].probe.is_some()
            || runs[idx].vias.iter().any(|v| {
                v.drill != Drill::Through
                    || v.vip
                    || v.filled
                    || v.capped
                    || !v.nfp.is_empty()
                    || v.backdrill.is_some()
            })
        {
            continue;
        }
        let mut todo = choices(b, &runs[idx]);
        'next: while !todo.is_empty() && accepted.len() + rejected.len() < LIMIT {
            let count = todo.len();
            for (trial, mut entry) in todo {
                if accepted.len() + rejected.len() >= LIMIT {
                    break;
                }
                entry["net"] = json!(n);
                let pending = choices(b, &trial);
                if pending.len() >= count {
                    entry["error"] = json!("no reduction");
                    rejected.push(entry);
                    continue;
                }
                let old = std::mem::replace(&mut runs[idx], trial);
                if let Err(e) = guard(runs) {
                    runs[idx] = old;
                    entry["error"] = json!(e);
                    rejected.push(entry);
                    continue;
                }
                entry["before"] = json!(count);
                entry["after"] = json!(pending.len());
                accepted.push(entry);
                todo = pending;
                continue 'next;
            }
            break;
        }
    }
    Ok(
        json!({"before_sha256":before,"after_sha256":hash(&json!(runs).to_string()),"edits":accepted,
     "rejected":rejected,"limit":LIMIT,"scope":"Pre-probe power branch proposals only. Require independent CAM and electrical review."}),
    )
}

#[cfg(test)]
mod tests;
