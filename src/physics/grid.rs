//! Weighted finite-volume links. Symmetric Dirichlet elimination and IC(0)-PCG.
use super::*;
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
pub(super) struct Factor {
    d: Vec<f64>,
    ptr: Vec<usize>,
    lower: Vec<Entry>,
    l: Vec<Entry>,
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
        let mut rows = vec![Vec::new(); n];
        let mut canonical = (0..n).collect::<Vec<_>>();
        fn root(t: &mut [usize], mut i: usize) -> usize {
            while t[i] != i {
                t[i] = t[t[i]];
                i = t[i]
            }
            i
        }
        for &Link { a, b, g } in &self.edges {
            if (!fem && g <= 0.) || !g.is_finite() {
                return Err("E_RANGE conductance".into());
            }
            let i = root(&mut canonical, a);
            let j = root(&mut canonical, b);
            canonical[j] = i;
            d[a] += g;
            d[b] += g;
            if self.fixed[a].is_none() && self.fixed[b].is_none() {
                rows[a.max(b)].push(Entry { j: a.min(b), v: -g })
            }
        }
        let mut grounded = vec![false; n];
        for i in 0..n {
            if self.fixed[i].is_some() || self.shunt[i] > 0. {
                grounded[root(&mut canonical, i)] = true
            }
        }
        let mut lower = Vec::<Entry>::with_capacity(self.edges.len());
        let mut ptr = vec![0];
        for (i, mut row) in rows.into_iter().enumerate() {
            if !grounded[root(&mut canonical, i)] {
                return Err(format!("E_SINGULAR unreferenced component at cell {i}"));
            }
            if self.fixed[i].is_some() {
                d[i] = 1.
            }
            row.sort_unstable_by_key(|z| z.j);
            for e in row {
                if lower.len() > ptr[i] && lower.last().unwrap().j == e.j {
                    lower.last_mut().unwrap().v += e.v
                } else {
                    lower.push(e)
                }
            }
            ptr.push(lower.len());
        }
        // P1 stiffness matrices may have positive off-diagonals near constrained
        // boundaries. Build IC on the graph of positive links, preserving the
        // full symmetric Galerkin operator in d/lower for residuals and PCG.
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
                e.v = e.v.min(0.);
            }
        }
        let mut inv = vec![0.; n];
        for i in 0..n {
            let mut v = pre[i];
            for k in ptr[i]..ptr[i + 1] {
                let j = l[k].j;
                let mut val = l[k].v;
                let (mut p, mut z) = (ptr[i], ptr[j]);
                while p < k && z < ptr[j + 1] {
                    match l[p].j.cmp(&l[z].j) {
                        std::cmp::Ordering::Less => p += 1,
                        std::cmp::Ordering::Greater => z += 1,
                        _ => {
                            val -= l[p].v * l[z].v;
                            p += 1;
                            z += 1
                        }
                    }
                }
                val *= inv[j];
                l[k].v = val;
                v -= val * val;
            }
            if v <= 0. || !v.is_finite() {
                return Err(format!("E_CONDITION IC pivot {i}"));
            }
            inv[i] = 1. / v.sqrt();
        }
        Ok(Factor {
            d,
            ptr,
            lower,
            l,
            inv,
        })
    }
    pub fn solve(&self, warm: Option<&[f64]>, tol: f64, limit: usize) -> Res<Solution> {
        self.iterate(&self.factor(false)?, warm, tol, limit)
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
            d,
            ptr,
            lower,
            l,
            inv,
        } = factor;
        let n = self.rhs.len();
        let apply = |x: &[f64], y: &mut [f64]| {
            for i in 0..n {
                let mut a = d[i] * x[i];
                for e in &lower[ptr[i]..ptr[i + 1]] {
                    a += e.v * x[e.j];
                    y[e.j] += e.v * x[i]
                }
                y[i] = a
            }
        };
        let pc = |r: &[f64], z: &mut [f64]| {
            for i in 0..n {
                let mut a = r[i];
                for e in &l[ptr[i]..ptr[i + 1]] {
                    a -= e.v * z[e.j]
                }
                z[i] = a * inv[i]
            }
            for i in (0..n).rev() {
                z[i] *= inv[i];
                let v = z[i];
                for e in &l[ptr[i]..ptr[i + 1]] {
                    z[e.j] -= e.v * v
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
            for i in 0..n {
                x[i] += a * p[i];
                r[i] -= a * tmp[i]
            }
            err = norm(&r);
            prev = rz;
        }
        Err(format!(
            "E_CONVERGE field iterations={limit} residual={err:e}"
        ))
    }
}
