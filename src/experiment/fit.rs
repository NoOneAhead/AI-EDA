//! Small bounded least-squares models. Uncertainty is conditional on supplied independent sigmas.
use super::*;
use std::f64::consts::TAU;
type Pair = [f64; 2];
struct Sample {
    x: f64,
    y: f64,
    sigma: f64,
    drive: f64,
}
fn predict(model: &str, t: &Sample, [a, b]: Pair) -> f64 {
    let x = t.x;
    match model {
        "line" => x * a + b,
        "offset" => x + a * t.drive,
        "reference" => x + a,
        "ohm" | "path" | "gain" | "dcr" => x * a,
        "capacitance" => t.drive * (1. - (-x / a).exp()),
        "esr" => a.hypot(1. / (TAU * x * t.drive)),
        "pole" => a / (1. + (x / b).powi(2)).sqrt(),
        "thermal" => t.drive * a * (1. - (-x / b).exp()),
        "parallel" => x * a * b / (a + b),
        _ => unreachable!(),
    }
}
fn residual(m: &str, r: &Sample, p: Pair) -> f64 {
    // Evaluate tiny offsets around large common-mode signals without rounding x + offset.
    let delta = match m {
        "offset" => p[0].mul_add(r.drive, r.x - r.y),
        "reference" => (r.x - r.y) + p[0],
        "line" => p[0].mul_add(r.x, p[1] - r.y),
        "ohm" | "path" | "gain" | "dcr" => p[0].mul_add(r.x, -r.y),
        _ => predict(m, r, p) - r.y,
    };
    delta / r.sigma
}
fn loss(r: f64, k: f64) -> f64 {
    if r.abs() > k {
        k * (2. * r.abs() - k)
    } else {
        r * r
    }
}
fn errors(m: &str, set: &[Sample], p: Pair) -> Value {
    let mut mae = 0.;
    let mut mse = 0.;
    let mut z = 0.;
    for r in set {
        let e = residual(m, r, p) * r.sigma;
        mae += e.abs();
        mse += e * e;
        z += (e / r.sigma).powi(2)
    }
    let n = set.len() as f64;
    json!({"n":n,"mae":mae/n,"rmse":(mse/n).sqrt(),"normalized_rmse":(z/n).sqrt()})
}
struct System {
    aa: f64,
    ab: f64,
    bb: f64,
    ax: f64,
    bx: f64,
    cost: f64,
}
struct Problem<'a> {
    m: &'a str,
    dim: usize,
    lo: Pair,
    hi: Pair,
    scale: Pair,
    huber: f64,
    train: Vec<Sample>,
    hold: Vec<Sample>,
}
impl Problem<'_> {
    fn evaluate(&self, p: Pair) -> Res<System> {
        let mut w = System {
            aa: 0.,
            ab: 0.,
            bb: if self.dim == 2 { 0. } else { 1. },
            ax: 0.,
            bx: 0.,
            cost: 0.,
        };
        for t in &self.train {
            let e = residual(self.m, t, p);
            let weight = if e.abs() > self.huber {
                self.huber / e.abs()
            } else {
                1.
            };
            let mut j = [0.; 2];
            for k in 0..self.dim {
                let exact = match self.m {
                    "line" => Some([t.x, 1.][k]),
                    "ohm" | "path" | "gain" | "dcr" => Some(t.x),
                    "offset" => Some(t.drive),
                    "reference" => Some(1.),
                    _ => None,
                };
                if let Some(d) = exact {
                    j[k] = d * self.scale[k] / t.sigma;
                    continue;
                }
                let delta = self.scale[k] * 1e-6;
                let mut u = p;
                let mut v = p;
                u[k] = (p[k] + delta).min(self.hi[k]);
                v[k] = (p[k] - delta).max(self.lo[k]);
                j[k] = (predict(self.m, t, u) - predict(self.m, t, v)) / (u[k] - v[k])
                    * self.scale[k]
                    / t.sigma
            }
            w.aa += weight * j[0] * j[0];
            w.ab += weight * j[0] * j[1];
            w.bb += weight * j[1] * j[1];
            w.ax -= weight * e * j[0];
            w.bx -= weight * e * j[1];
            w.cost += loss(e, self.huber)
        }
        check(
            [w.aa, w.ab, w.bb, w.ax, w.bx, w.cost]
                .iter()
                .all(|x| x.is_finite()),
            "nonfinite normal matrix",
        )?;
        Ok(w)
    }
    fn solve(&self, mut p: Pair) -> Res<Value> {
        let mut w = self.evaluate(p)?;
        let before = errors(self.m, &self.hold, p);
        let mut lambda = 1e-5;
        let mut status = "unconverged";
        let mut iter = 0;
        for i in 1..=80 {
            iter = i;
            // First-order stationarity in units of the local (whitened) column norm.
            if w.aa > 0.
                && w.bb > 0.
                && (w.ax.abs() / w.aa.sqrt()).max(w.bx.abs() / w.bb.sqrt()) < 1e-7
            {
                status = "candidate";
                break;
            }
            let aa = w.aa * (1. + lambda);
            let bb = w.bb * (1. + lambda);
            let det = aa * bb - w.ab * w.ab;
            if det <= 0. || !det.is_finite() {
                break;
            }
            let step = [
                (bb * w.ax - w.ab * w.bx) / det,
                (aa * w.bx - w.ab * w.ax) / det,
            ];
            let mut trial = p;
            let mut movement = 0f64;
            for k in 0..self.dim {
                trial[k] = (p[k] + self.scale[k] * step[k]).clamp(self.lo[k], self.hi[k]);
                movement = movement.max(((trial[k] - p[k]) / self.scale[k]).abs())
            }
            let next = self.evaluate(trial)?;
            if movement < 1e-10 && lambda < 1. && (next.cost - w.cost).abs() <= 1e-9 * (1. + w.cost)
            {
                status = "candidate";
                break;
            }
            if next.cost <= w.cost + 1e-12 {
                p = trial;
                w = next;
                if movement < 1e-10 && lambda < 1. {
                    status = "candidate";
                    break;
                }
                lambda = (lambda * 0.2).max(1e-12)
            } else {
                lambda *= 10.
            }
        }
        let det = w.aa * w.bb - w.ab * w.ab;
        let corr = -w.ab / (w.aa.sqrt() * w.bb.sqrt());
        let identifiable = det.is_finite() && det > 0. && corr.abs() < 0.9999;
        let mut ci = vec![];
        if identifiable {
            for k in 0..self.dim {
                let half = 1.96 * self.scale[k] * ([w.bb, w.aa][k] / det).sqrt();
                ci.push([p[k] - half, p[k] + half]);
                if half >= self.scale[k] || p[k] == self.lo[k] || p[k] == self.hi[k] {
                    status = "weak_or_boundary"
                }
            }
        } else {
            status = "unidentifiable"
        }
        let train = errors(self.m, &self.train, p);
        let after = errors(self.m, &self.hold, p);
        if status == "candidate" {
            status = if num(&after["normalized_rmse"])? <= 3.
                && num(&train["normalized_rmse"])? <= 3.
                && num(&after["rmse"])? <= num(&before["rmse"])? + 1e-14
            {
                "holdout_pass"
            } else {
                "rejected"
            }
        }
        Ok(
            json!({"status":status,"parameters":p[..self.dim],"iterations":iter,"correlation":(self.dim>1).then_some(corr),"ci95_linearized":ci,"scaled_sensitivity":[w.aa.sqrt(),if self.dim>1{w.bb.sqrt()}else{0.}],"train":train,"holdout_before":before,"holdout_after":after,"next":if identifiable{"replicate on a separate sample"}else{"vary excitation or measure one parameter independently"}}),
        )
    }
}
fn board(q: &Value, out: &mut Value) -> Res<()> {
    let d = project::bind(q)?;
    check(
        q["model"] == "pole"
            && q["scope"] == "sample"
            && d.project["input"]["requirements"]["stress"] == "reference_box",
        "overlay limited to sample, buffered LP with stress contract",
    )?;
    let gain = num(&out["parameters"][0])?;
    let fc = positive(&out["parameters"][1])?;
    let ir = &d.ir;
    let rf = project::value(ir, "R4", "Ohm")?;
    let rin = -rf / gain - project::value(ir, "SourceR", "Ohm")?;
    let cf = 1. / (TAU * rf * fc);
    let mut overlay = ir.clone();
    out["provenance"] = d.origin();
    out["eir"] = json!({"R3":rin,"C6":cf});
    out["conversion"] =
        json!("effective inverting single pole conditional on fixed R4 and source resistance");
    for (k, unit, y) in [("R3", "Ohm", rin), ("C6", "F", cf)] {
        let nominal = project::value(ir, k, unit)?;
        let part = project::part(ir, k)?;
        if (y / nominal - 1.).abs() > positive(&part["tolerance"])? {
            out["status"] = json!("assembly_review");
            return Ok(());
        }
        for p in overlay["parts"]
            .as_array_mut()
            .ok_or("E_LAB missing parts")?
        {
            if p["id"] == k {
                p["value"] = json!(y)
            }
        }
    }
    out["nominal"] = crate::design::bridge::laboratory(&d.project, d.ir.clone())?;
    out["recheck"] = crate::design::bridge::laboratory(&d.project, overlay)
        .unwrap_or_else(|e| json!({"ok":false,"error":e}));
    out["status"] = json!(
        if out["nominal"]["ok"] == true && out["recheck"]["ok"] == true {
            "validated"
        } else {
            "rejected"
        }
    );
    out["kind"] = json!("overlay");
    Ok(())
}
pub(super) fn run(q: &Value) -> Res<Value> {
    if q["op"] == "validate" {
        let (key, r) = record(local(&q["record"])?)?;
        check(matches!(s(&r["kind"]), "overlay" | "fit"), "fit record")?;
        let mut input = object(&r["request"])?;
        input["op"] = json!("calibrate");
        input["view"] = json!("full");
        let fresh = run(&input)?;
        let close = list(&fresh["parameters"]).len() == list(&r["parameters"]).len()
            && list(&fresh["parameters"])
                .iter()
                .zip(list(&r["parameters"]))
                .all(|(a, b)| {
                    a.as_f64()
                        .zip(b.as_f64())
                        .is_some_and(|(a, b)| (a - b).abs() <= 1e-9 * b.abs().max(1e-18))
                });
        check(
            close
                && fresh["status"] == r["status"]
                && fresh["provenance"]["dut"] == r["provenance"]["dut"],
            "calibration replay mismatch",
        )?;
        return Ok(
            json!({"status":fresh["status"],"record":key,"parameters":fresh["parameters"],"holdout":fresh["holdout_after"],"validation_scope":fresh["validation_scope"],"evidence_source":fresh["evidence_source"],"reproduced":true}),
        );
    }
    let m = text(&q["model"])?;
    let dim = match m {
        "line" | "thermal" | "pole" | "parallel" => 2,
        "ohm" | "gain" | "dcr" | "path" | "offset" | "reference" | "capacitance" | "esr" => 1,
        _ => return Err(err("unsupported fit model")),
    };
    let mut problem = Problem {
        m,
        dim,
        lo: [0.; 2],
        hi: [0.; 2],
        scale: [0.; 2],
        huber: n(q, "huber", f64::INFINITY)?,
        train: vec![],
        hold: vec![],
    };
    check(
        problem.huber > 0. && list(&q["bounds"]).len() == dim && list(&q["initial"]).len() == dim,
        "bounds, initial and loss",
    )?;
    let mut init = [0.; 2];
    for (k, x) in init.iter_mut().enumerate().take(dim) {
        let a = num(&q["bounds"][k][0])?;
        let b = num(&q["bounds"][k][1])?;
        *x = num(&q["initial"][k])?;
        check(
            a < b
                && *x >= a
                && *x <= b
                && (a > 0.
                    || matches!(m, "line" | "gain" | "offset" | "reference")
                    || m == "pole" && k == 0),
            "parameter bounds",
        )?;
        problem.lo[k] = a;
        problem.hi[k] = b;
        problem.scale[k] = b - a
    }
    let axis = text(&q["split"])?;
    check(
        matches!(axis, "serial" | "lot" | "temp_c" | "load" | "band" | "run"),
        "holdout axis",
    )?;
    let mut ids = BTreeSet::new();
    let mut groups = BTreeMap::new();
    for r in list(&q["samples"]) {
        let id = text(&r["id"])?;
        let group = &r[axis];
        let test = r["set"] == "holdout";
        check(
            ids.insert(id)
                && !group.is_null()
                && (test || r["set"] == "train")
                && groups
                    .insert(group.to_string(), test)
                    .is_none_or(|old| old == test),
            "duplicate observation, missing group or split leakage",
        )?;
        let t = Sample {
            x: num(&r["x"])?,
            y: num(&r["y"])?,
            sigma: positive(&r["sigma"])?,
            drive: n(r, "drive", 1.)?,
        };
        check(
            !matches!(m, "thermal" | "pole" | "capacitance" | "esr")
                || t.x >= 0. && t.drive > 0. && (m != "esr" || t.x > 0.),
            "model domain",
        )?;
        if test {
            problem.hold.push(t)
        } else {
            problem.train.push(t)
        }
    }
    check(
        problem.train.len() > dim && problem.hold.len() >= dim,
        "insufficient independent rows",
    )?;
    let mut r = problem.solve(init)?;
    r["kind"] = json!("fit");
    r["model"] = json!(m);
    r["bounds"] = q["bounds"].clone();
    r["provenance"] = json!({"samples":hash(&q["samples"]),"split":axis,"groups":groups});
    r["validation_scope"] = json!(
        "conditional on supplied data and model; no library update, level promotion or proof of cause"
    );
    r["uncertainty"] =
        json!("local inverse information, independent declared sigmas; robust CI heuristic");
    r["evidence_source"] = json!(match s(&q["evidence_source"]) {
        "synthetic" => "synthetic",
        "synthetic_fault" => "synthetic_fault",
        _ => "manual_input",
    });
    if q.get("dut").is_some() && r["status"] == "holdout_pass" {
        board(q, &mut r)?
    }
    let mut input = q.clone();
    input.as_object_mut().unwrap().remove("out");
    r["request"] = input;
    save(q, &mut r)?;
    Ok(compact(
        r,
        q,
        &["nominal", "recheck", "request", "provenance"],
    ))
}
