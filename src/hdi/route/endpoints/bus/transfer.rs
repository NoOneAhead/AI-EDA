//! Transfer a mechanical fanout between approved land geometries. Keep
//! terminals fixed and permit small clearance corrections on unpaired
//! internal doglegs. The entire board must still pass verification.
use super::*;
mod web;

fn restore_lines(lines: &[(Pt, Pt, usize)], r: &Run) -> Value {
    let changed = lines
        .iter()
        .zip(&r.lines)
        .enumerate()
        .filter_map(|(i, (p, q))| (p != q).then_some((i, p)))
        .collect::<Vec<_>>();
    json!({"count":lines.len(),"restore":changed})
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Guide {
    through_um: [i32; 3],
    floor_um: i32,
    prior: Map<String, Map<String, i32>>,
    #[serde(default)]
    shrink_um: Map<String, i32>,
}

pub(super) fn guide(deck: &mut Deck, raw: &Value) -> Res<()> {
    let g: Guide = parse(raw)?;
    let [t, f, w] = deck.through_um.ok_or("E_BUS missing mechanical pad")?;
    let [tool, bore, land] = g.through_um;
    require(
        (21..=100).contains(&g.floor_um)
            && f == bore
            && t <= tool
            && tool <= t + 60
            && land >= w
            && land <= w + 60
            && w - t >= land - tool
            && deck.locked.is_empty()
            && deck.rules.ground_pour_pitch_um.is_some(),
        "E_BUS invalid fanout transfer",
    )?;
    let mut seen = Set::new();
    for part in &mut deck.parts {
        let Some(changes) = g.prior.get(&part.mpn) else {
            continue;
        };
        let pkg = part.package.as_mut().ok_or("missing guide land")?;
        require(
            !changes.is_empty() && pkg.source.get("footprint_revision").is_none(),
            "locked guide land",
        )?;
        for (name, &before) in changes {
            let v = pkg.lands.get_mut(name).ok_or("missing guide land")?;
            require(
                v.rect
                    && !v.smd
                    && v.pth_um.is_none()
                    && v.vip_um.is_empty()
                    && v.extra_copper_um.is_empty()
                    && (20..g.floor_um).contains(&before)
                    && g.floor_um - before <= 25
                    && v.mask.minus(v.size) == Pt(2 * g.floor_um, 2 * g.floor_um),
                "E_BUS illegal guide opening",
            )?;
            if let Some(&d) = g.shrink_um.get(&part.mpn) {
                require(
                    (1..=40).contains(&d)
                        && v.size == v.paste
                        && v.paste_offsets.is_none()
                        && (200..=3000).contains(&v.size.0)
                        && (200..=3000).contains(&v.size.1)
                        && d <= 2 * (g.floor_um - before),
                    "E_BUS guide envelope",
                )?;
                v.size = v.size.plus(Pt(d, d));
                v.paste = v.size;
            }
            v.mask = v.size.plus(Pt(2 * before, 2 * before));
        }
        seen.insert(part.mpn.clone());
    }
    require(
        g.shrink_um.keys().all(|k| seen.contains(k))
            && !seen.is_empty()
            && seen.len() == g.prior.len(),
        "E_BUS unbound guide land",
    )?;
    deck.through_um = Some(g.through_um);
    Ok(())
}

fn rejoin(r: &mut Run, moved: &Map<Pt, Pt>) {
    let mut taps = Map::new();
    for (a, z, l) in &mut r.lines {
        let (p, q) = (*a, *z);
        let mut renew = |u: Pt, v: Pt| {
            let Some(&next) = moved.get(&u) else { return u };
            let Pt(x, y) = next.minus(u);
            let Pt(a, b) = v.minus(u);
            if i64::from(x) * i64::from(b) == i64::from(y) * i64::from(a) && u.d2(v) > u.d2(next) {
                next
            } else {
                taps.insert((u, *l), next);
                u
            }
        };
        *a = renew(p, q);
        *z = renew(q, p);
    }
    // Off-axis contacts retain their previous junction. The added
    // centreline is wholly contained in the new annular pad.
    for ((mut a, l), z) in taps {
        let Pt(x, y) = z.minus(a);
        if x != 0 && y != 0 && x.abs() != y.abs() {
            let t = Pt(a.0, z.1);
            r.lines.push((a, t, l));
            a = t;
        }
        r.lines.push((a, z, l));
    }
}

// Move the central segment of an orthogonal dogleg only when its
// clearance to a newly placed via requires it. Its fixed neighbours
// absorb opposite changes; no tap, layer transition or pair may move.
fn clear_bends(
    b: &Board,
    runs: &mut [Run],
    points: &[(String, Pt)],
    m: &mut Meter,
) -> Res<Vec<Value>> {
    let mut changes = Vec::new();
    let diameter = b.d.through_um.ok_or("E_BUS through diameter")?[2];
    let clearance = (diameter + b.d.line + 1) / 2 + b.d.gap;
    for r in runs {
        let k = &r.net;
        if b.d.pairs.iter().any(|(a, z, _)| k == a || k == z)
            || b.d.coupled.iter().any(|pair| pair.nets.contains(k))
        {
            continue;
        }
        for i in 1..r.lines.len().saturating_sub(1) {
            let (u, a, first) = r.lines[i - 1];
            let (p, q, l) = r.lines[i];
            let (z, v, last) = r.lines[i + 1];
            if p != a || q != z || l != first || l != last || l == 1 || l == b.n() {
                continue;
            }
            let horizontal = a.1 == z.1 && a.0 != z.0 && u.0 == a.0 && v.0 == z.0;
            let vertical = a.0 == z.0 && a.1 != z.1 && u.1 == a.1 && v.1 == z.1;
            if !horizontal && !vertical {
                continue;
            }
            let normal = |s: Pt| if horizontal { s.1 } else { s.0 };
            let along = |s: Pt| if horizontal { s.0 } else { s.1 };
            let mut delta = 0_i32;
            for (owner, at) in points {
                if owner == k
                    || along(*at) <= along(a).min(along(z))
                    || along(*at) >= along(a).max(along(z))
                {
                    continue;
                }
                let d = normal(a) - normal(*at);
                if d.abs() >= clearance || d == 0 {
                    continue;
                }
                let step = d.signum() * (clearance - d.abs());
                require(
                    (delta == 0 || delta.signum() == step.signum()) && step.abs() <= 25,
                    "E_BUS incompatible bends",
                )?;
                if step.abs() > delta.abs() {
                    delta = step;
                }
            }
            if delta == 0 {
                continue;
            }
            let before = normal(a);
            let after = before + delta;
            require(
                (normal(u).min(normal(v)) + 1..normal(u).max(normal(v))).contains(&before)
                    && (normal(u).min(normal(v)) + 1..normal(u).max(normal(v))).contains(&after)
                    && !r.vias.iter().any(|h| h.at == a || h.at == z)
                    && r.lines.iter().enumerate().all(|(j, &(x, y, s))| {
                        s != l
                            || (i - 1..=i + 1).contains(&j)
                            || ![x, y].iter().any(|t| *t == a || *t == z)
                    }),
                "E_BUS constrained bend",
            )?;
            if m.left(k) == 0 {
                return Err(format!("E_BUS bend budget {k}"));
            }
            m.spend(k, 1);
            let shift = if horizontal {
                Pt(0, delta)
            } else {
                Pt(delta, 0)
            };
            r.lines[i - 1].1 = a.plus(shift);
            r.lines[i] = (a.plus(shift), z.plus(shift), l);
            r.lines[i + 1].0 = z.plus(shift);
            changes.push(json!({"net":k,"at":i,"from":[a,z,l],"shift":shift}));
        }
    }
    Ok(changes)
}

// On a length-matched route, a short two-step turn can leave a
// partially open diagonal between the long legs. Replace the two
// middle legs by their 45-degree chord, never a copper bridge across
// an otherwise retained delay. The endpoints, layer and vias stay put.
fn stair(r: &Run, i: usize, width: i32, gap: i32, layers: usize) -> Option<Pt> {
    let (a, p, l) = r.lines[i - 1];
    let (x, c, u) = r.lines[i];
    let (z, q, v) = r.lines[i + 1];
    let (y, d, h) = r.lines[i + 2];
    if [p, c, q] != [x, z, y] || [l, l, l] != [u, v, h] || l == 1 || l == layers {
        return None;
    }
    let f = c.minus(p);
    let g = q.minus(c);
    let leg = c.taxicab(p);
    if leg <= width
        || leg != q.taxicab(c)
        || !((f.0 == 0 && g.1 == 0) || (f.1 == 0 && g.0 == 0))
        || direction(p.minus(a)) != direction(g)
        || direction(d.minus(q)) != direction(f)
        || p.d2(q) >= i64::from(width + gap).pow(2)
    {
        return None;
    }
    let replacement = Shape::stroke(p, q, width);
    if r.vias.iter().any(|via| {
        replacement.too_close(Shape::circle(via.at, via.land), gap) || [p, c, q].contains(&via.at)
    }) || r.lines.iter().enumerate().any(|(j, &(s, t, k))| {
        k == l
            && !(i - 1..=i + 2).contains(&j)
            && (replacement.too_close(Shape::stroke(s, t, width), gap)
                || [s, t].iter().any(|a| [p, c, q].contains(a)))
    }) {
        return None;
    }
    Some(c)
}

fn chamfer(b: &Board, runs: &mut [Run], m: &mut Meter) -> Vec<Value> {
    let mut changes = Vec::new();
    for k in 0..runs.len() {
        let r = &runs[k];
        let net = r.net.clone();
        if !b.d.pairs.iter().any(|(a, z, _)| *a == net || *z == net)
            || b.d.coupled.iter().any(|pair| pair.nets.contains(&net))
            || b.d.locked.contains(&net)
            || b.d.rules.clearance.contains_key(&net)
            || !r.width_um.is_empty()
            || b.width(&net) != b.d.line
            || b.nets[&net].len() != 2
        {
            continue;
        }
        // Descending indices keep earlier positions stable after removal.
        for i in (1..r.lines.len().saturating_sub(2)).rev() {
            if m.left(&net) == 0 || changes.len() >= 64 {
                break;
            }
            let Some(c) = stair(&runs[k], i, b.d.line, b.d.gap, b.n()) else {
                continue;
            };
            let (p, _, l) = runs[k].lines[i];
            let (_, q, _) = runs[k].lines[i + 1];
            m.spend(&net, 1);
            runs[k].lines.splice(i..=i + 1, [(p, q, l)]);
            let accepted = b.verify(runs).is_ok_and(|open| open.is_empty());
            if !accepted {
                runs[k].lines.splice(i..=i, [(p, c, l), (c, q, l)]);
            }
            changes.push(json!({"net":net,"index":i,"corner":c,"accepted":accepted}));
        }
    }
    changes
}

pub(super) fn transfer(b: &Board, runs: &mut [Run], m: &mut Meter) -> V {
    let old = hash(&json!(runs).to_string());
    let start = m.work;
    let mut log = vec![];
    let mut points = Vec::new();
    let mut joins = Map::new();
    let masks = b
        .pins
        .iter()
        .filter_map(|pin| {
            let v = pin.land.as_ref()?;
            Some(v.shape(pin.at, v.mask))
        })
        .collect::<Vec<_>>();
    let dam = b.proc.mask_bridge;
    for r in runs.iter_mut() {
        let k = &r.net;
        require(
            r.width_um.is_empty() && r.probe.is_none(),
            "E_BUS nonuniform transfer",
        )?;
        let mut moved = Map::new();
        for (i, h) in r.vias.iter_mut().enumerate() {
            let p = h.at;
            let mut v = b.via(p, None);
            require(
                h.first == 1
                    && h.last == b.n()
                    && h.drill == Drill::Through
                    && !h.filled
                    && !h.capped
                    && !h.vip
                    && h.nfp.is_empty()
                    && h.backdrill.is_none()
                    && h.land >= v.land
                    && h.finished == v.finished,
                "E_BUS unsupported transfer",
            )?;
            let at = Shape::circle(p, v.land);
            if masks.iter().any(|a| at.too_close(*a, dam)) {
                require(
                    !b.d.pairs.iter().any(|(a, z, _)| k == a || k == z)
                        && !b.d.coupled.iter().any(|pair| pair.nets.contains(k)),
                    "E_BUS timed terminal move",
                )?;
                let bound = ((h.land - v.land) / 2 + 12).min(25);
                require(
                    v.land > b.d.line + 4 * bound,
                    "E_BUS insufficient transfer pad",
                )?;
                let near = masks
                    .iter()
                    .filter(|s| at.too_close(**s, dam + 2 * bound + 1))
                    .collect::<Vec<_>>();
                let mut dest = None;
                let short = near
                    .iter()
                    .map(|s| f64::from(dam) - at.clearance(**s))
                    .fold(0.0_f64, f64::max);
                let first = (short / std::f64::consts::SQRT_2).ceil() as i32;
                'radius: for distance in first.max(1)..=bound {
                    for lateral in 0..=distance {
                        if f64::from(distance * distance + lateral * lateral) < short * short - 1e-8
                        {
                            continue;
                        }
                        for (x, y) in [(distance, lateral), (lateral, distance)] {
                            for offset in [Pt(x, y), Pt(-x, y), Pt(x, -y), Pt(-x, -y)] {
                                let point = p.plus(offset);
                                if m.left(k) == 0 {
                                    return Err(format!("E_BUS fanout budget {k}"));
                                }
                                m.spend(k, 1);
                                if near
                                    .iter()
                                    .all(|s| !Shape::circle(point, v.land).too_close(**s, dam))
                                {
                                    dest = Some(point);
                                    break 'radius;
                                }
                            }
                        }
                    }
                }
                let to = dest.ok_or_else(|| format!("E_BUS blocked transfer {k} {p:?}"))?;
                v.at = to;
                moved.insert(p, to);
                points.push((k.clone(), to));
                log.push(json!({"net":k,"via":i,"from":p,"to":to}));
            }
            *h = v;
        }
        if !moved.is_empty() {
            let lines = r.lines.clone();
            rejoin(r, &moved);
            joins.insert(r.net.clone(), restore_lines(&lines, r));
        }
    }
    // A full clearance replay is mandatory, including hole pairs,
    // foreign traces, planes and unchanged matched launches.
    let bends = clear_bends(b, runs, &points, m)?;
    let relief = web::relieve(b, runs, m, &points)?;
    let chamfers = chamfer(b, runs, m);
    let missing = b.verify(runs)?;
    let mut record = json!({"before":old,"after":hash(&json!(runs).to_string()),
        "work":m.work-start,"bends":bends,"chamfers":chamfers,"moves":log,"joins":joins,"unresolved":missing});
    if !relief.is_empty() {
        record["plane_relief"] = json!(relief);
    }
    Ok(record)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_trim_open_inner_stairs_without_a_barrel_or_branch() {
        let (a, p, c, q, z) = (
            Pt(0, 0),
            Pt(600, 0),
            Pt(600, 130),
            Pt(730, 130),
            Pt(730, 600),
        );
        let mut r = Run {
            lines: vec![(a, p, 3), (p, c, 3), (c, q, 3), (q, z, 3)],
            ..Run::default()
        };
        assert_eq!(stair(&r, 1, 110, 104, 6), Some(c));
        assert!(stair(&r, 1, 110, 70, 6).is_none());
        assert!(stair(&r, 1, 130, 104, 6).is_none());
        assert!(stair(&r, 1, 110, 104, 3).is_none());
        r.lines.push((c, Pt(500, 130), 3));
        assert!(stair(&r, 1, 110, 104, 6).is_none());
        r.lines.pop();
        r.vias.push(parse(&json!({"at":q,"first":1,"last":6,"drill":"through","tool":300,"finished":250,"plate":25,"land":500,"anti":790})).unwrap());
        assert!(stair(&r, 1, 110, 104, 6).is_none());
    }

    #[test]
    fn channel_relief_moves_only_simple_internal_bends_with_available_work() {
        let (mut b, _) = super::super::taps::tests::supply_fixture();
        b.d.through_um = Some([300, 250, 480]);
        let clearance = 240 + b.d.gap + b.d.line / 2;
        for rotate in [false, true] {
            let point = |x, y| if rotate { Pt(y, x) } else { Pt(x, y) };
            let corner = point(4000, 5000);
            let mut input: Run = parse(&json!({"net":"SUP"})).unwrap();
            input.lines = vec![
                (point(4000, 3500), corner, 2),
                (corner, point(6500, 5000), 2),
                (point(6500, 5000), point(6500, 7600), 2),
            ];
            let close = point(5000, 5000 + clearance - 9);
            let via = [("GND".into(), close)];
            let mut routes = [input.clone()];
            let mut m = meter(0, 1);
            assert!(clear_bends(&b, &mut routes, &via, &mut m).is_err());
            assert_eq!(m.work, 0);
            assert_eq!(input.lines, routes[0].lines);
            let mut m = meter(2, 2);
            let res = clear_bends(&b, &mut routes, &via, &mut m).unwrap();
            assert_eq!(res.len(), 1);
            assert_eq!(routes[0].lines[1].0, point(4000, 4991));
            assert_eq!(routes[0].length(), input.length());
            assert!(
                clear_bends(&b, &mut routes, &via, &mut m)
                    .unwrap()
                    .is_empty()
            );
            for kind in 0..4 {
                let mut trial = [input.clone()];
                match kind {
                    0 => b.d.pairs.push(("SUP".to_owned(), "RETURN".to_owned(), 100)),
                    1 => {
                        b.d.pairs.clear();
                        for line in &mut trial[0].lines {
                            line.2 = 1;
                        }
                    }
                    2 => trial[0].lines.push((corner, point(3000, 5000), 2)),
                    _ => trial[0].lines[2].1 = point(6500, 4000),
                }
                let before = trial[0].lines.clone();
                let result = clear_bends(&b, &mut trial, &via, &mut m);
                if kind < 2 {
                    assert!(result.unwrap().is_empty());
                } else {
                    assert!(result.is_err());
                }
                assert_eq!(trial[0].lines, before);
            }
            assert_eq!(m.work, 1);
        }
    }
}
