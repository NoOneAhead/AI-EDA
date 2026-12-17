//! Joint escape to interchangeable test access points. The residual graph
//! reroutes existing paths across layers, while each channel vertex and each
//! physical exit can serve just one ball. No per-pin path is prescribed.
use super::*;
use std::collections::VecDeque;
pub(super) mod perimeter;

#[derive(Clone)]
struct Edge {
    dst: usize,
    rev: usize,
    available: bool,
    forward: bool,
}

struct Graph {
    edges: Vec<Vec<Edge>>,
    work: usize,
    limit: usize,
    relabels: usize,
    reroutes: usize,
}

impl Graph {
    fn new(limit: usize) -> Self {
        Self {
            edges: vec![vec![], vec![]],
            work: 0,
            limit,
            relabels: 0,
            reroutes: 0,
        }
    }
    fn node(&mut self) -> usize {
        self.edges.push(vec![]);
        self.edges.len() - 1
    }
    fn link(&mut self, a: usize, z: usize) {
        let (i, j) = (self.edges[a].len(), self.edges[z].len());
        self.edges[a].push(Edge {
            dst: z,
            rev: j,
            available: true,
            forward: true,
        });
        self.edges[z].push(Edge {
            dst: a,
            rev: i,
            available: false,
            forward: false,
        });
    }
    fn charge(&mut self) -> bool {
        if self.work == self.limit {
            return false;
        }
        self.work += 1;
        true
    }
    // Improved shortest augmenting paths with reverse distance labelling.
    // A cut during the walk leaves every completed integral route intact.
    fn assign(&mut self) {
        let n = self.edges.len();
        let mut d = vec![n; n];
        let mut pos = vec![0; n];
        let mut count = vec![0; n + 1];
        let mut path = vec![0];
        let mut last = self.relabels;
        loop {
            let mut queue = VecDeque::from([1]);
            d.fill(n);
            pos.fill(0);
            count.fill(0);
            path.truncate(1);
            d[1] = 0;
            while let Some(i) = queue.pop_front() {
                if !self.charge() {
                    return;
                }
                for e in &self.edges[i] {
                    if !e.available && d[e.dst] == n {
                        d[e.dst] = d[i] + 1;
                        queue.push_back(e.dst)
                    }
                }
            }
            for &x in &d {
                count[x] += 1;
            }
            while d[0] < n {
                if self.relabels - last >= n {
                    last = self.relabels;
                    break;
                }
                if !self.charge() {
                    return;
                }
                let i = *path.last().unwrap();
                if i == 1 {
                    let mut rerouted = false;
                    path.pop();
                    for &j in &path {
                        let e = &mut self.edges[j][pos[j]];
                        e.available = false;
                        rerouted |= !e.forward;
                        let (z, r) = (e.dst, e.rev);
                        self.edges[z][r].available = true;
                    }
                    self.reroutes += usize::from(rerouted);
                    path.truncate(1);
                } else if let Some(offset) = self.edges[i][pos[i]..]
                    .iter()
                    .position(|e| e.available && d[e.dst] + 1 == d[i])
                {
                    pos[i] += offset;
                    path.push(self.edges[i][pos[i]].dst);
                } else {
                    count[d[i]] -= 1;
                    if count[d[i]] == 0 {
                        return;
                    }
                    d[i] = self.edges[i]
                        .iter()
                        .filter(|e| e.available)
                        .map(|e| d[e.dst] + 1)
                        .min()
                        .unwrap_or(n)
                        .min(n);
                    count[d[i]] += 1;
                    pos[i] = 0;
                    self.relabels += 1;
                    if i != 0 {
                        path.pop();
                    }
                }
            }
            if d[0] >= n {
                return;
            }
        }
    }
    fn next(&self, i: usize) -> Option<usize> {
        self.edges[i]
            .iter()
            .find(|e| e.forward && !e.available)
            .map(|e| e.dst)
    }
}

fn scale(p: Pt, r: i32) -> Pt {
    Pt(p.0 * r, p.1 * r)
}
fn dot(a: Pt, z: Pt) -> i32 {
    a.0 * z.0 + a.1 * z.1
}
fn side(p: Pt, half: Pt) -> (i32, Pt) {
    [Pt(1, 0), Pt(0, 1), Pt(-1, 0), Pt(0, -1)]
        .into_iter()
        .map(|d| (dot(half, d).abs() - dot(p, d), d))
        .min_by_key(|&(r, d)| (r, dot(p, d.rotate(90)) > 0))
        .unwrap()
}
fn line(run: &mut Run, a: Pt, z: Pt, l: usize) {
    if a == z {
        return;
    }
    if let Some((p, t, i)) = run.lines.last_mut()
        && *i == l
        && *t == a
        && (p.0 == a.0 && a.0 == z.0 || p.1 == a.1 && a.1 == z.1)
    {
        *t = z;
    } else {
        run.lines.push((a, z, l));
    }
}

struct Field {
    center: Pt,
    h: i32,
    front: usize,
    back: usize,
    taps: Map<Pt, Run>,
    direct: Vec<Run>,
    extent: Pt,
}

impl Field {
    fn plan(b: &Board, body: Shape, face: usize, ids: &[&Pin]) -> Option<Self> {
        // Infer the lead lattice from the land coordinates. A slightly
        // displaced land must physically cover the chosen take-off point.
        let pitch = |x: bool| {
            let a = ids
                .iter()
                .map(|p| if x { p.at.0 } else { p.at.1 })
                .collect::<Set<_>>()
                .into_iter()
                .collect::<Vec<_>>();
            // A column with staggered lands still represents one track.
            // Measure centre-to-centre instead of subtracting each cluster's
            // width from its pitch. Treat rotated axes symmetrically.
            let mut groups: Vec<(i32, i32)> = vec![];
            for q in a {
                if let Some((lo, hi)) = groups.last_mut()
                    && q - *lo <= b.d.line + b.d.gap
                {
                    *hi = q;
                } else {
                    groups.push((q, q));
                }
            }
            let mut gaps = groups
                .windows(2)
                .map(|g| (g[1].0 + g[1].1 - g[0].0 - g[0].1) / 2)
                .collect::<Vec<_>>();
            gaps.sort();
            gaps.get(gaps.len() / 2).copied()
        };
        let (px, py) = (pitch(true)?, pitch(false)?);
        let p = px.max(py);
        if p % 2 != 0 || px.abs_diff(py) > p as u32 / 8 {
            return None;
        }
        let h = p / 2;
        let center = Pt((body.lo.0 + body.hi.0) / 2, (body.lo.1 + body.hi.1) / 2);
        let half = body.hi.minus(center);
        let nx = (half.0 + h / 2) / h;
        let ny = (half.1 + h / 2) / h;
        if nx.min(ny) < 5
            || (nx - 4) * (ny - 4) < (b.n() as i32) * nx.min(ny)
            || nx.max(ny) > 80
            || h < b.d.line + b.d.gap
            || h < (b.via(center, None).land + b.d.line) / 2 + b.d.gap
        {
            return None;
        }
        let radius = Pt(nx * h, ny * h);
        let front = face;
        let back = b.n() + 1 - front;
        let mut taps = Map::new();
        let mut direct = vec![];
        let mut seen = Set::new();
        let stride = (900 + h - 1) / h;
        let exterior = 500 + (stride - 1) * 900 + 900;
        let side_scale = (exterior + h - 1) / h;
        let extent = Pt((nx + side_scale) * h, (ny + side_scale) * h);
        for &pin in ids {
            let v = pin.at.minus(center);
            let snap = |x: i32, n: i32| ((x + n * h).div_euclid(p) * 2 + 1 - n) * h;
            let at = Pt(snap(v.0, nx), snap(v.1, ny));
            let launch = center.plus(at);
            if !seen.insert(at) || !pin.shape().touches(Shape::circle(launch, b.d.line)) {
                return None;
            }
            let (depth, mut d) = side(at, radius);
            if depth < h {
                return None;
            }
            let mut r = Run {
                net: pin.net.clone(),
                ..Default::default()
            };
            let core = nx % 2 == 0 && ny % 2 == 0 && at.0.abs() == h && at.1.abs() == h;
            let offset = Pt(if at.0 < 0 { -h } else { h }, if at.1 < 0 { -h } else { h });
            if core || depth <= 3 * h {
                let s = if core {
                    let a = at.plus(at.rotate(90));
                    d = Pt(a.0.signum(), a.1.signum());
                    a
                } else if depth == h {
                    at
                } else {
                    at.plus(offset)
                };
                let tangent = d.rotate(90);
                let index = dot(s, tangent) / h;
                let reach = dot(half, d).abs() + 500 + index.rem_euclid(stride) * 900;
                let goal = center.plus(scale(d, reach)).plus(scale(tangent, index * h));
                line(&mut r, launch, center.plus(s), front);
                line(&mut r, center.plus(s), goal, front);
                r.probe = Some((goal, front));
                direct.push(r)
            } else {
                let q = at.plus(offset);
                let via = b.via(center.plus(q), None);
                line(&mut r, launch, via.at, face);
                r.vias.push(via);
                if taps.insert(q, r).is_some() {
                    return None;
                }
            }
        }
        Some(Self {
            center,
            h,
            front,
            back,
            taps,
            direct,
            extent,
        })
    }
    fn axis(&self, n: i32, track: i32) -> Vec<i32> {
        let h = self.h;
        let mut v = vec![];
        for x in -n / h..=n / h {
            // Split the empty axial aisle if both new channels respect pitch.
            // The integer geometry graph uses the actual lane boundaries,
            // independent of the step used for the fine-grid maze fallback.
            if x == 0 && 2 * (h / 3) >= track {
                v.extend([-h / 3, h / 3]);
            } else {
                v.push(x * h);
            }
        }
        v
    }
    fn outlet(&self, b: &Board, u: Pt, l: usize, row: i32) -> Option<Run> {
        let (depth, d) = side(u, self.extent);
        let t = d.rotate(90);
        let x = dot(u, t);
        if depth != 0 || x.abs() + 2 * self.h > dot(self.extent, t).abs() || x % (2 * self.h) != 0 {
            return None;
        }
        let a = self.center.plus(u);
        let stagger = (x / (2 * self.h)).rem_euclid((900 + 2 * self.h - 1) / (2 * self.h)) * 500;
        let mut r = Run::default();
        let (z, face) = if row == 0 {
            let z = a.plus(scale(d, stagger + 400));
            line(&mut r, a, z, l);
            (z, self.back)
        } else {
            let p = a.plus(scale(d, 1600 + (row - 1) * 1800));
            let v = p.plus(scale(t, self.h));
            let z = v.plus(scale(d, 600 + stagger));
            line(&mut r, a, p, l);
            line(&mut r, p, v, l);
            r.vias.push(b.via(v, None));
            line(&mut r, v, z, self.front);
            (z, self.front)
        };
        r.probe = Some((z, face));
        Some(r)
    }

    fn solve(self, b: &Board, g: &mut Graph) -> Res<Vec<Run>> {
        let mut w = World::new(b)?;
        for run in self.direct.iter().chain(self.taps.values()) {
            w.insert(run)?;
        }

        let mut starts = Map::new();
        for &q in self.taps.keys() {
            let i = g.node();
            g.link(0, i);
            starts.insert(q, i);
        }
        let xs = self.axis(self.extent.0, b.d.line + b.d.gap);
        let ys = self.axis(self.extent.1, b.d.line + b.d.gap);
        let layers =
            std::iter::once(self.back).chain((2..b.n()).filter(|i| !b.d.planes.contains_key(i)));
        let mut locations = HashMap::new();
        let mut ends = Map::new();
        for (row, l) in layers.enumerate() {
            let mut grid = Map::new();
            for &x in &xs {
                for &y in &ys {
                    require(g.charge(), "flow budget")?;
                    let p = Pt(x, y);
                    let at = self.center.plus(p);
                    if !starts.contains_key(&p) && !w.clear("", Shape::circle(at, b.d.line), l) {
                        continue;
                    }
                    let out = g.node();
                    let input = if let Some(&source) = starts.get(&p) {
                        g.link(source, out);
                        None
                    } else {
                        let i = g.node();
                        g.link(i, out);
                        Some(i)
                    };
                    grid.insert(p, (input, out));
                    locations.insert(out, (at, l));
                    if let Some(r) = self.outlet(b, p, l, row as i32)
                        && r.probe.is_some_and(|(q, f)| w.terminal("", q, f))
                        && r.vias.iter().all(|v| w.drill("", v))
                        && r.lines
                            .iter()
                            .all(|&(a, z, j)| w.clear("", Shape::stroke(a, z, b.d.line), j))
                    {
                        g.link(out, 1);
                        ends.insert(out, r);
                    }
                }
            }
            for (i, &x) in xs.iter().enumerate() {
                for (j, &y) in ys.iter().enumerate() {
                    let q = Pt(x, y);
                    let Some(&(_, src)) = grid.get(&q) else {
                        continue;
                    };
                    let key = self.taps.get(&q).map_or("", |r| r.net.as_str());
                    for dst in [
                        xs.get(i + 1).map(|&z| Pt(z, y)),
                        xs.get(i.wrapping_sub(1)).map(|&z| Pt(z, y)),
                        ys.get(j + 1).map(|&z| Pt(x, z)),
                        ys.get(j.wrapping_sub(1)).map(|&z| Pt(x, z)),
                    ]
                    .into_iter()
                    .flatten()
                    {
                        if let Some(&(Some(z), _)) = grid.get(&dst)
                            && w.clear(
                                key,
                                Shape::stroke(self.center.plus(q), self.center.plus(dst), b.d.line),
                                l,
                            )
                        {
                            g.link(src, z)
                        }
                    }
                }
            }
        }
        g.assign();
        let mut runs = self.direct;
        for (q, mut r) in self.taps {
            let Some(mut i) = g.next(starts[&q]) else {
                continue;
            };
            let (mut p, l) = locations[&i];
            loop {
                if g.next(i) == Some(1) {
                    let outlet = ends.remove(&i).ok_or("missing outlet")?;
                    r.lines.extend(outlet.lines);
                    r.vias.extend(outlet.vias);
                    r.probe = outlet.probe;
                    break;
                }
                i = g.next(i).and_then(|z| g.next(z)).ok_or("broken flow")?;
                let z = locations[&i].0;
                line(&mut r, p, z, l);
                p = z
            }
            runs.push(r)
        }
        Ok(runs)
    }
}

pub(super) fn solve(b: &Board, limit: Option<usize>) -> Option<Res<Solution>> {
    if b.proc.buildup != 0
        || !b.d.pairs.is_empty()
        || !b.d.coupled.is_empty()
        || !b.d.locked.is_empty()
        || !b.d.planes.is_empty()
        || !b.d.rules.clearance.is_empty()
        || !b
            .nets
            .iter()
            .all(|(k, p)| p.len() == 1 && b.d.probes.contains(k) && b.pins[p[0]].array)
    {
        return None;
    }
    let start = Instant::now();
    let mut fs = vec![];
    let mut cells = 0;
    let cap = b.nets.len() * if b.d.budget == 0 { 20000 } else { b.d.budget };
    let mut g = Graph::new(limit.map_or(cap, |m| m.min(cap)));
    for &(s, l) in &b.bodies {
        let ids = b
            .pins
            .iter()
            .filter(|p| p.l == l && !p.net.is_empty() && s.touches(p.shape()))
            .collect::<Vec<_>>();
        let f = Field::plan(b, s, l, &ids)?;
        if f.taps.is_empty() {
            return None;
        }
        cells +=
            (2 * f.extent.0 / f.h + 2) as usize * (2 * f.extent.1 / f.h + 2) as usize * (b.n() - 1);
        if cells > 100000 || cells + b.nets.len() > g.limit {
            return None;
        }
        fs.push(f)
    }
    g.work = b.nets.len();
    let mut runs = vec![];
    let mut vertices = 0;
    let solve = || -> Res<_> {
        for f in fs {
            // Never augment a field after its paths were materialized. Keep
            // the cumulative work counter across fields, not the residual arcs.
            g.edges = vec![vec![], vec![]];
            runs.extend(f.solve(b, &mut g)?);
            vertices = vertices.max(g.edges.len());
        }
        b.verify(&runs)
    };
    let open = match solve() {
        Ok(v) => v,
        Err(reason) => {
            let remaining = g.limit - g.work;
            return Some(
                guided::solve(b, &[], &Set::new(), "guided", Some(remaining)).map(|mut s| {
                    s.diagnostic["channel_rejected"] = json!({"reason":reason,"expanded":g.work});
                    s.stats.expanded += g.work;
                    s.us = start.elapsed().as_micros();
                    s
                }),
            );
        }
    };
    let errors = open
        .iter()
        .cloned()
        .map(|k| {
            (
                k,
                if g.work == g.limit {
                    "budget"
                } else {
                    "channel_cut"
                }
                .into(),
            )
        })
        .collect();
    let diagnostic = json!({"method":"channel_flow","relabels":g.relabels,"reroutes":g.reroutes,
        "remaining":g.limit-g.work,"vertices":vertices});
    Some(Ok(Solution {
        diagnostic,
        stats: Stats {
            expanded: g.work,
            ripped: g.reroutes,
            ..Default::default()
        },
        runs,
        open,
        errors,
        us: start.elapsed().as_micros(),
    }))
}

#[cfg(test)]
mod tests;
