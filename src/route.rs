use crate::model::*;
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet, BinaryHeap};

struct Grid<'a> {
    board: &'a Board,
    cols: usize,
    rows: usize,
    occupied: Vec<(Shape, u8)>,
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
            }
            forbidden_vias.push(p.shape());
        }
        for route in done.values() {
            occupied.extend(route.copper(r));
            forbidden_vias.extend(route.vias.iter().map(|&p| Shape::circle(p, r.via)));
        }
        Self {
            board: b,
            cols: (b.size.0 / r.grid) as usize + 1,
            rows: (b.size.1 / r.grid) as usize + 1,
            occupied,
            forbidden_vias,
        }
    }
    fn valid(&self, s: Shape, l: u8) -> bool {
        let b = self.board;
        s.inside(b.size, b.rules.edge)
            && !self
                .occupied
                .iter()
                .any(|(other, mask)| l & mask != 0 && s.too_close(*other, b.rules.gap))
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
        tree.insert(self.key(p.at, 0));
        if p.drill != 0 {
            tree.insert(self.key(p.at, 1));
        }
    }

    // Multi-source A*: branch from any existing point on this net's tree.
    fn path(&self, tree: &BTreeSet<usize>, pin: &Pad, budget: &mut usize) -> Res<Vec<usize>> {
        let r = &self.board.rules;
        let mut g = vec![u32::MAX; 2 * self.rows * self.cols];
        let mut parent = vec![usize::MAX; g.len()];
        let mut q = BinaryHeap::new();
        let h = |p: Pt| (pin.at.taxicab(p) / r.grid) as u32;
        for &k in tree {
            g[k] = 0;
            q.push(Reverse((h(self.point(k).0), 0u32, k)))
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
            if p == pin.at && (z == 0 || pin.drill > 0) {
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
            for delta in [Pt(d, 0), Pt(0, d), Pt(-d, 0), Pt(0, -d), Pt(0, 0)] {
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
                    z == layer && from.0 != at.0 && from.1 != at.1
                };
                let step = if via {
                    20
                } else if turning {
                    3
                } else {
                    1
                };
                let candidate = cost + step;
                if g[next] <= candidate {
                    continue;
                }
                if via {
                    if !self.via(at) {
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
        self.seed(&pads[pins[0]], &mut tree);
        let mut route = Route::default();
        for &idx in &pins[1..] {
            let p = &pads[idx];
            let path = self.path(&tree, p, budget)?;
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
                    if start.0 == a.0 && a.0 == b.0 || start.1 == a.1 && a.1 == b.1 {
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
    if b.size != prev.board.size || b.rules != prev.board.rules {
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
            let design = Design {
                board: b,
                routes: done,
                reused,
            };
            crate::check::design(&design)?;
            return Ok(design);
        }
    }
    unreachable!()
}
