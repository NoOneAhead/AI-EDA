//! Ordinary bus connections after the timing-sensitive group has settled.
//! Candidate traces overlay immutable access taps. Only a compatible
//! lane allocation becomes copper, then the ordinary solver handles gaps.
use super::*;

// Retain a bounded choice of two-bend lanes or a single-layer maze path.
fn candidates(w: &World, k: &str, a: Pt, z: Pt, l: usize, m: &mut Meter) -> Vec<Run> {
    let b = w.b;
    let mut result = vec![];
    let (xs, ys) = cluster::lattice(b, a, z);
    let mut lanes = xs
        .into_iter()
        .map(|x| (Pt(x, a.1), Pt(x, z.1)))
        .chain(ys.into_iter().map(|y| (Pt(a.0, y), Pt(z.0, y))))
        .collect::<Vec<_>>();
    lanes.sort_by_key(|&(u, v)| (a.taxicab(u) + v.taxicab(z), u.taxicab(v)));
    for (u, v) in lanes {
        if m.left(k) == 0 || result.len() >= 3 {
            break;
        }
        m.spend(k, 1);
        let spans = [(a, u), (u, v), (v, z)];
        if !spans
            .iter()
            .all(|&(p, q)| p == q || w.clear(k, Shape::stroke(p, q, b.d.line), l))
        {
            continue;
        }
        let mut leg = Run {
            net: k.to_owned(),
            ..Run::default()
        };
        for (p, q) in spans {
            append(&mut leg, p, q, l)
        }
        if !leg.lines.is_empty() && !result.iter().any(|r: &Run| r.lines == leg.lines) {
            result.push(leg)
        }
    }
    if result.is_empty() && m.left(k) > 12 {
        let cap = m.cap;
        m.cap = m.cap.min(m.work.saturating_add(900));
        if let Some(r) = cluster::weave(w, k, a, z, &[l], m) {
            debug_assert!(r.vias.is_empty());
            result.push(r)
        }
        m.cap = cap;
    }
    result
}

// Vertices are candidate runs, grouped by net. Edges denote copper conflicts.
// A trial only commits if all displaced nets can be assigned again.
struct Paths {
    names: Vec<String>,
    pool: Vec<Run>,
    choices: Vec<Vec<usize>>,
    conflicts: Vec<Set<usize>>,
}
impl Paths {
    fn place(
        &self,
        group: usize,
        current: &mut Vec<Option<usize>>,
        held: &mut Set<usize>,
        m: &mut Meter,
        depth: usize,
        quota: &mut usize,
    ) -> bool {
        let k = &self.names[group];
        let mut ways = Vec::new();
        for &id in &self.choices[group] {
            if *quota == 0 || m.left(k) == 0 {
                break;
            }
            *quota -= 1;
            m.spend(k, 1);
            let victims = current
                .iter()
                .enumerate()
                .filter_map(|(i, key)| {
                    key.is_some_and(|j| self.conflicts[id].contains(&j))
                        .then_some(i)
                })
                .collect::<Vec<_>>();
            if victims.is_empty() {
                current[group] = Some(id);
                return true;
            }
            if depth > 0 && victims.len() <= 2 && victims.iter().all(|j| !held.contains(j)) {
                ways.push((victims.len(), self.conflicts[id].len(), id, victims));
            }
        }
        ways.sort();
        held.insert(group);
        let mut ok = false;
        for (_, _, id, victims) in ways {
            if *quota == 0 {
                break;
            }
            let mut next = current.clone();
            next[group] = Some(id);
            for &j in &victims {
                next[j] = None;
            }
            if victims
                .iter()
                .all(|&j| self.place(j, &mut next, held, m, depth - 1, quota))
            {
                *current = next;
                ok = true;
                break;
            }
        }
        held.remove(&group);
        ok
    }
}

fn allocate(
    b: &Board,
    m: &mut Meter,
    fans: &Map<usize, Run>,
    fixed: &mut Vec<Run>,
    history: &mut Vec<Value>,
) -> Res<()> {
    let before = m.work;
    let mut paths = Paths {
        names: vec![],
        pool: vec![],
        choices: vec![],
        conflicts: vec![],
    };
    let w = build(b, fixed, fans)?;
    let active = (1..=b.n())
        .filter(|l| {
            !b.d.planes.contains_key(l) && m.layers.as_ref().is_none_or(|set| set.contains(l))
        })
        .collect::<Vec<_>>();
    let mut stalled = vec![];
    for (k, ids) in &b.nets {
        if ids.len() != 2
            || b.plane(k).is_some()
            || b.d.coupled.iter().any(|c| c.nets.contains(k))
            || fixed.iter().any(|r| r.net == *k)
            || b.d.pairs.iter().any(|(a, z, _)| k == a || k == z)
        {
            continue;
        }
        let tips = [ids[0], ids[1]];
        if !tips.iter().all(|&i| b.pins[i].array)
            || b.pins[tips[0]].id.split('.').next() == b.pins[tips[1]].id.split('.').next()
        {
            continue;
        }
        let [Some(a), Some(z)] =
            tips.map(|i| fans.get(&i).and_then(|r| r.vias.last().map(|v| v.at)))
        else {
            continue;
        };
        let mut options = vec![];
        {
            let legs = active
                .iter()
                .flat_map(|&l| candidates(&w, k, a, z, l, m))
                .collect::<Vec<_>>();
            for leg in legs {
                let mut edges = Set::new();
                let peers = paths.pool.iter().enumerate().filter(|(_, r)| r.net != *k);
                if m.left(k) == 0 || m.left(k) < peers.clone().count() {
                    break;
                }
                for (j, r) in peers {
                    m.spend(k, 1);
                    if leg.lines.iter().any(|&(x, y, l)| {
                        let s = Shape::stroke(x, y, b.d.line);
                        r.lines.iter().any(|&(a, z, h)| {
                            l == h
                                && s.too_close(
                                    Shape::stroke(a, z, b.d.line),
                                    b.spacing(k).max(b.spacing(&r.net)),
                                )
                        })
                    }) {
                        edges.insert(j);
                        paths.conflicts[j].insert(paths.pool.len());
                    }
                }
                options.push(paths.pool.len());
                paths.pool.push(leg);
                paths.conflicts.push(edges);
            }
        }
        if !options.is_empty() {
            paths.names.push(k.to_owned());
            paths.choices.push(options);
        } else {
            stalled.push(k.clone());
        }
    }
    for group in &mut paths.choices {
        group.sort_by_key(|&id| (paths.conflicts[id].len(), paths.pool[id].length()))
    }
    let mut chosen = vec![None; paths.names.len()];
    let mut order = (0..chosen.len()).collect::<Vec<_>>();
    order.sort_by_key(|&i| {
        (
            paths.choices[i].len(),
            Reverse(
                paths.choices[i]
                    .iter()
                    .map(|&v| paths.conflicts[v].len())
                    .sum::<usize>(),
            ),
        )
    });
    if !m.array_radius.is_empty() {
        // A short fixed lane consumes less of the shared corridor. Leave
        // the farther reaches to the subsequent multilayer trunk search.
        order.sort_by_key(|&i| {
            let k = &paths.names[i];
            let ids = &b.nets[k];
            if m.array_radius.contains_key(k) {
                b.pins[ids[0]].at.taxicab(b.pins[ids[1]].at)
            } else {
                i32::MAX
            }
        });
    }
    for i in order {
        paths.place(i, &mut chosen, &mut Set::new(), m, 5, &mut 1900);
    }
    let mut accepted = vec![];
    for id in chosen.into_iter().flatten() {
        let mut r = paths.pool[id].clone();
        for i in &b.nets[&r.net] {
            r.vias.extend(fans[i].vias.clone());
            r.lines.extend(&fans[i].lines)
        }
        if b.flight_length(&r).is_ok() {
            accepted.push(r.net.clone());
            fixed.push(r)
        }
    }
    build(b, fixed, fans)?;
    let mut row = json!({"mesh":true,"tracks":paths.pool.len(),"groups":paths.names,"unreachable":stalled,"assigned":accepted,"work":m.work-before});
    if !m.array_radius.is_empty() {
        row["short_first_radius_um"] = json!(m.array_radius);
    }
    history.push(row);
    Ok(())
}

// Only isolated ground stitches are eligible. Never remove a launch via or
// one touched by a ground track. Review every transition and ground again.
fn returns(
    b: &Board,
    m: &mut Meter,
    fixed: &mut Vec<Run>,
    hold: &Set<String>,
    fans: &Map<usize, Run>,
) -> Res<Value> {
    let initial = m.work;
    let Some(j) = fixed.iter().position(|r| r.net == b.d.ground) else {
        return Ok(Value::Null);
    };
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|c| c.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    let limit = b.d.coupled.iter().map(|c| c.stitch).max().unwrap_or(pitch);
    let mut slots = Map::<Pt, usize>::new();
    for p in &b.pins {
        if p.net.is_empty() || hold.contains(&p.net) || !p.array || b.plane(&p.net).is_some() {
            continue;
        }
        for dx in [-pitch / 2, pitch / 2] {
            for dy in [-pitch / 2, pitch / 2] {
                *slots.entry(p.at.plus(Pt(dx, dy))).or_default() += 1;
            }
        }
    }
    let baseline = b.verify(fixed)?;
    let sound = |test: &[Run]| {
        pair::review(b, test).is_ok()
            && b.verify(test)
                .is_ok_and(|open| open.iter().all(|k| baseline.contains(k)))
    };
    let mut changed = vec![];
    let size = fixed[j].vias.len();
    for i in (0..size).rev() {
        let old = fixed[j].vias[i].at;
        let load = *slots.get(&old).unwrap_or(&0);
        if load == 0
            || fixed[j].lines.iter().any(|&(a, z, _)| {
                Shape::stroke(a, z, b.d.line).touches(Shape::circle(old, fixed[j].vias[i].land))
            })
        {
            continue;
        }
        let mut next = fixed.clone();
        let prior = next[j].vias.remove(i);
        if m.left(&b.d.ground) == 0 {
            break;
        }
        m.spend(&b.d.ground, 1);
        if sound(&next) {
            *fixed = next;
            changed.push(json!({"from":old,"removed":true}));
            continue;
        }
        let w = build(b, &next, fans)?;
        let distance = (limit * 2 / pitch).min(8);
        let mut options = vec![];
        for x in -distance..=distance {
            for y in -distance..=distance {
                let at = old.plus(Pt(x * pitch, y * pitch));
                let other = slots.get(&at).copied().unwrap_or_default();
                if other < load {
                    options.push((other, at.d2(old), at))
                }
            }
        }
        options.sort();
        for (other, _, at) in options {
            if m.left(&b.d.ground) == 0 {
                break;
            }
            m.spend(&b.d.ground, 1);
            let mut v = prior.clone();
            v.at = at;
            if b.validate(&v).is_err() || !w.drill(&b.d.ground, &v) {
                continue;
            }
            next[j].vias.insert(i, v);
            if sound(&next) {
                *fixed = next;
                changed.push(json!({"from":old,"to":at,"neighbors":[load,other]}));
                break;
            }
            next[j].vias.remove(i);
        }
    }
    Ok(json!({"return_changes":changed,"expanded":m.work-initial}))
}

// First try to close the reference planes while retaining every fan. If
// necessary, release two-terminal reservations first, then all placeholders.
// The timing group and captured copper remain active in every attempt.

fn planes(
    b: &Board,
    m: &mut Meter,
    fans: &mut Map<usize, Run>,
    fixed: &mut Vec<Run>,
    history: &mut Vec<Value>,
) -> Res<()> {
    let mut missing = b.verify(fixed)?;
    let start = m.work;
    let mut trials = vec![];
    for k in b.d.planes.values().collect::<Set<_>>() {
        if !missing.contains(k) || m.left(k) == 0 {
            continue;
        }
        for mask in 0..=2 {
            let mut r = fixed
                .iter()
                .find(|r| &r.net == k)
                .cloned()
                .unwrap_or_else(|| Run {
                    net: k.clone(),
                    ..Run::default()
                });
            let mut available = fans.clone();
            if mask == 1 {
                available.retain(|_, r| b.nets[&r.net].len() > 2)
            }
            if mask == 2 {
                available.clear()
            }
            let mut w = build(b, fixed, &available)?;
            let prior = m.work;
            if recover::supply(&mut w, k, &mut r, m).is_err() {
                continue;
            }
            let mut test = fixed.clone();
            test.retain(|s| s.net != *k);
            test.push(r);
            let complete = b
                .verify(&test)
                .is_ok_and(|v| !v.contains(k) && v.iter().all(|h| missing.contains(h)));
            let mut dropped = Set::<String>::new();
            if complete {
                let mut restore = build(b, &test, &available)?;
                for (&i, s) in fans.iter() {
                    if available.contains_key(&i)
                        || dropped.contains(&s.net)
                        || test.iter().any(|q| q.net == s.net)
                    {
                        continue;
                    }
                    if m.left(&s.net) == 0 {
                        dropped.insert(s.net.clone());
                        continue;
                    }
                    m.spend(&s.net, 1);
                    if restore.insert(s).is_ok() {
                        available.insert(i, s.clone());
                    } else {
                        dropped.insert(s.net.clone());
                        available.retain(|_, r| s.net != r.net);
                        restore = build(b, &test, &available)?;
                    }
                }
                available.retain(|_, s| !dropped.contains(&s.net));
                *fixed = test;
                *fans = available;
                missing.retain(|h| h != k);
            }
            trials.push(json!({"net":k,"mask":mask,"expanded":m.work-prior,"complete":complete,"displaced":dropped}));
            if complete {
                break;
            }
        }
    }
    history.push(json!({"preflight":trials,"cost":m.work-start}));
    Ok(())
}

// Use the more exposed end on either array. A common rotation or a
// reversal of the pin list cannot reverse this rank. Explicit priorities
// disable both automatic tie breakers. No change to the board's rules.
fn ordinary_ranks(b: &Board, goals: &domains::Goals) -> Map<String, i32> {
    let centers =
        b.d.parts
            .iter()
            .map(|p| (p.id.as_str(), p.at))
            .collect::<Map<_, _>>();
    b.nets
        .iter()
        .filter_map(|(k, ids)| {
            if goals.required.contains(k)
                || goals.protected.contains(k)
                || !domains::augment::eligible(b, k)
            {
                return None;
            }
            let radius = |i: usize| {
                let p = &b.pins[i];
                let (part, _) = p.id.split_once('.')?;
                let d = p.at.minus(*centers.get(part)?);
                Some(d.0.abs().max(d.1.abs()))
            };
            Some((k.clone(), radius(ids[0])?.max(radius(ids[1])?)))
        })
        .collect()
}

pub(super) fn route(
    b: &Board,
    m: &mut Meter,
    fans: &mut Map<usize, Run>,
    fixed: &mut Vec<Run>,
    protected: &Set<String>,
    history: &mut Vec<Value>,
    goals: Option<&domains::Goals>,
) -> Res<()> {
    let moved = returns(b, m, fixed, protected, fans)?;
    if !moved.is_null() {
        history.push(moved)
    }
    planes(b, m, fans, fixed, history)?;
    if let Some(goals) = goals
        && m.work < m.cap
    {
        domains::reserve(b, m, fixed, fans, history, goals)?;
        if goals.retune
            && b.d.rules.priority.is_empty()
            && m.work < m.cap
            && b.verify(fixed)?
                .iter()
                .all(|k| !goals.protected.contains(k))
        {
            m.array_radius = ordinary_ranks(b, goals);
        }
    }
    allocate(b, m, fans, fixed, history)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exposed_end_is_symmetric_and_respects_net_classes() {
        let chip = |id: &str, x: i32, offset: i32| {
            json!({"id":id,"at":[x,8000],"mpn":id,"bind":{"A1":"LINK","A2":"BUSY"},
                "package":{"source":{"scope":"synthetic"},"kind":"LGA","height":1000,
                "body":[4400,4600],"court":100,"tolerance":0,
                "lands":{"p":{"size":[400,400],"mask":[500,500],"paste":[400,400],"rect":false}},
                "sites":[["A1","A","passive",[offset,-500],"p"],["A2","B","passive",[0,1000],"p"]]}})
        };
        let q = json!({"size":[20000,16000],"process":"ML23","grid":100,"line":150,"gap":150,
            "copper":[18,18,18,18],"dielectric":[80,1000,80],"ground":"GND","planes":{},
            "parts":[chip("L",5000,650),chip("R",15000,-1300)]});
        let mut b = Board::compile(parse(&q).unwrap(), &library().unwrap()).unwrap();
        let mut g = domains::Goals::declare(&b, &json!({"bus_domains":{"retune":true}}), true)
            .unwrap()
            .unwrap();
        g.protected.insert("BUSY".into());
        let expected = Map::from([("LINK".into(), 1300)]);
        assert_eq!(ordinary_ranks(&b, &g), expected);
        b.nets.get_mut("LINK").unwrap().reverse();
        assert_eq!(ordinary_ranks(&b, &g), expected);
        g.required.insert("LINK".into());
        assert!(ordinary_ranks(&b, &g).is_empty());
        g.required.remove("LINK");
        let i = b.nets["LINK"][0];
        b.pins[i].array = false;
        assert!(ordinary_ranks(&b, &g).is_empty());
    }
}
