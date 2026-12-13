use crate::model::*;
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet, BinaryHeap};

// Broad phase for A* steps. Index the bounds inflated by the largest query
// radius, one lattice step and clearance, then run the exact predicate locally.
// Long retained traces use the full scan. Limit memory on pathological shapes.
const TILE: i32 = 2000;
struct Tiles {
    cols: usize,
    bins: Vec<Vec<usize>>,
}
impl Tiles {
    fn build(b: &Board, shapes: &[(Shape, u8)]) -> Option<Self> {
        if shapes.len() < 36 {
            return None;
        }
        let r = &b.rules;
        let cols = (b.size.0 / TILE + 1) as usize;
        let mut bins = vec![Vec::new(); cols * (b.size.1 / TILE + 1) as usize];
        let mut room = 200_000;
        for (idx, (s, _)) in shapes.iter().enumerate() {
            let pad = s.radius + r.gap + r.grid + r.width.max(r.via) / 2;
            let x0 = (s.lo.0 - pad).max(0) / TILE;
            let x1 = (s.hi.0 + pad).min(b.size.0) / TILE;
            let y0 = (s.lo.1 - pad).max(0) / TILE;
            let y1 = (s.hi.1 + pad).min(b.size.1) / TILE;
            room -= (x1 - x0 + 1) * (y1 - y0 + 1);
            if room < 0 {
                return None;
            }
            for y in y0..=y1 {
                for x in x0..=x1 {
                    bins[y as usize * cols + x as usize].push(idx)
                }
            }
        }
        Some(Self { cols, bins })
    }
    fn at(&self, p: Pt) -> &[usize] {
        &self.bins[(p.1 / TILE) as usize * self.cols + (p.0 / TILE) as usize]
    }
}
struct Grid<'a> {
    board: &'a Board,
    cols: usize,
    rows: usize,
    occupied: Vec<(Shape, u8)>,
    tiles: Option<Tiles>,
    forbidden_vias: Vec<Shape>,
}
impl<'a> Grid<'a> {
    fn new(b: &'a Board, done: &BTreeMap<String, Route>, name: &str) -> Self {
        let r = &b.rules;
        let mut occupied = vec![];
        let mut forbidden_vias = vec![];
        for p in &b.pads {
            if p.net != name {
                occupied.push((p.shape(), p.layers()))
            } else {
                forbidden_vias.push(p.shape());
            }
        }
        for route in done.values() {
            occupied.extend(route.copper(r));
        }
        Self {
            board: b,
            cols: (b.size.0 / r.grid) as usize + 1,
            rows: (b.size.1 / r.grid) as usize + 1,
            tiles: Tiles::build(b, &occupied),
            occupied,
            forbidden_vias,
        }
    }
    fn valid(&self, s: Shape, l: u8) -> bool {
        let b = self.board;
        if !s.inside(b.size, b.rules.edge) {
            return false;
        }
        let hit = |&(other, mask): &(Shape, u8)| l & mask != 0 && s.too_close(other, b.rules.gap);
        let delta = s.hi.minus(s.lo);
        if let Some(tiles) = &self.tiles
            && delta.0.max(delta.1) <= b.rules.grid
        {
            !tiles.at(s.lo).iter().any(|&i| hit(&self.occupied[i]))
        } else {
            !self.occupied.iter().any(hit)
        }
    }
    fn via(&self, p: Pt) -> bool {
        let r = &self.board.rules;
        let v = Shape::circle(p, r.via);
        r.vias && self.valid(v, 3) && !self.forbidden_vias.iter().any(|x| x.too_close(v, r.gap))
    }
    fn key(&self, p: Pt, layer: usize) -> usize {
        (layer * self.rows + (p.1 / self.board.rules.grid) as usize) * self.cols
            + (p.0 / self.board.rules.grid) as usize
    }
    fn point(&self, key: usize) -> (Pt, usize) {
        let grid = self.board.rules.grid;
        (
            Pt(
                (key % self.cols) as i32 * grid,
                ((key / self.cols) % self.rows) as i32 * grid,
            ),
            key / (self.cols * self.rows),
        )
    }
    fn seed(&self, p: &Pad, tree: &mut BTreeSet<usize>) {
        tree.insert(self.key(p.entry(self.board.rules.grid), 0));
        if p.drill != 0 {
            tree.insert(self.key(p.entry(self.board.rules.grid), 1));
        }
    }

    // Multi-source A*: branch from any existing point on this net's tree.
    fn path(
        &self,
        tree: &BTreeSet<usize>,
        pin: &Pad,
        budget: &mut usize,
        top_only: bool,
    ) -> Res<Vec<usize>> {
        let r = &self.board.rules;
        let mut g = vec![u64::MAX; 2 * self.rows * self.cols];
        let mut parent = vec![usize::MAX; g.len()];
        let mut q = BinaryHeap::new();
        let target = pin.entry(r.grid);
        let h = |p: Pt| {
            let Pt(x, y) = target.minus(p);
            let diagonal = if r.diagonal { x.abs().min(y.abs()) } else { 0 };
            ((1000 * p.taxicab(target) - 586 * diagonal) / r.grid) as u64
        };
        for &k in tree {
            g[k] = 0;
            q.push(Reverse((h(self.point(k).0), 0u64, k)))
        }
        while let Some(Reverse((_, cost, k))) = q.pop() {
            if g[k] != cost {
                continue;
            }
            if *budget == 0 {
                return Err("E_BUDGET search budget exhausted".into());
            }
            *budget -= 1;
            let (p, z) = self.point(k);
            if p == target && (z == 0 || pin.drill > 0) {
                let mut path = vec![k];
                let mut j = k;
                while parent[j] != usize::MAX {
                    j = parent[j];
                    path.push(j)
                }
                path.reverse();
                return Ok(path);
            }
            let d = r.grid;
            let moves = [
                Pt(d, 0),
                Pt(0, d),
                Pt(-d, 0),
                Pt(0, -d),
                Pt(0, 0),
                Pt(d, d),
                Pt(d, -d),
                Pt(-d, d),
                Pt(-d, -d),
            ];
            for &delta in &moves[..if r.diagonal { 9 } else { 5 }] {
                let at = p.plus(delta);
                if at.0 < 0 || at.1 < 0 || at.0 > self.board.size.0 || at.1 > self.board.size.1 {
                    continue;
                }
                let via = at == p;
                let next = self.key(at, if via { 1 - z } else { z });
                // Bias paths away from needless stair-steps. Retain one best
                // predecessor per cell, so bend minimization is heuristic.
                let turning = parent[k] != usize::MAX && {
                    let (from, layer) = self.point(parent[k]);
                    z == layer && p.minus(from) != delta
                };
                let step = if via {
                    20_000
                } else {
                    let base = if delta.0 != 0 && delta.1 != 0 {
                        1414
                    } else {
                        1000
                    };
                    base + if turning { 2000 } else { 0 }
                };
                let candidate = cost + step;
                if g[next] <= candidate {
                    continue;
                }
                if via {
                    if top_only || !self.via(at) {
                        continue;
                    }
                } else if !self.valid(Shape::stroke(p, at, r.width), 1 << z) {
                    continue;
                }
                g[next] = candidate;
                parent[next] = k;
                q.push(Reverse((candidate + h(at), candidate, next)))
            }
        }
        Err(format!(
            "E_ROUTE no path to {} on this grid with existing tracks",
            pin.id
        ))
    }
    fn route(&mut self, pins: &[usize], budget: &mut usize) -> Res<Route> {
        let mut tree = BTreeSet::new();
        let pads = &self.board.pads;
        let mut prioritized = vec![];
        for link in &self.board.electrical.links {
            if pads[pins[0]].net == link.rail {
                for name in [&link.supply, &link.capacitor] {
                    prioritized.push(
                        *pins
                            .iter()
                            .find(|&&i| &pads[i].id == name)
                            .ok_or("E_BYPASS_ROUTE missing supply terminal")?,
                    )
                }
            }
        }
        if !prioritized.is_empty() {
            for i in pins {
                if !prioritized.contains(i) {
                    prioritized.push(*i)
                }
            }
        }
        let pins = if prioritized.is_empty() {
            pins
        } else {
            &prioritized
        };
        self.seed(&pads[pins[0]], &mut tree);
        let mut route = Route::default();
        for &idx in &pins[1..] {
            let p = &pads[idx];
            let path = if let Some(link) = self
                .board
                .electrical
                .links
                .iter()
                .find(|link| link.capacitor == p.id)
            {
                let mut from = BTreeSet::new();
                self.seed(self.board.pad(&link.supply)?, &mut from);
                self.path(&from, p, budget, true)?
            } else {
                self.path(&tree, p, budget, false)?
            };
            let mut tail = route.lines.len();
            for w in path.windows(2) {
                let (a, l) = self.point(w[0]);
                let (b, m) = self.point(w[1]);
                if l != m {
                    route.vias.push(a);
                    self.forbidden_vias
                        .push(Shape::circle(a, self.board.rules.via));
                    tail = route.lines.len();
                    continue;
                }
                if route.lines.len() > tail {
                    let (start, end, _) = route.lines.last_mut().unwrap();
                    let Pt(dx, dy) = a.minus(*start);
                    let Pt(sx, sy) = b.minus(a);
                    if dx.signum() == sx.signum() && dy.signum() == sy.signum() {
                        *end = b;
                        continue;
                    }
                }
                route.lines.push((a, b, 1 << l));
            }
            tree.extend(path);
            self.seed(p, &mut tree);
        }
        Ok(route)
    }
}

fn retain(b: &Board, prev: &Design) -> BTreeMap<String, Route> {
    let mut out = BTreeMap::new();
    if b.electrical.links != prev.board.electrical.links
        || b.size != prev.board.size
        || b.rules != prev.board.rules
        || b.variant != prev.board.variant
    {
        return out;
    }
    for (name, new) in &b.nets {
        let Some(old) = prev.board.nets.get(name) else {
            continue;
        };
        if !new
            .iter()
            .map(|&i| &b.pads[i])
            .eq(old.iter().map(|&i| &prev.board.pads[i]))
        {
            continue;
        }
        let route = &prev.routes[name];
        // A moved pad on a different net can invalidate an otherwise unchanged track.
        let g = Grid::new(b, &out, name);
        if route.copper(&b.rules).all(|(s, l)| g.valid(s, l))
            && route.vias.iter().all(|&v| g.via(v))
        {
            out.insert(name.clone(), route.clone());
        }
    }
    out
}

pub fn solve(b: Board, prev: Option<&Design>) -> Res<Design> {
    let mut done = prev.map(|v| retain(&b, v)).unwrap_or_default();
    let mut order: Vec<_> = b.nets.keys().cloned().collect();
    order.sort_by_key(|n| b.nets[n].len());
    if b.variant >= 4 {
        order.reverse();
    }
    if !b.electrical.links.is_empty() {
        order.sort_by_key(|n| !b.electrical.links.iter().any(|link| &link.rail == n));
    }
    let mut budget = 2_000_000;
    // Retry from a clean board with the blocked net first. Failure of this
    // bounded heuristic is not a proof of infeasibility.
    for attempt in 0..3 {
        let reused = done.len();
        let mut failure = None;
        for name in &order {
            if done.contains_key(name) {
                continue;
            }
            let mut grid = Grid::new(&b, &done, name);
            match grid.route(&b.nets[name], &mut budget) {
                Ok(r) => {
                    done.insert(name.clone(), r);
                }
                Err(e) => {
                    failure = Some((name.clone(), e));
                    break;
                }
            }
        }
        if let Some((failed, msg)) = failure {
            if attempt == 2 || budget == 0 {
                return Err(format!("{msg} net={failed}"));
            }
            done.clear();
            if attempt == 1 {
                order.reverse()
            }
            order.sort_by_key(|n| n != &failed);
        } else {
            let fill = crate::fill::build(&b, &done)?;
            let design = Design {
                fill,
                board: b,
                routes: done,
                reused,
            };
            crate::check::design(&design)?;
            crate::erc::measure_design(&design)?;
            return Ok(design);
        }
    }
    unreachable!()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn tile_prefilter_agrees_with_full_scan() {
        let b = crate::lang::parse(include_str!("../examples/quad.board")).unwrap();
        let mut done = BTreeMap::new();
        done.insert(
            "extra".into(),
            Route {
                lines: vec![
                    (Pt(1000, 1000), Pt(31000, 31000), 1),
                    (Pt(1000, 31000), Pt(31000, 1000), 2),
                ],
                vias: vec![Pt(25000, 26000)],
            },
        );
        let grid = Grid::new(&b, &done, "GND");
        assert!(grid.tiles.is_some());
        let mut plain = Grid::new(&b, &done, "GND");
        plain.tiles = None;
        for x in 0..=160 {
            for y in 0..=160 {
                let p = Pt(x * 200, y * 200);
                assert_eq!(grid.via(p), plain.via(p), "{p:?}");
                for d in [
                    Pt(200, 0),
                    Pt(200, 200),
                    Pt(-200, 200),
                    Pt(0, -200),
                    Pt(-1000, 1000),
                ] {
                    let s = Shape::stroke(p, p.plus(d), b.rules.width);
                    for layer in [1, 2] {
                        assert_eq!(grid.valid(s, layer), plain.valid(s, layer), "{p:?} {d:?}");
                    }
                }
            }
        }
    }
}
