//! Bounded, common XY partition. A child replaces its parent at every layer.
//! There is no parallel copy of the old cell, via or parent edge.
use std::collections::{BTreeMap, BTreeSet};
use std::ops::Range;
type ResultOf<T> = Result<T, String>;
type Point = [i32; 2];
pub(super) type Rect = [i32; 4];
pub(super) type Edge = (usize, usize, f64);
const CAP: usize = 300_000;
const MAX_PAIRS: usize = 16_000_000;
const EPS: f64 = 1e-7;

fn require(ok: bool, why: &str) -> ResultOf<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_REFINED {why}"))
    }
}
fn area(q: Rect) -> f64 {
    f64::from((q[2] - q[0]).max(0)) * f64::from((q[3] - q[1]).max(0))
}
fn intersection(a: Rect, b: Rect) -> Rect {
    [
        a[0].max(b[0]),
        a[1].max(b[1]),
        a[2].min(b[2]),
        a[3].min(b[3]),
    ]
}
#[derive(Clone, Copy)]
pub(super) struct Hole {
    pub at: Point,
    pub tool: i32,
    pub bore: i32,
}
impl Hole {
    fn area(self, d: i32) -> f64 {
        std::f64::consts::PI * 0.25 * f64::from(d).powi(2)
    }
    fn cut(self, q: Rect, d: i32) -> f64 {
        let r = f64::from(d) / 2.;
        let f = |x, y| super::super::disk(f64::from(x - self.at[0]), f64::from(y - self.at[1]), r);
        (f(q[2], q[3]) - f(q[2], q[1]) - f(q[0], q[3]) + f(q[0], q[1])).clamp(0., area(q))
    }
    fn blocked(self, axis: usize, x: i32, lo: i32, hi: i32) -> f64 {
        let d = (0.25 * f64::from(self.bore).powi(2) - f64::from(x - self.at[axis]).powi(2))
            .max(0.)
            .sqrt();
        let y = f64::from(self.at[1 - axis]);
        ((y + d).min(f64::from(hi)) - (y - d).max(f64::from(lo))).max(0.)
    }
}

pub(super) struct Cell {
    pub rect: Rect,
    pub base: f64,
    pub wall: f64,
}
impl Cell {
    fn solid(&self) -> f64 {
        self.base + self.wall
    }
}
struct Face {
    u: usize,
    v: usize,
    axis: usize,
    open: f64,
}

pub(super) struct Layout {
    pub cells: Vec<Cell>,
    pub active: usize,
    pub coarse: usize,
    pub layers: usize,
    pub empty: usize,
    pub pitch: i32,
    pub shape: [usize; 2],
    pub gap: f64,
    pub max_wall_error: f64,
    tiles: Vec<Range<usize>>,
    owners: Vec<Range<usize>>,
    pub projection: Vec<(usize, f64)>,
    faces: Vec<Face>,
    pub power: Vec<f64>,
}

fn indices(q: Rect, h: i32, nx: usize) -> impl Iterator<Item = usize> {
    (q[1] / h..=(q[3] - 1) / h)
        .flat_map(move |j| (q[0] / h..=(q[2] - 1) / h).map(move |i| j as usize * nx + i as usize))
}
pub(super) fn axis(
    lo: i32,
    h: i32,
    dimension: usize,
    lands: &[(Rect, f64)],
    active: bool,
) -> ResultOf<Vec<i32>> {
    if !active {
        return Ok(vec![lo, lo + h]);
    }
    let mut split = BTreeSet::from([lo, lo + h]);
    for (pad, _) in lands {
        for x in [pad[dimension], pad[dimension + 2]] {
            if lo < x && x < lo + h {
                split.insert(x);
            }
        }
    }
    // Mandatory pad boundaries precede optional 50 um cuts. Reject a
    // narrow mandatory interval rather than shifting the source.
    for x in (lo + 50..lo + h).step_by(50) {
        if split.range(x - 7..=x + 7).next().is_none() {
            split.insert(x);
        }
    }
    let v: Vec<_> = split.into_iter().collect();
    require(
        v.windows(2).all(|p| p[1] - p[0] >= 8),
        "unresolved land boundary",
    )?;
    Ok(v)
}

#[derive(Default)]
struct Sources {
    refined: BTreeSet<usize>,
    land: BTreeMap<usize, Vec<(Rect, f64)>>,
    holes: BTreeMap<usize, Vec<usize>>,
}
fn supports(size: Point, h: i32, lands: &[(Rect, f64)], holes: &[Hole]) -> ResultOf<Sources> {
    let mut map = Sources::default();
    let nx = (size[0] / h) as usize;
    let mut budget = 0;
    let bounds = [0, 0, size[0], size[1]];
    for &(q, w) in lands {
        require(
            area(q) > 0. && intersection(q, bounds) == q && (0.0..=100.).contains(&w),
            "invalid land or power",
        )?;
        if w == 0. {
            continue;
        }
        for i in indices(q, h, nx) {
            budget += 1;
            require(budget <= 100_000, "land projection budget")?;
            map.land.entry(i).or_default().push((q, w / area(q)));
        }
        let ring = intersection([q[0] - h, q[1] - h, q[2] + h, q[3] + h], bounds);
        map.refined.extend(indices(ring, h, nx));
    }
    require(!map.land.is_empty(), "no active rectangular sources")?;
    for (id, &v) in holes.iter().enumerate() {
        let [x, y] = v.at;
        require(
            0 < v.bore
                && v.bore < v.tool
                && v.tool <= 5000
                && x.abs_diff(0) <= 500000
                && y.abs_diff(0) <= 500000,
            "hole dimensions",
        )?;
        let r = (v.tool + 1) / 2;
        let q = [x - r, y - r, x + r, y + r];
        require(intersection(q, bounds) == q, "hole clipped by board")?;
        for i in indices(q, h, nx) {
            budget += 1;
            let local = map.holes.entry(i).or_default();
            require(
                budget <= 500_000 && local.len() < 64,
                "hole projection budget",
            )?;
            for &u in local.iter() {
                let a = holes[u];
                let d2 = f64::from(a.at[0] - x).powi(2) + f64::from(a.at[1] - y).powi(2);
                require(
                    4. * d2 >= f64::from(a.tool + v.tool).powi(2),
                    "overlapping drills",
                )?;
            }
            local.push(id);
        }
    }
    Ok(map)
}
impl Layout {
    pub fn new(
        size: Point,
        h: i32,
        layers: usize,
        lands: &[(Rect, f64)],
        holes: &[Hole],
    ) -> ResultOf<Self> {
        Self::with_flux(size, h, layers, lands, holes, &[])
    }

    pub fn with_flux(
        size: Point,
        h: i32,
        layers: usize,
        lands: &[(Rect, f64)],
        holes: &[Hole],
        extra: &[usize],
    ) -> ResultOf<Self> {
        require(
            (100..=1500).contains(&h)
                && (2..=32).contains(&layers)
                && size.iter().all(|x| *x > h && *x <= 500000 && *x % h == 0)
                && lands.len() <= 4096
                && holes.len() <= 4096,
            "grid or source budget",
        )?;
        let [nx, ny] = size.map(|v| (v / h) as usize);
        let m = nx * ny;
        require(m * layers <= CAP, "parent budget")?;
        let mut map = supports(size, h, lands, holes)?;
        for &i in extra {
            require(
                i < m && map.refined.insert(i),
                "invalid or duplicate flux parent",
            )?;
        }
        let mut out = Self {
            cells: vec![],
            tiles: Vec::with_capacity(m),
            faces: vec![],
            owners: Vec::with_capacity(m),
            projection: vec![],
            power: vec![],
            coarse: m,
            active: map.refined.len(),
            layers,
            empty: 0,
            gap: 0.,
            max_wall_error: 0.,
            pitch: h,
            shape: [nx, ny],
        };
        let mut rings = vec![Vec::new(); holes.len()];
        let mut erased = Vec::new();
        let mut jobs = 0_usize;
        for i in 0..m {
            let lo = [(i % nx) as i32 * h, (i / nx) as i32 * h];
            let pads = map.land.get(&i).map_or(&[][..], Vec::as_slice);
            let via = map.holes.get(&i).map_or(&[][..], Vec::as_slice);
            let fine = map.refined.contains(&i);
            let xx = axis(lo[0], h, 0, pads, fine)?;
            let yy = axis(lo[1], h, 1, pads, fine)?;
            jobs += (xx.len() - 1) * (yy.len() - 1) * (1 + via.len() + pads.len());
            require(jobs <= 2_000_000, "geometry budget")?;
            let start = out.cells.len();
            let mut gone = None;
            for y in yy.windows(2) {
                for x in xx.windows(2) {
                    let rect = [x[0], y[0], x[1], y[1]];
                    let full = area(rect);
                    let mut base = full;
                    let mut wall = 0.;
                    let node = out.cells.len();
                    for &index in via {
                        let v = holes[index];
                        let outer = v.cut(rect, v.tool);
                        let inner = v.cut(rect, v.bore);
                        require(outer + EPS >= inner, "negative wall")?;
                        let rim = (outer - inner).max(0.);
                        base -= outer;
                        wall += rim;
                        if rim > EPS {
                            rings[index].push((node, rim));
                        }
                        if inner >= full - EPS {
                            gone = Some(index);
                        }
                    }
                    require(base >= -EPS && wall >= 0., "overlapping cuts")?;
                    base = base.max(0.);
                    let input = pads
                        .iter()
                        .map(|&(p, w)| w * area(intersection(p, rect)))
                        .sum::<f64>();
                    require(
                        input == 0. || (base - full).abs() <= EPS,
                        "source touches drill",
                    )?;
                    if base + wall <= EPS {
                        continue;
                    }
                    require((node + 1) * layers <= CAP, "child budget")?;
                    out.cells.push(Cell { rect, base, wall });
                    out.power.push(input);
                }
            }
            let end = out.cells.len();
            out.tiles.push(start..end);
            if start == end {
                erased.push((i, gone.ok_or("E_REFINED no barrel owner")?));
            }
        }
        let total = lands.iter().map(|p| p.1).sum::<f64>();
        out.gap = (out.power.iter().sum::<f64>() - total).abs();
        require(out.gap <= 1e-10 * total.max(1.), "source imbalance")?;
        let mut missing = BTreeMap::new();
        out.empty = erased.len();
        for (i, index) in erased {
            missing.insert(i, index);
        }
        for (j, v) in holes.iter().enumerate() {
            let total = rings[j].iter().map(|p| p.1).sum::<f64>();
            let exact = v.area(v.tool) - v.area(v.bore);
            out.max_wall_error = out.max_wall_error.max((total - exact).abs() / exact);
        }
        require(out.max_wall_error < 1e-8, "wall projection")?;
        let solid = out.cells.iter().map(Cell::solid).sum::<f64>();
        let expected =
            area([0, 0, size[0], size[1]]) - holes.iter().map(|v| v.area(v.bore)).sum::<f64>();
        require((solid - expected).abs() < 1e-8 * expected, "solid area")?;
        for i in 0..m {
            let lo = out.projection.len();
            if let Some(&id) = missing.get(&i) {
                // A coarse Joule bin can lie fully inside a hole. Use its
                // actual annular wall for both temperature and power.
                let sum = rings[id].iter().map(|p| p.1).sum::<f64>();
                require(sum > 0., "missing wall coupling")?;
                out.projection
                    .extend(rings[id].iter().map(|&(j, w)| (j, w / sum)));
            } else {
                let range = out.tiles[i].clone();
                let sum = range.clone().map(|j| out.cells[j].solid()).sum::<f64>();
                out.projection
                    .extend(range.map(|j| (j, out.cells[j].solid() / sum)));
            }
            require(out.projection.len() <= 4 * CAP, "projection budget")?;
            out.owners.push(lo..out.projection.len());
        }
        out.interfaces(&map, holes)?;
        Ok(out)
    }

    fn interfaces(&mut self, search: &Sources, holes: &[Hole]) -> ResultOf<()> {
        let nx = self.shape[0];
        let mut work = 0;
        for i in 0..self.coarse {
            let cuts = search.holes.get(&i).map_or(&[][..], Vec::as_slice);
            let candidates = [
                Some(i),
                (i % nx + 1 < nx).then_some(i + 1),
                (i + nx < self.coarse).then_some(i + nx),
            ];
            for other in candidates.into_iter().flatten() {
                for a in self.tiles[i].clone() {
                    let start = self.tiles[other].start.max(a + 1);
                    for z in start..self.tiles[other].end {
                        work += 1;
                        require(work <= MAX_PAIRS, "neighbour budget")?;
                        let p = self.cells[a].rect;
                        let q = self.cells[z].rect;
                        // Row-major parent and child order means a face always
                        // points right or down. A vertex has no contact area.
                        let axis = if p[2] == q[0] {
                            0
                        } else if p[3] == q[1] {
                            1
                        } else {
                            continue;
                        };
                        let t = 1 - axis;
                        let lo = p[t].max(q[t]);
                        let hi = p[t + 2].min(q[t + 2]);
                        if hi <= lo {
                            continue;
                        }
                        let covered = cuts
                            .iter()
                            .map(|&j| holes[j].blocked(axis, q[axis], lo, hi))
                            .sum::<f64>();
                        let open = f64::from(hi - lo) - covered;
                        require(open >= -EPS, "overlapping aperture")?;
                        if open > EPS {
                            self.faces.push(Face {
                                u: a,
                                v: z,
                                axis,
                                open,
                            });
                        }
                    }
                }
            }
        }
        require(self.faces.len() <= 4 * self.cells.len(), "face budget")
    }

    /// Aggregate once per endpoint over all layers. Already subdivided
    /// parents and erased cells cannot consume a second refinement budget.
    pub fn select_flux(
        &self,
        links: impl Iterator<Item = Edge>,
        requested: usize,
        maximum: usize,
    ) -> ResultOf<Vec<(usize, f64)>> {
        let n = self.cells.len();
        let mut incident = vec![0.; n];
        for (a, b, watts) in links {
            require(
                a < self.nodes() && b < self.nodes() && a != b && watts.is_finite(),
                "invalid heat flow",
            )?;
            let half = 0.5 * watts.abs();
            incident[a % n] += half;
            incident[b % n] += half;
        }
        let mut candidates = Vec::new();
        for (i, tile) in self.tiles.iter().enumerate() {
            if tile.len() != 1 {
                continue;
            }
            let j = tile.start;
            let r = self.cells[j].rect;
            if r[2] - r[0] == self.pitch && r[3] - r[1] == self.pitch && incident[j] > 0. {
                candidates.push((i, incident[j]));
            }
        }
        let sum = candidates.iter().map(|p| p.1).sum::<f64>();
        require(sum.is_finite(), "nonfinite heat flux")?;
        // A relative floor excludes numerical background, independent of
        // total load. The score ranks transport, not heat generation.
        candidates.retain(|p| p.1 >= sum * 1e-6);
        candidates.sort_by(|a, b| b.1.total_cmp(&a.1).then(a.0.cmp(&b.0)));
        // No land boundary can occur outside the source halo. New cells
        // are at most ceil(h/50)^2, even if a parent abuts a through hole.
        let cost = (self.pitch as usize).div_ceil(50).pow(2) * self.layers;
        let available = maximum.min(CAP).saturating_sub(self.nodes()) / cost;
        candidates.truncate(requested.min(available));
        Ok(candidates)
    }

    pub fn nodes(&self) -> usize {
        self.cells.len() * self.layers
    }
    pub fn centre(&self, node: usize) -> (Point, usize) {
        let n = self.cells.len();
        let q = self.cells[node % n].rect;
        ([(q[0] + q[2]) / 2, (q[1] + q[3]) / 2], 1 + node / n)
    }
    pub fn span(&self, i: usize) -> &[(usize, f64)] {
        &self.projection[self.owners[i].clone()]
    }
    pub fn push(&self, watts: &[f64]) -> ResultOf<Vec<f64>> {
        require(
            watts.len() == self.coarse * self.layers
                && watts.iter().all(|w| w.is_finite() && *w >= 0.),
            "Joule grid",
        )?;
        let mut result = vec![0.; self.nodes()];
        for (i, &w) in watts.iter().enumerate() {
            if w == 0. {
                continue;
            }
            let offset = i / self.coarse * self.cells.len();
            for &(j, f) in self.span(i % self.coarse) {
                result[offset + j] += f * w;
            }
        }
        let before = watts.iter().sum::<f64>();
        require(
            (result.iter().sum::<f64>() - before).abs() < 1e-10 * before.max(1.),
            "Joule projection loss",
        )?;
        Ok(result)
    }
    pub fn pull(&self, field: &[f64], target: &mut [f64]) -> ResultOf<()> {
        require(
            field.len() == self.nodes()
                && target.len() == self.coarse * self.layers
                && field.iter().all(|x| x.is_finite()),
            "thermal grid",
        )?;
        for (i, result) in target.iter_mut().enumerate() {
            let offset = i / self.coarse * self.cells.len();
            *result = self
                .span(i % self.coarse)
                .iter()
                .map(|&(j, f)| field[offset + j] * f)
                .sum();
        }
        Ok(())
    }

    pub fn link(
        &self,
        layer: usize,
        halves: &[[f64; 4]],
        film: f64,
        [dielectric_um, span_um]: [f64; 2],
        sink: &mut [f64],
        edges: &mut Vec<Edge>,
    ) -> ResultOf<()> {
        let n = self.cells.len();
        let offset = layer * n;
        require(
            layer < self.layers
                && halves.len() == n
                && sink.len() == self.nodes()
                && film > 0.
                && (layer == 0 || dielectric_um > 0. && span_um > 0.),
            "coupling dimension",
        )?;
        for face in &self.faces {
            let axis = face.axis;
            let u = face.u;
            let v = face.v;
            let p = self.cells[u].rect;
            let q = self.cells[v].rect;
            let d1 = f64::from(p[axis + 2] - p[axis]) * halves[u][axis * 2 + 1];
            let d2 = f64::from(q[axis + 2] - q[axis]) * halves[v][axis * 2];
            let g = face.open / (d1 + d2);
            require(g.is_finite() && g > 0., "invalid face")?;
            edges.push((offset + u, offset + v, g));
        }
        for (j, c) in self.cells.iter().enumerate() {
            let node = offset + j;
            if layer == 0 || layer + 1 == self.layers {
                sink[node] = film * c.solid() * 1e-12;
            }
            if layer > 0 {
                let g = 1e-6 * (0.3 * c.base / dielectric_um + 390. * c.wall / span_um);
                require(g > 0. && g.is_finite(), "invalid vertical coupling")?;
                edges.push((node - n, node, g));
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixed() -> Layout {
        Layout::new(
            [4000, 4000],
            200,
            4,
            &[([1080, 1140, 1950, 1570], 0.08)],
            &[Hole {
                at: [2700, 1300],
                tool: 390,
                bore: 350,
            }],
        )
        .unwrap()
    }
    #[test]
    fn source_and_barrel_conservation() {
        let t = fixed();
        assert!(t.active > 0 && t.empty == 1 && t.max_wall_error < 1e-8 && t.gap < 1e-12);
        assert_eq!(t.shape, [20, 20]);
        assert_eq!(t.pitch, 200);
        let coarse = 6 * 20 + 13;
        let mut v = vec![0.; t.layers * t.coarse];
        v[coarse] = 0.2;
        let mapped = t.push(&v).unwrap();
        assert!(
            t.span(coarse)
                .iter()
                .all(|&(j, w)| w > 0. && t.cells[j].wall > 0. && mapped[j] > 0.)
        );
        let f: Vec<_> = (0..t.nodes()).map(|i| (i % 97) as f64).collect();
        t.pull(&f, &mut v).unwrap();
        let work = f.iter().zip(mapped).map(|(t, q)| t * q).sum::<f64>();
        assert!((work - v[coarse] * 0.2).abs() < 1e-10);
        assert_eq!(t.centre(t.cells.len()).1, 2);
        assert!(t.push(&[0.]).is_err());
    }
    #[test]
    fn unique_faces_and_vertical_partition() {
        let t = fixed();
        let mut sink = vec![0.; t.nodes()];
        let mut edges = Vec::new();
        let halves = vec![[0.5; 4]; t.cells.len()];
        for l in 0..t.layers {
            t.link(l, &halves, 7., [100., 135.], &mut sink, &mut edges)
                .unwrap();
        }
        let mut endpoints = BTreeSet::new();
        for &(a, z, g) in &edges {
            assert!(a < z && g > 0. && endpoints.insert((a, z)));
        }
        let area = 4000_f64.powi(2);
        let circle = |d: f64| std::f64::consts::PI * d * d / 4.;
        assert!((sink.iter().sum::<f64>() - 14e-12 * (area - circle(350.))).abs() < 1e-13);
        let vertical = edges
            .iter()
            .filter(|&&(a, z, _)| z / t.cells.len() > a / t.cells.len())
            .map(|e| e.2)
            .sum::<f64>();
        let exact = 3e-6
            * ((area - circle(390.)) * 0.3 / 100. + (circle(390.) - circle(350.)) * 390. / 135.);
        assert!((vertical - exact).abs() < 1e-9);
    }
    #[test]
    fn flux_limits_duplicate_owners_and_symmetry() {
        let t = fixed();
        let n = t.cells.len();
        let coarse: Vec<_> = t
            .tiles
            .iter()
            .enumerate()
            .filter(|(_, r)| r.len() == 1)
            .collect();
        let (a, ta) = coarse[0];
        let (b, tb) = coarse[1];
        let (c, tc) = coarse[2];
        let flow = [(ta.start, tb.start, -2.), (tb.start + n, tc.start + n, 2.)];
        let rank = |request, cap| t.select_flux(flow.into_iter(), request, cap).unwrap();
        assert_eq!(rank(3, CAP), vec![(b, 2.), (a, 1.), (c, 1.)]);
        let reversed = flow.into_iter().map(|(x, y, f)| (y, x, -f));
        assert_eq!(rank(2, CAP), t.select_flux(reversed, 2, CAP).unwrap());
        assert_eq!(rank(3, t.nodes() + 64), vec![(b, 2.)]);
        assert!(rank(3, t.nodes() + 63).is_empty());
        assert!(rank(0, CAP).is_empty());
        assert!(
            t.select_flux([(0, 1, f64::NAN)].into_iter(), 3, CAP)
                .is_err()
        );
        assert!(
            t.select_flux([(1, t.nodes(), 0.)].into_iter(), 3, CAP)
                .is_err()
        );
        let make = |items: &[usize]| {
            Layout::with_flux(
                [4000, 4000],
                200,
                4,
                &[([1080, 1140, 1950, 1570], 0.08)],
                &[Hole {
                    at: [2700, 1300],
                    tool: 390,
                    bore: 350,
                }],
                items,
            )
        };
        let extra = make(&[b]).unwrap();
        assert_eq!(extra.active, t.active + 1);
        assert_eq!(extra.nodes(), t.nodes() + 60);
        assert_eq!(extra.power.iter().sum::<f64>(), t.power.iter().sum::<f64>());
        assert!(make(&[b, b]).is_err());
        assert!(make(&[t.coarse]).is_err());
        let core = t.tiles.iter().position(|r| r.len() > 1).unwrap();
        assert!(make(&[core]).is_err());
        let p = t.tiles[core].start;
        assert!(
            t.select_flux([(p, p + n, 1.)].into_iter(), 1, CAP)
                .unwrap()
                .is_empty()
        );
    }

    #[test]
    fn bounded_rejection() {
        let f = |s, h: &[Hole]| Layout::new([4000, 4000], 200, 4, &[(s, 0.08)], h).is_err();
        let z = Hole {
            at: [1700, 1500],
            tool: 390,
            bore: 350,
        };
        assert!(f([500, 500, 700, 700], &[z, z]));
        assert!(f([1000, 1200, 1800, 1600], &[z]));
        assert!(f([-5, 10, 80, 120], &[]));
        assert!(f([601, 500, 900, 1100], &[]));
        assert!(Layout::new([120000, 120000], 100, 4, &[], &[]).is_err());
    }
}
