//! Real charge/flux MNA. A trial owns its history, including the old KCL vector.
//! Only the two accepted half steps can become the next state.
use super::*;
use crate::electric::matrix::{Factor, Matrix, Z};
use std::sync::Arc;

#[derive(Clone, Debug)]
pub(super) struct Curve(pub Vec<[f64; 2]>);
impl Curve {
    pub fn read(v: &Value, positive_y: bool) -> Res<Self> {
        let a: Vec<[f64; 2]> = serde_json::from_value(v.clone()).map_err(|_| invalid("xy"))?;
        if !(2..=4096).contains(&a.len())
            || a.windows(2).any(|p| p[0][0] >= p[1][0])
            || a.iter().any(|p| {
                (positive_y && p[1] <= 0.) || p.iter().any(|x| !x.is_finite() || x.abs() > 1e25)
            })
        {
            return Err(invalid("increasing finite xy"));
        }
        Ok(Self(a))
    }
    pub fn at(&self, v: f64) -> f64 {
        let k = self.0.partition_point(|r| r[0] <= v);
        if k == 0 {
            return self.0[0][1];
        }
        let [a, y] = self.0[k - 1];
        if k == self.0.len() {
            return y;
        }
        let [b, z] = self.0[k];
        y + (z - y) * (v - a) / (b - a)
    }
}
#[derive(Clone)]
pub(super) struct Charge {
    c: Curve,
    // Primitive Q = integral C dV and stored U = integral V C dV.
    prefix: Vec<[f64; 2]>,
    origin: [f64; 2],
}
impl Charge {
    pub fn new(c: Curve) -> Self {
        let mut s = Self {
            c,
            prefix: vec![[0.; 2]],
            origin: [0.; 2],
        };
        for z in s.c.0.windows(2) {
            let [x, y] = z[0];
            let [b, t] = z[1];
            s.prefix
                .push(Self::piece(*s.prefix.last().unwrap(), x, y, b, t))
        }
        s.origin = s.raw(0.);
        s
    }
    fn piece([q, e]: [f64; 2], x: f64, c: f64, b: f64, d: f64) -> [f64; 2] {
        let h = b - x;
        let a = h * (c + d) * 0.5;
        [q + a, e + x * a + h * h * (c + 2. * d) / 6.]
    }
    fn raw(&self, v: f64) -> [f64; 2] {
        let i = self.c.0.partition_point(|r| r[0] <= v).saturating_sub(1);
        let [x, y] = self.c.0[i];
        Self::piece(self.prefix[i], x, y, v, self.c.at(v))
    }
    pub fn get(&self, v: f64) -> (f64, f64, f64) {
        let [q, e] = self.raw(v);
        (q - self.origin[0], self.c.at(v), e - self.origin[1])
    }
}
#[derive(Clone)]
pub(super) enum Law {
    R(f64),
    C(f64),
    Nonlinear(Charge),
    L(usize, f64),
    V(usize, Curve),
    I(Curve),
    Vccs(usize, usize, f64),
    Vcvs(usize, usize, usize, f64),
    Switch(usize, usize, f64, f64, f64, f64),
    Diode(f64, f64),
    Body(f64, f64, f64),
    Channel(usize, Arc<model::Mos>),
    // PWL driver command 0..1, finite source/sink impedance and current.
    Buffer(Curve, f64, f64),
}
impl Law {
    pub fn passive(&self, v: f64) -> Option<(f64, f64, f64, f64)> {
        match self {
            Self::R(r) => Some((v / r, 1. / r, 0., 0.)),
            Self::C(c) => Some((0., 0., c * v, *c)),
            Self::Nonlinear(c) => {
                let (q, s, _) = c.get(v);
                Some((0., 0., q, s))
            }
            Self::Diode(is, vt) => {
                let a = v / vt;
                let e = is * a.min(32.).exp();
                Some((e * (1. + (a - 32.).max(0.)) - is, e / vt, 0., 0.))
            }
            Self::Body(vf, r, tau) => {
                let (i, g) = soft(v - vf, 0.018);
                Some((i / r, g / r, i * tau / r, g * tau / r))
            }
            _ => None,
        }
    }
    pub fn storage(&self, v: f64) -> f64 {
        match self {
            Self::C(c) => 0.5 * c * v * v,
            Self::Nonlinear(c) => c.get(v).2,
            Self::Body(vf, r, tau) if *tau > 0. => {
                // U=VQ-integral Q dV. Integrate the rounded knee in bounded subintervals.
                let lo = v.min(*vf - 0.72);
                let hi = v.min(*vf + 0.72);
                let h = (hi - lo) / 64.;
                let mut a = 0.;
                for j in 0..64 {
                    let x = lo + h * j as f64;
                    a += h
                        * (soft(x - vf, 0.018).0
                            + 4. * soft(x - vf + 0.5 * h, 0.018).0
                            + soft(x - vf + h, 0.018).0)
                        / 6.;
                }
                if v > hi {
                    a += 0.5 * ((v - vf).powi(2) - (hi - vf).powi(2))
                }
                tau / r * (v * soft(v - vf, 0.018).0 - a)
            }
            _ => 0.,
        }
    }
}
pub fn soft(x: f64, w: f64) -> (f64, f64) {
    let y = x / w;
    if y > 35. {
        return (x, 1.);
    }
    let e = y.exp();
    (w * e.ln_1p(), e / (1. + e))
}
pub(super) struct Device {
    pub id: String,
    pub p: usize,
    pub n: usize,
    pub law: Law,
}
type WindingCut = (usize, Vec<(usize, usize, f64)>);
#[derive(Default)]
pub(super) struct Circuit {
    pub names: Vec<String>,
    pub ids: BTreeMap<String, usize>,
    pub parts: Vec<Device>,
    pub mutual: Vec<(usize, usize, f64)>,
    pub knots: Vec<f64>,
    // Differentiated winding cut-set for a floating star. Initialized by
    // the original DC row. State drift is checked independently.
    pub star: Option<WindingCut>,
    pub inductors: BTreeMap<String, (usize, f64)>,
}
impl Circuit {
    pub fn node(&mut self, s: &str) -> Res<usize> {
        if s.is_empty() || s.len() > 100 || s.starts_with('@') {
            return Err(invalid("node"));
        }
        if let Some(&k) = self.ids.get(s) {
            return Ok(k);
        }
        let i = self.names.len();
        self.names.push(s.into());
        self.ids.insert(s.into(), i);
        Ok(i)
    }
    fn branch(&mut self, s: &str) -> usize {
        let i = self.names.len();
        self.names.push(format!("@{s}"));
        i
    }
    pub fn read(deck: &Value) -> Res<Self> {
        use Law::*;
        let mut c = Self::default();
        c.node("0")?;
        let mut unique = BTreeSet::new();
        let mut couplings = vec![];
        for row in list(deck, "parts", 4096)? {
            let id = string(row, "id")?;
            if id.len() > 100 || !unique.insert(id) {
                return Err(invalid("duplicate or long id"));
            }
            let ty = string(row, "type")?;
            if ty == "K" {
                couplings.push(row);
                continue;
            }
            let p = c.node(string(row, "p")?)?;
            let n = c.node(string(row, "n")?)?;
            if p == n {
                return Err(invalid("shorted component"));
            }
            let value = || pos(row, "value");
            let mut wave = || -> Res<Curve> {
                if let Some(s) = row.get("pwl") {
                    let points = Curve::read(s, false)?;
                    if points.0[0][0] != 0. {
                        return Err(invalid("wave starts at 0"));
                    }
                    c.knots.extend(points.0.iter().map(|x| x[0]));
                    Ok(points)
                } else {
                    Ok(Curve(vec![[0., num(row, "value")?]]))
                }
            };
            let law = match ty {
                "R" => R(value()?),
                "C" => C(value()?),
                "CQ" => Nonlinear(Charge::new(Curve::read(&row["cv"], true)?)),
                "L" => {
                    let k = c.branch(id);
                    let l = value()?;
                    c.inductors.insert(id.into(), (k, l));
                    L(k, l)
                }
                "V" => {
                    let a = wave()?;
                    V(c.branch(id), a)
                }
                "I" => I(wave()?),
                "G" | "E" | "S" => {
                    let a = c.node(string(row, "cp")?)?;
                    let b = c.node(string(row, "cn")?)?;
                    match ty {
                        "G" => Vccs(a, b, num(row, "value")?),
                        "E" => Vcvs(a, b, c.branch(id), num(row, "value")?),
                        _ => Switch(
                            a,
                            b,
                            pos(row, "ron")?,
                            pos(row, "roff")?,
                            num(row, "threshold")?,
                            pos(row, "slope_v")?,
                        ),
                    }
                }
                "D" => Diode(pos(row, "is")?, pos(row, "vt")?),
                "body" => Body(
                    pos(row, "knee_v")?,
                    pos(row, "rd_ohm")?,
                    rf::nonnegative(row, "tau_s")?,
                ),
                "drive" => {
                    let a = wave()?;
                    if a.0.iter().any(|x| !(0. ..=1.).contains(&x[1])) {
                        return Err(invalid("driver fraction"));
                    }
                    Buffer(a, pos(row, "ohm")?, pos(row, "limit_a")?)
                }
                "channel" => Channel(
                    c.node(string(row, "gate")?)?,
                    Arc::new(model::Mos::load(row)?),
                ),
                _ => return Err(invalid("element type")),
            };
            c.parts.push(Device {
                id: id.into(),
                p,
                n,
                law,
            });
        }
        if c.names.len() < 2 || c.names.len() > 1024 || c.knots.len() > 65536 {
            return Err(invalid("MNA size"));
        }
        let mut pairs = BTreeSet::new();
        for r in couplings {
            let &(a, x) = c.inductors.get(string(r, "a")?).ok_or("E_INDUCTOR")?;
            let &(b, y) = c.inductors.get(string(r, "b")?).ok_or("E_INDUCTOR")?;
            let k = num(r, "value")?;
            if k.abs() >= 1. || a == b || !pairs.insert((a.min(b), a.max(b))) {
                return Err(invalid("coupling"));
            }
            c.mutual.push((a, b, k * (x * y).sqrt()))
        }
        if !c.mutual.is_empty() {
            let w: Vec<_> = c.inductors.values().copied().collect();
            if w.len() > 256 {
                return Err(invalid("coupled size"));
            }
            let mut a = vec![vec![0.; w.len()]; w.len()];
            for (j, &(_, l)) in w.iter().enumerate() {
                a[j][j] = l
            }
            for &(i, j, m) in &c.mutual {
                let lookup = |u| w.iter().position(|t| t.0 == u).unwrap();
                a[lookup(i)][lookup(j)] = m;
                a[lookup(j)][lookup(i)] = m;
            }
            super::em::passive(&a)?;
        }
        c.knots.sort_by(f64::total_cmp);
        c.knots.dedup();
        Ok(c)
    }
}
#[derive(Clone)]
pub(super) struct State {
    pub t: f64,
    pub x: Vec<f64>,
    f: Vec<f64>,
    pub q: Vec<f64>,
}
#[derive(Default)]
struct Stats {
    fine: usize,
    newton: usize,
    reject: usize,
    failure: usize,
    backtrack: usize,
    peak: f64,
    raw: f64,
    tiny: f64,
    large: f64,
    err: f64,
    reuse: usize,
}
struct Work {
    delta: Vec<f64>,
    increment: Vec<f64>,
    history: Vec<f64>,
    precise: bool,
    fine: bool,
    j: Vec<f64>,
    rhs: Vec<f64>,
    norm: Vec<f64>,
    size: usize,
    sparse: Matrix,
    factor: Factor,
    stats: Stats,
}
impl Work {
    fn new(n: usize) -> Self {
        Self {
            delta: vec![0.; n],
            increment: vec![0.; n],
            history: vec![0.; n],
            precise: false,
            fine: false,
            j: if n > 160 { vec![] } else { vec![0.; n * n] },
            rhs: vec![0.; n],
            norm: vec![0.; n],
            size: n,
            sparse: Matrix::new(n - 1),
            factor: Factor::default(),
            stats: Stats {
                tiny: f64::INFINITY,
                ..Default::default()
            },
        }
    }
    fn entry(&mut self, i: usize, k: usize, g: f64) {
        if self.size > 160 {
            if i != 0 && k != 0 && g != 0. {
                self.sparse.add(i - 1, k - 1, Z(g, 0.))
            }
        } else {
            self.j[i * self.size + k] += g
        }
    }
    fn jac(&mut self, p: usize, n: usize, k: usize, g: f64) {
        self.entry(p, k, g);
        self.entry(n, k, -g)
    }
    fn solve(&mut self, names: &[String]) -> Res<()> {
        let n = self.size;
        if n > 160 {
            for i in 1..n {
                self.sparse.b[i - 1] = Z(self.rhs[i], 0.);
            }
            let (x, hit) = self.factor.solve(&self.sparse, &names[1..])?;
            self.stats.reuse += usize::from(hit);
            for (o, v) in self.rhs[1..].iter_mut().zip(x) {
                *o = v.0
            }
            return Ok(());
        }
        for k in 1..n {
            let mut pivot = k;
            for i in k + 1..n {
                if self.j[i * n + k].abs() > self.j[pivot * n + k].abs() {
                    pivot = i
                }
            }
            let d = self.j[pivot * n + k];
            if d == 0. || !d.is_finite() {
                return Err(format!("E_SINGULAR floating or dependent {}", names[k]));
            }
            if pivot != k {
                self.rhs.swap(k, pivot);
                for i in k..n {
                    self.j.swap(k * n + i, pivot * n + i)
                }
            }
            let (before, after) = self.j.split_at_mut((k + 1) * n);
            let row = &before[k * n..];
            for (i, other) in after.chunks_exact_mut(n).enumerate() {
                let v = other[k] / d;
                if v != 0. {
                    for j in k + 1..n {
                        other[j] -= row[j] * v
                    }
                    self.rhs[k + 1 + i] -= self.rhs[k] * v;
                }
            }
        }
        for i in (1..n).rev() {
            let mut r = self.rhs[i];
            for k in i + 1..n {
                r -= self.j[i * n + k] * self.rhs[k]
            }
            self.rhs[i] = r / self.j[i * n + i];
            if !self.rhs[i].is_finite() {
                return Err("E_NUMERIC nonfinite MNA".into());
            }
        }
        self.rhs[0] = 0.;
        Ok(())
    }
}
impl Circuit {
    fn stamp(&self, s: &mut State, old: Option<&State>, trap: bool, w: &mut Work) -> f64 {
        let v = &s.x;
        let h = old.map_or(0., |o| (if trap { 2. } else { 1. }) / (s.t - o.t));
        s.f.fill(0.);
        s.q.fill(0.);
        if w.fine {
            w.increment.fill(0.)
        }
        if w.size > 160 {
            w.sparse.zero()
        } else {
            w.j.fill(0.)
        }
        w.norm.fill(0.);
        for part in &self.parts {
            let (p, n) = (part.p, part.n);
            let x = v[p] - v[n];
            use Law::*;
            let (a, g, q, dq) = if let Some(z) = part.law.passive(x) {
                z
            } else {
                match &part.law {
                    I(wave) => (wave.at(s.t), 0., 0., 0.),
                    Vccs(a, b, k) => {
                        w.jac(p, n, *a, *k);
                        w.jac(p, n, *b, -k);
                        (k * (v[*a] - v[*b]), 0., 0., 0.)
                    }
                    Switch(a, b, r, on, threshold, step) => {
                        let z = ((v[*a] - v[*b] - threshold) / step).tanh();
                        let g = 0.5 * ((1. + z) / r + (1. - z) / on);
                        let dg = 0.5 * (1. / r - 1. / on) * (1. - z * z) / step * x;
                        w.jac(p, n, *a, dg);
                        w.jac(p, n, *b, -dg);
                        (g * x, g, 0., 0.)
                    }
                    Channel(a, model) => {
                        let (i, gd, gm) = model.current(x, v[*a] - v[n]);
                        w.jac(p, n, *a, gm);
                        w.jac(p, n, n, -gm);
                        (i, gd, 0., 0.)
                    }
                    Buffer(pwl, r, imax) => {
                        let u = (x / (r * imax)).tanh();
                        let k = pwl.at(s.t);
                        (k * imax * u, k * (1. - u * u) / r, 0., 0.)
                    }
                    L(k, _) | V(k, _) | Vcvs(_, _, k, _) => {
                        let j = *k;
                        w.jac(p, n, j, 1.);
                        w.entry(j, p, 1.);
                        w.entry(j, n, -1.);
                        s.f[j] = x;
                        w.norm[j] = v[p].abs() + v[n].abs();
                        match &part.law {
                            L(_, l) => {
                                s.q[j] = -l * v[j];
                                w.entry(j, j, -l * h)
                            }
                            V(_, a) => s.f[j] -= a.at(s.t),
                            Vcvs(a, b, _, k) => {
                                s.f[j] -= k * (v[*a] - v[*b]);
                                w.entry(j, *a, -k);
                                w.entry(j, *b, *k)
                            }
                            _ => unreachable!(),
                        }
                        (v[j], 0., 0., 0.)
                    }
                    _ => unreachable!(),
                }
            };
            s.f[p] += a;
            s.f[n] -= a;
            s.q[p] += q;
            s.q[n] -= q;
            // In very small steps solve for changes. Avoid subtracting two nearly
            // equal stored charges, particularly across the large reservoir capacitor.
            if w.fine {
                let dx = w.delta[p] - w.delta[n];
                let last = old.unwrap();
                let x0 = last.x[p] - last.x[n];
                let inc = match &part.law {
                    L(k, l) => {
                        w.increment[*k] -= l * w.delta[*k];
                        0.
                    }
                    C(c) => c * dx,
                    Nonlinear(_) | Body(..) if dx.abs() < 1e-8 => {
                        part.law.passive(x0 + 0.5 * dx).unwrap().3 * dx
                    }
                    Nonlinear(_) | Body(..) => q - part.law.passive(x0).unwrap().2,
                    _ => 0.,
                };
                w.increment[p] += inc;
                w.increment[n] -= inc;
            }
            // At femtosecond steps near a charge knee, cancellation of large
            // capacitor charges limits the achievable KCL residual. Include a
            // bounded roundoff allowance and also report the raw residual.
            let bound = 8. * f64::EPSILON * h * (q.abs() + dq * (v[p].abs() + v[n].abs()));
            let scale = a.abs() + bound.min(1e-5) / 1e-8;
            w.norm[p] += scale;
            w.norm[n] += scale;
            let y = g + dq * h;
            w.jac(p, n, p, y);
            w.jac(p, n, n, -y)
        }
        for &(i, j, m) in &self.mutual {
            if w.fine {
                w.increment[i] -= m * w.delta[j];
                w.increment[j] -= m * w.delta[i]
            }
            s.q[i] -= m * v[j];
            s.q[j] -= m * v[i];
            w.entry(i, j, -h * m);
            w.entry(j, i, -h * m)
        }
        if old.is_some()
            && let Some((k, legs)) = &self.star
        {
            let i = *k;
            w.j[i * w.size..(i + 1) * w.size].fill(0.);
            w.norm[i] = 0.;
            s.f[i] = 0.;
            for &(p, n, g) in legs {
                s.f[i] += g * (v[p] - v[n]);
                w.norm[i] += g * (v[p].abs() + v[n].abs());
                w.entry(i, p, g);
                w.entry(i, n, -g);
            }
        }
        let mut merit = 0_f64;
        for k in 1..v.len() {
            let mut r = s.f[k];
            if let Some(o) = old {
                r += if w.fine {
                    (w.increment[k] - w.history[k]) * h
                } else {
                    (s.q[k] - o.q[k]) * h
                };
                if self.names[k].starts_with('@') {
                    w.norm[k] +=
                        (8. * f64::EPSILON * h * (s.q[k].abs() + o.q[k].abs())).min(1e-5) / 1e-8;
                }
                if trap && self.star.as_ref().is_none_or(|(i, _)| k != *i) {
                    r += o.f[k]
                }
            }
            if !r.is_finite() || !w.norm[k].is_finite() {
                return f64::INFINITY;
            }
            w.rhs[k] = -r;
            merit = merit.max(r.abs() / (1. + w.norm[k]))
        }
        merit
    }
    fn step(&self, w: &mut Work, old: Option<&State>, t: f64, trap: bool) -> Res<State> {
        let n = self.names.len();
        let mut s = old.cloned().unwrap_or_else(|| State {
            t,
            x: vec![0.; n],
            q: vec![0.; n],
            f: vec![0.; n],
        });
        s.t = t;
        if w.fine {
            w.delta.fill(0.);
            w.stats.fine += 1;
        }
        let mut merit = self.stamp(&mut s, old, trap, w);
        for iteration in 0..45 {
            if merit < (if old.is_some() { 1e-8 } else { 1e-12 })
                && (old.is_some() || iteration > 0)
            {
                w.stats.peak = w.stats.peak.max(merit);
                w.stats.raw = w
                    .stats
                    .raw
                    .max(w.rhs.iter().skip(1).map(|x| x.abs()).fold(0., f64::max));
                return Ok(s);
            }
            w.stats.newton += 1;
            w.solve(&self.names)?;
            let start = if w.fine { w.delta.clone() } else { s.x.clone() };
            let dx = w.rhs.clone();
            let mut lambda = 1.;
            loop {
                for k in 1..n {
                    let u = start[k] + lambda * dx[k];
                    if w.fine {
                        w.delta[k] = u;
                        s.x[k] = old.unwrap().x[k] + u
                    } else {
                        s.x[k] = u
                    }
                }
                let next = self.stamp(&mut s, old, trap, w);
                if next < merit || next < 1e-8 || lambda <= 1. / 256. {
                    merit = next;
                    break;
                }
                w.stats.backtrack += 1;
                lambda *= 0.5
            }
        }
        let k = (1..n)
            .max_by(|&a, &b| {
                (w.rhs[a].abs() / (1. + w.norm[a])).total_cmp(&(w.rhs[b].abs() / (1. + w.norm[b])))
            })
            .unwrap();
        Err(format!(
            "E_NEWTON t={t:e} scaled={merit:e} row={} residual={:e} scale={:e}",
            self.names[k], w.rhs[k], w.norm[k]
        ))
    }
    // L-stable, one-step TR-BDF2. Combine charge and flux histories,
    // never interpolate the voltage across a nonlinear capacitor.
    fn advance(&self, w: &mut Work, old: &State, end: f64, method: &str) -> Res<State> {
        w.fine = end - old.t < if w.precise { 1e-9 } else { 1e-12 };
        if w.fine {
            w.history.fill(0.);
        }
        if method != "trbdf2" {
            return self.step(w, Some(old), end, method == "trap");
        }
        let h = end - old.t;
        let gamma = 2. - std::f64::consts::SQRT_2;
        let mut stage = self.step(w, Some(old), old.t + gamma * h, true)?;
        let ratio = (1. - gamma).powi(2) / (gamma * (2. - gamma));
        if w.fine {
            for (z, &x) in w.history.iter_mut().zip(&w.increment) {
                *z = ratio * x
            }
        }
        for (q, a) in stage.q.iter_mut().zip(&old.q) {
            *q += ratio * (*q - a)
        }
        stage.t = end - h * (1. - gamma) / (2. - gamma);
        self.step(w, Some(&stage), end, false)
    }
    pub fn integrate(&self, cfg: &Value) -> Res<(Vec<State>, Value)> {
        self.period_map(cfg, None)
    }
    pub fn period_map(&self, cfg: &Value, seed: Option<Vec<f64>>) -> Res<(Vec<State>, Value)> {
        let stop = pos(cfg, "stop_s")?;
        let max = pos(cfg, "step_s")?.min(stop);
        let min = positive(real(cfg, "min_s", max * 1e-7)?, "min_s")?;
        let tol = positive(real(cfg, "rtol", 0.002)?, "rtol")?;
        let abs = positive(real(cfg, "atol", 0.0001)?, "atol")?;
        let method = cfg.get("method").and_then(Value::as_str).unwrap_or("trap");
        let trap = match method {
            "be" => false,
            "trap" | "trbdf2" => true,
            _ => return Err(invalid("method be, trap or trbdf2")),
        };
        let limit = count(cfg, "max_steps", 50000, 250000)?.min(6_000_000 / self.names.len());
        if min > max || stop > 1e4 || tol > 0.2 || min < stop * 1e-15 {
            return Err(invalid("duration, steps or tolerance"));
        }
        let storage = match cfg.get("estimator").and_then(Value::as_str) {
            None | Some("all") => false,
            Some("storage") => true,
            _ => return Err(invalid("estimator")),
        };
        let mut algebraic = 0_f64;
        let mut w = Work::new(self.names.len());
        w.precise = cfg["conditioned"] == true;
        let restart = seed.is_some() && w.precise;
        let init = if let Some(x) = seed {
            let n = self.names.len();
            if x.len() != n || x[0] != 0. || x.iter().any(|v| !v.is_finite()) {
                return Err(invalid("initial state"));
            }
            let mut a = State {
                t: 0.,
                x,
                f: vec![0.; n],
                q: vec![0.; n],
            };
            self.stamp(&mut a, None, false, &mut w);
            a
        } else {
            self.step(&mut w, None, 0., false)?
        };
        let mut states = vec![init];
        let mut h = max;
        let mut hit = 0;
        let mut t = 0.;
        let mut last_error = String::new();
        while t < stop {
            if states.len() + 2 > limit || w.stats.reject > limit {
                return Err(format!(
                    "E_BUDGET t={t:e} accepted={} rejected={} {last_error}",
                    states.len(),
                    w.stats.reject
                ));
            }
            let k = self.knots.partition_point(|&r| r <= t);
            let next = self.knots.get(k).copied().unwrap_or(stop).min(stop);
            let end = if t + h >= next - stop * 1e-14 {
                next
            } else {
                t + h
            };
            h = end - t;
            let old = states.last().unwrap();
            if t + 0.5 * h <= t || t + 0.5 * h >= end {
                return Err(invalid("time resolution"));
            }
            let method = if restart && t == 0. { "be" } else { method };
            let trap = trap && method != "be";
            let mut trial = || -> Res<(State, State, f64)> {
                let full = self.advance(&mut w, old, end, method)?;
                let half = self.advance(&mut w, old, t + 0.5 * h, method)?;
                let two = self.advance(&mut w, &half, end, method)?;
                if !storage && h <= min * (1. + 1e-8) {
                    let f = |i: usize| {
                        (full.x[i] - two.x[i]).abs()
                            / (abs + tol * full.x[i].abs().max(two.x[i].abs()))
                    };
                    let k = (1..full.x.len())
                        .max_by(|&i, &j| f(i).total_cmp(&f(j)))
                        .unwrap();
                    if f(k) > (if trap { 3. } else { 1. }) {
                        return Err(format!(
                            "LTE row={} old={} full={} half={} ratio={}",
                            self.names[k],
                            old.x[k],
                            full.x[k],
                            two.x[k],
                            f(k)
                        ));
                    }
                }
                let err = full
                    .x
                    .iter()
                    .zip(&two.x)
                    .map(|(x, y)| (x - y).abs() / (abs + tol * x.abs().max(y.abs())))
                    .fold(0., f64::max)
                    / (if trap { 3. } else { 1. });
                let err = if storage {
                    let mut worst = 0_f64;
                    for e in &self.parts {
                        let target = |s: &State| match e.law {
                            Law::L(j, _) => Some(s.x[j]),
                            Law::C(_) | Law::Nonlinear(_) => Some(s.x[e.p] - s.x[e.n]),
                            Law::Body(_, _, tau) if tau > 0. => Some(s.x[e.p] - s.x[e.n]),
                            _ => None,
                        };
                        if let (Some(x), Some(y)) = (target(&full), target(&two)) {
                            worst = worst.max((x - y).abs() / (abs + tol * x.abs().max(y.abs())))
                        }
                    }
                    let d = worst / (if trap { 3. } else { 1. });
                    if d <= 1. {
                        algebraic = algebraic.max(err)
                    }
                    d
                } else {
                    err
                };
                Ok((half, two, err))
            };
            let ratio = match trial() {
                Ok((a, b, error)) => {
                    let factor = (0.88 * error.max(1e-10).powf(if trap { -1. / 3. } else { -0.5 }))
                        .clamp(0.17, 2.5);
                    if error <= 1. {
                        w.stats.err = w.stats.err.max(error);
                        w.stats.tiny = w.stats.tiny.min(h / 2.);
                        w.stats.large = w.stats.large.max(h / 2.);
                        hit += usize::from(end == next && self.knots.get(k) == Some(&end));
                        states.push(a);
                        states.push(b);
                        t = end;
                        h = (h * factor).clamp(min, max);
                        continue;
                    }
                    last_error = format!("LTE={error:e}");
                    factor
                }
                Err(e) => {
                    w.stats.failure += 1;
                    last_error = e;
                    0.25
                }
            };
            w.stats.reject += 1;
            if h <= min * (1. + 1e-8) + 2. * f64::EPSILON * t {
                return Err(format!("E_STEP t={t:e} min={min:e} {last_error}"));
            }
            h = (h * ratio).max(min);
        }
        let s = w.stats;
        let diag = json!({"converged":true,"unknowns":self.names.len()-1,"steps":states.len()-1,"rejected":s.reject,"newton":s.newton,"retries":s.failure,"damping":s.backtrack,"scaled_residual":s.peak,"max_row_residual":s.raw,"normalized_lte":s.err,"min_s":s.tiny,"max_s":s.large,"events":hit,"storage_lte":storage,"all_state_lte_if_storage":algebraic,"increment_trials":s.fine,"sparse_hits":s.reuse,"method":method});
        Ok((states, diag))
    }
}
pub(super) fn run(q: &Value) -> V {
    let c = Circuit::read(q)?;
    let (states, numeric) = c.integrate(q)?;
    let mut v = json!({"ok":true,"numeric":numeric,"names":c.names,"initial":states[0].x,"end":states.last().unwrap().x});
    if q["detail"] == true {
        v["wave"] = json!(states.iter().map(|s| (s.t, &s.x)).collect::<Vec<_>>())
    }
    Ok(v)
}
