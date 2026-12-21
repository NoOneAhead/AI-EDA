//! Finish short antipad clearances in the mechanical transfer. All trials
//! share the bus meter. No terminal or coupled launch can move. The target
//! deck, including length groups, is verified after all local edits.
use super::*;

const LIMIT: i32 = 25;
const DIRECTIONS: [Pt; 8] = [
    Pt(1, 0),
    Pt(0, 1),
    Pt(-1, 0),
    Pt(0, -1),
    Pt(1, 1),
    Pt(1, -1),
    Pt(-1, 1),
    Pt(-1, -1),
];
type Slot = (usize, usize);

fn conflict(b: &Board, runs: &[Run], (i, j): Slot) -> Option<Slot> {
    let r = &runs[i];
    let v = &r.vias[j];
    for (idx, s) in runs.iter().enumerate().skip(i) {
        for (via, z) in s.vias.iter().enumerate() {
            if (idx, via) > (i, j)
                && b.d
                    .planes
                    .iter()
                    .any(|(&l, p)| !b.web_clear(l, p, &r.net, v, &s.net, z))
            {
                return Some((idx, via));
            }
        }
    }
    None
}

fn fixed(b: &Board, k: &str) -> bool {
    b.d.locked.contains(k)
        || b.d
            .coupled
            .iter()
            .any(|pair| pair.nets.iter().any(|s| s == k))
}

// A moved barrel may approach the middle of a long track. Slide a diagonal
// between parallel legs without changing the length. For a straight obstacle
// trim the displaced interval at a 45-degree knee near the affected end.
fn lane(b: &Board, r: &mut Run, i: usize, via: &Via, gap: i32, m: &mut Meter) -> V {
    let k = &r.net;
    require(
        i > 0
            && i + 1 < r.lines.len()
            && !fixed(b, k)
            && !b.d.rules.clearance.contains_key(k)
            && b.width(k) == b.d.line,
        "E_BUS constrained plane relief",
    )?;
    let [(u, a, l), (p, q, h), (d, w, t)] = [r.lines[i - 1], r.lines[i], r.lines[i + 1]];
    require(
        a == p
            && d == q
            && l == h
            && h == t
            && !r.vias.iter().any(|v| [p, q].contains(&v.at))
            && !r.lines.iter().enumerate().any(|(j, &(x, y, s))| {
                s == l
                    && !(i - 1..=i + 1).contains(&j)
                    && ([p, q].contains(&x) || [p, q].contains(&y))
            }),
        "E_BUS branched plane relief",
    )?;
    let horizontal = u.1 == p.1 && q.1 == w.1;
    let vertical = u.0 == p.0 && q.0 == w.0;
    let diagonal = (p.0 - q.0).abs() == (p.1 - q.1).abs();
    require(
        (horizontal && (diagonal || p.0 == q.0)) || (vertical && (diagonal || p.1 == q.1)),
        "E_BUS oblique plane relief",
    )?;
    let pad = Shape::circle(via.at, via.land);
    let first = via.at.d2(p) < via.at.d2(q);
    let axis = if horizontal { Pt(1, 0) } else { Pt(0, 1) };
    let tangent = direction(q.minus(p));
    let prior = r.lines[i - 1..=i + 1].to_vec();
    for distance in 1..=LIMIT {
        for step in [distance, -distance] {
            if m.left(k) == 0 {
                return Err(format!("E_BUS plane track budget {k}"));
            }
            m.spend(k, 1);
            let delta = Pt(axis.0 * step, axis.1 * step);
            let (x, y) = (p.plus(delta), q.plus(delta));
            if Shape::stroke(x, y, b.d.line).too_close(pad, gap)
                || direction(x.minus(u)) != direction(p.minus(u))
                || direction(w.minus(y)) != direction(w.minus(q))
            {
                continue;
            }
            let mut patch = vec![(u, x, l), (x, y, l), (y, w, l)];
            if !diagonal {
                let near = if first { p } else { q };
                let along = |s: Pt| if horizontal { s.1 } else { s.0 };
                let span = (along(via.at) - along(near)).abs()
                    + (via.land + b.d.line + 1) / 2
                    + gap
                    + b.d.line;
                if span + distance + b.d.line >= p.taxicab(q) {
                    continue;
                }
                let sign = if first { 1 } else { -1 };
                let at = |len| near.plus(Pt(tangent.0 * len * sign, tangent.1 * len * sign));
                let corner = at(span).plus(delta);
                let back = at(span + distance);
                patch = if first {
                    vec![
                        (u, x, l),
                        (x, corner, l),
                        (corner, back, l),
                        (back, q, l),
                        (q, w, l),
                    ]
                } else {
                    vec![
                        (u, p, l),
                        (p, back, l),
                        (back, corner, l),
                        (corner, y, l),
                        (y, w, l),
                    ]
                };
            }
            if patch
                .iter()
                .any(|&(s, t, _)| s == t || Shape::stroke(s, t, b.d.line).too_close(pad, gap))
            {
                continue;
            }
            let count = patch.len();
            r.lines.splice(i - 1..=i + 1, patch);
            return Ok(json!({"net":k,"at":i-1,"from":prior,"count":count,"step":step}));
        }
    }
    Err(format!("E_BUS lane blocked {k} {p:?}"))
}

fn repair(
    b: &Board,
    w: &World<'_>,
    runs: &mut [Run],
    pair: [Slot; 2],
    m: &mut Meter,
    protected: &Set<Pt>,
) -> V {
    let mut screened = vec![];
    let mut best = None;
    for (i, j) in pair {
        let r = &runs[i];
        let k = &r.net;
        let v = &r.vias[j];
        let count = DIRECTIONS.len() * LIMIT as usize;
        if fixed(b, k)
            || protected.contains(&v.at)
            || b.d.pairs.iter().any(|(a, z, _)| a == k || z == k)
            || m.left(k) < count
            || v.land <= b.width(k) + 4 * LIMIT
        {
            continue;
        }
        let mut adjacent = vec![];
        let mut traces = vec![];
        let start = Shape::circle(v.at, v.land);
        for (a, s) in runs.iter().enumerate() {
            for (z, h) in s.vias.iter().enumerate() {
                if (i, j) != (a, z)
                    && 4 * v.at.d2(h.at)
                        < i64::from(v.anti + h.anti + 2 * b.plane_web() + 4 * LIMIT).pow(2)
                {
                    adjacent.push((&s.net, h))
                }
            }
            if a == i {
                continue;
            }
            let gap = b.spacing(k).max(b.spacing(&s.net));
            for (h, &(p, q, _)) in s.lines.iter().enumerate() {
                let line = Shape::stroke(p, q, b.trace_width(s, h));
                if start.too_close(line, gap + 2 * LIMIT) {
                    traces.push((a, h, line, gap))
                }
            }
        }
        screened.push((k, j));
        for distance in 1..=LIMIT {
            for Pt(dx, dy) in DIRECTIONS {
                m.spend(k, 1);
                let mut test = v.clone();
                test.at = v.at.plus(Pt(dx * distance, dy * distance));
                if adjacent.iter().any(|(name, h)| {
                    b.d.planes
                        .iter()
                        .any(|(&l, plane)| !b.web_clear(l, plane, k, &test, name, h))
                }) || !w.drill(k, &test)
                {
                    continue;
                }
                let land = Shape::circle(test.at, v.land);
                let edits = traces
                    .iter()
                    .filter(|(_, _, line, space)| land.too_close(*line, *space))
                    .map(|&(a, h, _, space)| (a, h, space))
                    .collect::<Vec<_>>();
                if edits.iter().any(|&(a, _, _)| fixed(b, &runs[a].net)) {
                    continue;
                }
                let option = (edits.len(), v.at.d2(test.at), i, j, test.at, edits);
                if best.as_ref().is_none_or(|old| option < *old) {
                    best = Some(option)
                }
            }
        }
    }
    let screened = json!(screened);
    let (_, _, i, j, to, edits) = best.ok_or_else(|| {
        format!(
            "E_BUS no local web relief {} {}",
            runs[pair[0].0].net, runs[pair[1].0].net
        )
    })?;
    let r = &mut runs[i];
    let old = r.lines.clone();
    let from = r.vias[j].at;
    r.vias[j].at = to;
    let barrel = r.vias[j].clone();
    rejoin(r, &Map::from([(from, to)]));
    let mut event = json!({"net":r.net,"via":j,"from":from,"to":to,
        "screened":screened,"join":restore_lines(&old,r)});
    let mut lanes = vec![];
    for (a, h, gap) in edits.into_iter().rev() {
        lanes.push(lane(b, &mut runs[a], h, &barrel, gap, m)?)
    }
    event["lanes"] = json!(lanes);
    Ok(event)
}

pub(super) fn relieve(
    b: &Board,
    runs: &mut [Run],
    m: &mut Meter,
    points: &[(String, Pt)],
) -> Res<Vec<Value>> {
    let mut history = vec![];
    if b.d.rules.artwork_inspection.is_none() {
        return Ok(history);
    }
    let pins = World::new(b)?;
    let mut protected = points.iter().map(|q| q.1).collect::<Set<_>>();
    for i in 0..runs.len() {
        for j in 0..runs[i].vias.len() {
            if let Some(other) = conflict(b, runs, (i, j)) {
                let item = repair(b, &pins, runs, [(i, j), other], m, &protected)?;
                protected.insert(parse(&item["to"])?);
                history.push(item);
            }
        }
    }
    Ok(history)
}

#[cfg(test)]
mod tests {
    use super::super::super::taps::tests::supply_fixture;
    use super::*;

    fn pair() -> (Board, Vec<Run>) {
        let (mut b, _) = supply_fixture();
        let card: Value =
            serde_json::from_str(include_str!("../../../../../../library/laminate/fine.json"))
                .unwrap();
        b.d.rules.artwork_inspection = Some(parse(&card["screen"]["artwork_inspection"]).unwrap());
        b.d.rules.plane_web_um = Some(90);
        b.d.through_um = Some([300, 250, 460]);
        b.d.planes.insert(2, "GND".into());
        let left = b.via(Pt(8000, 11000), None);
        let right = b.via(left.at.plus(Pt(left.anti + 96, 0)), None);
        let rows = [("A", left), ("B", right)].map(|(k, v)| Run {
            net: k.into(),
            vias: vec![v],
            ..Run::default()
        });
        (b, rows.to_vec())
    }

    #[test]
    fn reopened_deck_reapplies_the_etched_limit() {
        let (b, r) = pair();
        assert_eq!(b.plane_web(), 104);
        assert!(conflict(&b, &r, (0, 0)).is_some());
        let mut coarse = b.terminal_template();
        assert_eq!(coarse.plane_web(), 90);
        assert!(conflict(&coarse, &r, (0, 0)).is_none());
        coarse.d.rules.plane_web_um = Some(108);
        assert_eq!(coarse.plane_web(), 108);
        assert!(conflict(&coarse, &r, (0, 0)).is_some());
    }

    #[test]
    fn charge_every_visit_and_leave_matched_barrels_untouched() {
        let (mut b, mut runs) = pair();
        let mut m = meter(199, 200);
        assert!(relieve(&b, &mut runs, &mut m, &[]).is_err());
        assert_eq!(m.work, 0);
        b.d.pairs.push(("A".into(), "STROBE".into(), 300));
        let original = runs[0].vias[0].at;
        let mut m = meter(200, 200);
        let log = relieve(&b, &mut runs, &mut m, &[]).unwrap();
        assert_eq!((m.work, log.len()), (200, 1));
        assert_eq!(runs[0].vias[0].at, original);
        assert_eq!(log[0]["net"], "B");
        assert!(conflict(&b, &runs, (0, 0)).is_none());
        assert!(relieve(&b, &mut runs, &mut m, &[]).unwrap().is_empty());
        assert_eq!(m.work, 200);
    }

    #[test]
    fn trim_only_the_last_interval_and_do_not_spend_past_the_cap() {
        let (b, _) = pair();
        for rotate in [false, true] {
            let pt = |x, y| if rotate { Pt(y, x) } else { Pt(x, y) };
            let (u, p, q, w) = (pt(0, 0), pt(0, 1500), pt(5000, 1500), pt(5000, 2500));
            let via = b.via(pt(4400, 1945), None);
            let mut r = Run {
                net: "A".into(),
                lines: vec![(u, p, 1), (p, q, 1), (q, w, 1)],
                ..Run::default()
            };
            let old = r.lines.clone();
            let mut m = meter(1, 1);
            assert!(lane(&b, &mut r, 1, &via, 150, &mut m).is_err());
            assert_eq!(r.lines, old);
            let mut m = meter(20, 20);
            let event = lane(&b, &mut r, 1, &via, 150, &mut m).unwrap();
            assert_eq!(event["step"], -10);
            assert_eq!(m.work, 20);
            assert_eq!(r.lines.len(), 5);
            assert_eq!(r.lines[0], old[0]);
            assert_eq!(r.lines[4].1, w);
            assert!(r.lines.windows(2).all(|pair| pair[0].1 == pair[1].0));
        }
    }
}
