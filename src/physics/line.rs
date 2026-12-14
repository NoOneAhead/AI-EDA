//! Symmetry half domains for single, odd and even quasi-static modes.
use super::*;
const C: f64 = 299792458.;
pub(super) const EPS: f64 = 8.8541878128e-12;
#[derive(Default)]
pub(super) struct Lines {
    memo: BTreeMap<String, Value>,
}
fn axis(mut knots: Vec<f64>, step: f64) -> Vec<f64> {
    knots.sort_by(f64::total_cmp);
    knots.dedup_by(|a, b| (*a - *b).abs() < 1e-9);
    let mut a = vec![knots[0]];
    for p in knots.windows(2) {
        let d = p[1] - p[0];
        let n = ((d / step).sqrt() * 2.3).ceil().clamp(2., 128.) as usize;
        for j in 1..=n {
            let u = (j as f64 / n as f64) * PI;
            a.push(if j == n {
                p[1]
            } else {
                p[0] + d * (1. - u.cos()) / 2.
            })
        }
    }
    a
}
#[derive(Clone)]
struct Section {
    w: f64,
    t: f64,
    h: f64,
    top: Option<f64>,
    cover: Option<f64>,
    cover_er: Option<f64>,
    er: f64,
    gap: Option<f64>,
    side: Option<f64>,
    pitch: f64,
}
impl Section {
    fn read(q: &Value) -> Res<Self> {
        let w = pos(q, "width_um")?;
        let t = real(q, "copper_um", 0.)?;
        let h = pos(q, "height_um")?;
        let extra = |k: &str| q.get(k).map(|_| pos(q, k)).transpose();
        let er = pos(q, "er")?;
        let s = Self {
            w,
            t,
            h,
            er,
            top: extra("upper_um")?,
            cover: extra("cover_um")?,
            cover_er: extra("cover_er")?,
            gap: extra("gap_um")?,
            side: extra("coplanar_um")?,
            pitch: positive(real(q, "mesh_um", h / 12.)?, "mesh_um")?,
        };
        if !(1.0..=40.).contains(&er)
            || s.cover.is_some() != s.cover_er.is_some()
            || s.cover_er.is_some_and(|x| !(1.0..=40.).contains(&x))
            || s.top.is_some() && s.cover.is_some()
            || t < 0.
            || [
                Some(h),
                Some(w),
                s.top,
                s.side,
                s.gap,
                s.cover,
                Some(s.pitch),
            ]
            .into_iter()
            .flatten()
            .any(|v| !(0.01..=1e5).contains(&v))
            || t > 1000.
        {
            return Err(invalid("section dimensions"));
        }
        Ok(s)
    }
    fn analytic(&self) -> Res<(f64, f64)> {
        if self.gap.is_some() || self.side.is_some() || self.cover.is_some() {
            return Err("E_UNSUPPORTED use level 3 for coupled, covered or coplanar".into());
        }
        let u = self.w / self.h;
        let r = self.t / self.h;
        if !(0.05..=20.).contains(&u) || r > 0.5 {
            return Err("E_UNSUPPORTED analytic w/h or t/h".into());
        }
        if let Some(k) = self.top {
            if (k - self.h).abs() > 1e-6 || self.t > 0. {
                return Err("E_UNSUPPORTED use level 3 for thick or offset stripline".into());
            }
            let x = u * 0.5;
            return Ok((
                30. * PI / self.er.sqrt() / (x - (0.35 - x).max(0.).powi(2) + 2. * 2f64.ln() / PI),
                self.er,
            ));
        }
        let du = if r == 0. {
            0.
        } else {
            r / PI * (1. + 4. * std::f64::consts::E / r * (6.517 * u).sqrt().tanh().powi(2)).ln()
        };
        let v = u + du * (1. + 1. / (self.er - 1.).sqrt().cosh()) / 2.;
        let a = 1.
            + ((v.powi(4) + (v / 52.).powi(2)) / (v.powi(4) + 0.432)).ln() / 49.
            + (1. + (v / 18.1).powi(3)).ln() / 18.7;
        let b = 0.564 * ((self.er - 0.9) / (self.er + 3.)).powf(0.053);
        let ee = (self.er + 1.) / 2. + (self.er - 1.) / 2. * (1. + 10. / v).powf(-a * b);
        let z = |x: f64| {
            let f = 6. + (2. * PI - 6.) * (-(30.666 / x).powf(0.7528)).exp();
            59.9585 * (f / x + (1. + 4. / x.powi(2)).sqrt()).ln()
        };
        Ok((z(v) / ee.sqrt(), ee * (z(u + du) / z(v)).powi(2)))
    }
    fn mode(&self, odd: bool, vacuum: bool) -> Res<(f64, Value)> {
        let left = self.gap.unwrap_or(0.) * 0.5;
        let right = left
            + if self.gap.is_some() {
                self.w
            } else {
                self.w / 2.
            };
        let side = right + self.side.unwrap_or(self.h * 14.);
        let top = self.h + self.t;
        let mut xk = vec![0., left, right, side];
        if self.side.is_some() {
            xk.push(side + self.h * 6.)
        }
        let xs = axis(xk, self.pitch);
        let lid = top + self.cover.unwrap_or(0.);
        let ys = axis(
            vec![0., self.h, top, lid, lid + self.top.unwrap_or(12. * self.h)],
            self.pitch,
        );
        let nx = xs.len();
        let ny = ys.len();
        let mut a = Grid::new(nx * ny);
        let eps = |y: f64| {
            if vacuum {
                1.
            } else if self.top.is_some() || y <= self.h {
                self.er
            } else if y <= lid {
                self.cover_er.unwrap_or(1.)
            } else {
                1.
            }
        };
        for (j, &y) in ys.iter().enumerate() {
            for (i, &x) in xs.iter().enumerate() {
                let n = j * nx + i;
                let metal = y >= self.h && y <= top;
                if j == 0
                    || self.top.is_some() && j == ny - 1
                    || odd && i == 0
                    || metal && self.side.is_some() && x >= side
                {
                    a.fix(n, 0.)?
                }
                if metal && x >= left && x <= right {
                    a.fix(n, 1.)?
                }
                if i > 0 && j > 0 {
                    let dx = x - xs[i - 1];
                    let dy = y - ys[j - 1];
                    let e = eps(y) * 0.5;
                    a.edge(n, n - 1, e * dy / dx);
                    a.edge(n - nx, n - nx - 1, e * dy / dx);
                    a.edge(n, n - nx, e * dx / dy);
                    a.edge(n - 1, n - nx - 1, e * dx / dy)
                }
            }
        }
        let s = a.solve(None, 1e-9, 3000)?;
        let sum = a
            .edges
            .iter()
            .map(|e| e.g * (s.x[e.a] - s.x[e.b]).powi(2))
            .sum::<f64>();
        let factor = if self.gap.is_some() { 1. } else { 2. };
        Ok((EPS * sum * factor, s.stats()))
    }
}
fn parameters(z: f64, ee: f64) -> Value {
    let vel = C / ee.sqrt();
    json!({"z_ohm":z,"effective_er":ee,"c_f_m":1./(vel*z),"l_h_m":z/vel,"velocity_m_s":vel,"delay_s_m":1./vel})
}
impl Lines {
    pub fn section(&mut self, q: &Value) -> V {
        let s = Section::read(q)?;
        let level = count(q, "level", 3, 3)?;
        let key = format!(
            "{level}:{:?}",
            [
                Some(s.w),
                Some(s.t),
                Some(s.h),
                s.top,
                Some(s.er),
                s.gap,
                s.side,
                s.cover,
                s.cover_er,
                Some(s.pitch)
            ]
        );
        if let Some(v) = self.memo.get(&key) {
            let mut r = v.clone();
            r["hit"] = json!(true);
            return Ok(r);
        }
        let mut r = json!({"level":level,"hit":false,"scope":"quasi-TEM, uniform section, perfect references, planar cover only when specified, no dispersion or roughness"});
        if level == 1 {
            let (z, e) = s.analytic()?;
            r["metrics"] = parameters(z, e);
            r["model"] = json!("Hammerstad-Jensen microstrip or thin centred stripline")
        } else if level == 3 {
            let mut stats = vec![];
            for odd in [false, true] {
                if odd && s.gap.is_none() {
                    continue;
                }
                let (c0, a) = s.mode(odd, true)?;
                let (c, b) = s.mode(odd, false)?;
                let z = 1. / (C * (c * c0).sqrt());
                let ee = c / c0;
                if !z.is_finite() || ee < 0.9999 || ee > s.er.max(s.cover_er.unwrap_or(1.)) + 1e-4 {
                    return Err("E_NUMERIC electrostatic energy".into());
                }
                stats.extend([a, b]);
                if s.gap.is_none() {
                    r["metrics"] = parameters(z, ee)
                } else {
                    r[if odd { "odd" } else { "even" }] = parameters(z, ee);
                }
            }
            if s.gap.is_some() {
                let (e, o) = (&r["even"], &r["odd"]);
                let z = pos(o, "z_ohm")?;
                r["metrics"] = json!({"odd_ohm":z,"even_ohm":pos(e,"z_ohm")?,"diff_ohm":2.*z,"common_ohm":pos(e,"z_ohm")?/2.,"cm_f_m":(pos(o,"c_f_m")?-pos(e,"c_f_m")?)/2.,"mutual_h_m":(pos(e,"l_h_m")?-pos(o,"l_h_m")?)/2.,"delay_s_m":o["delay_s_m"]});
            }
            r["mesh_um"] = json!(s.pitch);
            r["numeric"] = Value::Array(stats);
        } else {
            return Err(invalid("impedance level 1 or 3"));
        }
        if self.memo.len() >= 256 {
            self.memo.clear()
        }
        self.memo.insert(key, r.clone());
        Ok(r)
    }
}

// Nearest declared planes. Other signal layers are ignored, not made into planes.
pub(super) fn board_section(b: &Board, l: usize, w: i32) -> V {
    if !b.stack.signals.contains(&l) {
        return Err(invalid("signal layer"));
    }
    let stack = &b.stack;
    let n = stack.count();
    let plane = |&i: &usize| stack.copper[i - 1].plane.is_some();
    let mut refs = [(1..l).rev().find(plane), (l + 1..=n).find(plane)];
    if l == 1 {
        refs.swap(0, 1)
    }
    let r = refs[0].ok_or("E_UNSUPPORTED no declared plane, provide explicit section")?;
    let sep = |i: usize| {
        stack.distance(l, i) as f64
            - (stack.copper[l - 1].thickness + stack.copper[i - 1].thickness) as f64 / 2.
    };
    let mut hi = l.max(r);
    let mut lo = l.min(r);
    if let Some(k) = refs[1] {
        lo = lo.min(k);
        hi = hi.max(k)
    }
    let dies = &stack.dielectrics[lo - 1..hi - 1];
    let er = dies.iter().map(|d| d.thickness as f64).sum::<f64>()
        / dies
            .iter()
            .map(|d| 1000. * d.thickness as f64 / d.er_milli as f64)
            .sum::<f64>();
    let mut q = json!({"layer":l,"references":refs,"width_um":w,"height_um":sep(r),"er":er,"copper_um":stack.copper[l-1].thickness});
    if let Some(other) = refs[1] {
        q["upper_um"] = json!(sep(other))
    } else if l != 1 && l != n {
        return Err("E_UNSUPPORTED inner conductor needs two reference planes".into());
    }
    Ok(q)
}
impl Lines {
    pub fn query(&mut self, d: Option<&Design>, q: &Value) -> V {
        let mut options = vec![];
        if q.get("layers").is_some() || q.get("layer").is_some() {
            let b = &d.ok_or("E_MISSING board for layer")?.board;
            let layers = q["layers"]
                .as_array()
                .map_or_else(|| vec![&q["layer"]], |v| v.iter().collect());
            for l in layers {
                let k = l.as_u64().ok_or_else(|| invalid("layer"))? as usize;
                let net = q["net"].as_str().unwrap_or("");
                let mut x = board_section(b, k, 0)?;
                x["min_width_um"] = json!(b.width_on(net, k));
                x["width_um"] = q
                    .get("width_um")
                    .cloned()
                    .unwrap_or(json!(b.width_on(net, k)));
                x["min_gap_um"] = json!(b.gap_on(net, k));
                for key in [
                    "gap_um",
                    "coplanar_um",
                    "mesh_um",
                    "level",
                    "cover_um",
                    "cover_er",
                ] {
                    if let Some(v) = q.get(key) {
                        x[key] = v.clone()
                    }
                }
                options.push(x)
            }
        } else {
            options.push(q.clone())
        }
        let mut trials = vec![];
        for base in options {
            let widths = q["widths_um"]
                .as_array()
                .cloned()
                .unwrap_or_else(|| vec![base["width_um"].clone()]);
            let gaps = q["gaps_um"]
                .as_array()
                .cloned()
                .unwrap_or_else(|| vec![base["gap_um"].clone()]);
            if widths.len().saturating_mul(gaps.len()) + trials.len() > 128 {
                return Err("E_LIMIT section trials".into());
            }
            for w in widths {
                for g in &gaps {
                    let mut x = base.clone();
                    x["width_um"] = w.clone();
                    if !g.is_null() {
                        x["gap_um"] = g.clone()
                    }
                    if pos(&x, "width_um")?
                        < real(q, "min_width_um", 0.)?.max(real(&base, "min_width_um", 0.)?)
                    {
                        continue;
                    }
                    if !g.is_null()
                        && pos(&x, "gap_um")?
                            < real(q, "min_gap_um", 0.)?.max(real(&base, "min_gap_um", 0.)?)
                    {
                        continue;
                    }
                    let r = self.section(&x)?;
                    let key = if x.get("gap_um").is_some() {
                        "diff_ohm"
                    } else {
                        "z_ohm"
                    };
                    let z = pos(&r["metrics"], key)?;
                    let err = (z - real(q, "target_ohm", z)?).abs();
                    trials.push((err, x, r))
                }
            }
        }
        trials.sort_by(|a, b| a.0.total_cmp(&b.0));
        let (err, x, mut r) = trials
            .first()
            .cloned()
            .ok_or("E_QUERY no manufacturable trial")?;
        if q.get("target_ohm").is_some() {
            pos(q, "target_ohm")?;
            let fresh = Lines::default().section(&x)?;
            if fresh["metrics"] != r["metrics"] {
                return Err("E_INCONSISTENT section".into());
            }
            r["selection"] =
                json!({"section":x,"error_ohm":err,"trials":trials.len(),"forward_verified":true});
            if q.get("tolerance_ohm").is_some() && err > num(q, "tolerance_ohm")? {
                r["status"] = json!("fail")
            }
            if q["detail"] == true {
                r["trials"] = json!(
                    trials
                        .iter()
                        .map(|(e, c, v)| json!([c, e, v["metrics"]]))
                        .collect::<Vec<_>>()
                )
            }
        }
        if q.get("corners").is_some() {
            let mut seq = vec![];
            for patch in list(q, "corners", 32)? {
                let mut input = x.clone();
                for (k, v) in patch.as_object().ok_or("E_QUERY corner patch")? {
                    if !matches!(
                        k.as_str(),
                        "width_um"
                            | "height_um"
                            | "upper_um"
                            | "copper_um"
                            | "er"
                            | "gap_um"
                            | "cover_um"
                            | "cover_er"
                    ) {
                        return Err(invalid(k));
                    }
                    input[k] = v.clone()
                }
                seq.push(json!([patch, self.section(&input)?["metrics"]]))
            }
            r["corners"] = Value::Array(seq)
        }
        Ok(r)
    }
}
