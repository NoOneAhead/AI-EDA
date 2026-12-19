//! Change only strokes incident on moved SMD centres. A plane leaf via may
//! slide with its pad when the old drill violates the new mask opening.
use super::*;
pub(in crate::hdi) mod probe;

type Line = (Pt, Pt, usize);
struct Tail {
    line: usize,
    from: Pt,
    to: Pt,
    layer: usize,
    drill: Option<(usize, Pt)>,
}
#[derive(Default)]
pub(in crate::hdi) struct Meter {
    pub(in crate::hdi) work: usize,
    pub(in crate::hdi) cap: usize,
    pub(in crate::hdi) active: Set<String>,
    pub(in crate::hdi) blocked: Option<String>,
}
impl Meter {
    fn step(&mut self) -> Res<()> {
        require(self.work < self.cap, "local ECO budget exhausted")?;
        self.work += 1;
        Ok(())
    }
}

// For a staircase we admit either 45-degree bend orientation, then orthogonal
// bends. Each tested path consumes one unit, as does each tested drill site.
pub(in crate::hdi) fn paths(p: Pt, q: Pt, l: usize) -> Vec<Vec<Line>> {
    if p == q {
        return vec![];
    }
    let d = q.minus(p);
    let a = d.0.abs().min(d.1.abs());
    let diag = Pt(d.0.signum() * a, d.1.signum() * a);
    let mut paths = vec![];
    for m in [p.plus(diag), q.minus(diag), Pt(p.0, q.1), Pt(q.0, p.1)] {
        let path = [(p, m, l), (m, q, l)]
            .into_iter()
            .filter(|(x, y, _)| x != y)
            .collect::<Vec<_>>();
        if !paths.contains(&path) {
            paths.push(path)
        }
    }
    paths
}

fn plane_leaf(b: &Board, r: &Run, idx: usize, p: Pt) -> Option<usize> {
    let layer = b.plane(&r.net)?;
    let (i, v) = r.vias.iter().enumerate().find(|(_, v)| v.at == p)?;
    if v.drill != Drill::Through
        || v.vip
        || !v.layers().contains(&layer)
        || !v.nfp.is_empty()
        || v.backdrill.is_some()
    {
        return None;
    }
    let s = Shape::circle(v.at, v.land);
    if r.lines.iter().enumerate().any(|(j, &(x, z, l))| {
        j != idx && v.layers().contains(&l) && s.touches(Shape::stroke(x, z, b.trace_width(r, j)))
    }) || r
        .probe
        .is_some_and(|(x, _)| s.touches(Shape::circle(x, 500)))
        || b.pins
            .iter()
            .any(|a| a.net == r.net && s.touches(a.shape()))
    {
        return None;
    }
    Some(i)
}
fn plan(b: &Board, r: &Run, moved: &Map<(Pt, usize), Pt>) -> Res<(Run, Vec<Tail>)> {
    let mut keep = Run {
        net: r.net.clone(),
        probe: r.probe,
        ..Run::default()
    };
    let mut tails = vec![];
    let mut hits = Set::new();
    let mut removed = Set::new();
    for (j, &(x, z, l)) in r.lines.iter().enumerate() {
        let a = moved.get(&(x, l));
        let c = moved.get(&(z, l));
        if a.is_none() && c.is_none() {
            if let Some(&width) = r.width_um.get(&j) {
                keep.width_um.insert(keep.lines.len(), width);
            }
            keep.lines.push((x, z, l));
            continue;
        }
        if a.is_some() {
            hits.insert((x, l));
        }
        if c.is_some() {
            hits.insert((z, l));
        }
        let (from, to, drill) = match (a, c) {
            (Some(&p), Some(&q)) => (p, q, None),
            (Some(&p), None) => (
                p,
                z,
                plane_leaf(b, r, j, z).map(|i| (i, z.plus(p.minus(x)))),
            ),
            (None, Some(&p)) => (
                p,
                x,
                plane_leaf(b, r, j, x).map(|i| (i, x.plus(p.minus(z)))),
            ),
            _ => unreachable!(),
        };
        if let Some((i, _)) = drill {
            require(removed.insert(i), "ambiguous plane leaf")?;
        }
        tails.push(Tail {
            line: j,
            from,
            to,
            layer: l,
            drill,
        });
    }
    require(
        hits.len() == moved.len(),
        "missing explicit terminal centre",
    )?;
    keep.vias = r
        .vias
        .iter()
        .enumerate()
        .filter(|(i, _)| !removed.contains(i))
        .map(|(_, v)| v.clone())
        .collect();
    Ok((keep, tails))
}
fn connect(w: &mut World, r: &mut Run, tail: &Tail, m: &mut Meter) -> Res<Vec<Line>> {
    let mut sites = vec![tail.to];
    if let Some((_, at)) = tail.drill {
        sites.push(at);
        let g = w.b.d.grid;
        for n in 1..=6 {
            for d in [Pt(n * g, 0), Pt(-n * g, 0), Pt(0, n * g), Pt(0, -n * g)] {
                sites.push(at.plus(d));
            }
        }
    }
    let mut tried = Set::new();
    for end in sites {
        if !tried.insert(end) {
            continue;
        }
        let via = if let Some((i, _)) = tail.drill {
            m.step()?;
            let mut v = r.vias[i].clone();
            v.at = end;
            if !w.drill(&r.net, &v) {
                continue;
            }
            Some(v)
        } else {
            None
        };
        for lines in paths(tail.from, end, tail.layer) {
            m.step()?;
            if lines
                .iter()
                .all(|&(a, z, l)| w.clear(&r.net, Shape::stroke(a, z, w.b.width(&r.net)), l))
            {
                let branch = Run {
                    net: r.net.clone(),
                    lines,
                    vias: via.iter().cloned().collect(),
                    ..Run::default()
                };
                w.insert(&branch)?;
                if let (Some((i, _)), Some(v)) = (tail.drill, via) {
                    r.vias[i] = v;
                }
                return Ok(branch.lines);
            }
        }
    }
    Err(format!(
        "E_ECO no local path {} L{} {:?}",
        r.net, tail.layer, tail.from
    ))
}

pub(in crate::hdi) fn apply(
    b: &Board,
    seed: &[Run],
    edits: &[Edit],
    m: &mut Meter,
    lib: &Value,
) -> Res<(Board, Vec<Run>, Value)> {
    require(!edits.is_empty() && edits.len() <= 32, "local ECO scope")?;
    let mut deck = b.d.clone();
    let mut seen = Set::new();
    for edit in edits {
        let Edit::Move { id, at, rot } = edit;
        require(
            !deck.rules.fixed.contains(id) && seen.insert(id),
            "fixed or repeated part",
        )?;
        let p = deck
            .parts
            .iter_mut()
            .find(|p| p.id == *id)
            .ok_or("E_ECO unknown part")?;
        require(*at != p.at || rot.is_some_and(|r| r != p.rot), "no change")?;
        require(
            at.0 >= 0 && at.1 >= 0 && at.0 <= deck.size.0 && at.1 <= deck.size.1,
            "outside board",
        )?;
        for k in p.bind.values().filter(|k| !k.is_empty()) {
            require(
                !deck.locked.contains(k)
                    && !deck.coupled.iter().any(|c| c.nets.contains(k))
                    && !deck.pairs.iter().any(|(x, y, _)| x == k || y == k),
                "protected net",
            )?;
        }
        p.at = *at;
        if let Some(angle) = rot {
            p.rot = *angle
        }
    }
    let next = Board::compile(deck, lib)?;
    require(next.pins.len() == b.pins.len(), "pin count")?;
    let mut pins = Map::<String, Map<(Pt, usize), Pt>>::new();
    for (old, new) in b.pins.iter().zip(&next.pins) {
        require(
            old.id == new.id && old.net == new.net && old.l == new.l,
            "pin changed",
        )?;
        if old.at == new.at {
            continue;
        }
        require(
            old.land
                .as_ref()
                .is_some_and(|l| l.pth_um.is_none() && l.vip_um.is_empty()),
            "fixed hole",
        )?;
        if !old.net.is_empty() {
            let key = &old.net;
            m.active.insert(key.clone());
            let targets = pins.entry(key.clone()).or_default();
            require(
                targets.insert((old.at, old.l), new.at).is_none(),
                "ambiguous pad",
            )?;
        }
    }
    require(!pins.is_empty(), "no affected contacts")?;
    let mut plans = Map::new();
    let mut w = World::new(&next)?;
    for (i, r) in seed.iter().enumerate() {
        m.blocked = Some(r.net.clone());
        if let Some(contacts) = pins.get(&r.net) {
            // Only a nominal tail may move. Preserve unrelated flares
            // byte for byte, relabel their line numbers after the edit.
            require(
                r.width_um.is_empty()
                    || (b
                        .d
                        .rules
                        .power
                        .as_ref()
                        .is_some_and(|p| p["spread_max_um"].is_number())
                        && r.width_um.values().all(|&u| u >= b.width(&r.net))),
                "local ECO cannot move a width transition",
            )?;
            let (keep, tails) = plan(b, r, contacts)?;
            require(
                tails.iter().all(|t| !r.width_um.contains_key(&t.line)),
                "local ECO cannot move a width transition",
            )?;
            w.insert(&keep)?;
            plans.insert(i, tails);
        } else {
            w.insert(r)?;
        }
    }
    require(plans.len() == pins.len(), "missing run")?;
    let mut runs = seed.to_vec();
    let mut delta = vec![];
    let total = seed.iter().map(|r| r.lines.len()).sum::<usize>();
    let mut cut = 0;
    let mut placed = 0;
    let mut count = 0;
    let mut via_count = 0;
    for (i, tails) in plans {
        let r = &mut runs[i];
        m.blocked = Some(r.net.clone());
        let mut replacements = Map::new();
        let start = m.work;
        let mut added = 0;
        for tail in &tails {
            let lines = connect(&mut w, r, tail, m)?;
            added += lines.len();
            replacements.insert(tail.line, lines);
        }
        let old = &seed[i];
        r.lines.clear();
        r.width_um.clear();
        for (j, &line) in old.lines.iter().enumerate() {
            if let Some(new) = replacements.remove(&j) {
                r.lines.extend(new);
            } else {
                if let Some(&width) = old.width_um.get(&j) {
                    r.width_um.insert(r.lines.len(), width);
                }
                r.lines.push(line);
            }
        }
        let via_changes = old
            .vias
            .iter()
            .zip(&r.vias)
            .enumerate()
            .filter(|(_, (v, u))| v.at != u.at)
            .map(|(j, (v, u))| json!({"index":j,"from":v.at,"to":u.at}))
            .collect::<Vec<_>>();
        via_count += via_changes.len();
        cut += tails.len();
        placed += added;
        count += usize::from(*r != *old);
        delta.push(json!({"net":r.net,"segments_replaced":tails.len(),"added":added,"moved_vias":via_changes,"expanded":m.work-start,"length_delta_um":r.length()-old.length()}));
    }
    m.blocked = None;
    require(next.verify(&runs)?.is_empty(), "local ECO open")?;
    let report = json!({"touched":m.active,"changed":count,"retained":seed.len()-count,"net_count":seed.len(),"segments_old":total,"segments_retained":total-cut,"segments_added":placed,"vias_moved":via_count,"details":delta});
    Ok((next, runs, report))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bend_choices_are_distinct_and_connected_in_every_quadrant() {
        let p = Pt(50, 70);
        assert!(paths(p, p, 1).is_empty());
        for x in [-200, 0, 200] {
            for y in [-200, -150, 0, 150, 200] {
                let q = p.plus(Pt(x, y));
                if p == q {
                    continue;
                }
                let choices = paths(p, q, 4);
                assert!(!choices.is_empty());
                for (i, path) in choices.iter().enumerate() {
                    assert!(!choices[..i].contains(path));
                    let mut cursor = p;
                    for &(a, b, l) in path {
                        assert_eq!(cursor, a);
                        assert_eq!(l, 4);
                        assert_ne!(a, b);
                        assert!(a.0 == b.0 || a.1 == b.1 || a.0.abs_diff(b.0) == a.1.abs_diff(b.1));
                        cursor = b;
                    }
                    assert_eq!(cursor, q);
                }
            }
        }
    }
    #[test]
    fn budget_never_restarts_on_failed_site() {
        for cap in [0, 1, 2, 10] {
            let mut m = Meter {
                cap,
                ..Default::default()
            };
            for trial in 0..cap + 5 {
                assert_eq!(m.step().is_ok(), trial < cap);
            }
            assert_eq!(m.work, cap);
        }
    }
}
