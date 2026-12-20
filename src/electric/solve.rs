use super::*;
use ir::Kind::*;
use matrix::*;
#[derive(Clone, Default)]
pub struct State {
    pub x: Vec<Z>,
    pub currents: Vec<Z>,
}
#[derive(Clone, Copy)]
pub enum Mode<'a> {
    Dc,
    Initial,
    Step {
        t: f64,
        h: f64,
        trap: bool,
        old: &'a State,
    },
    Ac {
        omega: f64,
        bias: &'a State,
        test: Option<(usize, usize)>,
    },
}
impl Mode<'_> {
    fn dynamic(self) -> bool {
        matches!(self, Self::Initial | Self::Step { .. })
    }
    fn time(self) -> f64 {
        if let Self::Step { t, .. } = self {
            t
        } else {
            0.
        }
    }
}
#[derive(Default)]
pub struct Stats {
    pub iterations: usize,
    pub reused: usize,
    pub nnz: usize,
    pub points: usize,
    pub kcl: f64,
    pub kvl: f64,
    pub relative: f64,
}
impl Stats {
    pub fn report(&self, c: &Circuit) -> Value {
        json!({"nodes":c.nodes,"order":c.labels.len(),"nonzero":self.nnz,"iterations":self.iterations,"solves":self.points,"lu_hits":self.reused,"kcl_a":self.kcl,"kvl_v":self.kvl,"scaled_residual":self.relative})
    }
}
#[derive(Default)]
pub struct Solver {
    pub matrix: Option<Matrix>,
    pub factor: Factor,
    pub stats: Stats,
}
impl Part {
    pub(super) fn amplifier_loads(&self, c: &Circuit) -> Res<Vec<usize>> {
        let mut seen = std::collections::BTreeSet::new();
        let ids = self.opt["amp_loads"]
            .as_array()
            .ok_or("E_MODEL amplifier loads")?;
        ids.iter()
            .map(|key| {
                let name = name(key)?;
                c.parts
                    .iter()
                    .position(|p| p.id == name && p.kind == Amp && p.n == self.n)
                    .filter(|&j| seen.insert(j))
                    .ok_or_else(|| "E_MODEL missing or repeated amplifier".to_owned())
            })
            .collect()
    }

    pub fn drop(&self, x: &[Z]) -> Z {
        at(x, self.p) - at(x, self.n)
    }
    fn drive(&self, mode: Mode) -> Res<Z> {
        if let Mode::Ac { test, .. } = mode {
            let m = if test.is_some() {
                0.
            } else {
                val(&self.opt, "ac", self.kind.unit(), 0.)?
            };
            let angle = val(&self.opt, "phase_deg", "", 0.)?.to_radians();
            return Ok(Z(m * angle.cos(), m * angle.sin()));
        }
        if mode.dynamic() && self.opt.get("wave").is_some() {
            return Ok(Z(
                super::waves::sample(
                    self,
                    if matches!(mode, Mode::Initial) {
                        -f64::EPSILON
                    } else {
                        mode.time()
                    },
                )?,
                0.,
            ));
        }
        Ok(Z(self.v, 0.))
    }
    // Pair (admittance, independent branch current) or voltage/current equation.
    fn companion(&self, mode: Mode, x: &[Z], idx: usize) -> Res<(Z, Z)> {
        let mut y = Z::default();
        let mut i = Z::default();
        match self.kind {
            R | Input => y = Z(1. / self.v, 0.),
            C => match mode {
                Mode::Ac { omega, .. } => y = Z(0., omega * self.v),
                Mode::Step { h, old, trap, .. } => {
                    y = Z(self.v / h * if trap { 2. } else { 1. }, 0.);
                    i = -y * self.drop(&old.x);
                    if trap {
                        i = i - old.currents[idx]
                    }
                }
                _ => (),
            },
            I | Load => i = self.drive(mode)?,
            Diode | Led => {
                let bias = if let Mode::Ac { bias, .. } = mode {
                    &bias.x
                } else {
                    x
                };
                let dv = self.drop(bias).0;
                let e = (dv / self.aux).exp();
                let g = self.v * e / self.aux;
                if !g.is_finite() {
                    return Err(format!("E_CONVERGE {} exponential overflow", self.id));
                }
                y = Z(g, 0.);
                if !matches!(mode, Mode::Ac { .. }) {
                    i = Z(self.v * (e - 1.) - g * dv, 0.)
                }
            }
            _ => (),
        }
        Ok((y, i))
    }
}
fn stamp(c: &Circuit, m: &mut Matrix, mode: Mode, x: &[Z]) -> Res<()> {
    m.zero();
    if let Mode::Ac {
        test: Some((p, n)), ..
    } = mode
    {
        m.inject(n, p, Z::ONE)
    }
    for (j, d) in c.parts.iter().enumerate() {
        let (p, n, k) = (d.p, d.n, d.row);
        let ic = matches!(mode, Mode::Initial) && d.opt.get("ic").is_some();
        if !d.kind.source() && !(d.kind == C && ic) {
            if k != G {
                m.add(k, k, Z::ONE)
            }
            if d.kind == Vccs {
                let gain = Z(d.v, 0.);
                m.add(p, d.a, gain);
                m.add(p, d.b, -gain);
                m.add(n, d.a, -gain);
                m.add(n, d.b, gain)
            } else {
                let (y, i) = d.companion(mode, x, j)?;
                m.link(p, n, y);
                m.inject(p, n, i);
            }
            continue;
        }
        if d.kind == Switch {
            let s = if matches!(mode, Mode::Ac { .. }) {
                d.v
            } else {
                d.drive(mode)?.0
            };
            if s == 0. {
                m.add(k, k, Z::ONE);
                continue;
            }
            if s != 1. {
                return Err("E_MODEL binary switch waveform".into());
            }
        }
        m.add(p, k, Z::ONE);
        m.add(n, k, -Z::ONE);
        if d.kind == L && ic {
            m.add(k, k, Z::ONE);
            m.rhs(k, Z(num(&d.opt["ic"], "A")?, 0.));
            continue;
        }
        m.add(k, p, Z::ONE);
        m.add(k, n, -Z::ONE);
        match d.kind {
            V | Output | C => {
                let u = if d.kind == C {
                    Z(num(&d.opt["ic"], "V")?, 0.)
                } else {
                    d.drive(mode)?
                };
                if p == n && u.abs() > 0. {
                    return Err(format!("E_SHORT {}", d.id));
                }
                m.add(k, k, Z(-d.aux, 0.));
                m.rhs(k, u)
            }
            L => match mode {
                Mode::Ac { omega, .. } => m.add(k, k, Z(0., -omega * d.v)),
                Mode::Step { h, trap, old, .. } => {
                    let z = Z(d.v / h * if trap { 2. } else { 1. }, 0.);
                    m.add(k, k, -z);
                    m.rhs(k, -z * old.x[k]);
                    if trap {
                        m.rhs(k, -d.drop(&old.x))
                    }
                }
                _ => (),
            },
            E | Amp => {
                m.add(k, d.a, Z(-d.v, 0.));
                m.add(k, d.b, Z(d.v, 0.))
            }
            Ldo => {
                // Current drawn at input equals load current + Iq. Regulation checked separately.
                m.add(d.a, k, -Z::ONE);
                m.add(n, k, Z::ONE);
                if !matches!(mode, Mode::Ac { .. }) {
                    m.rhs(k, Z(d.v, 0.));
                    m.inject(d.a, n, Z(d.aux, 0.))
                }
            }
            _ => (),
        }
    }
    Ok(())
}
fn currents(c: &Circuit, mode: Mode, x: &[Z]) -> Res<Vec<Z>> {
    c.parts
        .iter()
        .enumerate()
        .map(|(j, d)| {
            if d.kind.source() || d.kind == C && matches!(mode, Mode::Initial) && d.row != G {
                return Ok(x[d.row]);
            }
            if d.kind == Vccs {
                return Ok(Z(d.v, 0.) * (at(x, d.a) - at(x, d.b)));
            }
            let (y, i) = d.companion(mode, x, j)?;
            Ok(y * d.drop(x) + i)
        })
        .collect()
}
fn singular(c: &Circuit, mode: Mode, reason: String) -> Res<State> {
    let mut seen = BTreeMap::new();
    for d in &c.parts {
        let u = match d.kind {
            V => d.drive(mode)?,
            L if matches!(mode, Mode::Dc) => Z::default(),
            Switch if d.v == 1. => Z::default(),
            Ldo => Z(d.v, 0.),
            _ => continue,
        };
        let (key, v) = if d.p >= d.n {
            ((d.p, d.n), u)
        } else {
            ((d.n, d.p), -u)
        };
        if let Some((id, val)) = seen.insert(key, (&d.id, v)) {
            if val != v {
                return Err(format!(
                    "E_CONFLICT {id} {} incompatible voltages or short",
                    d.id
                ));
            }
            return Err(format!(
                "E_SINGULAR {id} {} current sharing undetermined",
                d.id
            ));
        }
    }
    Err(reason)
}
// Ideal outputs are independent of a private regulator input. Determine
// sourcing channels first, then stamp that fixed set into its KCL. An
// amplifier sinking current dissipates it locally, never back into VIN.
pub(super) fn sourcing(c: &Circuit, x: &[Z]) -> Res<Vec<(usize, usize)>> {
    let mut active = Vec::new();
    let mut seen = std::collections::BTreeSet::new();
    for (reg, stage) in c
        .parts
        .iter()
        .enumerate()
        .filter(|(_, p)| p.kind == Ldo && p.opt.get("input_range_mv").is_some())
    {
        for j in stage.amplifier_loads(c)? {
            if !seen.insert(j) {
                return Err("E_MODEL shared private input amplifier".into());
            }
            if x[c.parts[j].row].0 < 0. {
                active.push((reg, j));
            }
        }
    }
    Ok(active)
}

impl Solver {
    pub fn run(
        &mut self,
        c: &Circuit,
        mode: Mode,
        start: Option<&State>,
        limit: usize,
    ) -> Res<State> {
        let size = c.labels.len();
        if self.matrix.as_ref().is_none_or(|m| m.a.len() != size) {
            self.matrix = Some(Matrix::new(size))
        }
        let m = self.matrix.as_mut().unwrap();
        let nl = !matches!(mode, Mode::Ac { .. })
            && c.parts.iter().any(|d| matches!(d.kind, Diode | Led));
        let mut x = if nl && let Some(s) = start {
            s.x.clone()
        } else {
            vec![Z::default(); size]
        };
        for _ in 0..limit {
            crate::job::checkpoint()?;
            stamp(c, m, mode, &x)?;
            let (z, hit) = match self.factor.solve(m, &c.labels) {
                Ok(y) => y,
                Err(e) if e.starts_with("E_SINGULAR") => return singular(c, mode, e),
                Err(e) => return Err(e),
            };
            self.stats.iterations += 1;
            self.stats.reused += hit as usize;
            let mut z = z;
            if matches!(mode, Mode::Dc) {
                let active = sourcing(c, &z)?;
                if !active.is_empty() {
                    if nl {
                        return Err("E_MODEL nonlinear private input".into());
                    }
                    crate::job::checkpoint()?;
                    for &(stage, amp) in &active {
                        let d = &c.parts[stage];
                        let row = c.parts[amp].row;
                        m.add(d.a, row, -Z::ONE);
                        m.add(d.n, row, Z::ONE);
                    }
                    let (y, reused) = self.factor.solve(m, &c.labels)?;
                    self.stats.iterations += 1;
                    self.stats.reused += reused as usize;
                    if sourcing(c, &y)? != active
                        || active.iter().any(|&(_, idx)| {
                            let row = c.parts[idx].row;
                            (z[row] - y[row]).abs() > 1e-12 * (1. + z[row].abs())
                        })
                    {
                        return Err("E_MODEL amplifier responds to private input".into());
                    }
                    z = y;
                }
            }
            if nl {
                let mut delta = 0_f64;
                let mut alpha = 1_f64;
                for d in c.parts.iter().filter(|d| matches!(d.kind, Diode | Led)) {
                    let dv = (d.drop(&z) - d.drop(&x)).0;
                    delta = delta.max(dv.abs());
                    if dv > d.aux * 4. {
                        alpha = alpha.min(d.aux * 4. / dv)
                    }
                }
                for (v, t) in x.iter_mut().zip(z) {
                    *v = *v + Z(alpha, 0.) * (t - *v)
                }
                if delta > 1e-10 {
                    continue;
                }
                stamp(c, m, mode, &x)?;
            } else {
                x = z
            }
            let (a, v, r) = m.residual(&x, c.nodes)?;
            let s = &mut self.stats;
            s.kcl = s.kcl.max(a);
            s.kvl = s.kvl.max(v);
            s.relative = s.relative.max(r);
            s.points += 1;
            s.nnz = s.nnz.max(
                m.a.iter()
                    .flat_map(|r| r.values())
                    .filter(|z| z.abs() != 0.)
                    .count(),
            );
            let currents = currents(c, mode, &x)?;
            if currents.iter().any(|z| !z.finite()) {
                return Err("E_NUMERIC nonfinite branch current".into());
            }
            return Ok(State { x, currents });
        }
        Err(format!("E_CONVERGE Newton limit {limit}"))
    }
}
