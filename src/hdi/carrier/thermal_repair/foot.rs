//! Widen a loaded supply branch or offset it towards the hot side of its land.
//! Keep every unrelated segment, probe and via. The caller rechecks bypass
//! lengths, supply order, manufacturing and all pressure cases on the new runs.
use super::*;

fn axis(p: Pt, y: bool) -> i32 {
    if y { p.1 } else { p.0 }
}
fn offset(p: Pt, y: bool, d: i32) -> Pt {
    if y {
        Pt(p.0, p.1 + d)
    } else {
        Pt(p.0 + d, p.1)
    }
}

fn driven<'a>(b: &'a Board, hot: Pt, pitch: i32, watts: &Map<String, f64>) -> Res<&'a Pin> {
    require(
        (1..=10000).contains(&pitch)
            && hot.0 >= 0
            && hot.1 >= 0
            && hot.0 < b.d.size.0
            && hot.1 < b.d.size.1
            && hot.0 % pitch == pitch / 2
            && hot.1 % pitch == pitch / 2,
        "foot hotspot is not a cell centre",
    )?;
    require(
        watts.values().all(|w| w.is_finite() && *w >= 0.),
        "foot watts",
    )?;
    let mut overlap = b.pins.iter().filter(|p| {
        p.l == 1
            && watts.get(&p.id).is_some_and(|w| *w > 0.)
            && p.land.as_ref().is_some_and(|a| {
                a.rect
                    && a.pth_um.is_none()
                    && a.extra_copper_um.is_empty()
                    && 2 * (p.at.0 - hot.0).abs() < a.size.0 + pitch
                    && 2 * (p.at.1 - hot.1).abs() < a.size.1 + pitch
            })
    });
    let pin = overlap.next().ok_or("E_HEAT no loaded land")?;
    require(
        overlap.next().is_none() && unlocked(b, &pin.net) && b.plane(&pin.net).is_some(),
        "foot ambiguous or protected supply",
    )?;
    Ok(pin)
}

fn bypass<'a>(b: &'a Board, p: &Pin, along: bool) -> Res<&'a Pin> {
    let mut mates = Set::new();
    for (a, z, _) in &b.d.rules.near {
        if *a == p.id {
            mates.insert(z.as_str());
        } else if *z == p.id {
            mates.insert(a.as_str());
        }
    }
    b.pins
        .iter()
        .filter(|t| {
            mates.contains(t.id.as_str())
                && t.net == p.net
                && t.l == p.l
                && t.role == "passive"
                && t.at != p.at
                && axis(t.at, along) == axis(p.at, along)
        })
        .min_by_key(|t| (p.at.d2(t.at), &t.id))
        .ok_or_else(|| "E_HEAT no perpendicular bypass".into())
}

// Only a simple chain. A pin, full-width plateau, via, probe or T-junction
// terminates the search before it can displace a required landing.
fn trace(
    r: &Run,
    start: Pt,
    end: Pt,
    along: bool,
    limit: i32,
    width: impl Fn(usize) -> i32,
    taps: &Set<Pt>,
) -> Res<Vec<(usize, Pt)>> {
    let direction = (axis(end, !along) - axis(start, !along)).signum();
    let mut at = start;
    let mut chain = Vec::<(usize, Pt)>::new();
    loop {
        let mut next = None;
        let mut degree = 0;
        for (j, &(a, z, l)) in r.lines.iter().enumerate() {
            if l != 1 || chain.last().is_some_and(|&(i, _)| i == j) {
                continue;
            }
            let other = if a == at {
                z
            } else if z == at {
                a
            } else {
                continue;
            };
            degree += 1;
            if axis(other, along) == axis(start, along)
                && direction * (axis(other, !along) - axis(at, !along)) > 0
                && start.d2(other) <= start.d2(end)
            {
                require(next.is_none(), "foot multiple continuations")?;
                next = Some((j, other));
            }
        }
        let Some((i, z)) = next else { break };
        if (!chain.is_empty() && degree != 1)
            || taps.iter().any(|&t| path::on(at, z, t))
            || r.vias.iter().any(|v| path::on(at, z, v.at))
            || r.probe.is_some_and(|(t, l)| l == 1 && path::on(at, z, t))
        {
            break;
        }
        // A crossing point in the interior need not be an endpoint on this segment.
        require(
            !r.lines.iter().any(|&(x, y, l)| {
                l == 1
                    && [x, y]
                        .iter()
                        .any(|&t| t != at && t != z && path::on(at, z, t))
            }),
            "foot interior tap",
        )?;
        chain.push((i, z));
        if width(i) == limit && start.d2(z) >= i64::from(limit).pow(2) {
            break;
        }
        if chain.len() >= 64 {
            break;
        }
        at = z;
    }
    require(
        chain.len() >= 2 && width(chain.last().unwrap().0) == limit,
        "foot no full-width trunk",
    )?;
    Ok(chain)
}

fn jog(start: Pt, chain: &[(usize, Pt)], along: bool, d: i32) -> Res<Vec<Pt>> {
    let end = chain.last().ok_or("E_HEAT empty branch")?.1;
    let delta = axis(end, !along) - axis(start, !along);
    let sign = delta.signum();
    require(
        d != 0 && delta.abs() > 2 * d.abs(),
        "foot offset exceeds return path",
    )?;
    let back = offset(offset(end, along, d), !along, -sign * d.abs());
    let mut points = vec![start, offset(start, along, d)];
    for &(_, t) in chain {
        if sign * (axis(back, !along) - axis(t, !along)) <= 0 {
            break;
        }
        points.push(offset(t, along, d));
    }
    points.extend([back, end]);
    Ok(points)
}

fn allowed(w: &World<'_>, net: &str, prior: &[Shape], a: Pt, z: Pt, max: i32) -> Res<i32> {
    let copper = |d| {
        let shape = Shape::stroke(a, z, 2 * d);
        w.clear(net, shape, 1)
            && w.near(shape, 1, 0).all(|(_, m)| {
                // No new direct connection to previously separate same-net copper.
                m.k != net
                    || !shape.touches(m.s)
                    || (m.via.is_none_or(|j| !w.holes[j].1.nfp.contains(&1))
                        && prior.iter().any(|s| s.touches(m.s)))
            })
    };
    let mut lo = (w.b.width(net) + 1) / 2;
    let mut hi = max / 2;
    require(lo <= hi && copper(lo), "foot narrow or blocked lead")?;
    while lo < hi {
        let mid = (lo + hi + 1) / 2;
        if copper(mid) {
            lo = mid;
        } else {
            hi = mid - 1;
        }
    }
    Ok(lo * 2)
}

fn replace(r: &Run, chain: &[(usize, Pt)], points: &[Pt], widths: &[i32]) -> Run {
    let remove: Set<_> = chain.iter().map(|p| p.0).collect();
    let mut updated = r.clone();
    updated.width_um.clear();
    updated.lines.clear();
    for (i, &line) in r.lines.iter().enumerate() {
        if i == chain[0].0 {
            for (xy, &w) in points.windows(2).zip(widths) {
                updated.width_um.insert(updated.lines.len(), w);
                updated.lines.push((xy[0], xy[1], 1));
            }
        }
        if !remove.contains(&i) {
            if let Some(&w) = r.width_um.get(&i) {
                updated.width_um.insert(updated.lines.len(), w);
            }
            updated.lines.push(line);
        }
    }
    updated
}

pub(super) fn shifted(
    b: &Board,
    runs: &[Run],
    hot: Pt,
    pitch: i32,
    watts: &Map<String, f64>,
    steps: usize,
) -> Res<(Vec<Run>, Value)> {
    let p = driven(b, hot, pitch, watts)?;
    let size = p.land.as_ref().ok_or("E_HEAT no supply land")?.size;
    let along = size.1 > size.0;
    let d =
        b.d.grid
            .checked_mul(i32::try_from(steps).map_err(|_| "E_HEAT steps")?)
            .ok_or("E_HEAT offset")?;
    let signed = d * (axis(hot, along) - axis(p.at, along)).signum();
    require(
        size.0 != size.1 && d >= 0 && d < axis(size, along) / 2 && signed.abs() == d,
        "foot outside land",
    )?;
    let cap = bypass(b, p, along)?;
    let limit =
        b.d.rules
            .power
            .as_ref()
            .and_then(|v| v["spread_max_um"].as_i64())
            .filter(|v| (2..=1600).contains(v))
            .ok_or("E_HEAT no spread ceiling")? as i32;
    let ri = index(runs, &p.net)?;
    let r = &runs[ri];
    let world = route::replay(b, runs)?;
    let taps = b
        .pins
        .iter()
        .filter(|t| t.id != p.id && t.net == p.net && t.l == 1)
        .map(|t| t.at)
        .collect();
    let chain = trace(
        r,
        p.at,
        cap.at,
        along,
        limit,
        |i| b.trace_width(r, i),
        &taps,
    )?;
    let prior: Vec<_> = chain
        .iter()
        .map(|&(i, _)| {
            let (a, z, _) = r.lines[i];
            Shape::stroke(a, z, b.trace_width(r, i))
        })
        .collect();
    let points = if d == 0 {
        std::iter::once(p.at)
            .chain(chain.iter().map(|p| p.1))
            .collect()
    } else {
        jog(p.at, &chain, along, signed)?
    };
    let widths = points
        .windows(2)
        .map(|xz| allowed(&world, &p.net, &prior, xz[0], xz[1], limit))
        .collect::<Res<Vec<_>>>()?;
    let mut out = runs.to_vec();
    if d == 0 {
        for (&(i, _), &w) in chain.iter().zip(&widths) {
            if w > b.trace_width(r, i) {
                out[ri].width_um.insert(i, w);
            }
        }
        require(out[ri] != *r, "foot no wider section")?;
    } else {
        out[ri] = replace(r, &chain, &points, &widths);
    }
    require(b.verify(&out)?.is_empty(), "foot open nets")?;
    require(
        route::power_audit(b, &out)?["ok"] == true,
        "foot failed power paths",
    )?;
    let report = json!({"net":p.net,"land":p.id,"bypass":cap.id,"hot":hot,"pitch_um":pitch,
        "steps":steps,"offset_um":signed,"watts":watts[&p.id],
        "original":chain.iter().map(|&(i,_)|(i,b.trace_width(r,i))).collect::<Vec<_>>(),
        "path":points,"width_um":widths,"length_change_um":out[ri].length()-r.length(),
        "status":"geometry_only","qualified":false,"adopted":false});
    Ok((out, report))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn leg() -> Run {
        // Reversed and interleaved segments; indices need not follow travel order.
        Run {
            net: "AUX".into(),
            lines: vec![
                (Pt(4000, 1500), Pt(4000, 1300), 1),
                (Pt(5000, 1900), Pt(6000, 1900), 1),
                (Pt(4000, 1000), Pt(4000, 1300), 1),
                (Pt(4000, 1500), Pt(4000, 1800), 1),
                (Pt(4000, 1800), Pt(4000, 2300), 1),
            ],
            width_um: Map::from([(1, 330), (3, 600), (4, 440)]),
            probe: Some((Pt(5000, 1900), 1)),
            ..Run::default()
        }
    }

    fn follow(r: &Run, taps: &Set<Pt>) -> Res<Vec<(usize, Pt)>> {
        trace(
            r,
            Pt(4000, 1000),
            Pt(4000, 2300),
            false,
            600,
            |i| r.width_um.get(&i).copied().unwrap_or(200),
            taps,
        )
    }

    #[test]
    fn reconnect_and_preserve_unrelated_widths() {
        let r = leg();
        let chain = follow(&r, &Set::new()).unwrap();
        assert_eq!(chain.iter().map(|v| v.0).collect::<Vec<_>>(), [2, 0, 3]);
        let path = jog(Pt(4000, 1000), &chain, false, -200).unwrap();
        assert_eq!(
            path,
            [
                Pt(4000, 1000),
                Pt(3800, 1000),
                Pt(3800, 1300),
                Pt(3800, 1500),
                Pt(3800, 1600),
                Pt(4000, 1800)
            ]
        );
        let new = replace(&r, &chain, &path, &[200, 280, 360, 520, 600]);
        assert_eq!(new.lines[0], r.lines[1]);
        assert_eq!(new.lines[6], r.lines[4]);
        assert_eq!(new.width_um[&0], 330);
        assert_eq!(new.width_um[&6], 440);
        assert_eq!(new.probe, r.probe);
        assert_eq!(new.lines[1].0, Pt(4000, 1000));
        assert_eq!(new.lines[5].1, Pt(4000, 1800));
    }

    #[test]
    fn rotated_or_too_short() {
        let chain = [(7, Pt(800, 100)), (1, Pt(400, 100))];
        let start = Pt(1000, 100);
        assert_eq!(
            jog(start, &chain, true, 150).unwrap(),
            [
                start,
                Pt(1000, 250),
                Pt(800, 250),
                Pt(550, 250),
                Pt(400, 100)
            ]
        );
        assert!(jog(start, &chain, true, -300).is_err());
        assert!(jog(start, &chain, true, 0).is_err());
    }

    #[test]
    fn keep_taps_probes_and_branches() {
        let mut r = leg();
        assert!(follow(&r, &Set::from([Pt(4000, 1300)])).is_err());
        r.probe = Some((Pt(4000, 1400), 1));
        assert!(follow(&r, &Set::new()).is_err());
        r.probe = None;
        r.lines.push((Pt(4000, 1300), Pt(4200, 1300), 1));
        assert!(follow(&r, &Set::new()).is_err());
        r.lines.pop();
        r.lines.push((Pt(4000, 1400), Pt(4300, 1400), 1));
        assert!(follow(&r, &Set::new()).is_err());
    }
}
