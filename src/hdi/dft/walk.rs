//! Find an exposed test contact by walking from actual surface copper.
//! The source set includes both accessible ends of a through barrel.
//! Every settled point consumes one check, with at most four axial edges.
use super::*;
use std::{cmp::Reverse, collections::BinaryHeap};

type Node = (usize, Pt);

pub(super) fn step(b: &Board) -> i32 {
    b.d.grid.clamp(50, ACCESS_STEP as i32)
}

// Keep a common lattice for all roots, including their exact axes. Using
// an existing barrel as the origin retains lanes between close via rows.
fn axis(origin: i32, max: i32, pitch: i32, extra: impl Iterator<Item = i32>) -> Vec<i32> {
    let mut grid: Vec<_> = (origin.rem_euclid(pitch)..max)
        .step_by(pitch as usize)
        .chain(extra)
        .collect();
    grid.sort_unstable();
    grid.dedup();
    grid
}

fn trace(prev: &Map<Node, Pt>, l: usize, end: Pt) -> Vec<Pt> {
    let mut pts = vec![end];
    let mut heading = Pt(0, 0);
    let mut at = end;
    loop {
        let p = prev[&(l, at)];
        if p == at {
            break;
        }
        let Pt(dx, dy) = p.minus(at);
        let dir = Pt(dx.signum(), dy.signum());
        if dir == heading {
            *pts.last_mut().unwrap() = p;
        } else {
            pts.push(p);
            heading = dir;
        }
        at = p;
    }
    pts.reverse();
    pts
}

fn neighbors(p: Pt, x: &[i32], y: &[i32]) -> impl Iterator<Item = Pt> {
    let i = x.binary_search(&p.0).unwrap();
    let j = y.binary_search(&p.1).unwrap();
    [
        x.get(i.wrapping_sub(1)).map(|&n| Pt(n, p.1)),
        x.get(i + 1).map(|&n| Pt(n, p.1)),
        y.get(j.wrapping_sub(1)).map(|&n| Pt(p.0, n)),
        y.get(j + 1).map(|&n| Pt(p.0, n)),
    ]
    .into_iter()
    .flatten()
}

impl Search<'_> {
    // A contact can consume the only usable exit of another rail. Estimate
    // each shortest escape on the same unchanged copper, then resolve the
    // least remaining length margin first. Reserve at least half the remaining
    // checks for the actual paths. No placement from this survey is committed.
    pub(super) fn walk_order(
        &mut self,
        b: &Board,
        runs: &[Run],
        points: &[Point],
    ) -> Res<Vec<(String, Option<i32>)>> {
        let mut order: Vec<_> = self
            .blocked
            .iter()
            .filter(|(_, v)| v.as_str() == "search_exhausted")
            .map(|(name, _)| (name.clone(), None))
            .collect();
        if order.len() < 2 || self.checks >= self.budget {
            return Ok(order);
        }
        let world = route::replay(b, runs)?;
        let limit = self.checks + (self.budget - self.checks) / 2;
        for (net, len) in &mut order {
            if self.checks >= limit {
                break;
            }
            *len = self.find(&world, runs, net, points, limit, |_, _, _, path| {
                Ok(Some(path.windows(2).map(|w| w[0].taxicab(w[1])).sum()))
            })?;
        }
        order.sort_by_key(|entry| Reverse(entry.1));
        Ok(order)
    }
    pub(super) fn walk(
        &mut self,
        b: &Board,
        runs: &[Run],
        net: &str,
        points: &[Point],
    ) -> Res<Option<(Board, Vec<Run>)>> {
        let world = route::replay(b, runs)?;
        let trial = self.find(&world, runs, net, points, self.budget, |s, i, l, path| {
            s.contact(&world, runs, i, l, path, true)
        })?;
        if let Some(trial) = trial {
            let mut edit = trial.edit;
            edit["walk"] = json!(true);
            self.blocked.remove(net);
            self.additions.push(edit);
            return Ok(Some((trial.board, trial.runs)));
        }
        let reason = if self.checks >= self.budget || self.rejected >= 128 {
            "budget"
        } else {
            "surface_exhausted"
        };
        self.blocked.insert(net.into(), reason.into());
        Ok(None)
    }
    fn find<T>(
        &mut self,
        world: &World,
        runs: &[Run],
        net: &str,
        points: &[Point],
        limit: usize,
        mut on_path: impl FnMut(&mut Self, usize, usize, &[Pt]) -> Res<Option<T>>,
    ) -> Res<Option<T>> {
        let b = world.b;
        let index = runs
            .iter()
            .position(|r| r.net == net)
            .ok_or("E_HDI net not routed")?;
        let r = &runs[index];
        let f = self.f;
        let roots = anchors(b, r, f);
        if roots.is_empty() {
            return Ok(None);
        }
        let origin = r.vias.first().map(|v| v.at).unwrap_or(roots[0].1);
        let pitch = step(b);
        let x = axis(origin.0, b.d.size.0, pitch, roots.iter().map(|t| t.1.0));
        let y = axis(origin.1, b.d.size.1, pitch, roots.iter().map(|t| t.1.1));
        let mut prev = Map::new();
        let mut pending = BinaryHeap::new();
        let mut best = Map::new();
        for (l, p) in roots {
            pending.push(Reverse((0, 0, (l, p), p)));
            best.insert((l, p), (0, 0));
        }
        let width = b.width(net);
        while let Some(Reverse((distance, bends, (l, p), parent))) = pending.pop() {
            if prev.contains_key(&(l, p)) {
                continue;
            }
            if self.checks >= limit || self.rejected >= 128 {
                return Ok(None);
            }
            self.checks += 1;
            prev.insert((l, p), parent);
            if world.terminal(net, p, l)
                && f.fits(b, p, l, points, None)
                && via_clear(f, self.nominal, b, runs, p, l)
                && let Some(choice) = on_path(self, index, l, &trace(&prev, l, p))?
            {
                return Ok(Some(choice));
            }
            for q in neighbors(p, &x, &y) {
                if prev.contains_key(&(l, q)) {
                    continue;
                }
                let length = distance + p.taxicab(q);
                let turns = bends + i32::from(parent != p && parent.0 != q.0 && parent.1 != q.1);
                let cost = (length, turns);
                if length > MAX_BEND_LENGTH || best.get(&(l, q)).is_some_and(|x| *x <= cost) {
                    continue;
                }
                if world.clear(net, Shape::stroke(p, q, width), l) {
                    best.insert((l, q), cost);
                    pending.push(Reverse((length, turns, (l, q), p)));
                }
            }
        }
        Ok(None)
    }
}
