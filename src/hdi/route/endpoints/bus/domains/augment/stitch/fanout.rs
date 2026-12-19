//! Free a pad trapped between two rows of through barrels. Exchange a
//! nearby supply tap and move a row of signal launches out of the way
//! of the opposite pad. Only a complete verified transaction survives.
use super::pivot::{axial, dot, hole, scaled, touches};
use super::*;

#[derive(Clone, Copy)]
struct Tap {
    entry: Move,
    supply: Move,
}

#[derive(Clone, Copy)]
struct Row {
    pull: Move,
    slide: [Move; 2],
}

// Look for an exit already used by a diagonal launch, with a supply
// leaf on an adjacent corner of that same pad. Reflect the supply's
// barrel about its pad, keeping the original layer transition.
fn taps(b: &Board, runs: &[Run], g: &Goals, p: &Pin, h: i32) -> Vec<Tap> {
    let mut choices = Vec::new();
    for (index, r) in runs.iter().enumerate().filter(|(_, r)| ordinary(b, g, r)) {
        for &pin in &b.nets[&r.net] {
            let q = &b.pins[pin];
            let Some((_, from, _)) = edge(r, q.at, Some(p.l)) else {
                continue;
            };
            if q.l != p.l || !straight(p.at, from, h) || !straight(q.at, from, h) || !hole(r, from)
            {
                continue;
            }
            for (s, t) in runs.iter().enumerate().filter(|(_, r)| {
                g.power.contains(&r.net)
                    && !g.planes.contains(&r.net)
                    && !g.protected.contains(&r.net)
                    && r.probe.is_none()
                    && r.width_um.is_empty()
                    && !b.d.rules.width_um.contains_key(&r.net)
            }) {
                for v in &t.vias {
                    let to = v.at;
                    if !straight(q.at, to, h) || from.taxicab(to) != h * 2 || *v != b.via(to, None)
                    {
                        continue;
                    }
                    let Some((_, at, _)) = edge(t, to, Some(p.l)) else {
                        continue;
                    };
                    if !straight(at, to, h) {
                        continue;
                    }
                    let Some(&leaf) = b.nets[&t.net]
                        .iter()
                        .find(|&&j| b.pins[j].l == p.l && b.pins[j].at == at)
                    else {
                        continue;
                    };
                    choices.push(Tap {
                        entry: Move {
                            index,
                            pin,
                            from,
                            to,
                        },
                        supply: Move {
                            index: s,
                            pin: leaf,
                            from: to,
                            to: at.plus(at.minus(to)),
                        },
                    });
                }
            }
        }
    }
    choices
}

// A long surface escape and a row of adjacent dogbones may enclose
// the far terminal. Try both permutations on the next row of holes.
fn rows(b: &Board, runs: &[Run], g: &Goals, p: &Pin, h: i32) -> Vec<Row> {
    let mut choices = Vec::new();
    let mut launches = Map::new();
    let mut long = vec![];
    for (index, r) in runs.iter().enumerate().filter(|(_, r)| ordinary(b, g, r)) {
        for &pin in &b.nets[&r.net] {
            let q = &b.pins[pin];
            if p.l != q.l || q.at.taxicab(p.at) > 6 * h {
                continue;
            }
            let Some((_, from, _)) = edge(r, q.at, Some(p.l)) else {
                continue;
            };
            if straight(q.at, from, h) && hole(r, from) {
                launches.insert(
                    from,
                    Move {
                        index,
                        pin,
                        from,
                        to: from,
                    },
                );
            } else {
                for v in &r.vias {
                    if straight(p.at, v.at, h) && v.at.taxicab(q.at) > 2 * h {
                        long.push(Move {
                            index,
                            pin,
                            from: v.at,
                            to: v.at,
                        });
                    }
                }
            }
        }
    }
    for mut pull in long {
        for &a in launches.values() {
            if !straight(p.at, a.from, h) || pull.from.taxicab(a.from) != 2 * h {
                continue;
            }
            let step = a.from.minus(pull.from);
            let Some(&z) = launches.get(&a.from.plus(step)) else {
                continue;
            };
            if !straight(b.pins[pull.pin].at, z.from, h)
                || a.index == z.index
                || a.index == pull.index
                || z.index == pull.index
            {
                continue;
            }
            pull.to = z.from;
            let offset = pull.from.plus(a.from.minus(p.at)).minus(p.at);
            let targets = [a.from.plus(offset), z.from.plus(offset)];
            for [x, y] in [targets, [targets[1], targets[0]]] {
                choices.push(Row {
                    pull,
                    slide: [Move { to: x, ..a }, Move { to: y, ..z }],
                });
            }
        }
    }
    choices
}

// Stop all overlapping spokes at the first retained junction on the
// far side of a crossing. The subsequent board check must prove that
// every plane terminal is reconnected.
fn split_spokes(r: &mut Run, at: Pt, l: usize, h: i32) -> Res<Pt> {
    let mut cut = vec![];
    for (i, &(a, z, level)) in r.lines.iter().enumerate() {
        if level != l
            || !axial(z.minus(a))
            || a == at
            || z == at
            || a.taxicab(z) != a.taxicab(at) + at.taxicab(z)
        {
            continue;
        }
        let (via, end) = if hole(r, a) { (a, z) } else { (z, a) };
        require(
            hole(r, via) && !hole(r, end) && via.taxicab(at) == 2 * h,
            "shared crossing",
        )?;
        cut.push((i, via, end));
    }
    let &(_, via, tip) = cut
        .iter()
        .min_by_key(|s| s.2.taxicab(at))
        .ok_or("no plane crossing")?;
    require(cut.iter().all(|v| v.1 == via), "different plane roots")?;
    for (i, _, end) in cut.into_iter().rev() {
        if end == tip {
            r.lines.remove(i);
        } else {
            r.lines[i] = (end, tip, l);
        }
    }
    Ok(tip)
}

impl Tap {
    fn apply(
        self,
        b: &Board,
        m: &mut Meter,
        runs: &mut [Run],
        open: &[String],
        h: i32,
        event: &mut Value,
    ) -> Res<()> {
        let mv = self.supply;
        let pin = &b.pins[mv.pin];
        let plane = runs
            .iter()
            .position(|r| {
                r.net == b.d.ground
                    && b.d.planes.values().any(|s| *s == r.net)
                    && r.probe.is_none()
                    && r.width_um.is_empty()
                    && !b.d.rules.width_um.contains_key(&r.net)
            })
            .ok_or("no return plane")?;
        charge(m, &runs[plane].net)?;
        let tip = split_spokes(&mut runs[plane], mv.to, pin.l, h)?;
        let r = &mut runs[mv.index];
        charge(m, &r.net)?;
        let mut trunk = relocate(b, runs, mv, false)?;
        let r = &mut runs[mv.index];
        require(!hole(r, trunk.z), "shared supply trunk")?;
        let (j, end, _) = edge(r, trunk.z, Some(trunk.layer)).ok_or("supply junction")?;
        r.lines.remove(j);
        trunk.z = end;
        charge(m, &runs[self.entry.index].net)?;
        let branch = relocate(b, runs, self.entry, false)?;
        let mut w = replay(b, runs)?;
        // Try simple bends before resorting to a grid search.
        for gap in [trunk, branch] {
            let r = &mut runs[gap.index];
            require(
                m.layers.as_ref().is_none_or(|s| s.contains(&gap.layer)),
                "inactive layer",
            )?;
            let mut restored = false;
            for path in crate::hdi::eco::local::paths(gap.a, gap.z, gap.layer) {
                charge(m, &r.net)?;
                if path
                    .iter()
                    .all(|&(x, y, l)| w.clear(&r.net, Shape::stroke(x, y, b.d.line), l))
                {
                    w.insert(&Run {
                        net: r.net.clone(),
                        lines: path.clone(),
                        ..Default::default()
                    })?;
                    r.lines.extend(path);
                    restored = true;
                    break;
                }
            }
            require(restored, "blocked tap trunk")?;
        }
        let ground = &b.d.ground;
        let mut joins = vec![];
        for &i in &b.nets[ground] {
            let a = &b.pins[i];
            if a.l != pin.l || a.at.taxicab(tip) > 5 * h {
                continue;
            }
            for &j in &b.nets[ground] {
                let z = &b.pins[j];
                if a.l == z.l && axial(a.at.minus(z.at)) && a.at.taxicab(z.at) == 2 * h {
                    joins.push((a.at.taxicab(tip), a.at, z.at));
                }
            }
        }
        joins.sort();
        for (_, a, z) in joins {
            charge(m, ground)?;
            if !w.clear(ground, Shape::stroke(a, z, b.d.line), pin.l) {
                continue;
            }
            runs[plane].lines.push((a, z, pin.l));
            if b.verify(runs).is_ok_and(|v| v == open) {
                event["return_bridge"] = json!([a, z]);
                return Ok(());
            }
            runs[plane].lines.pop();
        }
        Err("isolated plane branch".into())
    }
}

// A matched trace running between the two via rows can keep exactly
// the same length: move a section toward its return bend, shortening
// that bend by the depth of the new shoulder.
fn shift(r: &mut Run, sites: [Pt; 2], h: i32) -> Option<usize> {
    for (i, &(a, z, l)) in r.lines.iter().enumerate() {
        if !axial(z.minus(a)) {
            continue;
        }
        for (corner, tail) in [(a, z), (z, a)] {
            let mut adjacent = touches(r, corner)
                .into_iter()
                .filter(|s| s.0 != i && s.2 == l);
            let Some((j, end, _)) = adjacent.next() else {
                continue;
            };
            if adjacent.next().is_some() {
                continue;
            }
            let u = direction(tail.minus(corner));
            let n = direction(end.minus(corner));
            if !axial(n) || dot(n, u) != 0 || hole(r, corner) {
                continue;
            }
            let [p, q] = sites.map(|s| s.minus(corner));
            let depth = dot(p, n);
            let far = dot(p, u).max(dot(q, u)) + h;
            if depth.abs() >= h
                || dot(q, n) != depth
                || dot(p, u).min(dot(q, u)) < 0
                || far >= corner.taxicab(tail)
                || depth + h >= corner.taxicab(end)
            {
                continue;
            }
            let shoulder = corner.plus(scaled(u, far));
            let d = scaled(n, depth + h);
            let new = corner.plus(d);
            r.lines[i] = (tail, shoulder, l);
            r.lines[j] = (new, end, l);
            r.lines
                .extend([(shoulder, shoulder.plus(d), l), (shoulder.plus(d), new, l)]);
            return Some(l);
        }
    }
    None
}

fn withdraw(b: &Board, runs: &mut [Run], mv: Move, m: &mut Meter, sites: &[Pt]) -> Res<Gap> {
    let pin = &b.pins[mv.pin];
    let r = &mut runs[mv.index];
    charge(m, &r.net)?;
    let mut at = pin.at;
    for _ in 0..4 {
        let (i, next, _) = edge(r, at, Some(pin.l)).ok_or("surface branch")?;
        r.lines.remove(i);
        at = next;
        if at == mv.from || hole(r, at) {
            break;
        }
    }
    require(at == mv.from, "remote tap")?;
    let v = r
        .vias
        .iter_mut()
        .find(|v| v.at == at)
        .ok_or("missing barrel")?;
    v.at = mv.to;
    let (i, mut z, l) = edge(r, at, None).ok_or("branched barrel")?;
    require(l != pin.l, "no transition")?;
    r.lines.remove(i);
    // Include bends inside the new antipad clearance in the repair.
    let d = b.via(mv.to, None).pad(l) + b.d.line + 2 * b.spacing(&r.net);
    while sites.iter().any(|s| 4 * s.d2(z) < i64::from(d).pow(2)) {
        require(!hole(r, z), "occupied trunk")?;
        let (i, next, _) = edge(r, z, Some(l)).ok_or("trunk branch")?;
        r.lines.remove(i);
        z = next;
    }
    Ok(Gap {
        index: mv.index,
        a: mv.to,
        z,
        layer: l,
    })
}
impl Row {
    fn apply(
        self,
        b: &Board,
        m: &mut Meter,
        runs: &mut [Run],
        g: &Goals,
        h: i32,
        event: &mut Value,
    ) -> Res<()> {
        let sites = self.slide.map(|mv| mv.to);
        let lateral = runs.iter_mut().find_map(|r| {
            if !g.protected.contains(&r.net)
                || r.probe.is_some()
                || !r.width_um.is_empty()
                || b.d.rules.width_um.contains_key(&r.net)
                || b.d.coupled.iter().any(|p| p.nets.contains(&r.net))
            {
                return None;
            }
            let length = b.flight_length(r).ok()?;
            let layer = shift(r, sites, h)?;
            Some((r, layer, length))
        });
        let (line, layer, length) = lateral.ok_or("no matching corner")?;
        charge(m, &line.net)?;
        require(
            m.layers.as_ref().is_none_or(|s| s.contains(&layer))
                && (b.flight_length(line)? - length).abs() < 1e-8,
            "matched trace length",
        )?;
        event["matched"] = json!(line.net);
        let moves = [self.pull, self.slide[0], self.slide[1]];
        let targets = moves.map(|mv| mv.to);
        let mut gaps = vec![];
        for mv in moves {
            gaps.push(withdraw(b, runs, mv, m, &targets)?);
        }
        let mut w = replay(b, runs)?;
        for mv in moves {
            let r = &mut runs[mv.index];
            let p = &b.pins[mv.pin];
            let mut restored = false;
            for leg in rays(&r.net, p, mv.to, b) {
                charge(m, &r.net)?;
                if leg
                    .lines
                    .iter()
                    .all(|&(a, z, l)| w.clear(&r.net, Shape::stroke(a, z, b.d.line), l))
                {
                    w.insert(&Run {
                        net: r.net.clone(),
                        lines: leg.lines.clone(),
                        ..Default::default()
                    })?;
                    r.lines.extend(leg.lines);
                    restored = true;
                    break;
                }
            }
            require(restored, "blocked row launch")?;
        }
        for gap in gaps {
            link(&mut w, m, runs, gap)?;
            b.flight_length(&runs[gap.index])?;
        }
        Ok(())
    }
}

pub(in crate::hdi::route::endpoints::bus) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    g: &Goals,
    history: &mut Vec<Value>,
    layers: &[usize],
) {
    if !g.transfer
        || !g.retune
        || !m.flight
        || open.is_empty()
        || open
            .iter()
            .any(|k| g.protected.contains(k) || g.required.contains(k))
    {
        return;
    }
    let Some(h) =
        b.d.coupled
            .iter()
            .find_map(|c| c.via_pitch_um)
            .filter(|p| *p >= 8 && p % 2 == 0)
            .map(|p| p / 2)
    else {
        return;
    };
    let start = m.work;
    let spent = m.spent.clone();
    let mut attempts = vec![];
    'target: for k in open.clone() {
        if m.left(&k) == 0
            || !eligible(b, &k)
            || runs.iter().any(|r| r.net == k)
            || b.d.rules.width_um.contains_key(&k)
        {
            continue;
        }
        for (side, &id) in b.nets[&k].iter().enumerate() {
            let p = &b.pins[id];
            let q = &b.pins[b.nets[&k][1 - side]];
            let back = b.n() + 1 - p.l;
            if p.l != q.l || p.l == back || !layers.contains(&p.l) || !layers.contains(&back) {
                continue;
            }
            for tap in taps(b, runs, g, p, h) {
                for row in rows(b, runs, g, q, h) {
                    if charge(m, &k).is_err() {
                        continue 'target;
                    }
                    let mut next = runs.clone();
                    let mut event = json!({"net":k,"pin":p.id,"tap":[tap.entry.from,tap.entry.to,tap.supply.to],
                    "supply":b.pins[tap.supply.pin].id,"entry":b.pins[tap.entry.pin].id,
                    "surface":b.pins[row.pull.pin].id,"row":row.slide.map(|mv|&b.pins[mv.pin].id),"promoted":row.slide.map(|mv|mv.to),"accepted":false});
                    let apply = (|| -> Res<Vec<String>> {
                        tap.apply(b, m, &mut next, open, h, &mut event)?;
                        row.apply(b, m, &mut next, g, h, &mut event)?;
                        let at = tap.entry.from;
                        let mut signal = Run {
                            net: k.clone(),
                            lines: vec![(p.at, at, p.l)],
                            vias: vec![b.via(at, None)],
                            ..Default::default()
                        };
                        let mut w = replay(b, &next)?;
                        w.insert(&signal)?;
                        let before = m.work;
                        let path = cluster::search_grid(
                            &w,
                            &k,
                            [at, q.at],
                            layers,
                            m,
                            Some((back, q.l)),
                            Some(cluster::Grid::Exterior),
                        );
                        event["trunk_cost"] = json!(m.work - before);
                        let path = path.ok_or("blocked exterior")?;
                        signal.lines.extend(path.lines);
                        signal.vias.extend(path.vias);
                        b.flight_length(&signal)?;
                        next.push(signal);
                        let left = b.verify(&next)?;
                        require(
                            !left.contains(&k) && left.iter().all(|k| open.contains(k)),
                            "lost connection",
                        )?;
                        Ok(left)
                    })();
                    match apply {
                        Ok(left) => {
                            *runs = next;
                            *open = left;
                            event["accepted"] = json!(true);
                            attempts.push(event);
                            continue 'target;
                        }
                        Err(issue) => event["issue"] = json!(issue),
                    }
                    attempts.push(event)
                }
            }
        }
    }
    if m.work > start {
        let charges = m
            .spent
            .iter()
            .filter_map(|(k, &v)| {
                let delta = v - spent.get(k).copied().unwrap_or_default();
                (delta > 0).then_some((k, delta))
            })
            .collect::<Map<_, _>>();
        history.push(json!({"fanout_exchange":attempts,"cost":m.work-start,"charges":charges,"expanded":m.work}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shoulder_follows_the_bend_and_preserves_length() {
        for n in [Pt(1, 0), Pt(-1, 0), Pt(0, 1), Pt(0, -1)] {
            for sign in [-1, 1] {
                let u = Pt(n.1 * sign, -n.0 * sign);
                let at = |x, y| Pt(271, -317).plus(scaled(u, x)).plus(scaled(n, y));
                let mut r = Run {
                    lines: vec![(at(0, 0), at(90, 0), 3), (at(0, 60), at(0, 0), 3)],
                    ..Default::default()
                };
                let old = r.length();
                assert_eq!(shift(&mut r, [at(19, 1), at(59, 1)], 20), Some(3));
                assert_eq!(r.length(), old);
                assert!(r.lines.contains(&(at(0, 21), at(0, 60), 3)));
                assert!(r.lines.contains(&(at(79, 21), at(0, 21), 3)));
            }
        }
    }

    #[test]
    fn reject_branch_and_short_shoulder_without_moving_copper() {
        let sites = [Pt(19, 1), Pt(59, 1)];
        for lines in [
            vec![(Pt(0, 0), Pt(79, 0), 1), (Pt(0, 0), Pt(0, 50), 1)],
            vec![(Pt(0, 0), Pt(80, 0), 1), (Pt(0, 0), Pt(0, 21), 1)],
            vec![(Pt(0, 0), Pt(80, 0), 1), (Pt(0, 0), Pt(0, 50), 2)],
            vec![
                (Pt(0, 0), Pt(80, 0), 1),
                (Pt(0, 0), Pt(0, 50), 1),
                (Pt(0, 0), Pt(-50, 0), 1),
            ],
        ] {
            let mut r = Run {
                lines: lines.clone(),
                ..Default::default()
            };
            assert_eq!(shift(&mut r, sites, 20), None);
            assert_eq!(r.lines, lines);
        }
    }
}
