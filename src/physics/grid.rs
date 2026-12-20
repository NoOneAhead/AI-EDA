//! Weighted finite-volume links. Symmetric Dirichlet elimination and IC(0)-PCG.
use super::*;
pub(super) mod separator;
#[derive(Clone, Copy, PartialEq)]
pub(super) struct Link {
    pub a: usize,
    pub b: usize,
    pub g: f64,
}
#[derive(Clone, Default)]
pub(super) struct Grid {
    pub edges: Vec<Link>,
    pub shunt: Vec<f64>,
    pub rhs: Vec<f64>,
    pub fixed: Vec<Option<f64>>,
}
pub(super) struct Solution {
    pub x: Vec<f64>,
    pub error: f64,
    pub iter: usize,
    pub nz: usize,
    pub initial: f64,
}
impl Solution {
    pub fn stats(&self) -> Value {
        json!({"nodes":self.x.len(),"nonzero":self.nz,"iterations":self.iter,"residual_inf":self.error,"initial_inf":self.initial})
    }
}
#[derive(Clone, Copy)]
struct Entry {
    j: usize,
    v: f64,
}
fn norm(x: &[f64]) -> f64 {
    x.iter().fold(0f64, |m, &v| {
        if v.is_finite() {
            m.max(v.abs())
        } else {
            f64::INFINITY
        }
    })
}
fn dot(x: &[f64], y: &[f64]) -> f64 {
    x.iter().zip(y).map(|(a, b)| a * b).sum()
}
// A regular section of the sorted lower triangle. Consecutive plane
// or volume cells usually have two or three predecessors, the last
// being i-1. A strip carries that one value in a register. Row order,
// summation order and all coefficients (including FEM signs) stay intact.
// Irregular rows use the original CSR path (degree 0).
#[derive(Clone, Copy)]
struct Strip {
    start: usize,
    end: usize,
    degree: usize,
}
impl Strip {
    fn find(ptr: &[usize], a: &[Entry]) -> Vec<Self> {
        let n = ptr.len() - 1;
        let mut groups = vec![];
        let mut generic = 0;
        let mut i = 0;
        while i < n {
            let d = ptr[i + 1] - ptr[i];
            if matches!(d, 2 | 3) && a[ptr[i + 1] - 1].j + 1 == i {
                let start = i;
                i += 1;
                while i < n && ptr[i + 1] - ptr[i] == d && a[ptr[i + 1] - 1].j + 1 == i {
                    i += 1;
                }
                // Avoid spending a dispatch per tiny island at cutouts.
                if i - start >= 8 {
                    if generic != start {
                        groups.push(Self {
                            start: generic,
                            end: start,
                            degree: 0,
                        });
                    }
                    groups.push(Self {
                        start,
                        end: i,
                        degree: d,
                    });
                    generic = i;
                }
            } else {
                i += 1;
            }
        }
        if generic < n {
            groups.push(Self {
                start: generic,
                end: n,
                degree: 0,
            });
        }
        groups
    }
    fn forward<const D: usize>(
        self,
        l: &[f64],
        cols: &[u32],
        r: &[f64],
        z: &mut [f64],
        inv: &[f64],
    ) {
        let mut last = z[self.start - 1];
        for (i, (row, col)) in
            (self.start..self.end).zip(l.as_chunks::<D>().0.iter().zip(cols.as_chunks::<D>().0))
        {
            let mut x = r[i];
            for k in 0..D - 1 {
                x -= row[k] * z[col[k] as usize];
            }
            last = (x - row[D - 1] * last) * inv[i];
            z[i] = last;
        }
    }
    fn back<const D: usize>(self, l: &[f64], cols: &[u32], z: &mut [f64], inv: &[f64]) {
        // The pending update for row i-1 must be flushed when a run ends.
        // Its column is unique (parallel edges already coalesced).
        let mut last = z[self.end - 1];
        for (i, (row, col)) in (self.start..self.end)
            .zip(l.as_chunks::<D>().0.iter().zip(cols.as_chunks::<D>().0))
            .rev()
        {
            let x = last * inv[i];
            z[i] = x;
            for k in 0..D - 1 {
                z[col[k] as usize] -= row[k] * x;
            }
            last = z[i - 1] - row[D - 1] * x;
        }
        z[self.start - 1] = last;
    }
    fn apply<const D: usize>(self, a: &[f64], cols: &[u32], d: &[f64], x: &[f64], y: &mut [f64]) {
        for (i, (row, col)) in
            (self.start..self.end).zip(a.as_chunks::<D>().0.iter().zip(cols.as_chunks::<D>().0))
        {
            let mut v = d[i] * x[i];
            for k in 0..D {
                let j = col[k] as usize;
                v += row[k] * x[j];
                y[j] += row[k] * x[i];
            }
            y[i] = v;
        }
    }
}
pub(super) struct Factor {
    strips: Vec<Strip>,
    d: Vec<f64>,
    ptr: Vec<usize>,
    // Both triangles use the exact same sorted graph. Node IDs are
    // bounded by the 1,200,000-cell gate before packing.
    cols: Vec<u32>,
    lower: Vec<f64>,
    l: Vec<f64>,
    inv: Vec<f64>,
}
/// Reuse only after matching the actual operator, including the Dirichlet mask.
/// Hashes are for evidence only. Equality here is exact, even for conductances.
pub(super) struct Cached {
    edges: Vec<Link>,
    fixed: Vec<Option<f64>>,
    shunt: Vec<f64>,
    factor: Factor,
}
impl Cached {
    pub fn matches(&self, a: &Grid) -> bool {
        self.shunt == a.shunt && self.fixed == a.fixed && self.edges == a.edges
    }
}
impl Grid {
    pub fn new(n: usize) -> Self {
        Self {
            edges: Vec::with_capacity(2 * n),
            shunt: vec![0.; n],
            rhs: vec![0.; n],
            fixed: vec![None; n],
        }
    }
    pub fn edge(&mut self, a: usize, b: usize, g: f64) {
        if a != b {
            self.edges.push(Link { a, b, g })
        }
    }
    pub fn fix(&mut self, i: usize, x: f64) -> Res<()> {
        if self.fixed[i].is_some_and(|v| v != x) {
            return Err("E_CONFLICT fixed boundary".into());
        }
        self.fixed[i] = Some(x);
        Ok(())
    }
    pub fn export(&self) -> Value {
        json!({"edges":self.edges.iter().map(|e|json!([e.a,e.b,e.g])).collect::<Vec<_>>(),"shunt":self.shunt,"rhs":self.rhs,"fixed":self.fixed})
    }
    fn factor(&self, fem: bool) -> Res<Factor> {
        let n = self.shunt.len();
        if n == 0 || n > 1_200_000 || self.edges.len() > 4_000_000 {
            return Err("E_LIMIT field order".into());
        }
        let mut d = self.shunt.clone();
        // Count before filling. Keeping each row in original edge order
        // preserves the rounding of parallel conductances during coalescing.
        let mut ptr = vec![0usize; n + 1];
        let mut canonical = (0..n).collect::<Vec<_>>();
        fn root(t: &mut [usize], mut i: usize) -> usize {
            while t[i] != i {
                t[i] = t[t[i]];
                i = t[i]
            }
            i
        }
        for &Link { a, b, g } in &self.edges {
            if a >= n || b >= n {
                return Err("E_RANGE conductor endpoint".into());
            }
            if (!fem && g <= 0.) || !g.is_finite() {
                return Err("E_RANGE conductance".into());
            }
            let i = root(&mut canonical, a);
            let j = root(&mut canonical, b);
            canonical[j] = i;
            d[a] += g;
            d[b] += g;
            if self.fixed[a].is_none() && self.fixed[b].is_none() {
                ptr[a.max(b) + 1] += 1
            }
        }
        let mut grounded = vec![false; n];
        for i in 0..n {
            if self.fixed[i].is_some() || self.shunt[i] > 0. {
                grounded[root(&mut canonical, i)] = true
            }
        }
        for i in 0..n {
            ptr[i + 1] += ptr[i];
        }
        let mut lower = vec![Entry { j: 0, v: 0. }; ptr[n]];
        for &Link { a, b, g } in &self.edges {
            if self.fixed[a].is_none() && self.fixed[b].is_none() {
                let next = &mut ptr[a.max(b)];
                lower[*next] = Entry { j: a.min(b), v: -g };
                *next += 1;
            }
        }
        // The write heads now mark row ends. Compact duplicates in place
        // and replace each spent head with its final row start.
        let mut start = 0;
        let mut write = 0;
        for i in 0..n {
            if !grounded[root(&mut canonical, i)] {
                return Err(format!("E_SINGULAR unreferenced component at cell {i}"));
            }
            if self.fixed[i].is_some() {
                d[i] = 1.
            }
            let end = ptr[i];
            ptr[i] = write;
            lower[start..end].sort_unstable_by_key(|z| z.j);
            for read in start..end {
                let e = lower[read];
                if write > ptr[i] && lower[write - 1].j == e.j {
                    lower[write - 1].v += e.v;
                } else {
                    lower[write] = e;
                    write += 1;
                }
            }
            start = end;
        }
        ptr[n] = write;
        lower.truncate(write);
        // P1 stiffness matrices may have positive off-diagonals near constrained
        // boundaries. Build IC on the graph of positive links, preserving the
        // full symmetric Galerkin operator in d/lower for residuals and PCG.
        let strips = Strip::find(&ptr, &lower);
        let cols: Vec<u32> = lower.iter().map(|e| e.j as u32).collect();
        let lower: Vec<_> = lower.into_iter().map(|e| e.v).collect();
        let mut l = lower.clone();
        let mut pre = d.clone();
        if fem {
            for &Link { a, b, g } in &self.edges {
                if g < 0. {
                    pre[a] -= g;
                    pre[b] -= g;
                }
            }
            for e in &mut l {
                *e = e.min(0.);
            }
        }
        let mut inv = vec![0.; n];
        for i in 0..n {
            let mut v = pre[i];
            for k in ptr[i]..ptr[i + 1] {
                let j = cols[k] as usize;
                let mut val = l[k];
                let (mut p, mut z) = (ptr[i], ptr[j]);
                while p < k && z < ptr[j + 1] {
                    match cols[p].cmp(&cols[z]) {
                        std::cmp::Ordering::Less => p += 1,
                        std::cmp::Ordering::Greater => z += 1,
                        _ => {
                            val -= l[p] * l[z];
                            p += 1;
                            z += 1
                        }
                    }
                }
                val *= inv[j];
                l[k] = val;
                v -= val * val;
            }
            if v <= 0. || !v.is_finite() {
                return Err(format!("E_CONDITION IC pivot {i}"));
            }
            inv[i] = 1. / v.sqrt();
        }
        Ok(Factor {
            strips,
            cols,
            d,
            ptr,
            lower,
            l,
            inv,
        })
    }
    fn residual(&self, x: &[f64], r: &mut [f64]) {
        let n = self.shunt.len();
        // Check the original link fluxes, independent of triangular factors.
        for i in 0..n {
            r[i] = self.rhs[i] - self.shunt[i] * x[i]
        }
        for &Link { a, b, g } in &self.edges {
            let f = (x[a] - x[b]) * g;
            r[a] -= f;
            r[b] += f
        }
        for i in 0..n {
            if let Some(v) = self.fixed[i] {
                r[i] = v - x[i]
            }
        }
    }
    pub fn solve(&self, warm: Option<&[f64]>, tol: f64, limit: usize) -> Res<Solution> {
        self.solve_timed(warm, tol, limit, None)
    }
    pub(super) fn solve_timed(
        &self,
        warm: Option<&[f64]>,
        tol: f64,
        limit: usize,
        iterations: Option<&mut std::time::Duration>,
    ) -> Res<Solution> {
        let factor = self.factor(false)?;
        let Some(total) = iterations else {
            return self.iterate(&factor, warm, tol, limit);
        };
        let start = std::time::Instant::now();
        let result = self.iterate(&factor, warm, tol, limit);
        *total += start.elapsed();
        result
    }
    pub fn solve_fem(&self, warm: Option<&[f64]>, tol: f64) -> Res<Solution> {
        self.iterate(&self.factor(true)?, warm, tol, 9000)
    }
    pub fn cache(&self) -> Res<Cached> {
        self.precondition(false)
    }
    pub fn precondition(&self, fem: bool) -> Res<Cached> {
        Ok(Cached {
            edges: self.edges.clone(),
            fixed: self.fixed.clone(),
            shunt: self.shunt.clone(),
            factor: self.factor(fem)?,
        })
    }
    pub fn cached(
        &self,
        c: &Cached,
        warm: Option<&[f64]>,
        tol: f64,
        limit: usize,
    ) -> Res<Solution> {
        if !c.matches(self) {
            return Err("E_INCONSISTENT operator".into());
        }
        self.iterate(&c.factor, warm, tol, limit)
    }
    fn iterate(
        &self,
        factor: &Factor,
        warm: Option<&[f64]>,
        tol: f64,
        limit: usize,
    ) -> Res<Solution> {
        let Factor {
            strips,
            cols,
            d,
            ptr,
            lower,
            l,
            inv,
        } = factor;
        let n = self.rhs.len();
        let apply = |x: &[f64], y: &mut [f64]| {
            for &group in strips {
                let block = &lower[ptr[group.start]..ptr[group.end]];
                let indices = &cols[ptr[group.start]..ptr[group.end]];
                match group.degree {
                    2 => group.apply::<2>(block, indices, d, x, y),
                    3 => group.apply::<3>(block, indices, d, x, y),
                    _ => {
                        for i in group.start..group.end {
                            let mut a = d[i] * x[i];
                            for k in ptr[i]..ptr[i + 1] {
                                let j = cols[k] as usize;
                                a += lower[k] * x[j];
                                y[j] += lower[k] * x[i]
                            }
                            y[i] = a
                        }
                    }
                }
            }
        };
        let pc = |r: &[f64], z: &mut [f64]| {
            for &group in strips {
                let block = &l[ptr[group.start]..ptr[group.end]];
                let indices = &cols[ptr[group.start]..ptr[group.end]];
                match group.degree {
                    2 => group.forward::<2>(block, indices, r, z, inv),
                    3 => group.forward::<3>(block, indices, r, z, inv),
                    _ => {
                        for i in group.start..group.end {
                            let mut a = r[i];
                            for k in ptr[i]..ptr[i + 1] {
                                a -= l[k] * z[cols[k] as usize]
                            }
                            z[i] = a * inv[i]
                        }
                    }
                }
            }
            for &group in strips.iter().rev() {
                let block = &l[ptr[group.start]..ptr[group.end]];
                let indices = &cols[ptr[group.start]..ptr[group.end]];
                match group.degree {
                    2 => group.back::<2>(block, indices, z, inv),
                    3 => group.back::<3>(block, indices, z, inv),
                    _ => {
                        for i in (group.start..group.end).rev() {
                            z[i] *= inv[i];
                            let v = z[i];
                            for k in ptr[i]..ptr[i + 1] {
                                z[cols[k] as usize] -= l[k] * v
                            }
                        }
                    }
                }
            }
        };
        let mut x = warm
            .filter(|p| p.len() == n)
            .map_or_else(|| vec![0.; n], |w| w.to_vec());
        for (i, a) in self.fixed.iter().enumerate() {
            if let Some(v) = a {
                x[i] = *v
            }
        }
        let mut r = vec![0.; n];
        let mut p = vec![0.; n];
        let mut tmp = vec![0.; n];
        let mut prev = 0.;
        let mut initial = 0.;
        let mut err = f64::INFINITY;
        for iter in 0..=limit {
            crate::job::checkpoint()?;
            if err <= tol || iter == 0 || iter == limit {
                self.residual(&x, &mut r);
                err = norm(&r);
                if iter == 0 {
                    initial = err
                }
                if err <= tol {
                    return Ok(Solution {
                        x,
                        error: err,
                        iter,
                        nz: n + lower.len() * 2,
                        initial,
                    });
                }
                prev = 0.;
            }
            if iter == limit {
                break;
            }
            pc(&r, &mut tmp);
            let rz = dot(&r, &tmp);
            let beta = if prev == 0. { 0. } else { rz / prev };
            for i in 0..n {
                p[i] = tmp[i] + beta * p[i]
            }
            apply(&p, &mut tmp);
            let denom = dot(&p, &tmp);
            if !(denom > 0. && rz.is_finite()) {
                return Err(format!("E_CONVERGE field breakdown residual={err}"));
            }
            let a = rz / denom;
            // Positive IEEE-754 encodings sort in magnitude order. Clamp
            // all nonfinite values (including either sign of NaN) to +inf.
            let mut largest = 0u64;
            for i in 0..n {
                x[i] += a * p[i];
                r[i] -= a * tmp[i];
                largest = largest.max(r[i].abs().to_bits());
            }
            err = f64::from_bits(largest.min(f64::INFINITY.to_bits()));
            prev = rz;
        }
        Err(format!(
            "E_CONVERGE field iterations={limit} residual={err:e}"
        ))
    }
}

#[cfg(test)]
mod tests;
