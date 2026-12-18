//! Replace a group of escape vias fed by one surface junction. Keep the
//! far barrels, the rest of the tree and every unrelated net in place.
use super::*;
mod link;

struct Arm {
    hole: Pt,
    end: Pt,
    lines: Vec<usize>,
}

// Only a straight-through barrel of degree two can be withdrawn. Stop at
// any junction, change of interior layer, or cycle. A final board check
// also covers contacts at crossings or along the interior of a segment.
fn groups(r: &Run, n: usize) -> Map<(Pt, usize), Vec<Arm>> {
    let mut groups = Map::new();
    if !r.width_um.is_empty()
        || r.vias.iter().any(|v| {
            v.drill != crate::hdi::stack::Drill::Through
                || v.first != 1
                || v.last != n
                || !v.nfp.is_empty()
                || v.vip
                || v.filled
                || v.capped
                || v.backdrill.is_some()
        })
    {
        return groups;
    }
    let holes = r.vias.iter().map(|v| v.at).collect::<Set<_>>();
    let mut adj = Map::<Pt, Vec<(usize, usize, Pt)>>::new();
    for (i, &(x, y, l)) in r.lines.iter().enumerate() {
        adj.entry(x).or_default().push((i, l, y));
        adj.entry(y).or_default().push((i, l, x));
    }
    for (&hub, edges) in &adj {
        if !holes.contains(&hub) || edges.len() < 3 {
            continue;
        }
        for &(first, face, hole) in edges {
            if !(face == 1 || face == n) || !holes.contains(&hole) {
                continue;
            }
            let mut at = hole;
            let mut ids = vec![first];
            let mut level = None;
            while adj[&at].len() == 2 && ids.len() <= r.lines.len() {
                let Some(&(i, l, z)) = adj[&at].iter().find(|e| Some(&e.0) != ids.last()) else {
                    break;
                };
                if l == 1 || l == n || level.is_some_and(|v| v != l) {
                    break;
                }
                level = Some(l);
                ids.push(i);
                if holes.contains(&z) {
                    if z != hub && z != hole {
                        groups
                            .entry((hub, face))
                            .or_insert_with(Vec::new)
                            .push(Arm {
                                hole,
                                end: z,
                                lines: ids,
                            });
                    }
                    break;
                }
                at = z;
            }
        }
    }
    groups.retain(|_, arms| {
        let distinct = arms
            .iter()
            .flat_map(|arm| [arm.hole, arm.end])
            .collect::<Set<_>>();
        arms.len() >= 2 && distinct.len() == arms.len() * 2
    });
    groups
}

// Reserve a share during a tap substitution or an augmenting search. This is
// part of the original per-net allowance, never an increase in the cap.
pub(in crate::hdi::route::endpoints::bus) fn reserve(
    b: &Board,
    m: &mut Meter,
    runs: &[Run],
    goals: &Goals,
) -> Map<String, usize> {
    let mut hold = Map::new();
    if goals.transfer && goals.augment && m.flight {
        for r in runs {
            let k = &r.net;
            if goals.power.contains(k)
                && !goals.planes.contains(k)
                && !goals.protected.contains(k)
                && !m.held.contains_key(k)
                && !groups(r, b.n()).is_empty()
            {
                let keep = m.left(k).min(m.per_net / 3);
                if keep > 0 {
                    hold.insert(k.clone(), keep);
                }
            }
        }
    }
    m.held.extend(hold.clone());
    hold
}

fn detach(wire: &mut Run, arms: &[Arm]) -> Set<Pt> {
    let remove = arms
        .iter()
        .flat_map(|a| a.lines.iter().copied())
        .collect::<Set<_>>();
    let mut i = 0;
    wire.lines.retain(|_| {
        i += 1;
        !remove.contains(&(i - 1))
    });
    wire.vias.retain(|v| !arms.iter().any(|a| a.hole == v.at));
    wire.vias
        .iter()
        .map(|v| v.at)
        .filter(|p| !arms.iter().any(|a| a.end == *p))
        .collect()
}

struct Attempt<'a> {
    b: &'a Board,
    arms: &'a [Arm],
    index: usize,
    face: usize,
    layers: &'a [usize],
    pins: [&'a Pin; 2],
}
impl Attempt<'_> {
    fn apply(
        &self,
        m: &mut Meter,
        next: &mut Vec<Run>,
        row: &mut Value,
    ) -> Res<(Vec<String>, Vec<Pt>)> {
        let Self {
            b,
            index,
            arms,
            face,
            layers,
            pins: [a, z],
        } = *self;
        let targets = detach(&mut next[index], arms);
        let mut w = replay(b, next)?;
        let k = &a.net;
        let reach = m.array_radius[k].saturating_mul(2);
        let before = m.work;
        // Search toward the congested group, starting at the remote pin.
        let signal = cluster::search_grid(
            &w,
            k,
            [a.at, z.at],
            layers,
            m,
            Some((a.l, z.l)),
            Some(cluster::Grid::Detour(reach)),
        );
        row["signal_work"] = json!(m.work - before);
        let signal = signal.ok_or("signal path")?;
        require(
            signal
                .vias
                .iter()
                .any(|v| arms.iter().any(|a| v.at == a.hole)),
            "no transferred hole",
        )?;
        row["length_um"] = json!(b.flight_length(&signal)?);
        w.insert(&signal)?;
        next.push(signal);
        let wire = &mut next[index];
        let back = b.n() + 1 - face;
        let mut legs = vec![];
        let mut anchors = vec![];
        for arm in arms {
            let start = arm.end;
            let &near = targets
                .iter()
                .min_by_key(|p| p.taxicab(start))
                .ok_or("tree anchor")?;
            let mark = m.work;
            let route = cluster::search_grid(
                &w,
                &wire.net,
                [start, near],
                layers,
                m,
                Some((back, back)),
                Some(cluster::Grid::Tree(reach, &targets)),
            );
            let mut leg = json!({"from":start,"work":m.work-mark});
            if let Some(r) = route {
                w.insert(&r)?;
                let contact = r.lines.first().ok_or("empty tree path")?.0;
                anchors.push(contact);
                leg["to"] = json!(contact);
                leg["added"] = json!(r.vias.iter().map(|v| v.at).collect::<Vec<_>>());
                wire.lines.extend(r.lines);
                wire.vias.extend(r.vias);
                legs.push(leg);
            } else {
                legs.push(leg);
                row["legs"] = json!(legs);
                return Err("tree path".into());
            }
        }
        row["legs"] = json!(legs);
        row["segments_um"] = json!(wire.length());
        Ok((b.verify(next)?, anchors))
    }
}

pub(super) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &Goals,
    history: &mut Vec<Value>,
    layers: &[usize],
) {
    if open.is_empty() || !m.flight || m.work >= m.cap {
        return;
    }
    let begin = m.work;
    let mut links = vec![];
    let mut events = vec![];
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|c| c.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    for index in 0..runs.len() {
        let name = runs[index].net.clone();
        if !goals.power.contains(&name)
            || goals.planes.contains(&name)
            || goals.protected.contains(&name)
            || m.left(&name) == 0
        {
            continue;
        }
        'groups: for ((hub, face), arms) in groups(&runs[index], b.n()) {
            if !layers.contains(&(b.n() + 1 - face)) {
                continue;
            }
            for k in open.clone() {
                if !augment::eligible(b, &k)
                    || goals.required.contains(&k)
                    || goals.protected.contains(&k)
                    || runs.iter().any(|r| r.net == k)
                    || m.left(&k) == 0
                    || m.left(&name) == 0
                {
                    continue;
                }
                let ids = &b.nets[&k];
                let mut pins = [&b.pins[ids[0]], &b.pins[ids[1]]];
                if !pins.iter().all(|p| layers.contains(&p.l)) {
                    continue;
                }
                let nearest = |p: &Pin| arms.iter().map(|a| p.at.d2(a.hole)).min().unwrap();
                pins.sort_by_key(|p| Reverse(nearest(p)));
                if pins[1].l != face || nearest(pins[1]) > i64::from(pitch).pow(2) / 2 {
                    continue;
                }
                let before = m.work;
                m.spend(&k, 1);
                let mut next = runs.clone();
                let mut row = json!({"net":k,"tree":name,"hub":hub,"face":face,"released":arms.iter().map(|a|a.hole).collect::<Vec<_>>(),"accepted":false,"signal_work":0});
                let job = Attempt {
                    b,
                    index,
                    arms: &arms,
                    face,
                    layers,
                    pins,
                };
                let result = job.apply(m, &mut next, &mut row);
                row["work"] = json!(m.work - before);
                match result {
                    Ok((left, anchors))
                        if !left.contains(&k) && left.iter().all(|n| open.contains(n)) =>
                    {
                        // A bounded, optional second pass links two distinct
                        // tie points only after the original exchange commits.
                        if let [a, z] = anchors.as_slice()
                            && a != z
                        {
                            let anchors = if a < z { [*a, *z] } else { [*z, *a] };
                            links.push(link::Link { index, anchors });
                        }
                        *runs = next;
                        *open = left;
                        row["accepted"] = json!(true);
                        events.push(row);
                        break 'groups;
                    }
                    Ok(_) => row["issue"] = json!("lost connectivity"),
                    Err(why) => row["issue"] = json!(why),
                }
                events.push(row);
            }
        }
    }
    if !events.is_empty() {
        history.push(json!({"supply_junctions":events,"cost":m.work-begin,"expanded":m.work}));
        link::run(b, m, runs, open, layers, links, history);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Run {
        let at = |x| Pt(x, 0);
        let barrel = |x| Via {
            at: at(x),
            first: 1,
            last: 6,
            tool: 300,
            finished: 260,
            plate: 20,
            land: 570,
            anti: 800,
            drill: crate::hdi::stack::Drill::Through,
            filled: false,
            capped: false,
            vip: false,
            nfp: Set::new(),
            backdrill: None,
        };
        Run {
            lines: vec![
                (at(0), Pt(0, 1000), 1),
                (at(1000), at(0), 1),
                (at(0), at(-1000), 1),
                (at(1000), at(1500), 3),
                (at(2000), at(1500), 3),
                (at(-1000), at(-2000), 4),
            ],
            vias: [-2000, -1000, 0, 1000, 2000].map(barrel).to_vec(),
            ..Default::default()
        }
    }

    #[test]
    fn detach_only_the_surface_relays() {
        let mut r = sample();
        let mut map = groups(&r, 6);
        let arms = map.remove(&(Pt(0, 0), 1)).unwrap();
        assert!(map.is_empty());
        assert_eq!(arms.len(), 2);
        let anchors = detach(&mut r, &arms);
        assert_eq!(anchors, Set::from([Pt(0, 0)]));
        assert_eq!(
            r.vias.iter().map(|v| v.at).collect::<Vec<_>>(),
            [Pt(-2000, 0), Pt(0, 0), Pt(2000, 0)]
        );
        assert_eq!(r.lines, vec![(Pt(0, 0), Pt(0, 1000), 1)]);
    }

    #[test]
    fn retain_forked_partial_and_special_barrels() {
        let mut fork = sample();
        fork.lines.push((Pt(1500, 0), Pt(1500, 500), 3));
        assert!(groups(&fork, 6).is_empty());
        let mut partial = sample();
        partial.vias[1].last = 5;
        assert!(groups(&partial, 6).is_empty());
        let mut special = sample();
        special.vias[1].nfp.insert(2);
        assert!(groups(&special, 6).is_empty());
        let mut layer = sample();
        layer.lines[4].2 = 4;
        assert!(groups(&layer, 6).is_empty());
    }
}
