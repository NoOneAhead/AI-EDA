//! If neighbouring ground or supply pads already feed the same rail
//! through parallel diagonals, join them on the pad row. This exposes
//! the centre of one cell without moving any plane barrel.
use super::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Bridge {
    line: usize,
    old: [Pt; 2],
    parallel: [Pt; 2],
}

fn bridges(r: &Run, face: usize, pitch: i32, pads: &Set<Pt>) -> Vec<Bridge> {
    let mut out = vec![];
    let mut edges = Set::new();
    for &(a, z, l) in &r.lines {
        if l == face && straight(a, z, pitch) {
            edges.extend([(a, z), (z, a)]);
        }
    }
    for (line, &(x, y, l)) in r.lines.iter().enumerate() {
        if l != face || !edges.contains(&(x, y)) || !pads.contains(&x) || !pads.contains(&y) {
            continue;
        }
        for (a, z) in [(x, y), (y, x)] {
            for via in [Pt(a.0, z.1), Pt(z.0, a.1)] {
                let end = z.plus(via.minus(a));
                if !pads.contains(&via) || !edges.contains(&(via, end)) {
                    continue;
                }
                // The rail must already cover both far endpoints. The
                // alternative has the same length to the shared point.
                if r.lines.iter().any(|&(u, v, n)| {
                    n == face
                        && axial(v.minus(u))
                        && [z, end]
                            .into_iter()
                            .all(|p| u.taxicab(v) == u.taxicab(p) + p.taxicab(v))
                }) {
                    out.push(Bridge {
                        line,
                        old: [a, z],
                        parallel: [via, end],
                    });
                }
            }
        }
    }
    out
}

pub(super) struct Escape<'a> {
    pub(super) board: &'a Board,
    pub(super) pins: [&'a Pin; 2],
    pub(super) at: Pt,
    pub(super) pitch: i32,
    pub(super) layers: &'a [usize],
    pub(super) open: &'a [String],
}

impl Escape<'_> {
    // Each trial owns its copper. The meter survives both a rejected
    // shortcut and the retry with the original plane intact.
    fn connect(
        &self,
        runs: &mut Vec<Run>,
        m: &mut Meter,
        site: Option<Pt>,
        event: &mut Value,
    ) -> Res<Vec<String>> {
        let [p, q] = self.pins;
        let b = self.board;
        let k = &p.net;
        let mut signal = Run {
            net: k.clone(),
            lines: vec![(p.at, self.at, p.l)],
            vias: vec![b.via(self.at, None)],
            ..Default::default()
        };
        let mut w = replay(b, runs)?;
        w.insert(&signal)?;
        if let Some(center) = site {
            let v = b.via(center, None);
            b.validate(&v)?;
            require(w.drill(k, &v), "blocked bridge site")?;
        }
        let start = m.work;
        let limit = if site.is_some() {
            m.per_net / 8
        } else {
            m.left(k)
        };
        let path = cluster::search_grid(
            &w,
            k,
            [self.at, q.at],
            self.layers,
            m,
            Some((b.n() + 1 - p.l, q.l)),
            Some(cluster::Grid::Exterior(limit)),
        );
        event["trunk_cost"] = json!(m.work - start);
        let path = path.ok_or("blocked exterior")?;
        require(
            site.is_none_or(|center| hole(&path, center)),
            "unused bridge site",
        )?;
        signal.lines.extend(path.lines);
        signal.vias.extend(path.vias);
        b.flight_length(&signal)?;
        runs.push(signal);
        let left = b.verify(runs)?;
        require(
            !left.contains(k) && left.iter().all(|n| self.open.contains(n)),
            "lost connection",
        )?;
        Ok(left)
    }

    pub(super) fn route(
        &self,
        runs: &mut Vec<Run>,
        m: &mut Meter,
        event: &mut Value,
    ) -> Res<Vec<String>> {
        let b = self.board;
        let face = self.pins[0].l;
        let mut options = vec![];
        for (index, r) in runs.iter().enumerate() {
            if b.plane(&r.net).is_none()
                || r.probe.is_some()
                || !r.width_um.is_empty()
                || b.d.rules.width_um.contains_key(&r.net)
                || m.left(&r.net) == 0
            {
                continue;
            }
            let pads = b.nets[&r.net]
                .iter()
                .map(|&i| &b.pins[i])
                .filter(|p| p.array && p.l == face && !fixed(p))
                .map(|p| p.at)
                .collect();
            for offer in bridges(r, face, self.pitch, &pads) {
                let [a, z] = offer.old;
                let center = a.plus(scaled(direction(z.minus(a)), self.pitch / 2));
                let cost = self.at.taxicab(center) + center.taxicab(self.pins[1].at);
                options.push((cost, index, center, offer));
            }
        }
        options.sort_by_key(|v| v.0);
        // One bounded attempt before the unmodified exterior search.
        if let Some((_, i, site, offer)) = options.into_iter().next() {
            let mut trial = runs.clone();
            let net = &runs[i].net;
            charge(m, net)?;
            trial[i].lines[offer.line] = (offer.old[0], offer.parallel[0], face);
            let mut record = json!({"plane":net,"old":offer.old,"parallel":offer.parallel,
                "site":site,"layer":face,"accepted":false});
            match self.connect(&mut trial, m, Some(site), &mut record) {
                Ok(left) => {
                    event["trunk_cost"] = record["trunk_cost"].clone();
                    record["accepted"] = json!(true);
                    event["bridge"] = record;
                    *runs = trial;
                    return Ok(left);
                }
                Err(reason) => record["issue"] = json!(reason),
            }
            event["bridge"] = record;
        }
        let result = self.connect(runs, m, None, event);
        if let Some(n) = event["bridge"]["trunk_cost"].as_u64() {
            event["trunk_cost"] = json!(n + event["trunk_cost"].as_u64().unwrap_or(0));
        }
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn parallel_feeds_require_a_continuous_rail_on_the_same_face() {
        for delta in [Pt(13, 0), Pt(-13, 0), Pt(0, 13), Pt(0, -13)] {
            let a = Pt(137, 79);
            let z = a.plus(delta).plus(Pt(delta.1, delta.0));
            let x = a.plus(delta);
            let end = z.plus(delta);
            let pads = Set::from([a, z, x]);
            let mut r = Run {
                lines: vec![(z, a, 1), (x, end, 1), (end.plus(delta), z.minus(delta), 1)],
                ..Default::default()
            };
            assert_eq!(
                bridges(&r, 1, 13, &pads),
                vec![Bridge {
                    line: 0,
                    old: [a, z],
                    parallel: [x, end]
                }]
            );
            assert!(bridges(&r, 1, 13, &Set::from([a, z])).is_empty());
            assert!(bridges(&r, 1, 12, &pads).is_empty());
            r.lines[2] = (end, z, 3);
            assert!(bridges(&r, 1, 13, &pads).is_empty());
            r.lines[2] = (end, end.plus(delta), 1);
            assert!(bridges(&r, 1, 13, &pads).is_empty());
            r.lines[2] = (end, z, 1);
            r.lines[1].2 = 3;
            assert!(bridges(&r, 1, 13, &pads).is_empty());
        }
    }
}
