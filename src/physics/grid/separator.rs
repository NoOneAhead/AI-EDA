//! Nested dissection on aligned layers with convection on both outer faces.
//! Only exact matches of the fixed network can share a factor. The right hand
//! side, feedback temperatures and solve history belong to a single load.
use super::{Grid, Link, Res, Solution, norm};
use std::sync::{Arc, Mutex};

const CACHE_BYTES: usize = 384 << 20;

// Storage scales with the number of cells times layer count. Work on
// separator fronts grows faster. Bound both before allocating a stencil.
fn stack(nx: usize, ny: usize, n: usize) -> Option<usize> {
    let cells = nx.checked_mul(ny)?;
    let layers = n.checked_div(cells)?;
    (matches!(layers, 2 | 4 | 6 | 8)
        && n.is_multiple_of(cells)
        && n <= 3_000_000 / (layers * layers))
        .then_some(layers)
}

#[derive(Default)]
pub(crate) struct HeatPool(Mutex<Vec<Arc<Sheet>>>);

pub(in crate::physics) struct Sheet {
    shape: (usize, usize),
    sink: Vec<f64>,
    edges: Vec<Link>,
    direct: Direct,
    nonzero: usize,
    bytes: usize,
}

impl HeatPool {
    pub(in crate::physics) fn get(
        &self,
        g: &Grid,
        nx: usize,
        ny: usize,
    ) -> Res<Option<Arc<Sheet>>> {
        // Keep small jobs, arbitrary graphs and the existing work meter on
        // the iterative path. Allocation is bounded before forming any front.
        let n = g.shunt.len();
        if !(8192..=240_000).contains(&n)
            || nx.min(ny) < 16
            || stack(nx, ny, n).is_none()
            || nx.max(ny) > 4 * nx.min(ny)
            || g.fixed.iter().any(Option::is_some)
            || g.edges.len() > 4 * n
            || crate::job::metered()
        {
            return Ok(None);
        }
        let mut pool = self.0.lock().map_err(|_| "E_THERMAL factor lock")?;
        if let Some(entry) = pool.iter().find(|x| x.shape == (nx, ny) && x.matches(g)) {
            return Ok(Some(entry.clone()));
        }
        let Some(heat) = Heat::stencil(g, nx, ny) else {
            return Ok(None);
        };
        let direct = heat.assemble()?;
        let bytes =
            direct.bytes + size_of_val(g.shunt.as_slice()) + size_of_val(g.edges.as_slice());
        let sheet = Arc::new(Sheet {
            shape: (nx, ny),
            sink: g.shunt.clone(),
            edges: g.edges.clone(),
            direct,
            nonzero: heat.nonzero,
            bytes,
        });
        if bytes <= CACHE_BYTES {
            while pool.len() >= 3
                || bytes + pool.iter().map(|s| s.bytes).sum::<usize>() > CACHE_BYTES
            {
                pool.remove(0);
            }
            pool.push(sheet.clone());
        }
        Ok(Some(sheet))
    }
}
impl Sheet {
    fn matches(&self, g: &Grid) -> bool {
        self.sink == g.shunt && self.edges == g.edges
    }
    pub(in crate::physics) fn solve(
        &self,
        g: &Grid,
        warm: Option<&[f64]>,
        tol: f64,
    ) -> Res<Solution> {
        if !self.matches(g) || g.rhs.len() != self.sink.len() || g.fixed.iter().any(Option::is_some)
        {
            return Err("E_THERMAL changed network".into());
        }
        let mut x = match warm {
            Some(t) if t.len() == g.rhs.len() => t.to_vec(),
            Some(_) => return Err("E_THERMAL warm dimension".into()),
            None => vec![0.; g.rhs.len()],
        };
        let mut r = vec![0.; x.len()];
        let mut initial = 0.;
        for iter in 0..=2 {
            g.residual(&x, &mut r);
            let error = norm(&r);
            if iter == 0 {
                initial = error;
            }
            if !error.is_finite() {
                return Err("E_THERMAL nonfinite residual".into());
            }
            if error <= tol {
                return Ok(Solution {
                    x,
                    error,
                    iter,
                    nz: self.nonzero,
                    initial,
                });
            }
            if iter < 2 {
                self.direct.solve(&mut r);
                for (t, &dt) in x.iter_mut().zip(&r) {
                    *t += dt;
                }
            }
        }
        Err("E_THERMAL sheet residual above tolerance".into())
    }
}

struct Heat {
    nx: usize,
    ny: usize,
    diag: Vec<f64>,
    e: Vec<f64>,
    up: Vec<f64>,
    down: Vec<f64>,
    nonzero: usize,
}
impl Heat {
    fn stencil(g: &Grid, nx: usize, ny: usize) -> Option<Self> {
        let n = g.shunt.len();
        let layers = stack(nx, ny, n)?;
        let m = nx * ny;
        if g.shunt
            .iter()
            .enumerate()
            .any(|(i, &s)| !s.is_finite() || s < 0. || ((i < m || i >= n - m) && s == 0.))
        {
            return None;
        }
        let mut h = Self {
            nx,
            ny,
            diag: g.shunt.clone(),
            e: vec![0.; n],
            up: vec![0.; n],
            down: vec![0.; n - m],
            nonzero: n,
        };
        for &Link { a, b, g } in &g.edges {
            let i = a.min(b);
            let j = a.max(b);
            if j >= n || !g.is_finite() || g <= 0. {
                return None;
            }
            // Walls and dielectric conductances may connect the same two nodes.
            let value = if j == i + 1 && j % nx != 0 {
                &mut h.e[i]
            } else if j == i + nx && i / m == j / m {
                &mut h.up[i]
            } else if j == i + m {
                &mut h.down[i]
            } else {
                return None;
            };
            if *value == 0. {
                h.nonzero += 2;
            }
            *value -= g;
            h.diag[i] += g;
            h.diag[j] += g;
        }
        // Every interior node must reach a positive sink. A complete
        // column of vertical links suffices, even without lateral paths.
        if layers > 2 && h.down.contains(&0.) {
            return None;
        }
        Some(h)
    }
}
// A child's Schur complement only involves the cells directly outside
// that rectangle. No fill can skip the line separating the two children.
struct Update {
    ids: Vec<usize>,
    upper: Vec<f64>,
}
struct Block {
    ids: Vec<usize>,
    pivots: usize,
    packed: Vec<f64>,
}
#[derive(Default)]
struct Direct {
    blocks: Vec<Block>,
    workspace: usize,
    bytes: usize,
}
#[derive(Clone, Copy)]
struct Rect {
    x: usize,
    y: usize,
    w: usize,
    h: usize,
}

impl Direct {
    // Eliminate only this separator. Use dense rows for the rank-one
    // updates, then retain only the triangular part needed by the solves.
    fn factor(&mut self, ids: Vec<usize>, s: usize, mut a: Vec<f64>) -> Res<Update> {
        let n = ids.len();
        let mut packed = Vec::with_capacity(n * s - s * (s - 1) / 2);
        for k in 0..s {
            let (pre, post) = a.split_at_mut((k + 1) * n);
            let row = &mut pre[k * n..];
            let diag = row[k];
            if !(diag > 0. && diag.is_finite()) {
                return Err("E_THERMAL nonpositive sheet pivot".into());
            }
            let inv = 1.0 / diag.sqrt();
            row[k] = inv;
            for v in &mut row[k + 1..] {
                *v *= inv;
            }
            packed.extend_from_slice(&row[k..]);
            for (i, block) in (k + 1..n).zip(post.chunks_exact_mut(n)) {
                let f = row[i];
                if f != 0. {
                    for (b, x) in block[i..].iter_mut().zip(&row[i..]) {
                        *b -= f * x;
                    }
                }
            }
        }
        let mut upper = Vec::with_capacity((n - s) * (n - s));
        for i in s..n {
            upper.extend_from_slice(&a[i * n + s..(i + 1) * n]);
        }
        let update = Update {
            ids: ids[s..].to_vec(),
            upper,
        };
        self.workspace = self.workspace.max(n);
        self.bytes += packed.capacity() * size_of::<f64>()
            + ids.capacity() * size_of::<usize>()
            + size_of::<Block>();
        self.blocks.push(Block {
            ids,
            pivots: s,
            packed,
        });
        Ok(update)
    }

    fn solve(&self, x: &mut [f64]) {
        let mut buf = vec![0.; self.workspace];
        for b in &self.blocks {
            let n = b.ids.len();
            let v = &mut buf[..n];
            for (t, &i) in v.iter_mut().zip(&b.ids) {
                *t = x[i];
            }
            let mut values = b.packed.as_slice();
            for i in 0..b.pivots {
                let (row, rest) = values.split_at(n - i);
                v[i] *= row[0];
                let t = v[i];
                for (z, y) in v[i + 1..].iter_mut().zip(&row[1..]) {
                    *z -= t * y;
                }
                values = rest;
            }
            for (&t, &i) in v.iter().zip(&b.ids) {
                x[i] = t;
            }
        }
        for b in self.blocks.iter().rev() {
            let n = b.ids.len();
            let v = &mut buf[..n];
            for (t, &i) in v.iter_mut().zip(&b.ids) {
                *t = x[i];
            }
            let mut values = b.packed.as_slice();
            for i in (0..b.pivots).rev() {
                let (rest, row) = values.split_at(values.len() - (n - i));
                let mut t = v[i];
                for (z, y) in v[i + 1..].iter().zip(&row[1..]) {
                    t -= z * y;
                }
                v[i] = t * row[0];
                values = rest;
            }
            for (&t, &i) in v.iter().zip(&b.ids[..b.pivots]) {
                x[i] = t;
            }
        }
    }
}
impl Heat {
    fn assemble(&self) -> Res<Direct> {
        let mut direct = Direct::default();
        let mut index = vec![usize::MAX; self.diag.len()];
        self.split(
            &mut direct,
            &mut index,
            Rect {
                x: 0,
                y: 0,
                w: self.nx,
                h: self.ny,
            },
        )?;
        Ok(direct)
    }
    fn split(&self, f: &mut Direct, index: &mut [usize], r: Rect) -> Res<Update> {
        let Rect { x, y, w, h } = r;
        let m = self.nx * self.ny;
        let layers = self.diag.len() / m;
        let mut sides = Vec::with_capacity(2);
        let mut ids = vec![];
        let mut add = |x: usize, y: usize| {
            let k = y * self.nx + x;
            ids.extend((0..layers).map(|l| k + l * m));
        };
        if w * h <= 9 {
            for j in y..y + h {
                for i in x..x + w {
                    add(i, j);
                }
            }
        } else if w >= h {
            let a = w / 2;
            for j in y..y + h {
                add(x + a, j);
            }
            sides.push(Rect { w: a, ..r });
            if w > a + 1 {
                sides.push(Rect {
                    x: x + a + 1,
                    w: w - a - 1,
                    ..r
                });
            }
        } else {
            let a = h / 2;
            for i in x..x + w {
                add(i, y + a);
            }
            sides.push(Rect { h: a, ..r });
            if h > a + 1 {
                sides.push(Rect {
                    y: y + a + 1,
                    h: h - a - 1,
                    ..r
                });
            }
        }
        let s = ids.len();
        let mut add = |x: usize, y: usize| {
            let k = y * self.nx + x;
            ids.extend((0..layers).map(|l| k + l * m));
        };
        for i in x..x + w {
            if y > 0 {
                add(i, y - 1);
            }
            if y + h < self.ny {
                add(i, y + h);
            }
        }
        for j in y..y + h {
            if x > 0 {
                add(x - 1, j);
            }
            if x + w < self.nx {
                add(x + w, j);
            }
        }

        let n = ids.len();
        // Assign scratch indices only after both children have finished. A
        // descendant outside this front must not alias a separator position.
        let mut children = Vec::with_capacity(sides.len());
        for side in sides {
            children.push(self.split(f, index, side)?);
        }
        for (i, &id) in ids.iter().enumerate() {
            index[id] = i;
        }
        let mut a = vec![0.; n * n];
        for child in children {
            let perm: Vec<_> = child.ids.iter().map(|&id| index[id]).collect();
            if perm.iter().any(|&p| p >= n) {
                return Err("E_THERMAL separator boundary".into());
            }
            for (u, &i) in perm.iter().enumerate() {
                for (v, &j) in perm.iter().enumerate().skip(u) {
                    a[i.min(j) * n + i.max(j)] += child.upper[u * perm.len() + v];
                }
            }
        }
        for (i, &u) in ids[..s].iter().enumerate() {
            a[i * n + i] += self.diag[u];
            let mut put = |v, g| {
                let j = index[v];
                if i < j && j < n {
                    a[i * n + j] += g;
                }
            };
            if u % self.nx > 0 {
                put(u - 1, self.e[u - 1]);
            }
            if u % self.nx + 1 < self.nx {
                put(u + 1, self.e[u]);
            }
            if u % m >= self.nx {
                put(u - self.nx, self.up[u - self.nx]);
            }
            if u % m + self.nx < m {
                put(u + self.nx, self.up[u]);
            }
            if u >= m {
                put(u - m, self.down[u - m]);
            }
            if u + m < self.diag.len() {
                put(u + m, self.down[u]);
            }
        }
        for &id in &ids {
            index[id] = usize::MAX;
        }

        f.factor(ids, s, a)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::physics::{FixedHeat, HeatOperator};

    fn pair(nx: usize, ny: usize) -> Grid {
        stack_grid(nx, ny, 2)
    }

    fn stack_grid(nx: usize, ny: usize, layers: usize) -> Grid {
        let m = nx * ny;
        let n = m * layers;
        let mut g = Grid::new(n);
        for i in 0..n {
            if i < m || i >= n - m {
                g.shunt[i] = 0.0001 + 0.00001 * (i % 7) as f64;
            }
            if !(i + 1).is_multiple_of(nx) {
                g.edge(i + 1, i, 0.01 + 0.002 * (i % 3) as f64);
            }
            if i % m + nx < m {
                g.edge(i, i + nx, 0.012 + 0.002 * (i % 5) as f64);
            }
            if i + m < n {
                g.edge(i, i + m, 0.0003);
                if i % 23 == 1 {
                    g.edge(i + m, i, 0.7);
                }
            }
        }
        g
    }

    #[test]
    fn uncooled_inner_layers_use_conduction_to_both_skins() {
        for (nx, ny, layers) in [(65, 37, 4), (44, 33, 6), (32, 35, 8)] {
            let mut g = stack_grid(nx, ny, layers);
            let n = g.shunt.len();
            let mid = n / 2 + nx + 3;
            g.rhs[mid] = 0.235;
            g.rhs[n - 4] = 0.145;
            let pool = HeatPool::default();
            let op = pool.get(&g, nx, ny).unwrap().unwrap();
            let exact = op.solve(&g, None, 1e-10).unwrap();
            let cold = g.solve(None, 1e-12, 4000).unwrap();
            assert_eq!(cold.nz, exact.nz);
            assert!(exact.error < 1e-11);
            assert!(
                exact
                    .x
                    .iter()
                    .zip(&cold.x)
                    .all(|(a, b)| (a - b).abs() < 1e-8)
            );
            let rejected: f64 = g.shunt.iter().zip(&exact.x).map(|(s, t)| s * t).sum();
            assert!((rejected - 0.38).abs() < 1e-10);
            g.rhs.fill(0.);
            g.rhs[2 * nx] = 0.1;
            assert!(Arc::ptr_eq(&op, &pool.get(&g, nx, ny).unwrap().unwrap()));
            let next = op.solve(&g, Some(&exact.x), 1e-10).unwrap();
            assert!(next.error < 1e-10 && next.x[mid] < exact.x[mid]);
            g.edge(mid, mid + 1, 0.005);
            assert!(op.solve(&g, None, 1e-10).is_err());
        }
    }
    #[test]
    fn interior_crossings_and_missing_vertical_paths_use_the_general_solver() {
        let (nx, ny) = (48, 48);
        let m = nx * ny;
        let g = stack_grid(nx, ny, 4);
        let pool = HeatPool::default();
        let reject = |x: &Grid| assert!(pool.get(x, nx, ny).unwrap().is_none());
        let mut bad = g.clone();
        bad.shunt[m + 4] = -0.001;
        reject(&bad);
        bad.shunt[m + 4] = f64::NAN;
        reject(&bad);
        let mut bad = g.clone();
        bad.shunt[4 * m - 2] = 0.;
        reject(&bad);
        let mut bad = g.clone();
        bad.edges.retain(|e| e.b != e.a + m || e.a != m + 4);
        reject(&bad);
        for (a, b) in [
            (5, 2 * m + 5),
            (m + 2, 2 * m + 4),
            (m - 1, m),
            (3 * m - 1, 3 * m - 1 + nx),
        ] {
            let mut wrong = g.clone();
            wrong.edge(a, b, 0.05);
            reject(&wrong);
        }
        assert!(stack(50, 55, 50 * 55 * 3).is_none());
        assert!(stack(80, 80, 80 * 80 * 8).is_none());
        assert!(stack(64, 64, 64 * 64 * 4 + 1).is_none());
        assert!(stack(usize::MAX, 2, 10240).is_none());
        assert!(pool.0.lock().unwrap().is_empty());
    }

    #[test]
    fn prescribed_fields_across_rectangular_splits() {
        for (nx, ny) in [
            (2, 2),
            (2, 13),
            (17, 2),
            (15, 18),
            (20, 20),
            (21, 31),
            (40, 29),
        ] {
            let mut g = pair(nx, ny);
            let t: Vec<f64> = (0..2 * nx * ny)
                .map(|i| 0.1 * (i % 57) as f64 + 12.)
                .collect();
            for (i, &v) in t.iter().enumerate() {
                g.rhs[i] = g.shunt[i] * v;
            }
            for l in &g.edges {
                let flux = (t[l.b] - t[l.a]) * l.g;
                g.rhs[l.b] += flux;
                g.rhs[l.a] -= flux;
            }
            let mut x = g.rhs.clone();
            let h = Heat::stencil(&g, nx, ny).unwrap();
            h.assemble().unwrap().solve(&mut x);
            assert!(
                t.iter().zip(&x).all(|(&a, &b)| (a - b).abs() < 1e-10),
                "{nx}x{ny}"
            );
        }
    }
    #[test]
    fn independent_loads_match_cold_iterative_fluxes() {
        let (nx, ny) = (75, 56);
        let mut g = pair(nx, ny);
        let links: Vec<_> = g.edges.iter().map(|l| (l.a, l.b, l.g)).collect();
        let pool = HeatPool::default();
        let n = g.rhs.len();
        let mut power = vec![0.; n];
        power[10] = 0.45;
        let mut op = FixedHeat::assemble(
            power.clone(),
            g.shunt.clone(),
            &links,
            Some((&pool, nx, ny)),
        )
        .unwrap();
        assert!(matches!(op.operator, HeatOperator::Sheet(_)));
        let mut heat = vec![0.; n];
        for i in 0..3 {
            if i == 1 {
                heat[n - 7] = 0.2;
            }
            if i == 2 {
                power[10] = 0.;
                power[100] = 0.1;
                op.reset_load(power.clone()).unwrap();
            }
            g.rhs = power.iter().zip(&heat).map(|(&a, &b)| a + b).collect();
            let (x, stats, balance) = op.solve(&heat).unwrap();
            let cold = g.solve(None, 1e-12, 4000).unwrap();
            assert_eq!(stats["warm"], i == 1);
            assert_eq!(stats["nonzero"], cold.nz);
            assert_eq!(stats["method"], "nested_dissection_cholesky");
            assert!(stats["residual_inf"].as_f64().unwrap() < 1e-12);
            assert!(balance.abs() < 1e-11);
            assert!(x.iter().zip(&cold.x).all(|(&a, &b)| (a - b).abs() < 1e-8));
            assert_eq!(op.solve(&heat).unwrap().1["iterations"], 0);
        }
    }
    #[test]
    fn reuse_requires_identical_links_shape_and_boundary() {
        let (nx, ny) = (72, 57);
        let mut g = pair(nx, ny);
        let pool = HeatPool::default();
        let a = pool.get(&g, nx, ny).unwrap().unwrap();
        g.rhs[0] = 0.007;
        assert!(Arc::ptr_eq(&a, &pool.get(&g, nx, ny).unwrap().unwrap()));
        assert!(pool.get(&g, ny, nx).unwrap().is_none());
        g.shunt[1] *= 2.;
        assert!(a.solve(&g, None, 1e-10).is_err());
        let b = pool.get(&g, nx, ny).unwrap().unwrap();
        assert!(!Arc::ptr_eq(&a, &b));
        g.edges[0].g *= 2.;
        assert!(b.solve(&g, None, 1e-10).is_err());
        let c = pool.get(&g, nx, ny).unwrap().unwrap();
        assert!(!Arc::ptr_eq(&b, &c));
        g.rhs[7] = f64::NAN;
        assert!(c.solve(&g, None, 1e-10).is_err());
        g.rhs[7] = 0.;
        g.fix(0, 0.).unwrap();
        assert!(pool.get(&g, nx, ny).unwrap().is_none());
    }
    #[test]
    fn unsupported_edges_and_budget_keep_general_solver() {
        let (nx, ny) = (64, 64);
        let base = pair(nx, ny);
        let pool = HeatPool::default();
        for (i, j) in [
            (nx - 1, nx),
            (nx * ny - 1, nx * ny + nx - 1),
            (5, nx * ny + 7),
            (2, 7),
        ] {
            let mut g = base.clone();
            g.edge(i, j, 0.009);
            assert!(pool.get(&g, nx, ny).unwrap().is_none());
        }
        let mut g = base.clone();
        g.shunt[1] = 0.;
        assert!(pool.get(&g, nx, ny).unwrap().is_none());
        assert!(pool.get(&base, usize::MAX, ny).unwrap().is_none());
        let small = pair(27, 16);
        assert!(pool.get(&small, 27, 16).unwrap().is_none());
    }

    #[test]
    fn parallel_loads_only_share_the_factor() {
        let (nx, ny) = (65, 64);
        let pool = HeatPool::default();
        let mut grid = pair(nx, ny);
        let drive = |index| {
            let mut g = grid.clone();
            g.rhs[index] = 0.75;
            let factor = pool.get(&g, nx, ny).unwrap().unwrap();
            let result = factor.solve(&g, None, 1e-10).unwrap();
            (factor, result.x)
        };
        let jobs = std::thread::scope(|scope| {
            let a = scope.spawn(|| drive(53));
            let b = scope.spawn(|| drive(7961));
            (a.join().unwrap(), b.join().unwrap())
        });
        let ((first, a), (second, b)) = jobs;
        assert!(Arc::ptr_eq(&first, &second));
        assert_eq!(pool.0.lock().unwrap().len(), 1);
        assert!(a[53] > b[53] && a[7961] < b[7961]);
        assert_eq!(a, drive(53).1);
        // Eviction cannot invalidate a live solve. Rebuilding the same
        // factor after three independent boundary changes must be exact.
        for i in 0..3 {
            grid.shunt[i] *= 2.;
            assert!(pool.get(&grid, nx, ny).unwrap().is_some());
        }
        assert_eq!(pool.0.lock().unwrap().len(), 3);
        let mut g = pair(nx, ny);
        g.rhs[53] = 0.75;
        let rebuilt = pool.get(&g, nx, ny).unwrap().unwrap();
        assert!(!Arc::ptr_eq(&first, &rebuilt));
        assert_eq!(a, first.solve(&g, None, 1e-10).unwrap().x);
        assert_eq!(a, rebuilt.solve(&g, None, 1e-10).unwrap().x);
    }
}
