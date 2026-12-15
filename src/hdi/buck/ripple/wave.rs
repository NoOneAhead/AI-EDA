//! Positive Fourier coefficients of a unit-period piecewise-linear
//! inductor current, multiplied by the capacitor-bank series impedance.
//! Exact ideal brick-wall cutoff; the continuous peak bound follows from
//! the sup norm of d²v/dphase² and the linear interpolation remainder.
use super::*;

pub(super) fn spectrum(
    duty: f64,
    ripple: f64,
    hz: f64,
    bank: [f64; 3],
    bw: f64,
    samples: usize,
) -> Res<[f64; 3]> {
    let [c, r, l] = bank;
    require(
        (0.0..1.).contains(&duty)
            && duty > 0.
            && ripple > 0.
            && hz > 0.
            && c > 0.
            && r >= 0.
            && l >= 0.
            && bw >= hz
            && bw / hz <= 160.
            && (512..=32768).contains(&samples),
        "spectrum parameters",
    )?;
    let terms = (bw / hz).floor() as usize;
    let mut trace = vec![0.; samples];
    let mut max_second = 0.;
    for k in 1..=terms {
        let x = TAU * k as f64;
        let (s, t) = (x * duty).sin_cos();
        let scale = 2. * ripple / (x * x * duty * (1. - duty));
        let (ir, ii) = (scale * (t - 1.), -scale * s);
        let reactance = x * hz * l - 1. / (x * hz * c);
        let (a, b) = (ir * r - ii * reactance, ir * reactance + ii * r);
        max_second += x * x * a.hypot(b);
        let (sin, cos) = (x / samples as f64).sin_cos();
        let mut z = (1., 0.);
        for v in &mut trace {
            *v += a * z.0 - b * z.1;
            z = (z.0 * cos - z.1 * sin, z.1 * cos + z.0 * sin);
        }
    }
    let lo = trace.iter().copied().fold(f64::INFINITY, f64::min);
    let hi = trace.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    Ok([
        hi - lo,
        max_second / (4. * (samples as f64).powi(2)),
        terms as f64,
    ])
}
