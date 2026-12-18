//! Match the intersection of all measured skew windows on a late signal.
//! A change of stop layer can over-correct flight length. Price the barrel
//! change and a delay cell together, straightening at most one untimed trace.
use super::*;
use crate::hdi::board::RouteChecks;

fn ordinary(b: &Board, r: &Run) -> bool {
    b.nets[&r.net].len() == 2
        && b.nets[&r.net].iter().all(|&i| !fixed(&b.pins[i]))
        && b.plane(&r.net).is_none()
        && r.width_um.is_empty()
        && r.probe.is_none()
        && b.width(&r.net) == b.d.line
        && r.vias.iter().all(|v| *v == b.via(v.at, None))
}

// A consecutive dogleg can be replaced by a single axial segment. Keep
// bends at either end, reject jumps between disjoint pieces or over a via.
fn shortcut(r: &Run, start: usize, end: usize) -> Option<Run> {
    let span = r.lines.get(start..=end)?;
    let &(a, _, l) = span.first()?;
    let &(_, z, _) = span.last()?;
    if a == z
        || (a.0 != z.0 && a.1 != z.1)
        || !span
            .windows(2)
            .all(|p| p[0].1 == p[1].0 && p[0].2 == p[1].2 && !r.vias.iter().any(|v| v.at == p[0].1))
    {
        return None;
    }
    let mut trial = r.clone();
    trial.lines.splice(start..=end, [(a, z, l)]);
    (trial.length() < r.length()).then_some(trial)
}

fn release(
    b: &Board,
    m: &mut Meter,
    runs: &[Run],
    goals: &domains::Goals,
    index: usize,
    moved: &Run,
    section: &[usize],
) -> Option<(usize, Run)> {
    let layer = moved.lines[section[0]].2;
    let mut change = None;
    for (j, r) in runs.iter().enumerate() {
        if index == j {
            continue;
        }
        let guard = b.spacing(&r.net).max(b.spacing(&moved.net));
        let mut hits = r.lines.iter().enumerate().filter_map(|(i, &(p, q, l))| {
            (l == layer
                && section.iter().any(|&t| {
                    let (a, z, _) = moved.lines[t];
                    Shape::stroke(a, z, b.d.line)
                        .too_close(Shape::stroke(p, q, b.width(&r.net)), guard)
                }))
            .then_some(i)
        });
        let Some(start) = hits.next() else { continue };
        if change.is_some()
            || goals.required.contains(&r.net)
            || goals.protected.contains(&r.net)
            || !ordinary(b, r)
            || m.left(&r.net) == 0
        {
            return None;
        }
        let end = hits.next_back().unwrap_or(start);
        // Allow the two shoulders of an obstructing plateau.
        for (left, right) in [(0, 0), (1, 1), (0, 1), (1, 0)] {
            let Some(first) = start.checked_sub(left) else {
                continue;
            };
            if let Some(flat) = shortcut(r, first, end + right) {
                m.spend(&r.net, 1);
                change = Some((j, flat));
                break;
            }
        }
        change.as_ref()?;
    }
    change
}

fn window(b: &Board, runs: &[Run], k: &str) -> Option<(i64, i64)> {
    let (mut lo, mut hi) = (0i64, i64::MAX);
    for (a, z, t) in &b.d.pairs {
        let peer = if a == k {
            z
        } else if z == k {
            a
        } else {
            continue;
        };
        let Some(r) = runs.iter().find(|p| &p.net == peer) else {
            continue;
        };
        let length = b.flight_length(r).ok()?;
        lo = lo.max((length - f64::from(*t)).ceil() as i64);
        hi = hi.min((length + f64::from(*t)).floor() as i64);
    }
    (lo <= hi && hi != i64::MAX).then_some((lo, hi))
}

pub(in super::super) fn relieve(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &domains::Goals,
    history: &mut Vec<Value>,
) -> Res<()> {
    if open.is_empty() || m.work == m.cap {
        return Ok(());
    }
    let mut before = RouteChecks::default();
    require(
        b.verify_observed(runs, Some(&mut before))? == *open,
        "stale timing relief",
    )?;
    let mut late = Map::<_, usize>::new();
    for &(edge, _) in &before.failed {
        let (a, z, _) = &b.d.pairs[edge];
        for k in [a, z] {
            if !b.d.coupled.iter().any(|c| c.nets.contains(k)) {
                *late.entry(k.clone()).or_default() += 1;
            }
        }
    }
    let mut order = late
        .into_iter()
        .map(|(k, n)| (Reverse(n), k))
        .collect::<Vec<_>>();
    order.sort();
    for (_, k) in order {
        let Some(i) = runs.iter().position(|r| r.net == k) else {
            continue;
        };
        let orig = &runs[i];
        if !ordinary(b, orig) || m.left(&k) == 0 || before.disconnected.contains(&k) {
            continue;
        }
        let Some((lo, hi)) = window(b, runs, &k) else {
            continue;
        };
        let prev = b.flight(orig)?;
        if prev.total() <= hi as f64 {
            continue;
        }
        let initial = m.work;
        let old = m.spent.clone();
        let holes = orig.vias.iter().map(|v| v.at).collect();
        let mut chains = balance::sections(&orig.lines, &holes);
        chains.sort_by_key(Vec::len);
        let mut accepted = None;
        'attempt: for section in chains {
            let from = orig.lines[section[0]].2;
            for l in 1..=b.n() {
                if l == from
                    || b.d.planes.contains_key(&l)
                    || m.layers.as_ref().is_some_and(|s| !s.contains(&l))
                    || section.len() > m.left(&k)
                {
                    continue;
                }
                m.spend(&k, section.len());
                let mut candidate = orig.clone();
                for &slot in &section {
                    candidate.lines[slot].2 = l
                }
                let Ok(short) = b.flight_length(&candidate) else {
                    continue;
                };
                if short > hi as f64 {
                    continue;
                }
                let Some((j, flat)) = release(b, m, runs, goals, i, &candidate, &section) else {
                    continue;
                };
                let mut w = World::new(b)?;
                for (id, r) in runs.iter().enumerate() {
                    if id != i && id != j {
                        w.insert(r)?
                    }
                }
                if w.insert(&flat).is_err()
                    || !section.iter().all(|&slot| {
                        let (a, z, _) = candidate.lines[slot];
                        w.clear(&k, Shape::stroke(a, z, b.d.line), l)
                    })
                {
                    continue;
                }
                if short < lo as f64 {
                    let aim = lo + (hi - lo) / 2;
                    let Some(grown) =
                        tune::one(&w, &candidate, m, aim - short.round() as i64, aim - lo)
                    else {
                        continue;
                    };
                    candidate = grown;
                }
                let Ok(next) = b.flight(&candidate) else {
                    continue;
                };
                let mut trial = runs.clone();
                trial[i] = candidate;
                trial[j] = flat;
                let mut check = RouteChecks::default();
                if let Ok(left) = b.verify_observed(&trial, Some(&mut check))
                    && !left.contains(&k)
                    && strict_gain(open, &left)
                    && preserves(&before, &check)
                {
                    let detail = json!({"straightened":runs[j].net,"section":section,
                        "layers":[from,l],"length_um":[prev.total(),short,next.total()],
                        "unused_barrel_um":[prev.stub_um,next.stub_um],"failed_after":check.failed.len()});
                    accepted = Some((trial, left, detail));
                    break 'attempt;
                }
            }
        }
        if m.work == initial {
            continue;
        }
        let charges = m
            .spent
            .iter()
            .filter_map(|(k, n)| {
                let cost = *n - old.get(k).copied().unwrap_or(0);
                (cost > 0).then_some((k, cost))
            })
            .collect::<Map<_, _>>();
        history.push(
            json!({"timing_relief":k,"bounds_um":[lo,hi],"cost":m.work-initial,
            "expanded":m.work,"charges":charges,"failed_before":before.failed.len(),
            "accepted":accepted.is_some(),"change":accepted.as_ref().map(|x| &x.2)}),
        );
        if let Some((trial, left, _)) = accepted {
            *runs = trial;
            *open = left;
            break;
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn bump() -> Run {
        Run {
            net: "test".into(),
            lines: vec![
                (Pt(0, 0), Pt(200, 200), 3),
                (Pt(200, 200), Pt(500, 200), 3),
                (Pt(500, 200), Pt(700, 0), 3),
            ],
            ..Run::default()
        }
    }

    #[test]
    fn straightening_keeps_contacts_and_requires_a_real_saving() {
        let r = bump();
        let moved = shortcut(&r, 0, 2).unwrap();
        assert_eq!(moved.lines, [(Pt(0, 0), Pt(700, 0), 3)]);
        assert!(shortcut(&moved, 0, 0).is_none());
        assert!(shortcut(&r, 1, 2).is_none());
        assert!(shortcut(&r, 0, 3).is_none());
        assert!(r == bump());
    }

    #[test]
    fn crossing_layers_or_disconnected_bends_are_ineligible() {
        let mut r = bump();
        r.lines[1].2 = 2;
        assert!(shortcut(&r, 0, 2).is_none());
        r.lines[1].2 = 3;
        r.lines[1].0.0 += 1;
        assert!(shortcut(&r, 0, 2).is_none());
    }
}
