//! Recover a group when a fitted edge beam runs out of seats.
//! Retain edge parts, locks and the most constrained proximity group.
use super::*;
use std::cmp::Reverse;

// In integer micrometres, the nearest disjoint position is one unit
// beyond the already expanded body (including tolerance and courtyard).
// Copper, mask and hole checks remain independent of this construction.
const SEPARATION: i32 = 1;
impl Scene<'_> {
    // Additional seats for dense areas. At each possible contact with
    // a vertical courtyard wall, sweep the free intervals in y. This
    // can find a residual pocket far from every electrical anchor.
    fn pockets(&self, s: &State, u: &Pose) -> Set<Pt> {
        let Pt(w, h) = self.d.size;
        let mut low = Pt(BODY_EDGE_UM, BODY_EDGE_UM).minus(u.body.lo);
        let mut high = Pt(w - BODY_EDGE_UM, h - BODY_EDGE_UM).minus(u.body.hi);
        for pad in &u.pins {
            let z = pad.shape();
            let limit = self.d.rules.copper_edge() + z.radius;
            low.0 = low.0.max(limit - z.lo.0);
            low.1 = low.1.max(limit - z.lo.1);
            high.0 = high.0.min(w - limit - z.hi.0);
            high.1 = high.1.min(h - limit - z.hi.1);
        }
        let gap = SEPARATION;
        let mut xs = Set::from([low.0, high.0]);
        let mut walls = vec![];
        for (j, pos) in s.iter().enumerate() {
            let Some(z) = pos else { continue };
            let p = &self.poses[j][z.r];
            if p.face != u.face {
                continue;
            }
            let b = p.body.shifted(z.at);
            let a = b.lo.minus(u.body.hi);
            let v = b.hi.minus(u.body.lo);
            xs.extend([a.0 - gap, v.0 + gap]);
            walls.push((a.1, v.1, a.0, v.0));
            // Land toes and mask openings may extend beyond the drawing.
            // Add their forbidden centre intervals before truncating the
            // beam. Round lands use a conservative bounding rectangle.
            for pad in &u.pins {
                let x = pad.land.as_ref().unwrap();
                for other in &p.pins {
                    let y = other.land.as_ref().unwrap();
                    let clearance = spacing(self.d, &pad.net).max(spacing(self.d, &other.net));
                    for (one, two, dist) in [
                        (pad.shape(), other.shape(), clearance),
                        (
                            x.shape(pad.at, x.mask),
                            y.shape(other.at, y.mask),
                            self.bridge,
                        ),
                    ] {
                        let extra = one.radius + two.radius + dist - 1;
                        if extra < 0 {
                            continue;
                        }
                        let e = Pt(extra, extra);
                        let lo = two.lo.plus(z.at).minus(one.hi).minus(e);
                        let hi = two.hi.plus(z.at).minus(one.lo).plus(e);
                        if lo.0 >= a.0 && lo.1 >= a.1 && hi.0 <= v.0 && hi.1 <= v.1 {
                            continue;
                        }
                        xs.extend([lo.0 - gap, hi.0 + gap]);
                        walls.push((lo.1, hi.1, lo.0, hi.0));
                    }
                }
            }
        }
        walls.sort_unstable();
        walls.dedup();
        let mut out = Set::new();
        for x in xs {
            if x < low.0 || x > high.0 {
                continue;
            }
            let mut y = low.1;
            for &(a, b, l, r) in &walls {
                if x < l || x > r {
                    continue;
                }
                if y <= high.1.min(a - gap) {
                    out.insert(Pt(x, y));
                    out.insert(Pt(x, high.1.min(a - gap)));
                }
                y = y.max(b + gap);
            }
            if y <= high.1 {
                out.insert(Pt(x, y));
                out.insert(Pt(x, high.1));
            }
        }
        out
    }

    // Reward shared lengths along already reserved sides so that the
    // remaining parts have continuous space. This is a ranking only.
    fn contact(&self, s: &State, i: usize, seat: Seat) -> i64 {
        let p = &self.poses[i][seat.r];
        let b = p.body.shifted(seat.at);
        let extent = b.hi.minus(b.lo);
        let Pt(w, h) = self.d.size;
        let mut total = 0;
        if b.lo.0 == BODY_EDGE_UM || w - b.hi.0 == BODY_EDGE_UM {
            total += extent.1;
        }
        if b.lo.1 == BODY_EDGE_UM || h - b.hi.1 == BODY_EDGE_UM {
            total += extent.0;
        }
        for (j, z) in s.iter().enumerate() {
            let Some(z) = z else { continue };
            let q = &self.poses[j][z.r];
            if j == i || p.face != q.face {
                continue;
            }
            let other = q.body.shifted(z.at);
            let x = b.hi.0.min(other.hi.0) - b.lo.0.max(other.lo.0);
            let y = b.hi.1.min(other.hi.1) - b.lo.1.max(other.lo.1);
            if x == -SEPARATION {
                total += y.max(0);
            }
            if y == -SEPARATION {
                total += x.max(0);
            }
        }
        i64::from(total)
    }

    // Equivalent seats are not equivalent electrical assignments.
    // Two proximity links can cross even though both centre distances
    // pass. Try exchanging the occupiers before committing their routes.
    fn uncross(&self, s: &mut State, order: &[usize], meter: &mut SearchBudget) {
        let links: Vec<_> = order
            .iter()
            .filter_map(|&i| {
                if self.poses[i][0].pins.len() != 2 {
                    return None;
                }
                let mut links = self
                    .near
                    .iter()
                    .filter_map(|&(x, y, _, _)| endpoints(x, y, i));
                let pair = links.next()?;
                (links.next().is_none() && pair.0.1.is_some() && pair.1.1.is_some()).then_some(pair)
            })
            .collect();
        for (n, &(a, b)) in links.iter().enumerate() {
            for &(u, v) in &links[..n] {
                let (i, j) = (a.0, u.0);
                if b.0 == j || v.0 == i || meter.limit - meter.tried < 2 {
                    continue;
                }
                let crosses = |s: &State| {
                    let at = |pin| self.at(s, pin).unwrap();
                    let sides = |a: Pt, b: Pt, c: Pt, d: Pt| {
                        let Pt(x, y) = b.minus(a);
                        let side = |p: Pt| {
                            let Pt(u, v) = p.minus(a);
                            (i64::from(x) * i64::from(v) - i64::from(y) * i64::from(u)).signum()
                        };
                        side(c) * side(d) < 0
                    };
                    sides(at(a), at(b), at(u), at(v)) && sides(at(u), at(v), at(a), at(b))
                };
                if !crosses(s) {
                    continue;
                }
                let exchange = |i: usize, j: usize| {
                    let z = s[j]?;
                    let p = &self.poses[j][z.r];
                    let r = self.poses[i]
                        .iter()
                        .position(|q| q.rot == p.rot && q.face == p.face && p.body == q.body)?;
                    Some(Seat { at: z.at, r })
                };
                let (Some(p), Some(q)) = (exchange(i, j), exchange(j, i)) else {
                    continue;
                };
                let score = |s: &State| Some(self.score(s, i)? + self.score(s, j)?);
                let old = score(s);
                let seats = (s[i], s[j]);
                meter.tried += 2;
                s[i] = Some(p);
                s[j] = Some(q);
                if crosses(s)
                    || !self.legal(s, i, p)
                    || !self.legal(s, j, q)
                    || !score(s)
                        .zip(old)
                        .is_some_and(|(after, before)| after < before)
                {
                    (s[i], s[j]) = seats;
                }
            }
        }
    }

    pub(super) fn fill(
        &self,
        mut s: State,
        width: usize,
        meter: &mut SearchBudget,
    ) -> Res<Option<(i64, State, Vec<usize>)>> {
        if !self.pairs.is_empty() {
            return Ok(None);
        }
        // Preserve the largest connected proximity group. Smaller groups
        // are allowed to move as long as every binding distance still holds.
        let mut peers = vec![Set::new(); s.len()];
        for &(a, b, _, _) in &self.near {
            peers[a.0].insert(b.0);
            peers[b.0].insert(a.0);
        }
        let area = |i: usize| {
            let b = self.poses[i][0].body;
            let Pt(x, y) = b.hi.minus(b.lo);
            i64::from(x) * i64::from(y)
        };
        let mut fixed = Set::new();
        if let Some(root) = (0..s.len())
            .filter(|&i| !peers[i].is_empty())
            .max_by_key(|&i| (peers[i].len(), area(i), Reverse(i)))
        {
            let mut todo = vec![root];
            while let Some(k) = todo.pop() {
                if fixed.insert(k) {
                    todo.extend(peers[k].iter().copied());
                }
            }
        }
        for (k, p) in self.d.parts.iter().enumerate() {
            if self.d.rules.edge.contains_key(&p.id) || self.d.rules.fixed.contains(&p.id) {
                fixed.insert(k);
            }
            if fixed.contains(&k) && s[k].is_none() {
                return Ok(None);
            }
            if !fixed.contains(&k) {
                s[k] = None;
            }
        }
        let mut order = vec![];
        while let Some(i) = (0..s.len())
            .filter(|v| !fixed.contains(v))
            .max_by_key(|&i| {
                (
                    peers[i].iter().any(|j| fixed.contains(j)),
                    area(i),
                    Reverse(i),
                )
            })
        {
            order.push(i);
            fixed.insert(i);
        }
        let width = width.clamp(1, 64);
        let mut beam = vec![(0i64, 0i64, s)];
        for (offset, &i) in order.iter().enumerate() {
            let owner = peers[i].iter().any(|k| order[offset + 1..].contains(k));
            // A short centre distance can conceal a blocked escape.
            // Prefer openings with a clear path to each placed mate.
            let guides: Vec<_> = self
                .near
                .iter()
                .filter_map(|&(a, b, _, _)| {
                    let (x, z) = endpoints(a, b, i)?;
                    let one = &self.poses[i][0].pins[x.1?];
                    let two = &self.poses[z.0][0].pins[z.1?];
                    if one.net.is_empty() || one.net != two.net || one.l != two.l {
                        return None;
                    }
                    Some(Guide {
                        a: x,
                        z,
                        net: one.net.clone(),
                        layer: one.l,
                    })
                })
                .collect();
            let mut next = vec![];
            for (used, cost, mut state) in beam {
                let mut options = Map::new();
                for (r, p) in self.poses[i].iter().enumerate() {
                    for at in self.pockets(&state, p) {
                        if meter.tried == meter.limit {
                            return Err(format!(
                                "E_BUDGET arrange {} tested={}",
                                self.d.parts[i].id, meter.tried
                            ));
                        }
                        meter.tried += 1;
                        let seat = Seat { at, r };
                        if !self.legal(&state, i, seat) {
                            continue;
                        }
                        state[i] = Some(seat);
                        if let Some(score) = self.score(&state, i) {
                            let b = p.body.shifted(at);
                            let detour: i64 =
                                guides.iter().map(|g| self.detour(&state, i, g)).sum();
                            let trial = (
                                used + detour - self.contact(&state, i, seat),
                                cost + score + detour,
                                seat,
                            );
                            // Preserve diversity across distinct openings.
                            // For one occupied rectangle retain the best angle.
                            let entry = options
                                .entry((b.lo, b.hi, owner.then_some(r)))
                                .or_insert(trial);
                            *entry = (*entry).min(trial);
                        }
                        state[i] = None;
                    }
                }
                for (packed, score, seat) in options.into_values() {
                    state[i] = Some(seat);
                    next.push((packed, score, state.clone()));
                }
            }
            if next.is_empty() {
                return Ok(None);
            }
            next.sort_unstable();
            // Permutations of identical outlines consume the same space.
            // Keep the best electrical cost for each set of rectangles.
            let mut unique = Set::new();
            beam = next
                .into_iter()
                .filter(|(_, _, s)| {
                    let mut shape: Vec<_> = order
                        .iter()
                        .filter_map(|&j| {
                            let z = s[j]?;
                            let p = &self.poses[j][z.r];
                            let b = p.body.shifted(z.at);
                            Some((
                                p.face,
                                b.lo,
                                b.hi,
                                peers[j].iter().any(|&k| s[k].is_none()).then_some(p.rot),
                            ))
                        })
                        .collect();
                    shape.sort_unstable();
                    unique.insert(shape)
                })
                .take(width)
                .collect();
        }
        let (_, cost, mut full) = beam.into_iter().min_by_key(|v| v.1).unwrap();
        self.uncross(&mut full, &order, meter);
        Ok(Some((cost, full, order)))
    }
}
