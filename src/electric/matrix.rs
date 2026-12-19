//! Row-sparse complex MNA. Stable row IDs avoid permuting the column index.
use super::*;
use std::{
    collections::BTreeSet,
    ops::{Add, Div, Mul, Neg, Sub},
};

#[derive(Debug, Default, Clone, Copy, PartialEq)]
pub struct Z(pub f64, pub f64);
impl Z {
    pub const ONE: Self = Self(1., 0.);
    pub fn abs(self) -> f64 {
        if self.1 == 0. {
            self.0.abs()
        } else {
            self.0.hypot(self.1)
        }
    }
    pub fn finite(self) -> bool {
        self.0.is_finite() && self.1.is_finite()
    }
}
impl Add for Z {
    type Output = Self;
    fn add(self, b: Self) -> Self {
        Z(self.0 + b.0, self.1 + b.1)
    }
}
impl Sub for Z {
    type Output = Self;
    fn sub(self, b: Self) -> Self {
        self + (-b)
    }
}
impl Neg for Z {
    type Output = Self;
    fn neg(self) -> Self {
        Z(-self.0, -self.1)
    }
}
impl Mul for Z {
    type Output = Self;
    fn mul(self, b: Self) -> Self {
        Z(self.0 * b.0 - self.1 * b.1, self.0 * b.1 + self.1 * b.0)
    }
}
impl Div for Z {
    type Output = Self;
    fn div(self, b: Self) -> Self {
        if b.1 == 0. {
            return Z(self.0 / b.0, self.1 / b.0);
        }
        let s = b.0.abs().max(b.1.abs());
        let u = b.0 / s;
        let v = b.1 / s;
        let d = u * u + v * v;
        Z(
            (self.0 / s * u + self.1 / s * v) / d,
            (self.1 / s * u - self.0 / s * v) / d,
        )
    }
}
pub const G: usize = usize::MAX;
pub fn at(x: &[Z], i: usize) -> Z {
    if i == G { Z::default() } else { x[i] }
}
type Row = BTreeMap<usize, Z>;
#[derive(Clone, PartialEq)]
pub struct Matrix {
    pub a: Vec<Row>,
    pub b: Vec<Z>,
}
impl Matrix {
    pub fn new(n: usize) -> Self {
        Self {
            a: vec![Row::new(); n],
            b: vec![Z::default(); n],
        }
    }
    pub fn zero(&mut self) {
        for row in &mut self.a {
            for z in row.values_mut() {
                *z = Z::default()
            }
        }
        self.b.fill(Z::default())
    }
    pub fn add(&mut self, i: usize, j: usize, z: Z) {
        if i != G && j != G {
            let q = self.a[i].entry(j).or_default();
            *q = *q + z
        }
    }
    pub fn rhs(&mut self, i: usize, z: Z) {
        if i != G {
            self.b[i] = self.b[i] + z
        }
    }
    pub fn link(&mut self, p: usize, n: usize, y: Z) {
        self.add(p, p, y);
        self.add(n, n, y);
        self.add(p, n, -y);
        self.add(n, p, -y)
    }
    pub fn inject(&mut self, p: usize, n: usize, i: Z) {
        self.rhs(p, -i);
        self.rhs(n, i)
    }
    pub fn residual(&self, x: &[Z], nodes: usize) -> Res<(f64, f64, f64)> {
        let (mut amp, mut volt, mut rel) = (0_f64, 0_f64, 0_f64);
        for (i, (row, b)) in self.a.iter().zip(&self.b).enumerate() {
            let mut err = -*b;
            let mut scale = b.abs();
            for (&j, &z) in row {
                let y = z * x[j];
                err = err + y;
                scale += y.abs()
            }
            let r = err.abs();
            if !r.is_finite() || !scale.is_finite() {
                return Err("E_NUMERIC nonfinite residual".into());
            }
            if i < nodes {
                amp = amp.max(r)
            } else {
                volt = volt.max(r)
            }
            let normalized = r / (scale + 1e-12);
            rel = rel.max(normalized);
            if r > 1e-11 + 1e-9 * scale {
                return Err(format!("E_RESIDUAL row {i} abs={r:e} scale={scale:e}"));
            }
        }
        Ok((amp, volt, rel))
    }
}
struct Pivot {
    row: usize,
    d: Z,
    lower: Vec<(usize, Z)>,
    upper: Vec<(usize, Z)>,
}
#[derive(Default)]
pub struct Factor {
    original: Vec<Row>,
    pivots: Vec<Pivot>,
}
impl Factor {
    /// Unit phase of det(A), including the sign of the permutation of rows.
    /// Avoid forming the determinant magnitude across widely different units.
    pub(super) fn orientation(&self) -> Res<Z> {
        let mut visited = vec![false; self.pivots.len()];
        let mut phase = Z::ONE;
        for (i, p) in self.pivots.iter().enumerate() {
            if !visited[i] {
                let mut j = i;
                visited[j] = true;
                while self.pivots[j].row != i {
                    j = self.pivots[j].row;
                    visited[j] = true;
                    phase = -phase;
                }
            }
            phase = phase * (p.d / Z(p.d.abs(), 0.));
        }
        if !phase.finite() || (phase.abs() - 1.).abs() > 1e-10 {
            return Err("E_NUMERIC invalid determinant phase".into());
        }
        Ok(phase / Z(phase.abs(), 0.))
    }

    fn decompose(m: &Matrix, labels: &[String]) -> Res<Self> {
        let n = m.a.len();
        let mut a = m.a.clone();
        let mut scale = vec![0_f64; n];
        let mut cols = vec![BTreeSet::new(); n];
        for (i, row) in a.iter().enumerate() {
            for (&j, &v) in row {
                scale[i] = scale[i].max(v.abs());
                if v.abs() > 0. {
                    cols[j].insert(i);
                }
            }
        }
        let mut pivots = Vec::with_capacity(n);
        let mut work = 0;
        for k in 0..n {
            let mut best = 0.;
            let mut r = G;
            for &i in &cols[k] {
                let score = a[i][&k].abs() / scale[i];
                if score > best {
                    best = score;
                    r = i
                }
            }
            if r == G {
                return Err(format!(
                    "E_SINGULAR {} floating node, open DC path or dependent constraints",
                    labels[k]
                ));
            }
            if best < 1e-15 {
                return Err(format!("E_CONDITION weak pivot {}", labels[k]));
            }
            let d = a[r][&k];
            let upper: Vec<_> = a[r]
                .range(k + 1..)
                .filter(|(_, v)| v.abs() > 0.)
                .map(|(&j, &v)| (j, v))
                .collect();
            for &(j, _) in &upper {
                cols[j].remove(&r);
            }
            let mut lower = vec![];
            for i in std::mem::take(&mut cols[k]) {
                if i == r {
                    continue;
                }
                let f = a[i][&k] / d;
                lower.push((i, f));
                work += upper.len() + 1;
                if work > 8_000_000 {
                    return Err("E_LIMIT excessive sparse fill".into());
                }
                for &(j, v) in &upper {
                    let q = a[i].entry(j).or_default();
                    let before = q.abs();
                    *q = *q - f * v;
                    if !q.finite() {
                        return Err("E_NUMERIC overflow in LU".into());
                    }
                    if q.abs() == 0. {
                        cols[j].remove(&i);
                    } else if before == 0. {
                        cols[j].insert(i);
                    }
                }
            }
            pivots.push(Pivot {
                row: r,
                d,
                upper,
                lower,
            })
        }
        Ok(Self {
            original: m.a.clone(),
            pivots,
        })
    }
    pub fn solve(&mut self, m: &Matrix, labels: &[String]) -> Res<(Vec<Z>, bool)> {
        let reused = self.original == m.a;
        if !reused {
            *self = Self::decompose(m, labels)?
        }
        let mut b = m.b.clone();
        for p in &self.pivots {
            for &(i, f) in &p.lower {
                b[i] = b[i] - f * b[p.row]
            }
        }
        let mut x = vec![Z::default(); b.len()];
        for (k, p) in self.pivots.iter().enumerate().rev() {
            let mut y = b[p.row];
            for &(j, u) in &p.upper {
                y = y - u * x[j]
            }
            x[k] = y / p.d;
            if !x[k].finite() {
                return Err("E_NUMERIC nonfinite solution".into());
            }
        }
        Ok((x, reused))
    }
}
