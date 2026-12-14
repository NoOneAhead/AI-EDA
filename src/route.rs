use crate::model::*;
mod local;
mod pair;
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
    fn build(b: &Board, width: i32, shapes: &[(Shape, Layer, i32)]) -> Option<Self> {
        if shapes.len() < 36 {
            return None;
        }
        let r = &b.rules;
        let cols = (b.size.0 / TILE + 1) as usize;
        let mut bins = vec![Vec::new(); cols * (b.size.1 / TILE + 1) as usize];
        let mut room = 200_000;
        let layer_gap = b.stack.copper.iter().map(|c| c.gap).max().unwrap_or(0);
        for (idx, (s, _, gap)) in shapes.iter().enumerate() {
            let pad = s.radius + layer_gap.max(*gap) + r.grid + width.max(r.via) / 2;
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
    deadline: Option<std::time::Instant>,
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
    guide: Option<(Route, i32)>,
    widths: Vec<i32>,
    enabled: Vec<bool>,
    layers: Vec<Layer>,
    switches: Vec<Vec<usize>>,
    plane: Option<Layer>,
    gap: i32,
    top_only: bool,
    fixed: usize,
    pressure: u64,
    protect: bool,
    strict_caps: BTreeSet<String>,
    board: &'a Board,
    cols: usize,
    rows: usize,
    occupied: Vec<(Shape, Layer, i32)>,
    tiles: Option<Tiles>,
    forbidden_vias: Vec<Shape>,
}
impl<'a> Grid<'a> {
    fn new(b: &'a Board, done: &BTreeMap<String, Route>, name: &str) -> Self {
        let r = &b.rules;
        let layers = b.stack.signals.clone();
        let widths = layers
            .iter()
            .map(|&l| b.width_on(name, l))
            .collect::<Vec<_>>();
        let width = *widths.iter().max().unwrap();
        let switches = (0..layers.len())
            .map(|i| {
                (0..layers.len())
                    .filter(|&j| {
                        j != i
                            && b.allowed(name, layers[j])
                            && b.stack
                                .paths
                                .get(name)
                                .is_none_or(|p| p.max_vias != Some(0))
                    })
                    .collect()
            })
            .collect();
        let gap = b.gap(name);
        let mut occupied = if b.partitions.get("avoid").is_some() {
            local::exclusions(b)
                .unwrap_or_default()
                .remove(name)
                .unwrap_or_default()
        } else {
            vec![]
        };
        for (place, s) in &b.constraints.keep {
            if !place {
                occupied.push((*s, ALL, gap))
            }
        }
        let mut forbidden_vias = vec![];
        for p in &b.pads {
            if b.stack
                .paths
                .get(name)
                .is_some_and(|p| p.reference.is_some())
                && p.drill != 0
                && p.net != name
            {
                occupied.push((p.shape(), p.layers(), gap.max(b.gap(&p.net)) + 200));
            } else if p.net != name {
                occupied.push((p.shape(), p.layers(), gap.max(b.gap(&p.net))))
            } else {
                forbidden_vias.push(p.shape());
            }
        }
        for (other, route) in done {
            if b.stack
                .paths
                .get(other)
                .is_some_and(|p| p.reference.is_some())
            {
                for (mut s, _) in route.copper(b, other) {
                    s.radius += 200;
                    forbidden_vias.push(s);
                }
            }
            if b.constraints.top.contains(other) {
                let clearance = gap.max(b.gap(other));
                occupied.extend(route.copper(b, other).map(|(s, l)| (s, l, clearance)));
            }
        }
        let fixed = occupied.len();
        for (other, route) in done {
            if b.constraints.top.contains(other) {
                continue;
            }
            let clearance = gap.max(b.gap(other));
            occupied.extend(route.copper(b, other).map(|(s, l)| (s, l, clearance)));
        }
        Self {
            board: b,
            guide: b
                .constraints
                .partner(name)
                .and_then(|(m, d)| done.get(m).map(|r| (r.clone(), d))),
            enabled: layers.iter().map(|&l| b.allowed(name, l)).collect(),
            layers,
            widths,
            switches,
            plane: b.through_plane(name),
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
    fn valid(&self, s: Shape, l: Layer) -> bool {
        self.penalty(s, l) == Some(0)
    }
    fn penalty(&self, s: Shape, l: Layer) -> Option<u64> {
        let b = self.board;
        if !s.inside(b.size, b.rules.edge) || !b.mech.clear(s, b.rules.edge, false) {
            return None;
        }
        let hit = |&(other, mask, gap): &(Shape, Layer, i32)| {
            overlaps(l, mask)
                && s.too_close(
                    other,
                    gap.max(if l == ALL && mask == ALL {
                        b.stack.copper.iter().map(|c| c.gap).max().unwrap_or(0)
                    } else {
                        b.stack.copper[l.max(mask) - 1].gap
                    }),
                )
        };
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
    fn via(&self, p: Pt) -> bool {
        let r = &self.board.rules;
        let v = Shape::circle(p, r.via);
        r.vias
            && self.valid(v, ALL)
            && !self.forbidden_vias.iter().any(|x| x.too_close(v, self.gap))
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
        tree.insert(self.key(
            p.entry(self.board.rules.grid),
            if p.face == 1 {
                0
            } else {
                self.layers.len() - 1
            },
        ));
        if p.drill != 0 && !self.top_only {
            for z in 1..self.layers.len() {
                tree.insert(self.key(p.entry(self.board.rules.grid), z));
            }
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
        search.reset(self.layers.len() * self.rows * self.cols);
        let Search {
            g,
            parent,
            touched,
            history,
            deadline,
        } = search;
        let mut q = BinaryHeap::new();
        let target = pin.entry(r.grid);
        let weight = if r.heuristic != 0 {
            r.heuristic
        } else if r.optimize {
            match r.mode {
                0 => 235,
                2 => 140,
                _ => 180,
            }
        } else {
            100
        };
        let h = |p: Pt, z: usize| {
            let Pt(x, y) = target.minus(p);
            let diagonal = if r.diagonal { x.abs().min(y.abs()) } else { 0 };
            let estimate = ((1000 * p.taxicab(target) - 586 * diagonal) / r.grid) as u64;
            estimate * u64::from(weight) / 100
                + if r.optimize && self.layers[z] != pin.face && pin.drill == 0 {
                    u64::from(r.via_cost)
                } else {
                    0
                }
        };
        for &k in tree {
            touched.push(k);
            g[k] = 0;
            q.push(Reverse((h(self.point(k).0, self.point(k).1), 0u64, k)))
        }
        while let Some(Reverse((_, cost, k))) = q.pop() {
            if (*budget & 1023) == 0 {
                crate::job::checkpoint()?
            }
            if g[k] != cost {
                continue;
            }
            if (*budget).is_multiple_of(512)
                && deadline.is_some_and(|t| std::time::Instant::now() >= t)
            {
                return Err("E_TIMEOUT routing time budget exhausted".into());
            }
            if *budget == 0 {
                return Err("E_BUDGET search budget exhausted".into());
            }
            *budget -= 1;
            let (p, z) = self.point(k);
            if p == target && (self.layers[z] == pin.face || pin.drill > 0) {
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
            let moves = &moves[..if r.diagonal { 9 } else { 5 }];
            let layer = self.layers[z];
            let c = &self.board.stack.copper[layer - 1];
            let can_route = self.enabled[z];
            for index in 0..moves.len() + self.switches[z].len().saturating_sub(1) {
                let delta = if index >= moves.len() {
                    Pt(0, 0)
                } else {
                    moves[index]
                };
                if !can_route && delta != Pt(0, 0) {
                    continue;
                }
                let at = p.plus(delta);
                if at.0 < 0 || at.1 < 0 || at.0 > self.board.size.0 || at.1 > self.board.size.1 {
                    continue;
                }
                let via = at == p;
                let nz = if via {
                    let option = if index == 4 {
                        0
                    } else {
                        index + 1 - moves.len()
                    };
                    let Some(&t) = self.switches[z].get(option) else {
                        continue;
                    };
                    t
                } else {
                    z
                };
                let next = self.key(at, nz);
                // Bias paths away from needless stair-steps. Retain one best
                // predecessor per cell, so bend minimization is heuristic.
                let turning = parent[k] != usize::MAX && {
                    let (from, layer) = self.point(parent[k]);
                    z == layer && p.minus(from) != delta
                };
                let step = if via {
                    u64::from(r.via_cost)
                        + u64::from(c.cost)
                        + u64::from(self.board.stack.copper[self.layers[nz] - 1].cost)
                        + if self.layers[nz].abs_diff(layer) > 1 {
                            self.board.stack.distance(layer, self.layers[nz]) as u64 / 2
                        } else {
                            0
                        }
                } else {
                    let base = if delta.0 != 0 && delta.1 != 0 {
                        1414
                    } else {
                        1000
                    };
                    base + if turning { 2000 } else { 0 }
                        + if c.direction == 1 && delta.1 != 0 || c.direction == -1 && delta.0 != 0 {
                            450
                        } else {
                            0
                        }
                };
                let candidate = cost + step;
                if g[next] <= candidate {
                    continue;
                }
                if let Some((paired, max)) = &self.guide {
                    if via {
                        if !paired
                            .vias
                            .iter()
                            .any(|&p| p.d2(at) <= i64::from(*max).pow(2))
                        {
                            continue;
                        }
                    } else if !paired.lines.iter().any(|&(x, y, l)| {
                        l == layer && Shape::stroke(x, y, 0).touches(Shape::circle(at, 2 * max))
                    }) {
                        continue;
                    }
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
                    self.penalty(v, ALL).map(|cost| cost * 5)
                } else {
                    self.penalty(Shape::stroke(p, at, self.widths[z]), layer)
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
                q.push(Reverse((candidate + h(at, nz), candidate, next)))
            }
        }
        if self.guide.is_some() {
            return Err(format!("E_CONSTRAINT differential corridor at {}", pin.id));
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
            route.lines.push((a, b, self.layers[l]));
        }
    }

    // A displaced pad can block a few bends in the same neighbourhood
    // as its net's old attachment. Cut only a simple surface chain. Never
    // delete an old junction, via, terminal or another layer to make it fit.
    fn bridge(
        &mut self,
        r: &mut Route,
        seed: &Pad,
        search: &mut Search,
        budget: &mut usize,
    ) -> Option<()> {
        let width = self.widths[0];
        let grid = self.board.rules.grid;
        let mut ends = BTreeMap::<Pt, usize>::new();
        let mut cut = Vec::new();
        for (i, &(a, z, l)) in r.lines.iter().enumerate() {
            if self.penalty(Shape::stroke(a, z, self.board.width_on(&seed.net, l)), l) == Some(0) {
                continue;
            }
            if l != 1 || !self.enabled[0] || cut.len() >= 12 {
                return None;
            }
            for p in [a, z] {
                *ends.entry(p).or_default() += 1;
            }
            cut.push(i);
        }
        if cut.is_empty() {
            return Some(());
        }
        let mut anchors = vec![];
        for (&p, &degree) in &ends {
            if degree == 1 {
                if self.penalty(Shape::circle(p, width), 1) != Some(0) {
                    return None;
                }
                anchors.push(p);
            } else if degree != 2
                || r.vias.contains(&p)
                || self
                    .board
                    .pads
                    .iter()
                    .any(|pin| pin.net == seed.net && pin.entry(grid) == p)
            {
                return None;
            }
        }
        let &[a, z] = anchors.as_slice() else {
            return None;
        };
        // Check that all removed edges form one path and have no side tap.
        let mut p = a;
        let mut seen = BTreeSet::new();
        while p != z {
            let &i = cut
                .iter()
                .find(|&&i| !seen.contains(&i) && (r.lines[i].0 == p || r.lines[i].1 == p))?;
            seen.insert(i);
            let (x, y, _) = r.lines[i];
            let internal =
                |t: Pt| t != a && t != z && Shape::stroke(x, y, 0).touches(Shape::circle(t, 0));
            if r.lines
                .iter()
                .enumerate()
                .any(|(j, &(u, v, l))| l == 1 && !cut.contains(&j) && (internal(u) || internal(v)))
                || r.vias.iter().copied().any(internal)
                || self
                    .board
                    .pads
                    .iter()
                    .any(|pin| pin.net == seed.net && internal(pin.entry(grid)))
            {
                return None;
            }
            p = if p == x { y } else { x };
        }
        if seen.len() != cut.len() {
            return None;
        }
        let mut goal = seed.clone();
        goal.at = z;
        let path = self
            .path(
                &BTreeSet::from([self.key(a, 0)]),
                &goal,
                budget,
                true,
                search,
            )
            .ok()?;
        if (path.len() - 1) as i32 * grid > a.taxicab(z) + 3000 {
            return None;
        }
        for i in cut.into_iter().rev() {
            r.lines.remove(i);
        }
        self.append(r, &path);
        Some(())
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
        if ids.len() < 2
            || ids.len() == 2 && !b.rules.optimize
            || b.stack != before.stack
            || b.mech != before.mech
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
        self.bridge(&mut r, moved[0].1, search, budget)?;
        if r.vias.iter().any(|&v| {
            self.penalty(Shape::circle(v, b.rules.via), ALL) != Some(0)
                || self
                    .forbidden_vias
                    .iter()
                    .any(|s| s.too_close(Shape::circle(v, b.rules.via), self.gap))
        }) {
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
    // Join a supply pin and its dedicated bypass before looking for an
    // entry to the plane. The plane itself is resolved later from copper.
    fn taps(&mut self, pins: &[usize], budget: &mut usize, search: &mut Search) -> Res<Route> {
        let b = self.board;
        let r = &b.rules;
        let net = &b.pads[pins[0]].net;
        let mut out = Route::default();
        let mut supplied = BTreeSet::new();
        for link in b.electrical.links.iter().filter(|link| link.rail == *net) {
            let src = b.pad(&link.supply)?;
            let dst = b.pad(&link.capacitor)?;
            let mut tree = BTreeSet::new();
            self.seed(src, &mut tree);
            self.protect = self.strict_caps.contains(&link.capacitor);
            let path = self.path(&tree, dst, budget, true, search)?;
            self.append(&mut out, &path);
            supplied.insert(&link.supply);
        }
        self.protect = false;
        let mut access = pins
            .iter()
            .filter_map(|&i| {
                let p = &b.pads[i];
                (p.drill > 0).then(|| p.entry(r.grid))
            })
            .collect::<BTreeSet<_>>();
        for &id in pins {
            let p = &b.pads[id];
            if p.drill != 0 || supplied.contains(&p.id) {
                continue;
            }
            let face = if p.face == 1 {
                0
            } else {
                self.layers.len() - 1
            };
            if !self.enabled[face] {
                return Err(format!("E_PATH need surface access net={net}"));
            }
            let origin = self.key(p.entry(r.grid), face);
            search.reset(self.layers.len() * self.cols * self.rows);
            let mut q = BinaryHeap::from([Reverse((0u64, origin))]);
            search.g[origin] = 0;
            search.touched.push(origin);
            let mut best = None;
            let d = r.grid;
            while let Some(Reverse((cost, k))) = q.pop() {
                if search.g[k] != cost {
                    continue;
                }
                if best.is_some_and(|(v, _, _)| cost >= v) {
                    break;
                }
                if *budget == 0 {
                    return Err("E_BUDGET plane access".into());
                }
                *budget -= 1;
                if (*budget).is_multiple_of(512)
                    && search
                        .deadline
                        .is_some_and(|t| std::time::Instant::now() >= t)
                {
                    return Err("E_TIMEOUT plane access".into());
                }
                let at = self.point(k).0;
                if access.contains(&at) {
                    best = Some((cost, k, false));
                    break;
                }
                let via = Shape::circle(at, r.via);
                if r.vias
                    && !self.top_only
                    && b.stack
                        .paths
                        .get(net)
                        .is_none_or(|p| p.max_vias.is_none_or(|v| v > out.vias.len()))
                    && !self
                        .forbidden_vias
                        .iter()
                        .any(|s| s.too_close(via, self.gap))
                    && let Some(penalty) = self.penalty(via, ALL)
                {
                    let value = cost
                        + penalty * 5
                        + search.history.get(k).copied().unwrap_or(0) as u64
                        + 4500;
                    if best.is_none_or(|(v, _, _)| v > value) {
                        best = Some((value, k, true))
                    }
                }
                for &delta in &[
                    Pt(d, 0),
                    Pt(0, d),
                    Pt(-d, 0),
                    Pt(0, -d),
                    Pt(d, d),
                    Pt(-d, d),
                    Pt(d, -d),
                    Pt(-d, -d),
                ][..if r.diagonal { 8 } else { 4 }]
                {
                    let next = at.plus(delta);
                    if !Shape::circle(next, self.widths[face]).inside(b.size, r.edge) {
                        continue;
                    }
                    let j = self.key(next, face);
                    let parent = search.parent[k];
                    let step = if delta.0 != 0 && delta.1 != 0 {
                        1414
                    } else {
                        1000
                    };
                    let alt = cost
                        + step
                        + if parent != usize::MAX && at.minus(self.point(parent).0) != delta {
                            1200
                        } else {
                            0
                        };
                    if alt >= search.g[j] {
                        continue;
                    }
                    let Some(extra) =
                        self.penalty(Shape::stroke(at, next, self.widths[face]), p.face)
                    else {
                        continue;
                    };
                    let alt = alt + extra + search.history.get(j).copied().unwrap_or(0) as u64;
                    if alt < search.g[j] {
                        if search.g[j] == u64::MAX {
                            search.touched.push(j)
                        }
                        search.g[j] = alt;
                        search.parent[j] = k;
                        q.push(Reverse((alt, j)));
                    }
                }
            }
            let (_, mut k, via) = best.ok_or_else(|| {
                format!(
                    "E_PLANE_ACCESS terminal={} net={net} check pads and via exclusions",
                    p.id
                )
            })?;
            let at = self.point(k).0;
            let mut path = vec![k];
            while k != origin {
                k = search.parent[k];
                path.push(k)
            }
            path.reverse();
            self.append(&mut out, &path);
            if via {
                access.insert(at);
                out.vias.push(at);
                self.forbidden_vias.push(Shape::circle(at, r.via));
            }
        }
        Ok(out)
    }
    fn route(&mut self, pins: &[usize], budget: &mut usize, search: &mut Search) -> Res<Route> {
        let mut tree = BTreeSet::new();
        if self.plane.is_some() {
            return self.taps(pins, budget, search);
        }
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
            // Incremental nearest-tree distances, including every reserved
            // bypass seed. Preserve the original order when distances tie.
            if start < sequence.len() {
                let mut dist = vec![i64::MAX; sequence.len()];
                for i in start..sequence.len() {
                    let mut pick = i;
                    for j in i..sequence.len() {
                        for &k in &sequence[if i == start { 0 } else { i - 1 }..i] {
                            dist[j] = dist[j].min(pads[k].at.d2(pads[sequence[j]].at));
                        }
                        if dist[j] < dist[pick] {
                            pick = j
                        }
                    }
                    sequence.swap(i, pick);
                    dist.swap(i, pick);
                }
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
    let mut policy = b.constraints.clone();
    policy.keep.clone_from(&old.constraints.keep);
    let envelope =
        b.mech != old.mech || b.constraints.keep != old.constraints.keep || b.size != old.size;
    if (&b.stack, &b.rules, b.variant, &policy, &b.electrical.links)
        != (
            &old.stack,
            &old.rules,
            old.variant,
            &old.constraints,
            &old.electrical.links,
        )
    {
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

        if prev.routes[n].copper(b, n).any(|(s, l)| {
            (envelope
                && (b.constraints.blocked(s, false)
                    || !s.inside(b.size, b.rules.edge)
                    || !b.mech.clear(s, b.rules.edge, false)))
                || obstacles.iter().any(|p| {
                    overlaps(l, p.layers())
                        && s.too_close(
                            p.shape(),
                            b.gap_on(n, l.max(p.layers()))
                                .max(b.gap_on(&p.net, l.max(p.layers()))),
                        )
                })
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
// Sample reachable cells nearest the failed terminal. The returned objects
// are near the actual search frontier, not necessarily a minimum cut.
fn frontier(
    b: &Board,
    done: &BTreeMap<String, Route>,
    net: &str,
    msg: &str,
    search: &Search,
) -> String {
    let Some(target) = b.pads.iter().find(|p| {
        p.net == net
            && msg
                .split_whitespace()
                .any(|w| w == p.id || w.strip_prefix("terminal=") == Some(&p.id))
    }) else {
        return String::new();
    };
    let grid = Grid::new(b, done, net);
    let mut near = BinaryHeap::new();
    for &id in &search.touched {
        let (p, z) = grid.point(id);
        near.push((p.d2(target.at), p, z));
        if near.len() > 96 {
            near.pop();
        }
    }
    let mut hits = BTreeMap::<&str, usize>::new();
    for (_, p, z) in near {
        let layer = grid.layers[z];
        let local = Shape::circle(p, grid.widths[z] + 2 * b.rules.grid);
        let mut add = |id, name: &str, s, l| {
            if overlaps(l, layer)
                && local.too_close(s, b.gap_on(net, layer).max(b.gap_on(name, layer)))
            {
                *hits.entry(id).or_default() += 1;
            }
        };
        for pin in &b.pads {
            if pin.net != net {
                add(pin.id.as_str(), &pin.net, pin.shape(), pin.layers())
            }
        }
        for (n, r) in done {
            for (s, l) in r.copper(b, n) {
                add(n, n, s, l)
            }
        }
        if b.constraints.blocked(local, false) {
            *hits.entry("keepout").or_default() += 1;
        }
        if !local.inside(b.size, b.rules.edge) {
            *hits.entry("edge").or_default() += 1;
        }
    }
    let mut rank = hits.into_iter().collect::<Vec<_>>();
    rank.sort_by_key(|p| Reverse(p.1));
    let objects = rank
        .iter()
        .take(8)
        .map(|v| v.0)
        .collect::<Vec<_>>()
        .join(",");
    format!(" terminal={} frontier={objects}", target.id)
}

fn rip_near(
    b: &Board,
    prev: Option<&Design>,
    done: &mut BTreeMap<String, Route>,
    failed: &str,
    halo: i32,
) -> usize {
    // Use the edited contacts first. A wide supply tree must not enlarge a
    // local conflict to its full bounding box on the first retry.
    let pads = &b.nets[failed];
    if pads.len() > 2
        && halo < 8000
        && let Some(old) = prev
    {
        let locations = pads
            .iter()
            .map(|&i| &b.pads[i])
            .filter(|p| old.board.pad(&p.id).ok() != Some(*p))
            .map(|p| p.shape())
            .collect::<Vec<_>>();
        if !locations.is_empty() {
            let count = done.len();
            done.retain(|n, r| {
                n != failed
                    && !b.constraints.related(failed).any(|t| t == n)
                    && !r
                        .copper(b, n)
                        .any(|(s, _)| locations.iter().any(|&p| p.too_close(s, halo)))
            });
            return count - done.len();
        }
    }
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
        !r.copper(b, n).any(|(s, _)| s.touches(region))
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
    let mut charge = |s: Shape, other: Shape, mask: Layer, gap: i32| {
        let (x, y) = s.ends();
        let delta = y.minus(x);
        let count = delta.0.abs().max(delta.1.abs()) / g;
        let step = Pt(g * delta.0.signum(), g * delta.1.signum());
        let mut p = x;
        for _ in 0..=count {
            if Shape::circle(p, 2 * s.radius).too_close(other, gap + g) {
                for (l, &physical) in b.stack.signals.iter().enumerate() {
                    if overlaps(mask, physical) {
                        affected.insert((p.0 / g, p.1 / g, l));
                    }
                }
            }
            p = p.plus(step)
        }
    };
    // Sweep conservative clearance intervals, then test exact capsule gaps.
    // Integer history updates are accumulated in the same ordered set.
    let mut events = Vec::new();
    for (net, r) in done {
        let gap = b.gap_on(net, ALL);
        for (s, l) in r.copper(b, net) {
            let pad = s.radius + gap;
            events.push((
                s.lo.0 - pad,
                s.hi.0 + pad,
                s.lo.1 - pad,
                s.hi.1 + pad,
                net,
                s,
                l,
            ))
        }
    }
    events.sort_unstable_by_key(|e| e.0);
    let mut active = Vec::<usize>::new();
    for (i, &(left, _, bottom, top, a, x, l)) in events.iter().enumerate() {
        active.retain(|&j| events[j].1 >= left);
        for &j in &active {
            let (_, _, lo, hi, z, y, m) = events[j];
            if a == z || hi < bottom || top < lo || !overlaps(l, m) {
                continue;
            }
            let mask = l.max(m);
            let gap = b.gap_on(a, mask).max(b.gap_on(z, mask));
            if x.too_close(y, gap) {
                dirty.insert(a.clone());
                dirty.insert(z.clone());
                charge(x, y, mask, gap);
                charge(y, x, mask, gap)
            }
        }
        active.push(i);
    }
    for (x, y, l) in affected {
        for dx in -1..=1 {
            for dy in -1..=1 {
                if (0..cols).contains(&(x + dx)) && (0..rows).contains(&(y + dy)) {
                    let idx = ((l as i32 * rows + y + dy) * cols + x + dx) as usize;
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
        if b.through_plane(&n).is_some() || b.electrical.links.iter().any(|l| l.rail == n) {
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
    let seeds =
        if !b.partitions.is_null() && prev.is_none_or(|d| d.board.partitions != b.partitions) {
            local::translate(&b)?
        } else if prev.is_none() {
            local::direct(&b)
        } else {
            BTreeMap::new()
        };
    seeded(b, prev, timing, seeds)
}
pub(crate) fn seeded(
    b: Board,
    prev: Option<&Design>,
    timing: &mut serde_json::Value,
    seeds: BTreeMap<String, Route>,
) -> Res<Design> {
    crate::job::spend("pcb")?;
    let start = std::time::Instant::now();
    if b.partitions.get("avoid").is_some() {
        local::exclusions(&b)?;
    }
    let prev = prev.filter(|d| d.board.partitions == b.partitions);
    let mut done = prev.map(|p| retain(&b, p)).unwrap_or(seeds);
    timing["seeded_nets"] = serde_json::json!(done.len());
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
                if b.variant >= 4 && !b.constraints.top.contains(n) {
                    -span
                } else {
                    span
                },
            )
        });
    }
    order.sort_by_key(|n| !b.electrical.links.iter().any(|link| &link.rail == n));
    order.sort_by_key(|n| !b.constraints.top.contains(n));
    order.sort_by_key(|n| Reverse(b.stack.paths.get(n).map_or(0, |p| p.priority)));
    let mut reusable = done.keys().cloned().collect::<BTreeSet<_>>();
    if prev.is_none() {
        reusable.clear()
    }
    let mut search = Search::default();
    let mut work = Work {
        mode: if prev.is_some() { "reparse" } else { "full" },
        ..Default::default()
    };
    search.deadline = b
        .rules
        .time_ms
        .map(|ms| start + std::time::Duration::from_millis(ms));
    let limit = b.rules.nodes.unwrap_or(if b.rules.optimize {
        match b.rules.mode {
            0 => 4_000_000,
            2 => 90_000_000,
            _ => 30_000_000,
        }
    } else {
        2_000_000
    });
    let mut budget = limit;
    let local = if !done.is_empty() { 3 } else { 0 };
    let rounds = if b.rules.optimize {
        [16, 72, 160][b.rules.mode as usize]
    } else {
        3
    };
    let mut todo = BTreeSet::new();
    let mut strict_caps = BTreeSet::new();
    let mut reopened = BTreeSet::new();
    let mut regrouped = false;
    let mut epoch = local;
    for attempt in 0..local + rounds {
        let negotiate = b.rules.optimize && attempt >= local;
        if negotiate && attempt == local {
            work.ripped += done.len();
            done.clear();
            reusable.clear();
            todo = order.iter().cloned().collect();
            search.history = vec![
                0;
                b.stack.signals.len()
                    * (b.size.0 / b.rules.grid + 1) as usize
                    * (b.size.1 / b.rules.grid + 1) as usize
            ];
        }
        work.attempts += 1;
        let mut failure = None;
        let mut paired = BTreeSet::new();
        for name in &order {
            if attempt == 0
                && !negotiate
                && !done.contains_key(name)
                && b.rules.optimize
                && !b.stack.paths.get(name).is_some_and(|p| p.sync)
                && let Some((mate, _)) = b.constraints.partner(name)
                && !done.contains_key(mate)
                && b.nets[name].len() == 2
                && b.pads[b.nets[name][0]]
                    .at
                    .taxicab(b.pads[b.nets[name][1]].at)
                    > 256 * b.rules.grid
                && let Ok(mate) = pair::run(&b, &mut done, name, &mut budget, &search)
            {
                if std::env::var_os("AIEDA_TRACE").is_some() {
                    eprintln!("corridor {name} {:?}", done[name]);
                }
                work.rerouted.extend([name.clone(), mate]);
                continue;
            }
            if b.stack.paths.get(name).is_some_and(|p| p.sync) {
                if !negotiate && reusable.contains(name) {
                    continue;
                }
                if !paired.contains(name) {
                    let mate = pair::run(&b, &mut done, name, &mut budget, &search)?;
                    work.rerouted.extend([name.clone(), mate.clone()]);
                    paired.insert(mate);
                }
                continue;
            }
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
                grid.pressure = (6500 + (attempt - epoch) as u64 * 1000).min(27000)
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
            let mut attempt_route = grid.route(&b.nets[name], &mut budget, &mut search);
            // An earlier top-only escape may become a wall when a higher
            // priority rail is ripped up. Re-open lower priority escapes once
            // in this round. They must be routed again before conflict checks.
            if negotiate
                && attempt_route
                    .as_ref()
                    .is_err_and(|e| e.starts_with("E_ROUTE"))
                && let Some(policy) = b.stack.paths.get(name)
                && reopened.insert(name.clone())
            {
                let victims = done
                    .keys()
                    .filter(|n| {
                        b.constraints.top.contains(*n)
                            && b.stack
                                .paths
                                .get(*n)
                                .is_some_and(|p| p.priority < policy.priority)
                            && b.constraints.partner(n).is_none()
                    })
                    .cloned()
                    .collect::<Vec<_>>();
                if !victims.is_empty() {
                    work.ripped += victims.len();
                    for n in victims {
                        done.remove(&n);
                        todo.insert(n);
                    }
                    let mut retry = Grid::new(&b, &done, name);
                    retry.pressure = grid.pressure;
                    retry.strict_caps.clone_from(&strict_caps);
                    attempt_route = retry.route(&b.nets[name], &mut budget, &mut search)
                }
            }
            match attempt_route {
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
            if negotiate
                && !regrouped
                && budget > 0
                && attempt + 1 < local + rounds
                && msg.starts_with("E_ROUTE")
                && reopened.contains(&failed)
            {
                // After repeated surface lockout keep verified pair corridors and
                // backtrack flexible spokes in short-access order. No new budget.
                regrouped = true;
                epoch = attempt + 1;
                reopened.clear();
                let count = done.len();
                done.retain(|n, _| b.constraints.partner(n).is_some());
                work.ripped += count - done.len();
                todo = order
                    .iter()
                    .filter(|n| !done.contains_key(*n))
                    .cloned()
                    .collect();
                search.history.fill(0);
                order.sort_by_key(|n| {
                    let ids = &b.nets[n];
                    let span = ids
                        .iter()
                        .map(|&i| b.pads[i].at.taxicab(b.pads[ids[0]].at))
                        .max()
                        .unwrap();
                    (
                        Reverse(b.stack.paths.get(n).map_or(0, |p| p.priority)),
                        !b.constraints.top.contains(n),
                        !b.electrical.links.iter().any(|link| &link.rail == n),
                        !b.constraints.related(n).any(|_| true),
                        b.constraints.class(n).is_some_and(|c| c.power),
                        span / (b.rules.grid * 8),
                        ids.len(),
                        n.clone(),
                    )
                });
                continue;
            }
            if negotiate || attempt == local + rounds - 1 || budget == 0 {
                return Err(format!(
                    "{msg} net={failed} attempts={} nodes={} ripped={}{}",
                    work.attempts,
                    limit - budget,
                    work.ripped,
                    frontier(&b, &done, &failed, &msg, &search)
                ));
            }
            if attempt < local {
                work.ripped += rip_near(&b, prev, &mut done, &failed, [1000, 3000, 8000][attempt]);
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
            // Round order alternates. A victim already visited in reverse
            // order stays pending until its route actually exists.
            todo.extend(order.iter().filter(|n| !done.contains_key(*n)).cloned());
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
                        "E_CONGESTION unresolved={} attempts={} nodes={} ripped={}",
                        todo.iter().cloned().collect::<Vec<_>>().join(","),
                        work.attempts,
                        limit - budget,
                        work.ripped
                    ));
                }
                order.reverse();
                continue;
            }
        }
        if negotiate && b.rules.mode != 0 {
            polish(&b, &mut done, &mut work, &mut search, &mut budget)
        }
        for n in &work.spliced {
            if let Some(r) = done.get_mut(n) {
                work.trimmed += crate::cleanup::prune(&b, n, r)
            }
        }
        if b.rules.optimize {
            let start = work.rerouted.len();
            crate::cleanup::compensate(&b, &mut done, &mut work);
            for n in &work.rerouted[start..] {
                reusable.remove(n);
            }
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
            if std::env::var_os("AIEDA_TRACE").is_some() {
                eprintln!(
                    "local trial {attempt} {:?} nodes={}",
                    b.constraints.evaluate(&done).err(),
                    limit - budget
                );
            }
            let touched = order
                .iter()
                .filter(|n| !reusable.contains(*n))
                .cloned()
                .collect::<Vec<_>>();
            for net in touched {
                work.ripped += rip_near(&b, prev, &mut done, &net, [1000, 3000, 8000][attempt]);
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
                    && p.board.mech == b.mech
                    && p.board.constraints == b.constraints
                    && p.board.size == b.size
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
        work.plane_taps = done
            .iter()
            .filter(|(n, _)| b.through_plane(n).is_some())
            .map(|(_, r)| r.vias.len())
            .sum();
        if std::env::var_os("AIEDA_TRACE").is_some() {
            for (ns, _, pair, _) in b.constraints.groups() {
                if pair.is_some() {
                    for n in ns {
                        eprintln!("diff {n} {:?}", done[n]);
                    }
                }
            }
        }
        let mut regions = crate::zones::build(&b, &done, prev, &mut work)?;
        if !b.stack.stitches.is_empty() {
            for (net, pitch) in &b.stack.stitches {
                if !b.rules.vias || b.constraints.top.contains(net) {
                    return Err(format!("E_STITCH via disabled net={net}"));
                }
                let mut added = 0;
                let radius = b.rules.via;
                let step = (*pitch + b.rules.grid - 1) / b.rules.grid * b.rules.grid;
                let mut points = BTreeSet::new();
                let mut returns = vec![];
                for x in (step..b.size.0).step_by(step as usize) {
                    for y in (step..b.size.1).step_by(step as usize) {
                        points.insert(Pt(x, y));
                    }
                }
                // A requested return via takes priority over periodic fencing.
                for (n, p) in &b.stack.paths {
                    if let (Some(l), Some(max)) = (p.reference, p.return_um)
                        && b.stack.copper[l - 1].plane.as_ref() == Some(net)
                    {
                        let gap = b.gap_on(net, ALL).max(b.gap_on(n, ALL));
                        let jump =
                            ((radius + gap + b.rules.grid - 1) / b.rules.grid) * b.rules.grid;
                        for &at in &done[n].vias {
                            if jump <= max {
                                for d in [Pt(jump, 0), Pt(-jump, 0), Pt(0, jump), Pt(0, -jump)] {
                                    returns.push((at.plus(d), Some((at, max))));
                                }
                            }
                        }
                    }
                }
                for (at, demand) in returns
                    .into_iter()
                    .chain(points.into_iter().map(|v| (v, None)))
                {
                    if let Some((center, max)) = demand
                        && done[net]
                            .vias
                            .iter()
                            .any(|&p| p.d2(center) <= i64::from(max).pow(2))
                    {
                        continue;
                    }
                    if done[net].vias.contains(&at) {
                        continue;
                    }
                    let shape = Shape::circle(at, radius);
                    if !b.mech.clear(shape, b.rules.edge, false)
                        || !shape.inside(b.size, b.rules.edge)
                        || b.constraints.blocked(shape, false)
                        || crate::check::via(&b, at).is_err()
                    {
                        continue;
                    }
                    let mut touched = BTreeSet::new();
                    for q in &regions {
                        if q.spec.net == *net && q.rects.iter().any(|s| s.touches(shape)) {
                            touched.insert(q.spec.layer);
                        }
                    }
                    for &(a, z, l) in &done[net].lines {
                        if shape.touches(Shape::stroke(a, z, b.width_on(net, l))) {
                            touched.insert(l);
                        }
                    }
                    if touched.len() < 2
                        || done.iter().any(|(n, r)| {
                            r.copper(&b, n).any(|(s, l)| {
                                let gap = b.gap_on(n, l).max(b.gap_on(net, l));
                                (n != net || l == ALL) && shape.too_close(s, gap)
                            })
                        })
                    {
                        continue;
                    }
                    if done[net].vias.len() >= 2048 {
                        return Err("E_STITCH via limit".into());
                    }
                    done.get_mut(net).unwrap().vias.push(at);
                    added += 1;
                }
                if added > 0 {
                    reusable.remove(net);
                }
                if done[net].vias.is_empty() {
                    return Err(format!("E_STITCH no legal two-layer attachment net={net}"));
                }
            }
            regions = crate::zones::build(&b, &done, None, &mut Work::default())?;
        }
        let design = Design {
            regions,
            work,
            scan,
            fill,
            board: b,
            routes: done,
            reused: reusable.len(),
        };
        timing["fill_ns"] = serde_json::json!(start.elapsed().as_nanos());
        let start = std::time::Instant::now();
        if search
            .deadline
            .is_some_and(|t| std::time::Instant::now() >= t)
        {
            return Err(format!(
                "E_TIMEOUT routing time budget exhausted nodes={}",
                design.work.expanded
            ));
        }
        crate::check::design(&design)?;
        if prev.is_some() {
            crate::fab::audit(&design)?;
        }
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

#[cfg(test)]
mod chain_repair {
    use super::*;
    #[test]
    fn reconnect_surviving_anchors_but_never_remove_a_branch() {
        let b = crate::lang::parse(
            r#"board chain = rect(24mm,20mm) | layers(4)
A = part("TP") | at(2mm,10mm)
B = part("TP") | at(20mm,10mm)
C = part("TP") | at(10mm,10mm)
D = part("TP") | at(10mm,3mm)
net X = [A.1,B.1]
net Y = [C.1,D.1]"#,
        )
        .unwrap();
        let seed = b.pad("A.1").unwrap();
        let mut grid = Grid::new(&b, &BTreeMap::new(), "X");
        let a = Pt(2000, 10000);
        let z = Pt(20000, 10000);
        let center = Pt(10000, 10000);
        let mut r = Route {
            lines: vec![(a, center, 1), (center, z, 1)],
            vias: vec![],
        };
        let mut blocked = r.clone();
        blocked.lines.push((center, Pt(10000, 15000), 1));
        let mut search = Search::default();
        let mut budget = 10000;
        assert!(
            grid.bridge(&mut blocked, seed, &mut search, &mut budget)
                .is_none()
        );
        assert_eq!(blocked.lines.len(), 3);
        grid.bridge(&mut r, seed, &mut search, &mut budget).unwrap();
        assert_eq!(r.lines.first().unwrap().0, a);
        assert_eq!(r.lines.last().unwrap().1, z);
        assert!(r.lines.len() >= 3 && r.vias.is_empty());
        assert!(r.copper(&b, "X").all(|(s, l)| grid.valid(s, l)));
        assert!(budget > 0);
    }
}
