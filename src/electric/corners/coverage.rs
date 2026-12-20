//! Bounds between the sampled vertices of a fixed linear circuit.
//!
//! Each independent part stamps a rank-one multiple of its conductance or
//! capacitance. The determinant D and Cramer numerators are multi-affine
//! in those variables. Each interior point is a nonnegative combination of
//! the vertex tuples. Dividing each tuple by |D| preserves this cone.
//! These are analytical model bounds evaluated with ordinary f64 arithmetic.
use super::{Axis, Circuit, Kind, Mode, Res, Solver, State, at, matrix::Z, num};
use std::f64::consts::{FRAC_PI_2, TAU};

#[derive(Default)]
pub(crate) struct Coverage {
    dc_sign: Option<bool>,
    sourcing: Option<Vec<(usize, usize)>>,
    resistors: Vec<Power>,
    bands: Vec<Vec<(Z, Z)>>,
}

struct Power {
    index: usize,
    bit: usize,
    limit: f64,
    drops: Vec<f64>,
}

pub(crate) struct Peak<'a> {
    pub axis: &'a Axis,
    pub limit: f64,
    pub voltage: f64,
    pub current: f64,
    pub mask: usize,
    pub ohm: f64,
}

pub(crate) struct Bound {
    pub lower: f64,
    pub upper: f64,
    pub numerator: Z,
    pub denominator: Z,
}

fn dot(a: Z, b: Z) -> f64 {
    a.0 * b.0 + a.1 * b.1
}

fn unit(z: Z) -> Z {
    z / Z(z.abs(), 0.)
}

/// Find a common positive projection. The final minimum is evaluated on
/// every vector, so search accuracy can only loosen the resulting bound.
fn support(points: &[Z]) -> Option<(Z, f64)> {
    let pivot = unit(points[0]);
    if points
        .iter()
        .any(|u| !u.finite() || u.abs() == 0. || !u.abs().is_finite())
    {
        return None;
    }
    let (mut lo, mut hi) = (-FRAC_PI_2, FRAC_PI_2);
    for p in points {
        let z = *p / pivot;
        let angle = z.1.atan2(z.0);
        lo = lo.max(angle - FRAC_PI_2);
        hi = hi.min(angle + FRAC_PI_2);
    }
    if lo >= hi {
        return None;
    }
    let evaluate = |a: f64| {
        let dir = unit(pivot * Z(a.cos(), a.sin()));
        let floor = points
            .iter()
            .map(|p| dot(*p, dir))
            .fold(f64::INFINITY, f64::min);
        (dir, floor)
    };
    // Within the common semicircle all dot products are concave in angle.
    for _ in 0..64 {
        let third = (hi - lo) / 3.;
        if evaluate(lo + third).1 < evaluate(hi - third).1 {
            lo += third;
        } else {
            hi -= third;
        }
    }
    let (dir, floor) = evaluate((hi + lo) / 2.);
    (floor > 0. && floor.is_finite()).then_some((dir, floor))
}

impl Coverage {
    pub(super) fn new(c: &Circuit, axes: &[Axis], count: usize) -> Res<Self> {
        let mut s = Self {
            bands: vec![vec![]; count],
            ..Self::default()
        };
        for (bit, a) in axes.iter().enumerate() {
            let part = &c.parts[a.index];
            if part.kind == Kind::R
                && let Some(raw) = part.opt.get("rated_w")
            {
                s.resistors.push(Power {
                    index: a.index,
                    bit,
                    limit: num(raw, "W")?,
                    drops: vec![],
                });
            }
        }
        Ok(s)
    }

    pub(super) fn dc(&mut self, c: &Circuit, solver: &Solver, state: &State) -> Res<()> {
        // One linear operator is required over the entire box. A switch
        // between sinking and sourcing needs a separate piecewise proof.
        let active = super::super::solve::sourcing(c, &state.x)?;
        if self.sourcing.as_ref().is_some_and(|old| old != &active) {
            return Err(
                "E_MODULE_UNRESOLVED amplifier sourcing changes across private feed corners".into(),
            );
        }
        self.sourcing = Some(active);
        let d = solver.factor.orientation()?;
        let positive = d.0 > 0.;
        if d.1 != 0.
            || self
                .dc_sign
                .replace(positive)
                .is_some_and(|old| old != positive)
        {
            return Err(
                "E_MODULE_UNRESOLVED DC determinant changes sign inside tolerance box".into(),
            );
        }
        for r in &mut self.resistors {
            r.drops.push(c.parts[r.index].drop(&state.x).0);
        }
        Ok(())
    }

    // With a fixed R, the largest absolute drop occurs at a vertex of
    // the other axes. On each resulting one-dimensional edge (V,I) lies
    // on the segment between the endpoint pairs. P=VI is quadratic there.
    pub(crate) fn peaks<'a>(&self, axes: &'a [Axis]) -> Res<Vec<Peak<'a>>> {
        let offset = axes.iter().take_while(|a| a.capacitor).count();
        let mut peaks = vec![];
        for r in &self.resistors {
            let axis = &axes[r.bit];
            let toggle = 1 << (r.bit - offset);
            let lo = axis.nominal * (1. - axis.tolerance);
            let hi = axis.nominal * (1. + axis.tolerance);
            let mut peak = Peak {
                axis,
                limit: r.limit,
                voltage: 0.,
                current: 0.,
                mask: 0,
                ohm: lo,
            };
            for (j, &v) in r.drops.iter().enumerate().filter(|(i, _)| i & toggle == 0) {
                let w = r.drops[j | toggle];
                let (i, k) = (v / lo, w / hi);
                let (dv, di) = (w - v, k - i);
                let mut points = vec![(lo, v, i), (hi, w, k)];
                if dv * di < 0. {
                    let t = -(dv * i + di * v) / (2. * dv * di);
                    if t > 0. && t < 1. {
                        let (u, a) = (v + dv * t, i + di * t);
                        let ohm = u / a;
                        if !ohm.is_finite() || ohm < lo || ohm > hi {
                            return Err(format!(
                                "E_MODULE_UNRESOLVED terminal={} ill-conditioned power edge",
                                axis.id
                            ));
                        }
                        points.push((ohm, u, a));
                    }
                }
                for (ohm, voltage, current) in points {
                    if voltage * current > peak.voltage * peak.current {
                        peak = Peak {
                            axis,
                            limit: r.limit,
                            voltage,
                            current,
                            mask: j << offset,
                            ohm,
                        };
                    }
                }
            }
            peaks.push(peak);
        }
        Ok(peaks)
    }

    pub(super) fn ac(&mut self, j: usize, solver: &Solver, h: Z) -> Res<()> {
        let d = solver.factor.orientation()?;
        self.bands[j].push((d, h));
        Ok(())
    }

    pub(crate) fn bound(&self, j: usize) -> Option<Bound> {
        let band = &self.bands[j];
        let reference = band[0].0;
        let mut a = Vec::with_capacity(band.len());
        let mut b = Vec::with_capacity(band.len());
        for &(phase, h) in band {
            let d = unit(phase / reference);
            a.push(d * h);
            b.push(d / Z(h.abs(), 0.));
        }
        // If |N_i| <= U * Re(D_i * conj(dir)) at every vertex the
        // triangle inequality gives |N| <= U |D| everywhere. Exchanging
        // numerator and denominator gives the lower bound.
        let (numerator, lower) = support(&a)?;
        let (denominator, inv) = support(&b)?;
        Some(Bound {
            lower,
            upper: 1. / inv,
            numerator,
            denominator,
        })
    }
}

/// Search only for counterexamples. This bounded search never establishes
/// feasibility. A missed violation leaves the requested interval unresolved.
pub(crate) fn counterexample(
    mut c: Circuit,
    axes: &[Axis],
    probe: &str,
    hz: f64,
    bounds: [f64; 2],
    seek_low: bool,
) -> Res<Option<(f64, String)>> {
    let input = c.node("@source")?;
    let out = c.node(probe)?;
    let mut solver = Solver::default();
    let mut budget = 256;
    let mut found = None;
    let mut tested = 0;
    // Vary all R, all C, both together, and individual axes. Round-robin
    // groups get one pass each before coordinate-specific refinements.
    let mut sets = vec![];
    for subset in [
        axes.iter().filter(|a| !a.capacitor).collect::<Vec<_>>(),
        axes.iter().filter(|a| a.capacitor).collect(),
        axes.iter().collect(),
    ] {
        if !subset.is_empty() && subset.len() > 1 {
            sets.push(subset);
        }
    }
    sets.extend(axes.iter().map(|a| vec![a]));
    for group in sets {
        for a in axes {
            c.parts[a.index].v = a.nominal;
        }
        let mut evaluate = |x: f64| -> Res<f64> {
            if budget == 0 || found.is_some() {
                return Ok(f64::INFINITY);
            }
            budget -= 1;
            tested += 1;
            for a in &group {
                c.parts[a.index].v = a.nominal * (1. + a.tolerance * x);
            }
            crate::job::spend("simulations")?;
            let bias = solver.run(&c, Mode::Dc, None, 100)?;
            crate::job::spend("simulations")?;
            let mode = Mode::Ac {
                omega: TAU * hz,
                bias: &bias,
                test: None,
            };
            let s = solver.run(&c, mode, None, 100)?;
            let (gain, _) = super::super::waves::response(at(&s.x, out), at(&s.x, input))?;
            if gain < bounds[0] || gain > bounds[1] {
                let values = group
                    .iter()
                    .map(|a| format!("{}:{}", a.id, c.parts[a.index].v))
                    .collect::<Vec<_>>()
                    .join(",");
                found = Some((gain, format!("interior={values} evaluations={tested}")));
            }
            Ok(if seek_low { gain } else { -gain })
        };
        let (mut lo, mut hi) = (-1., 1.);
        // Reuse one of the two interior evaluations after each shrink.
        let f = 0.5 * (5_f64.sqrt() - 1.);
        let (mut x, mut y) = (hi - f * (hi - lo), lo + f * (hi - lo));
        let (mut a, mut b) = (evaluate(x)?, evaluate(y)?);
        for _ in 0..32 {
            if a < b {
                hi = y;
                y = x;
                b = a;
                x = hi - f * (hi - lo);
                a = evaluate(x)?;
            } else {
                lo = x;
                x = y;
                a = b;
                y = lo + f * (hi - lo);
                b = evaluate(y)?;
            }
        }
        if found.is_some() || budget == 0 {
            break;
        }
    }
    Ok(found)
}
