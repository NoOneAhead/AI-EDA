//! Port algebra and restricted equal real reference Touchstone.
use super::*;
pub(super) use crate::electric::matrix::Z;
pub(super) type Mat = Vec<Vec<Z>>;
const ZERO: Z = Z(0., 0.);
const ONE: Z = Z::ONE;
fn realz(v: f64) -> Z {
    Z(v, 0.)
}
fn conj(v: Z) -> Z {
    Z(v.0, -v.1)
}
fn phase(z: Z) -> f64 {
    z.1.atan2(z.0)
}
pub(super) fn square(n: usize, f: impl Fn(usize, usize) -> Z) -> Mat {
    (0..n).map(|i| (0..n).map(|j| f(i, j)).collect()).collect()
}
pub(super) fn dump(v: &Mat) -> Value {
    json!(
        v.iter()
            .map(|row| row.iter().map(|z| [z.0, z.1]).collect::<Vec<_>>())
            .collect::<Vec<_>>()
    )
}
fn eye(i: usize, j: usize) -> Z {
    if i == j { ONE } else { ZERO }
}
pub(super) fn mul(a: &Mat, b: &Mat) -> Mat {
    square(a.len(), |i, j| {
        (0..a.len()).fold(ZERO, |s, k| s + a[i][k] * b[k][j])
    })
}
pub(super) fn inv(a: &Mat) -> Res<Mat> {
    let n = a.len();
    let mut r = square(n, eye);
    let mut x = a.clone();
    let scale = a.iter().flatten().map(|z| z.abs()).fold(0., f64::max);
    for i in 0..n {
        let p = (i..n)
            .max_by(|&j, &k| x[j][i].abs().total_cmp(&x[k][i].abs()))
            .unwrap();
        if x[p][i].abs() <= 1e-13 * scale {
            return Err("E_SINGULAR port transform".into());
        }
        x.swap(i, p);
        r.swap(i, p);
        let t = x[i][i];
        for k in 0..n {
            x[i][k] = x[i][k] / t;
            r[i][k] = r[i][k] / t
        }
        for j in 0..n {
            if j == i {
                continue;
            }
            let t = x[j][i];
            for k in 0..n {
                x[j][k] = x[j][k] - t * x[i][k];
                r[j][k] = r[j][k] - t * r[i][k]
            }
        }
    }
    let test = mul(a, &r);
    if (0..n).any(|i| (0..n).any(|j| !test[i][j].finite() || (test[i][j] - eye(i, j)).abs() > 1e-8))
    {
        return Err("E_CONDITION port residual".into());
    }
    Ok(r)
}
// LDL test of I-S* S. Zero pivots also require a zero off-diagonal column.
pub(super) fn passive(mut a: Mat) -> bool {
    for i in 0..a.len() {
        let p = a[i][i].0;
        if !p.is_finite() || p < -1e-9 || a[i][i].1.abs() > 1e-9 {
            return false;
        }
        if p <= 1e-12 {
            if (i + 1..a.len()).any(|j| a[j][i].abs() > 1e-8) {
                return false;
            }
        } else {
            for j in i + 1..a.len() {
                for k in i + 1..a.len() {
                    a[j][k] = a[j][k] - a[j][i] * conj(a[k][i]) / realz(p)
                }
            }
        }
    }
    true
}
pub(super) fn hz(q: &Value) -> Res<Vec<f64>> {
    let mut prev = -1.;
    list(q, "hz", 8193)?
        .iter()
        .map(|x| {
            let t = x
                .as_f64()
                .filter(|&f| (0.0..=1e14).contains(&f) && f > prev)
                .ok_or_else(|| invalid("strictly increasing hz"))?;
            prev = t;
            Ok(t)
        })
        .collect()
}
struct Table {
    z: f64,
    f: Vec<f64>,
    s: Vec<Mat>,
}
impl Table {
    fn read(q: &Value) -> Res<Self> {
        let n = count(q, "ports", 0, 4)?;
        if !matches!(n, 1 | 2 | 4) {
            return Err(invalid("1/2/4 ports"));
        }
        let mut reverse = match q.get("order") {
            None => n == 2,
            Some(x) if n == 2 && x == "21_12" => true,
            Some(x) if n == 2 && x == "12_21" => false,
            _ => return Err(invalid("explicit two-port order")),
        };
        let mut rows = vec![];
        // Restricted Touchstone 2.0 two-port, full matrix and common real reference.
        let mut state = 0;
        let mut expected = None;
        let mut opt = None;
        for raw in string(q, "text")?.lines() {
            let line = raw.split('!').next().unwrap().trim().to_ascii_uppercase();
            if line.is_empty() {
                continue;
            }
            if line.starts_with('[') {
                let (key, value) = line.split_once(']').ok_or("E_TS keyword")?;
                let value = value.trim();
                state = match (state, key, value) {
                    (0, "[VERSION", "2.0") if n == 2 && opt.is_none() => 1,
                    (1, "[NUMBER OF PORTS", "2") if opt.is_some() => 2,
                    (2, "[TWO-PORT DATA ORDER", "21_12" | "12_21") => {
                        if q.get("order").is_some() && reverse != (value == "21_12") {
                            return Err(invalid("conflicting order"));
                        }
                        reverse = value == "21_12";
                        3
                    }
                    (3, "[NUMBER OF FREQUENCIES", x) => {
                        expected = Some(x.parse::<usize>().map_err(|_| invalid("count"))?);
                        4
                    }
                    (4, "[MATRIX FORMAT", "FULL") => 5,
                    (4 | 5, "[NETWORK DATA", "") => 6,
                    (6, "[END", "") => 7,
                    _ => return Err(invalid("unsupported Touchstone block or keyword order")),
                };
                continue;
            }
            if let Some(option) = line.strip_prefix('#') {
                let fields = option.split_whitespace().collect::<Vec<_>>();
                let [unit, "S", fmt, "R", z] = fields.as_slice() else {
                    return Err(invalid("explicit option line"));
                };
                let k = match *unit {
                    "HZ" => 1.,
                    "KHZ" => 1e3,
                    "MHZ" => 1e6,
                    "GHZ" => 1e9,
                    _ => return Err(invalid("units")),
                };
                if !matches!(*fmt, "RI" | "MA" | "DB") || opt.is_some() || !rows.is_empty() {
                    return Err(invalid("option"));
                }
                opt = Some((
                    k,
                    fmt.to_string(),
                    positive(z.parse().unwrap_or_default(), "R")?,
                ));
            } else {
                if opt.is_none() || !matches!(state, 0 | 6) {
                    return Err(invalid("missing option"));
                }
                for token in line.split_whitespace() {
                    let x = token.parse::<f64>().map_err(|_| invalid("sample"))?;
                    if !x.is_finite() {
                        return Err(invalid("finite samples"));
                    }
                    rows.push(x)
                }
            }
        }
        let (k, fmt, z) = opt.ok_or("missing option")?;
        let len = 2 * n * n + 1;
        if !matches!(state, 0 | 7) || expected.is_some_and(|x| x != rows.len() / len) {
            return Err(invalid("incomplete Touchstone"));
        }
        if rows.is_empty() || !rows.len().is_multiple_of(len) || rows.len() > 8193 * len {
            return Err(invalid("row length"));
        }
        let mut f = vec![];
        let mut s = vec![];
        for r in rows.chunks(len) {
            let t = r[0] * k;
            if !(0.0..=1e14).contains(&t) || f.last().is_some_and(|last| *last >= t) {
                return Err(invalid("order"));
            }
            f.push(t);
            if fmt == "MA" && r[1..].iter().step_by(2).any(|&x| x < 0.) {
                return Err(invalid("negative magnitude"));
            }
            let m = square(n, |i, j| {
                let l = 1 + 2 * if reverse { j * n + i } else { i * n + j };
                let (a, b) = (r[l], r[l + 1]);
                if fmt == "RI" {
                    Z(a, b)
                } else {
                    let mag = if fmt == "DB" { 10f64.powf(a / 20.) } else { a };
                    Z(mag * b.to_radians().cos(), mag * b.to_radians().sin())
                }
            });
            if m.iter().flatten().any(|x| !x.finite()) {
                return Err(invalid("sample overflow"));
            }
            s.push(m)
        }
        Ok(Self { z, f, s })
    }
    fn at(&self, f: f64) -> Res<Mat> {
        let k = self.f.partition_point(|&v| v < f);
        if self.f.get(k) == Some(&f) {
            return Ok(self.s[k].clone());
        }
        if k == 0 || k == self.f.len() {
            return Err("E_BAND no extrapolation".into());
        }
        let t = realz((f - self.f[k - 1]) / (self.f[k] - self.f[k - 1]));
        Ok(square(self.s[0].len(), |i, j| {
            self.s[k - 1][i][j] * (ONE - t) + self.s[k][i][j] * t
        }))
    }
}

pub(super) fn write(f: &[f64], s: &[Mat], z: f64, fmt: &str) -> Res<String> {
    use std::fmt::Write;
    if !matches!(fmt, "RI" | "MA" | "DB") {
        return Err(invalid("format"));
    }
    let mut t = format!("# Hz S {fmt} R {z}\n");
    let n = s[0].len();
    for (freq, m) in f.iter().zip(s) {
        write!(t, "{freq}").unwrap();
        for i in 0..n {
            for j in 0..n {
                let a = if n == 2 { m[j][i] } else { m[i][j] };
                let (x, y) = match fmt {
                    "RI" => (a.0, a.1),
                    "MA" => (a.abs(), phase(a).to_degrees()),
                    _ => (
                        20. * positive(a.abs(), "zero DB magnitude")?.log10(),
                        phase(a).to_degrees(),
                    ),
                };
                write!(t, " {x:.15e} {y:.15e}").unwrap();
            }
            if n == 4 && i < 3 {
                t.push('\n')
            }
        }
        t.push('\n');
    }
    Ok(t)
}
fn root(z: Z) -> Z {
    Z(
        ((z.abs() + z.0) * 0.5).max(0.).sqrt(),
        ((z.abs() - z.0) * 0.5).max(0.).sqrt().copysign(z.1),
    )
}
type Chain = [Z; 4];
fn cascade([a, b, c, d]: Chain, [p, q, r, s]: Chain) -> Chain {
    [a * p + b * r, a * q + b * s, c * p + d * r, c * q + d * s]
}
fn section(x: &Value, w: f64, z0: Z) -> Res<Chain> {
    let nonneg = |k| nonnegative(x, k);
    let series = || -> Res<Z> { Ok(Z(nonneg("r_ohm")?, w * nonneg("l_h")?)) };
    match string(x, "kind")? {
        "series" => Ok([ONE, series()?, ZERO, ONE]),
        "shunt" => {
            let mut y = Z(0., w * nonneg("c_f")?);
            if x.get("r_ohm").is_some() {
                y = y + ONE / realz(pos(x, "r_ohm")?)
            }
            Ok([ONE, ZERO, y, ONE])
        }
        "line" | "stub" | "rlgc" => {
            let (g, b, c) = if x["kind"] == "rlgc" {
                let len = realz(pos(x, "length_m")?);
                let z = Z(
                    nonneg("r_m")? + nonneg("skin_ohm_m_sqrt_hz")? * (w / (2. * PI)).sqrt(),
                    w * pos(x, "l_m")?,
                ) * len;
                let wc = w * pos(x, "c_m")?;
                let y = Z(nonneg("g_m")? + wc * nonneg("tan_delta")?, wc) * len;
                (root(z * y), z, y)
            } else {
                let z = realz(pos(x, "z_ohm")?);
                let g = Z(nonneg("loss_np")?, w * pos(x, "delay_s")?);
                (g, g * z, g / z)
            };
            let d = Z(g.0.cosh() * g.1.cos(), g.0.sinh() * g.1.sin());
            let h = if g.abs() < 1e-8 {
                ONE + g * g / realz(6.)
            } else {
                Z(g.0.sinh() * g.1.cos(), g.0.cosh() * g.1.sin()) / g
            };
            if x["kind"] == "stub" {
                let y = if x.get("load_ohm").is_some() {
                    ONE / realz(pos(x, "load_ohm")?)
                } else {
                    ZERO
                };
                Ok([ONE, ZERO, (c * h + d * y) / (d + b * h * y), ONE])
            } else {
                Ok([d, b * h, c * h, d])
            }
        }
        "s2p" => {
            let t = Table::read(x)?;
            if realz(t.z) != z0 || t.s[0].len() != 2 {
                return Err(invalid("s2p reference or ports"));
            }
            let s = t.at(w / (2. * PI))?;
            let (a, b, c, d) = (s[0][0], s[0][1], s[1][0], s[1][1]);
            if c.abs() < 1e-10 {
                return Err("E_CONDITION S21 near zero".into());
            }
            let k = ONE / (c + c);
            Ok([
                k * ((ONE + a) * (ONE - d) + b * c),
                k * z0 * ((ONE + a) * (ONE + d) - b * c),
                k / z0 * ((ONE - a) * (ONE - d) - b * c),
                k * ((ONE - a) * (ONE + d) + b * c),
            ])
        }
        _ => Err(invalid("chain element")),
    }
}
pub(super) fn nonnegative(q: &Value, k: &str) -> Res<f64> {
    let v = real(q, k, 0.)?;
    if v < 0. {
        return Err(invalid(k));
    }
    Ok(v)
}
pub(super) fn line(q: &Value, f: &[f64], z: f64) -> Res<Vec<Mat>> {
    let xs = list(q, "chain", 4096)?;
    if xs.len() * f.len() > 4_000_000 {
        return Err("E_LIMIT chain".into());
    }
    let r = realz(z);
    f.iter()
        .map(|&hz| {
            let mut t = [ONE, ZERO, ZERO, ONE];
            for x in xs {
                t = cascade(t, section(x, 2. * PI * hz, r)?)
            }
            let [a, b, c, d] = t;
            let k = ONE / (a + b / r + c * r + d);
            let det = a * d - b * c;
            if !k.finite() || !det.finite() || [a, b / r, c * r, d].iter().any(|x| x.abs() > 1e6) {
                return Err("E_CONDITION ABCD dynamic range".into());
            }
            Ok(vec![
                vec![(a + b / r - c * r - d) * k, (k + k) * det],
                vec![k + k, (-a + b / r - c * r + d) * k],
            ])
        })
        .collect()
}
pub(super) fn mix(a: &Mat) -> Mat {
    let m = square(4, |i, j| {
        realz(
            if i % 2 != j / 2 {
                0.
            } else if i < 2 && j % 2 == 1 {
                -1.
            } else {
                1.
            } / 2f64.sqrt(),
        )
    });
    mul(&mul(&m, a), &square(4, |i, j| m[j][i]))
}
fn wave(q: &Value, f: &[f64], s: &[Mat], z: f64) -> V {
    let n = 2 * f.len() - 1;
    if !(9..=4097).contains(&n)
        || f[0] != 0.
        || f.iter()
            .enumerate()
            .any(|(i, v)| (v - i as f64 * f[1]).abs() > f[1] * 1e-7)
    {
        return Err(invalid("uniform DC spectrum 5..2049"));
    }
    let dt = 1. / (f[1] * n as f64);
    let rise = pos(q, "rise_s")?;
    let rs = real(q, "source_ohm", z)?;
    let rl = positive(real(q, "load_ohm", z)?, "load")?;
    if rs < 0. || rise >= dt * n as f64 / 5. {
        return Err(invalid("driver or time window"));
    }
    let gs = realz((rs - z) / (rs + z));
    let gl = realz((rl - z) / (rl + z));
    let mut spec = vec![];
    for (&hz, a) in f.iter().zip(s) {
        let g = a[0][0] + a[0][1] * a[1][0] * gl / (ONE - gl * a[1][1]);
        let v = a[1][0] * (ONE + gl) / (ONE - gl * a[1][1]) / (ONE - g * gs) * realz(z / (rs + z));
        let w = 2. * PI * hz;
        let sigma = rise / 2.5631;
        let phi = -4. * sigma * w;
        let k = Z(phi.cos(), phi.sin()) * realz((-0.5 * (sigma * w).powi(2)).exp());
        if !g.finite() || !v.finite() {
            return Err("E_CONDITION port feedback".into());
        }
        spec.push([k * g, k * v])
    }
    let mut steps = [0.; 2];
    let mut tdr = vec![];
    let mut tdt = vec![];
    let mut impulse = vec![];
    for t in 0..n {
        let mut y = [0.; 2];
        for (i, a) in spec.iter().enumerate() {
            let phi = 2. * PI * (i * t) as f64 / n as f64;
            let p = Z(phi.cos(), phi.sin()) * realz(if i == 0 { 1. } else { 2. });
            for k in 0..2 {
                y[k] += (a[k] * p).0 / n as f64
            }
        }
        for k in 0..2 {
            steps[k] += y[k]
        }
        tdr.push(steps[0]);
        tdt.push(steps[1]);
        impulse.push(y[1]);
    }
    let mut out = json!({"dt_s":dt,"window_s":dt*n as f64,"edge_center_s":rise*4./2.5631,"highest_bin_gain":(-0.5*(2.*PI*f.last().unwrap()*rise/2.5631).powi(2)).exp(),"max_v":tdt.iter().copied().fold(f64::NEG_INFINITY,f64::max),"min_v":tdt.iter().copied().fold(f64::INFINITY,f64::min),"dc_v":steps[1],"scope":"1 V Gaussian step, periodic bandlimited IDFT. Inspect bin gain and tail for aliasing. Ideal deterministic PRBS7 only."});
    if let Some(ui) = q.get("ui_s") {
        let m = (ui.as_f64().unwrap_or(0.) / dt).round() as usize;
        if m < 4 || m > n / 2 {
            return Err(invalid("ui_s resolution"));
        }
        let mut state = 0x7fu8;
        let bits = (0..127)
            .map(|_| {
                let v = (state >> 6) & 1;
                state = ((state << 1) & 127) | (((state >> 6) ^ (state >> 5)) & 1);
                v
            })
            .collect::<Vec<_>>();
        let mut eye = vec![];
        let (mut lo, mut hi) = (f64::INFINITY, f64::NEG_INFINITY);
        for k in 0..127 {
            let mut row = vec![];
            for i in 0..m {
                let y = impulse
                    .iter()
                    .enumerate()
                    .map(|(j, h)| {
                        h * bits[((k * m + i + 127 * m - j % (127 * m)) / m) % 127] as f64
                    })
                    .sum::<f64>();
                if i == m / 2 {
                    if bits[k] == 1 {
                        lo = lo.min(y)
                    } else {
                        hi = hi.max(y)
                    }
                }
                row.push(y)
            }
            if q["detail"] == true {
                eye.push(row)
            }
        }
        out["eye"] = json!({"ui_s":m as f64*dt,"center_opening_v":lo-hi,"aligned":"transmitter clock","traces":eye});
    }
    if q["detail"] == true {
        out["tdr_gamma"] = json!(tdr);
        out["tdt_v"] = json!(tdt)
    }
    Ok(out)
}

pub(super) fn report(q: &Value, f: &[f64], s: &[Mat], z: f64) -> V {
    let n = s[0].len();
    let mut passive_ok = true;
    let mut error = 0f64;
    let mut curve = vec![];
    let mut delays = vec![];
    let mut worst = 0f64;
    let mut min = 1e30f64;
    let mut prev = None;
    for (&freq, a) in f.iter().zip(s) {
        if a.iter().flatten().any(|v| !v.finite()) {
            return Err("E_CONDITION scattering".into());
        }
        passive_ok &= passive(square(n, |i, j| {
            eye(i, j) - (0..n).fold(ZERO, |v, k| v + conj(a[k][i]) * a[k][j])
        }));
        for i in 0..n {
            for j in 0..n {
                error = error.max((a[i][j] - a[j][i]).abs())
            }
        }
        let t = a[usize::from(n > 1)][0];
        let g = a[0][0];
        worst = worst.max(g.abs());
        min = min.min(t.abs());
        let mut delay = None;
        if let Some((fp, tp)) = prev
            && t.abs() > 1e-10
            && Z::abs(tp) > 1e-10
        {
            let d = -phase(t / tp) / (2. * PI * (freq - fp));
            delay = Some(d);
            delays.push(d)
        }
        prev = Some((freq, t));
        let db = |x: f64| (x > 0.).then(|| -20. * x.log10());
        let zin = realz(z) * (ONE + g) / (ONE - g);
        curve.push(json!([
            freq,
            db(g.abs()),
            if n > 1 { db(t.abs()) } else { None },
            phase(t),
            delay,
            zin.finite().then_some([zin.0, zin.1])
        ]));
    }
    let mut out = json!({"level":2,"ports":n,"z0":z,"samples":f.len(),"band_hz":[f[0],f.last()],"metrics":{"max_gamma":worst,"min_s21":(n>1).then_some(min),"reciprocity_error":error},"passive_samples":passive_ok,"negative_group_delay_bins":delays.iter().filter(|&&v|v < -1e-15).count(),"scope":"Real equal references, discrete passivity, nearest phase unwrap. Reciprocity only for reciprocal models. Delay screen does not establish causality."});
    if !passive_ok {
        out["status"] = json!("review")
    }
    if q["time"] == true {
        if n != 2 {
            return Err(invalid("two ports for waveform"));
        }
        out["time"] = wave(q, f, s, z)?
    }
    if q["detail"] == true {
        out["hz"] = json!(f);
        out["s"] = json!(s.iter().map(dump).collect::<Vec<_>>());
        out["curve"] = json!(curve);
        if n == 4 {
            out["mixed_ddcc"] = json!(s.iter().map(|m| dump(&mix(m))).collect::<Vec<_>>())
        }
        if q["convert"] == true {
            for (k, sgn, scale) in [("z", 1., z), ("y", -1., 1. / z)] {
                let mut rows = vec![];
                for a in s {
                    let u = square(n, |i, j| (eye(i, j) + realz(sgn) * a[i][j]) * realz(scale));
                    let v = inv(&square(n, |i, j| eye(i, j) - realz(sgn) * a[i][j]))?;
                    rows.push(dump(&mul(&u, &v)))
                }
                out[k] = json!(rows)
            }
        }
        if let Some(fmt) = q["format"].as_str() {
            out["touchstone"] = json!(write(f, s, z, fmt)?)
        }
    }
    Ok(out)
}
pub(super) fn run(q: &Value) -> V {
    if q["op"] == "touchstone" {
        let t = Table::read(q).map_err(|e| format!("E_TOUCHSTONE {e}"))?;
        let f = if q.get("hz").is_some() {
            hz(q)?
        } else {
            t.f.clone()
        };
        let n = t.s[0].len();
        let map = if let Some(v) = q.get("map") {
            serde_json::from_value::<Vec<usize>>(v.clone()).map_err(|_| invalid("map"))?
        } else {
            (0..n).collect()
        };
        if map.len() != n || map.iter().copied().collect::<BTreeSet<_>>() != (0..n).collect() {
            return Err(invalid("zero based port permutation"));
        }
        let mut a = vec![];
        for &freq in &f {
            let s = t.at(freq)?;
            a.push(square(n, |i, j| s[map[i]][map[j]]))
        }
        report(q, &f, &a, t.z)
    } else {
        let f = hz(q)?;
        let z = pos(q, "z0")?;
        report(q, &f, &line(q, &f, z)?, z)
    }
}
