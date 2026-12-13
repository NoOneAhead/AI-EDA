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
    fn build(b: &Board, width: i32, shapes: &[(Shape, u8, i32)]) -> Option<Self> {
        if shapes.len() < 36 {
            return None;
        }
        let r = &b.rules;
        let cols = (b.size.0 / TILE + 1) as usize;
        let mut bins = vec![Vec::new(); cols * (b.size.1 / TILE + 1) as usize];
        let mut room = 200_000;
        for (idx, (s, _, gap)) in shapes.iter().enumerate() {
            let pad = s.radius + *gap + r.grid + width.max(r.via) / 2;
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
#[derive(Default)]
struct Search {
    g: Vec<u64>,
    parent: Vec<usize>,
    touched: Vec<usize>,
    history: Vec<u32>,
}
impl Search {
    fn reset(&mut self, len: usize) {
        self.g.resize(len, u64::MAX);
        self.parent.resize(len, usize::MAX);
        for i in self.touched.drain(..) {
            self.g[i] = u64::MAX;
            self.parent[i] = usize::MAX
        }
    }
}
struct Grid<'a> {
    width: i32,
    gap: i32,
    top_only: bool,
    fixed: usize,
    pressure: u64,
    protect: bool,
    strict_caps: BTreeSet<String>,
    board: &'a Board,
    cols: usize,
    rows: usize,
    occupied: Vec<(Shape, u8, i32)>,
    tiles: Option<Tiles>,
    forbidden_vias: Vec<Shape>,
}
impl<'a> Grid<'a> {
    fn new(b: &'a Board, done: &BTreeMap<String, Route>, name: &str) -> Self {
        let r = &b.rules;
        let width = b.width(name);
        let gap = b.gap(name);
        let mut occupied = vec![];
        for (place, s) in &b.constraints.keep {
            if !place {
                occupied.push((*s, 3, gap))
            }
        }
        let mut forbidden_vias = vec![];
        for p in &b.pads {
            if p.net != name {
                occupied.push((p.shape(), p.layers(), gap.max(b.gap(&p.net))))
            } else {
                forbidden_vias.push(p.shape());
            }
        }
        for (other, route) in done {
            if b.constraints.top.contains(other) {
                let clearance = gap.max(b.gap(other));
                occupied.extend(
                    route
                        .copper(r, b.width(other))
                        .map(|(s, l)| (s, l, clearance)),
                );
            }
        }
        let fixed = occupied.len();
        for (other, route) in done {
            if b.constraints.top.contains(other) {
                continue;
            }
            let clearance = gap.max(b.gap(other));
            occupied.extend(
                route
                    .copper(r, b.width(other))
                    .map(|(s, l)| (s, l, clearance)),
            );
        }
        Self {
            board: b,
            width,
            gap,
            top_only: b.constraints.top.contains(name),
            fixed,
            pressure: 0,
            protect: false,
            strict_caps: BTreeSet::new(),
            cols: (b.size.0 / r.grid) as usize + 1,
            rows: (b.size.1 / r.grid) as usize + 1,
            tiles: Tiles::build(b, width, &occupied),
            occupied,
            forbidden_vias,
        }
    }
    #[cfg(test)]
    fn valid(&self, s: Shape, l: u8) -> bool {
        self.penalty(s, l) == Some(0)
    }
    fn penalty(&self, s: Shape, l: u8) -> Option<u64> {
        let b = self.board;
        if !s.inside(b.size, b.rules.edge) {
            return None;
        }
        let hit = |&(other, mask, gap): &(Shape, u8, i32)| l & mask != 0 && s.too_close(other, gap);
        let delta = s.hi.minus(s.lo);
        if let Some(tiles) = &self.tiles
            && delta.0.max(delta.1) <= b.rules.grid
        {
            if let Some(&i) = tiles.at(s.lo).iter().find(|&&i| hit(&self.occupied[i])) {
                return (self.pressure > 0 && i >= self.fixed).then_some(self.pressure);
            }
        } else if let Some(i) = self.occupied.iter().position(hit) {
            return (self.pressure > 0 && i >= self.fixed).then_some(self.pressure);
        }
        Some(0)
    }
    #[cfg(test)]
    fn via(&self, p: Pt) -> bool {
        let r = &self.board.rules;
        let v = Shape::circle(p, r.via);
        r.vias && self.valid(v, 3) && !self.forbidden_vias.iter().any(|x| x.too_close(v, self.gap))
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
        if p.drill != 0 && !self.top_only {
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
        search: &mut Search,
    ) -> Res<Vec<usize>> {
        let r = &self.board.rules;
        search.reset(2 * self.rows * self.cols);
        let Search {
            g,
            parent,
            touched,
            history,
        } = search;
        let mut q = BinaryHeap::new();
        let target = pin.entry(r.grid);
        let h = |p: Pt| {
            let Pt(x, y) = target.minus(p);
            let diagonal = if r.diagonal { x.abs().min(y.abs()) } else { 0 };
            let estimate = ((1000 * p.taxicab(target) - 586 * diagonal) / r.grid) as u64;
            if r.optimize {
                estimate * 6 / 5
            } else {
                estimate
            }
        };
        for &k in tree {
            touched.push(k);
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
                let penalty = if via {
                    let v = Shape::circle(at, r.via);
                    if self.top_only
                        || top_only
                        || !r.vias
                        || self.forbidden_vias.iter().any(|x| x.too_close(v, self.gap))
                    {
                        continue;
                    }
                    self.penalty(v, 3).map(|cost| cost * 5)
                } else {
                    self.penalty(Shape::stroke(p, at, self.width), 1 << z)
                };
                let Some(extra) = penalty else { continue };
                let candidate = if self.protect && top_only {
                    candidate + extra.min(10)
                } else {
                    candidate + extra + history.get(next).copied().unwrap_or(0) as u64
                };
                if g[next] <= candidate {
                    continue;
                }
                if g[next] == u64::MAX {
                    touched.push(next)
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
    fn append(&mut self, route: &mut Route, path: &[usize]) {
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
    }

    // Reconnect shifted surface terminals on a multi-drop tree. The original
    // access point is a connected node. Preserve every old branch only after
    // checking against the new obstacles, including drill-to-pad exclusions.
    fn splice(
        &mut self,
        prev: &Design,
        n: &str,
        search: &mut Search,
        budget: &mut usize,
    ) -> Option<Route> {
        let b = self.board;
        let before = &prev.board;
        let ids = &b.nets[n];
        if ids.len() < 3
            || b.size != before.size
            || b.rules != before.rules
            || b.variant != before.variant
            || b.constraints != before.constraints
            || b.electrical.links != before.electrical.links
        {
            return None;
        }
        let prior = before.nets.get(n)?;
        if prior.len() != ids.len() {
            return None;
        }
        let mut moved = vec![];
        for (&i, &j) in ids.iter().zip(prior) {
            let (a, p) = (&before.pads[j], &b.pads[i]);
            if a.id != p.id {
                return None;
            }
            if a == p {
                continue;
            }
            if p.drill != 0 || a.drill != 0 || a.at.d2(p.at) > 2000 * 2000 {
                return None;
            }
            moved.push((a, p));
        }
        if moved.is_empty() {
            return None;
        }
        let mut r = prev.routes.get(n)?.clone();
        if r.copper(&b.rules, b.width(n))
            .any(|(s, l)| self.penalty(s, l) != Some(0))
            || r.vias.iter().any(|&v| {
                self.forbidden_vias
                    .iter()
                    .any(|s| s.too_close(Shape::circle(v, b.rules.via), self.gap))
            })
        {
            return None;
        }
        for (old, pin) in moved {
            let src = old.entry(b.rules.grid);
            let dst = pin.entry(b.rules.grid);
            if !r
                .lines
                .iter()
                .any(|&(x, y, l)| l == 1 && Shape::stroke(x, y, 0).touches(Shape::circle(src, 0)))
            {
                return None;
            }
            let is_supply = b
                .electrical
                .links
                .iter()
                .any(|p| p.supply == pin.id || p.capacitor == pin.id);
            if r.lines.iter().any(|&(x, y, l)| {
                l == 1
                    && (dst == x
                        || dst == y
                        || !is_supply && Shape::stroke(x, y, 0).touches(Shape::circle(dst, 0)))
            }) {
                continue;
            }
            let tree = BTreeSet::from([self.key(src, 0)]);
            let path = self.path(&tree, pin, budget, true, search).ok()?;
            if (path.len() as i32 - 1) * b.rules.grid > 3000 {
                return None;
            }
            self.append(&mut r, &path);
        }
        Some(r)
    }
    fn route(&mut self, pins: &[usize], budget: &mut usize, search: &mut Search) -> Res<Route> {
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
        // Grow the tree towards the nearest remaining terminal on balanced multi-drop nets.
        let mut sequence = pins.to_vec();
        if self.board.rules.optimize {
            let start = 1.max(
                self.board
                    .electrical
                    .links
                    .iter()
                    .filter(|l| l.rail == pads[pins[0]].net)
                    .count()
                    * 2,
            );
            for i in start..sequence.len() {
                let pick = (i..sequence.len())
                    .min_by_key(|&j| {
                        sequence[..i]
                            .iter()
                            .map(|&k| pads[k].at.d2(pads[sequence[j]].at))
                            .min()
                    })
                    .unwrap();
                sequence.swap(i, pick);
            }
        }
        let pins = &sequence;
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
                self.protect = self.strict_caps.contains(&link.capacitor);
                self.path(&from, p, budget, true, search)?
            } else {
                self.path(&tree, p, budget, false, search)?
            };
            self.append(&mut route, &path);
            tree.extend(path);
            self.seed(p, &mut tree);
        }
        Ok(route)
    }
}

// Retained copper is already mutually checked. Only new obstacles and the
// adjacency closure of changed terminals can make the old solution invalid.
fn retain(b: &Board, prev: &Design) -> BTreeMap<String, Route> {
    let old = &prev.board;
    if (
        b.size,
        &b.rules,
        b.variant,
        &b.constraints,
        &b.electrical.links,
    ) != (
        old.size,
        &old.rules,
        old.variant,
        &old.constraints,
        &old.electrical.links,
    ) {
        return BTreeMap::new();
    }
    let mut invalid = BTreeSet::new();
    let prior: BTreeMap<_, _> = old.pads.iter().map(|p| (&p.id, p)).collect();
    let obstacles: Vec<_> = b
        .pads
        .iter()
        .filter(|p| prior.get(&p.id).copied() != Some(*p))
        .collect();
    for (n, ids) in &b.nets {
        if old.nets.get(n).is_none_or(|before| {
            !ids.iter()
                .map(|&i| &b.pads[i])
                .eq(before.iter().map(|&i| &old.pads[i]))
        }) {
            invalid.insert(n.clone());
            continue;
        }
        let gap = b.gap(n);
        if prev.routes[n].copper(&b.rules, b.width(n)).any(|(s, l)| {
            obstacles
                .iter()
                .any(|p| l & p.layers() != 0 && s.too_close(p.shape(), gap.max(b.gap(&p.net))))
        }) {
            invalid.insert(n.clone());
        }
    }
    loop {
        let extra = invalid
            .iter()
            .flat_map(|n| b.constraints.related(n).cloned())
            .collect::<Vec<_>>();
        let k = invalid.len();
        invalid.extend(extra);
        if k == invalid.len() {
            break;
        }
    }
    b.nets
        .keys()
        .filter(|n| !invalid.contains(*n))
        .map(|n| (n.clone(), prev.routes[n].clone()))
        .collect()
}
fn rip_near(b: &Board, done: &mut BTreeMap<String, Route>, failed: &str, halo: i32) -> usize {
    let pads = &b.nets[failed];
    let mut lo = b.size;
    let mut hi = Pt(0, 0);
    for &i in pads {
        let p = b.pads[i].at;
        lo = Pt(lo.0.min(p.0), lo.1.min(p.1));
        hi = Pt(hi.0.max(p.0), hi.1.max(p.1));
    }
    let region = Shape::rect(
        Pt((lo.0 + hi.0) / 2, (lo.1 + hi.1) / 2),
        hi.minus(lo).plus(Pt(2 * halo, 2 * halo)),
    );
    let count = done.len();
    done.retain(|n, r| {
        !r.copper(&b.rules, b.width(n))
            .any(|(s, _)| s.touches(region))
            && !b.constraints.related(failed).any(|t| t == n)
    });
    count - done.len()
}
// Negotiated congestion. Temporary overlaps never leave this function's
// caller. Accumulate prices only at actual collisions, at lattice resolution.
fn conflicts(b: &Board, done: &BTreeMap<String, Route>, search: &mut Search) -> BTreeSet<String> {
    let mut dirty = BTreeSet::new();
    let g = b.rules.grid;
    let cols = b.size.0 / g + 1;
    let rows = b.size.1 / g + 1;
    let mut affected = BTreeSet::new();
    let mut charge = |s: Shape, other: Shape, mask: u8, gap: i32| {
        let (x, y) = s.ends();
        let delta = y.minus(x);
        let count = delta.0.abs().max(delta.1.abs()) / g;
        let step = Pt(g * delta.0.signum(), g * delta.1.signum());
        let mut p = x;
        for _ in 0..=count {
            if Shape::circle(p, 2 * s.radius).too_close(other, gap + g) {
                for l in 0..2 {
                    if mask & (1 << l) != 0 {
                        affected.insert((p.0 / g, p.1 / g, l));
                    }
                }
            }
            p = p.plus(step)
        }
    };
    for (a, r) in done {
        for (z, t) in done.range(..a.clone()) {
            let gap = b.gap(a).max(b.gap(z));
            for (x, l) in r.copper(&b.rules, b.width(a)) {
                for (y, m) in t.copper(&b.rules, b.width(z)) {
                    if l & m != 0 && x.too_close(y, gap) {
                        dirty.insert(a.clone());
                        dirty.insert(z.clone());
                        charge(x, y, l & m, gap);
                        charge(y, x, l & m, gap)
                    }
                }
            }
        }
    }
    for (x, y, l) in affected {
        for dx in -1..=1 {
            for dy in -1..=1 {
                if (0..cols).contains(&(x + dx)) && (0..rows).contains(&(y + dy)) {
                    let idx = ((l * rows + y + dy) * cols + x + dx) as usize;
                    search.history[idx] += if dx == 0 && dy == 0 { 1300 } else { 180 };
                }
            }
        }
    }
    dirty
}
// One deterministic cleanup sweep over negotiated solutions. A speculative
// reroute sees every other net as a hard obstacle. Keep only an improvement,
// including soft-rule cost. Bypass trees are left untouched.
fn polish(
    b: &Board,
    done: &mut BTreeMap<String, Route>,
    work: &mut Work,
    search: &mut Search,
    budget: &mut usize,
) {
    search.history.clear();
    let mut left = (*budget).min(1_500_000);
    let allowance = left;
    let metric = |r: &Route| r.length() as u64 + 4000 * r.vias.len() as u64;
    let mut names = done.keys().cloned().collect::<Vec<_>>();
    names.sort_by_key(|n| Reverse(metric(&done[n])));
    for n in names {
        if left == 0 {
            break;
        }
        if b.electrical.links.iter().any(|l| l.rail == n) {
            continue;
        }
        let prior = b.constraints.evaluate(done);
        let old = done.remove(&n).unwrap();
        let mut grid = Grid::new(b, done, &n);
        work.rerouted.push(n.clone());
        let result = grid.route(&b.nets[&n], &mut left, search);
        if let Ok(new) = result {
            let price = metric(&new);
            done.insert(n.clone(), new);
            let next = b.constraints.evaluate(done);
            if next.is_ok_and(|x| prior.is_err() || price + x.0 < metric(&old) + prior.unwrap().0) {
                work.improved += 1;
                continue;
            }
        }
        done.insert(n, old);
    }
    *budget -= allowance - left;
}
pub fn solve(b: Board, prev: Option<&Design>) -> Res<Design> {
    timed(b, prev, &mut serde_json::Value::Null)
}
pub fn timed(b: Board, prev: Option<&Design>, timing: &mut serde_json::Value) -> Res<Design> {
    let start = std::time::Instant::now();
    let mut done = prev.map(|p| retain(&b, p)).unwrap_or_default();
    let mut order: Vec<_> = b.nets.keys().cloned().collect();
    order.sort_by_key(|n| b.nets[n].len());
    if b.variant >= 4 {
        order.reverse()
    }
    if b.rules.optimize {
        order.sort_by_key(|n| {
            let pins = &b.nets[n];
            let span = pins
                .iter()
                .map(|&i| b.pads[i].at.taxicab(b.pads[pins[0]].at))
                .max()
                .unwrap();
            let power = b.constraints.class(n).is_some_and(|c| c.power);
            (
                !b.constraints.related(n).any(|_| true),
                power,
                if b.variant >= 4 { -span } else { span },
            )
        });
    }
    order.sort_by_key(|n| !b.electrical.links.iter().any(|link| &link.rail == n));
    order.sort_by_key(|n| !b.constraints.top.contains(n));
    let mut reusable = done.keys().cloned().collect::<BTreeSet<_>>();
    let mut search = Search::default();
    let mut work = Work {
        mode: if prev.is_some() { "reparse" } else { "full" },
        ..Default::default()
    };
    let limit = if b.rules.optimize {
        30_000_000
    } else {
        2_000_000
    };
    let mut budget = limit;
    let local = if !done.is_empty() { 3 } else { 0 };
    let rounds = if b.rules.optimize { 72 } else { 3 };
    let mut todo = BTreeSet::new();
    let mut strict_caps = BTreeSet::new();
    for attempt in 0..local + rounds {
        let negotiate = b.rules.optimize && attempt >= local;
        if negotiate && attempt == local {
            work.ripped += done.len();
            done.clear();
            reusable.clear();
            todo = order.iter().cloned().collect();
            search.history = vec![
                0;
                2 * (b.size.0 / b.rules.grid + 1) as usize
                    * (b.size.1 / b.rules.grid + 1) as usize
            ];
        }
        work.attempts += 1;
        let mut failure = None;
        for name in &order {
            if negotiate {
                if !todo.contains(name) {
                    continue;
                }
                if done.remove(name).is_some() {
                    work.ripped += 1
                }
            } else if done.contains_key(name) {
                continue;
            }
            let mut grid = Grid::new(&b, &done, name);
            if negotiate {
                grid.strict_caps.clone_from(&strict_caps);
                grid.pressure = (2500 + (attempt - local) as u64 * 1300).min(30000)
            }
            work.rerouted.push(name.clone());
            if attempt == 0
                && !negotiate
                && let Some(p) = prev
                && let Some(r) = grid.splice(p, name, &mut search, &mut budget)
            {
                work.spliced.push(name.clone());
                done.insert(name.clone(), r);
                continue;
            }
            match grid.route(&b.nets[name], &mut budget, &mut search) {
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
            if std::env::var_os("AIEDA_TRACE").is_some() {
                eprintln!(
                    "{} {attempt} {} {failed}: {msg} ({})",
                    b.variant,
                    done.len(),
                    limit - budget
                )
            }
            if negotiate || attempt == local + rounds - 1 || budget == 0 {
                return Err(format!(
                    "{msg} net={failed} attempts={} nodes={} ripped={}",
                    work.attempts,
                    limit - budget,
                    work.ripped
                ));
            }
            if attempt < local {
                work.ripped += rip_near(&b, &mut done, &failed, [1000, 3000, 8000][attempt]);
            } else {
                work.ripped += done.len();
                done.clear();
                if attempt == local + 1 {
                    order.reverse()
                }
            }
            reusable.retain(|n| done.contains_key(n));
            order.sort_by_key(|n| n != &failed);
            continue;
        }
        if negotiate {
            todo = conflicts(&b, &done, &mut search);
            // A legal clearance solution can still detour around a costly
            // negotiated cell on a bypass link. Give those short paths
            // precedence in another round; never discount a physical block.
            if todo.is_empty() && attempt + 1 < local + rounds {
                for link in &b.electrical.links {
                    let r = &done[&link.rail];
                    let lengths = crate::erc::measure_links(
                        &b,
                        std::slice::from_ref(link),
                        r.lines.iter().filter(|p| p.2 == 1).map(|p| (p.0, p.1)),
                    );
                    if lengths.is_err() && strict_caps.insert(link.capacitor.clone()) {
                        todo.insert(link.rail.clone());
                    }
                }
            }
            if std::env::var_os("AIEDA_TRACE").is_some() {
                eprintln!(
                    "{} {attempt}: {} nodes={} {:?}",
                    b.variant,
                    todo.len(),
                    limit - budget,
                    todo
                )
            }
            if !todo.is_empty() {
                if attempt == local + rounds - 1 {
                    return Err(format!(
                        "E_CONGESTION unresolved={todo:?} attempts={} nodes={} ripped={}",
                        work.attempts,
                        limit - budget,
                        work.ripped
                    ));
                }
                order.reverse();
                continue;
            }
        }
        if negotiate {
            polish(&b, &mut done, &mut work, &mut search, &mut budget)
        }
        if attempt < local
            && (b.constraints.evaluate(&done).is_err()
                || crate::erc::measure(
                    &b,
                    done.values()
                        .flat_map(|r| r.lines.iter().filter(|p| p.2 == 1).map(|p| (p.0, p.1))),
                )
                .is_err())
        {
            let touched = order
                .iter()
                .filter(|n| !reusable.contains(*n))
                .cloned()
                .collect::<Vec<_>>();
            for net in touched {
                work.ripped += rip_near(&b, &mut done, &net, [1000, 3000, 8000][attempt]);
            }
            reusable.retain(|n| done.contains_key(n));
            continue;
        }
        if let Some(p) = prev {
            let mut old = std::collections::BTreeMap::new();
            for (n, r) in &p.routes {
                for s in &r.lines {
                    *old.entry((n, s)).or_insert(0usize) += 1;
                }
            }
            for (n, r) in &done {
                if p.board.width(n) != b.width(n) {
                    continue;
                }
                for s in &r.lines {
                    if let Some(count) = old.get_mut(&(n, s))
                        && *count > 0
                    {
                        *count -= 1;
                        work.same_segments += 1;
                    }
                }
            }
        }
        work.expanded = limit - budget;
        timing["routing_ns"] = serde_json::json!(start.elapsed().as_nanos());
        let start = std::time::Instant::now();
        work.fill_reused = b.pour.is_some()
            && prev.is_some_and(|p| {
                p.board.pads == b.pads
                    && p.board.pour == b.pour
                    && reusable.len() == b.nets.len()
                    && p.routes.len() == b.nets.len()
            });
        let (fill, scan) = if work.fill_reused {
            let p = prev.unwrap();
            (p.fill.clone(), p.scan.clone())
        } else {
            crate::fill::build(&b, &done, prev, &mut work)?
        };
        let design = Design {
            work,
            scan,
            fill,
            board: b,
            routes: done,
            reused: reusable.len(),
        };
        timing["fill_ns"] = serde_json::json!(start.elapsed().as_nanos());
        let start = std::time::Instant::now();
        crate::check::design(&design)?;
        crate::erc::measure_design(&design)?;
        timing["drc_ns"] = serde_json::json!(start.elapsed().as_nanos());
        return Ok(design);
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
