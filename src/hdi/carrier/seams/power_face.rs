//! Optional pre-DFT widening on an unlocked common return. Leave every
//! existing centreline, declared main width, pad, barrel and plane in place.
use super::*;

const LIMIT: usize = 32;

fn issues(b: &Board, r: &Run) -> Option<Vec<(Kind, Kind, i32)>> {
    let mut out = vec![];
    for &id in &b.nets[&r.net] {
        let land = b.pins[id].land.as_ref()?;
        if !land.vip_um.is_empty() || land.chamfer_um.is_some() {
            return None;
        }
    }
    for l in [1, b.n()] {
        let all = features(b, r, l);
        if all.len() > 512 {
            return None;
        }
        for (j, y) in all.iter().enumerate() {
            let Kind::Trace(_) = y.1 else { continue };
            for x in &all[..j] {
                let gap = b.d.gap;
                if exposed(x.0, y.0, &all, gap)
                    || matches!(x.1, Kind::Trace(_)) && parallel_slot(x.0, y.0, &all, gap)
                {
                    let d = x.0.clearance(y.0).ceil() as i32;
                    if d > 0 {
                        out.push((x.1, y.1, d));
                    }
                    if out.len() > LIMIT {
                        return None;
                    }
                }
            }
        }
    }
    Some(out)
}

fn widening(old: i32, gap: i32, etch: i32, cap: i32) -> Option<i32> {
    let new = old + 2 * (gap + 2 * etch + 1);
    (gap > 0 && new <= cap).then_some(new)
}

// Complete a full-width U between two *existing* through vias. Check
// the far crossbar and its span, so a second unfilled slot isn't created.
fn crossbar(r: &Run, i: usize, j: usize, cap: i32, etch: i32) -> Option<Edge> {
    let (a, z, l) = r.lines[i];
    let (c, d, k) = r.lines[j];
    if k != l {
        return None;
    }
    for (x, p) in [(a, z), (z, a)] {
        for (y, q) in [(c, d), (d, c)] {
            if x == y
                || (x.0 != y.0 && x.1 != y.1)
                || (x.0 != p.0 && x.1 != p.1)
                || x.minus(p) != y.minus(q)
                || (x.0 == y.0) != (x.1 == p.1)
                || x == p
                || cap <= 2 * etch
                || x.d2(p) >= i64::from(cap - 2 * etch).pow(2)
                || ![x, y].iter().all(|&t| r.vias.iter().any(|v| v.at == t))
                || !r.lines.iter().enumerate().any(|(idx, &(u, v, h))| {
                    h == l
                        && ((p, q) == (u, v) || (p, q) == (v, u))
                        && !r.width_um.contains_key(&idx)
                })
            {
                continue;
            }
            let e = (x, y, l);
            if r.lines.iter().all(|&f| f.2 != l || simple_tree(&[e, f])) {
                return Some(e);
            }
        }
    }
    None
}

pub(in crate::hdi) fn repair(b: &Board, runs: &mut [Run], bypass: &Value) -> V {
    let before = hash(&json!(runs).to_string());
    let net = &b.d.ground;
    let idx = runs
        .iter()
        .position(|r| &r.net == net)
        .ok_or("missing return")?;
    let guard = |paths: &[Run]| {
        require(
            b.verify(paths)?.is_empty() && route::power_audit(b, paths)?["ok"] == true,
            "return connectivity or power",
        )?;
        fanout::check_bypass(b, paths, bypass).map(|_| ())
    };
    guard(runs)?;
    let supported = b.d.rules.power.is_some()
        && b.d.rules.width_um.contains_key(net)
        && b.d.probes.is_empty()
        && runs.iter().all(|r| r.probe.is_none())
        && !b.d.locked.contains(net)
        && b.d.coupled.is_empty()
        && b.d.pairs.is_empty()
        && b.d.planes.values().any(|k| k == net)
        && b.proc.buildup == 0
        && runs[idx].vias.iter().all(|v| {
            v.drill == Drill::Through
                && v.first == 1
                && v.last == b.n()
                && !v.filled
                && !v.vip
                && !v.capped
                && v.nfp.is_empty()
                && v.backdrill.is_none()
        });
    let Some(mut pending) = supported.then(|| issues(b, &runs[idx])).flatten() else {
        return Ok(
            json!({"before_sha256":before,"after_sha256":before,"edits":[],
            "held":"scope_or_budget","tried":0}),
        );
    };
    let cap = b.width(net);
    let mut tried = 0;
    let mut edits = vec![];
    let mut rejected = vec![];
    while !pending.is_empty() && tried < LIMIT {
        let mut accepted = false;
        'pair: for (x, y, gap) in pending.clone() {
            let r = &runs[idx];
            let mut options = vec![];
            for kind in [x, y] {
                if let Kind::Trace(i) = kind {
                    let (a, z, l) = r.lines[i];
                    let w = b.trace_width(r, i);
                    if let Some(width) = widening(w, gap, b.proc.etch, cap) {
                        options.push((a.d2(z), i, (a, z, l), Some(w), width));
                    }
                }
            }
            if options.is_empty()
                && let (Kind::Trace(i), Kind::Trace(j)) = (x, y)
                && b.trace_width(r, i) == cap
                && b.trace_width(r, j) == cap
                && let Some(edge) = crossbar(r, i, j, cap, b.proc.etch)
            {
                options.push((0, r.lines.len(), edge, None, cap));
            }
            options.sort_unstable();
            for (_, i, edge, from, width) in options {
                if tried == LIMIT {
                    break 'pair;
                }
                tried += 1;
                let mut alt = runs[idx].clone();
                if from.is_some() {
                    alt.width_um.insert(i, width);
                } else {
                    alt.lines.push(edge);
                }
                let next = issues(b, &alt);
                if let Some(next) = next
                    && next.len() < pending.len()
                {
                    let old = std::mem::replace(&mut runs[idx], alt);
                    if let Err(reason) = guard(runs) {
                        runs[idx] = old;
                        rejected.push(json!({"index":i,"reason":reason}));
                        continue;
                    }
                    edits.push(json!({"net":net,"index":i,"edge":edge,"from_um":from,
                        "width_um":width,"gap_ceil_um":gap,"before":pending.len(),"after":next.len()}));
                    pending = next;
                    accepted = true;
                    break 'pair;
                }
                rejected.push(json!({"index":i,"reason":"budget_or_no_improvement"}));
            }
        }
        if !accepted {
            break;
        }
    }
    Ok(
        json!({"edits":edits,"held":pending.len(),"tried":tried,"rejected":rejected,
        "before_sha256":before,"after_sha256":hash(&json!(runs).to_string())}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn positive_overlap_under_etch_cannot_exceed_the_main_width() {
        assert_eq!(widening(160, 37, 2, 244), Some(244));
        assert_eq!(widening(160, 37, 2, 242), None);
        assert_eq!(widening(160, 0, 1, 300), None);
    }
    #[test]
    fn bar_requires_two_anchors_and_solid_overlap_with_opposite_side() {
        let (a, b, c, d) = (Pt(0, 0), Pt(900, 0), Pt(0, 1100), Pt(900, 1100));
        let mut r = Run {
            lines: vec![(a, b, 1), (c, d, 1), (d, b, 1)],
            ..Run::default()
        };
        for at in [a, c] {
            assert!(crossbar(&r, 0, 1, 1000, 2).is_none());
            r.vias.push(Via {
                at,
                first: 1,
                last: 4,
                tool: 340,
                finished: 300,
                plate: 20,
                land: 600,
                anti: 900,
                drill: Drill::Through,
                filled: false,
                capped: false,
                vip: false,
                nfp: Set::new(),
                backdrill: None,
            });
        }
        assert_eq!(crossbar(&r, 0, 1, 1000, 2), Some((a, c, 1)));
        assert!(crossbar(&r, 0, 1, 904, 2).is_none());
        r.lines[2].2 = 4;
        assert!(crossbar(&r, 0, 1, 1000, 2).is_none());
        r.lines[2].2 = 1;
        r.lines.push((Pt(-50, 450), Pt(100, 450), 1));
        assert!(crossbar(&r, 0, 1, 1000, 2).is_none());
    }
}
