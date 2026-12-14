use super::*;
use net::{Charge, Curve};
pub(super) fn record(id: &str) -> V {
    if id.is_empty()
        || id.len() > 80
        || !id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-_".contains(&c))
    {
        return Err(invalid("mpn"));
    }
    let dir = crate::catalog::root()?.join("power/dynamic25");
    let s = std::fs::read_to_string(dir.join(format!("{id}.json")))
        .map_err(|_| "E_MISSING dynamic model")?;
    let digest = hash(&s);
    if std::fs::read_to_string(dir.join(format!("{id}.sha256")))
        .unwrap_or_default()
        .trim()
        != digest
    {
        return Err("E_DIGEST dynamic model".into());
    }
    let mut m: Value = serde_json::from_str(&s).map_err(|_| invalid("dynamic JSON"))?;
    if m["mpn"] != id || m["family"] != "si-n-reduced-1" || m["format"] != 1 {
        return Err(invalid("model identity"));
    }
    for k in ["revision", "source", "pdf_sha256"] {
        string(&m, k)?;
    }
    m["digest"] = json!(digest);
    Ok(m)
}
fn curve(m: &Value, id: &str) -> Res<Curve> {
    Curve::read(&m["curves"][id]["fit"], false)
}
pub(super) struct Mos {
    sat: [Curve; 2],
    rd: [Curve; 2],
    t: f64,
    scale: f64,
}
impl Mos {
    pub fn load(row: &Value) -> Res<Self> {
        let m = record(string(row, "mpn")?)?;
        let t = real(row, "temp_c", 25.)?;
        if !(25. ..=125.).contains(&t) {
            return Err(invalid("25..125 C dynamic interpolation"));
        }
        Ok(Self {
            sat: [curve(&m, "id25")?, curve(&m, "id125")?],
            rd: [curve(&m, "r25")?, curve(&m, "r125")?],
            t: (t - 25.) / 100.,
            scale: positive(real(row, "r_scale", 1.)?, "r_scale")?,
        })
    }
    fn law(&self, d: f64, g: f64) -> (f64, f64) {
        let interpolate = |a: &[Curve; 2]| a[0].at(g) * (1. - self.t) + a[1].at(g) * self.t;
        let limit = interpolate(&self.sat).max(0.);
        let rd = interpolate(&self.rd) * 1e-3 * self.scale;
        let knee = (rd * limit).hypot(0.06);
        let y = (d / knee).tanh();
        (limit * y + d * 1e-10, limit * (1. - y * y) / knee + 1e-10)
    }
    pub fn current(&self, d: f64, g: f64) -> (f64, f64, f64) {
        let (i, gd) = self.law(d, g);
        (
            i,
            gd,
            (self.law(d, g + 1e-6).0 - self.law(d, g - 1e-6).0) / 2e-6,
        )
    }
}
// The external drain-to-gate voltage is the independent variable for Cgd.
// Qg is not another charge source. Only the low-Vgs pre-Miller slope is used.
pub(super) fn caps(m: &Value) -> Res<[Curve; 3]> {
    let gd = curve(m, "crss")?;
    let oss = curve(m, "coss")?;
    let scale = |a: &Curve, b: Option<&Curve>| -> Res<Curve> {
        let mut x: Vec<f64> = a.0.iter().map(|p| p[0]).collect();
        if let Some(b) = b {
            x.extend(b.0.iter().map(|p| p[0]));
            x.sort_by(f64::total_cmp);
            x.dedup()
        }
        let mut out = vec![];
        for v in x {
            out.push([
                v,
                positive(
                    (a.at(v) - b.map_or(0., |b| b.at(v))) * 1e-12,
                    "positive capacitance",
                )?,
            ])
        }
        Ok(Curve(out))
    };
    let cgd = scale(&gd, None)?;
    let cds = scale(&oss, Some(&gd))?;
    let q = curve(m, "gate")?;
    let mut gs = vec![];
    for r in q.0.windows(2) {
        let [a, x] = r[0];
        let [b, y] = r[1];
        if y > 2.4 || y - x < 0.05 {
            continue;
        }
        let c = (b - a) * 1e-9 / (y - x) - cgd.at(30.);
        if c > 0. {
            gs.push([(x + y) / 2., c])
        }
    }
    let c0 = positive(curve(m, "ciss")?.at(30.) * 1e-12 - cgd.at(30.), "cgs")?;
    gs.push([3., c0]);
    if gs.len() == 1 {
        gs.insert(0, [0., c0]);
    }
    Ok([cgd, cds, Curve(gs)])
}
pub(super) fn query(q: &Value) -> V {
    let m = record(string(q, "mpn")?)?;
    if q["op"] == "dynamic_curve" {
        let name = string(q, "curve")?;
        let a = curve(&m, name)?;
        let x = num(q, "x")?;
        let inside = x >= a.0[0][0] && x <= a.0.last().unwrap()[0];
        let mut v = json!({"ok":true,"inside":inside,"y":inside.then(||a.at(x)),"units":m["curves"][name]["units"],"sha":m["digest"]});
        if q["detail"] == true {
            v["data"] = m["curves"][name].clone()
        }
        return Ok(v);
    }
    let dc = Mos::load(q)?;
    let d = real(q, "vds", 30.)?;
    let g = real(q, "vgs", 0.)?;
    let (id, gd, gm) = dc.current(d, g);
    let [a, b, c] = caps(&m)?;
    let (q1, _, e1) = Charge::new(a.clone()).get(d);
    let (q2, _, e2) = Charge::new(b.clone()).get(d);
    let mut v = json!({"ok":true,"mpn":m["mpn"],"sha":m["digest"],"source":m["source"],"revision":m["revision"],"typical":m["table"],"gaps":m["gaps"],"channel_a":id,"gd_s":gd,"gm_s":gm,"vth_v":curve(&m,"vth")?.at(real(q,"temp_c",25.)?),"cgd_f":a.at(d-g),"cds_f":b.at(d),"cgs_f":c.at(g),"qoss_vgs0_c":q1+q2,"eoss_vgs0_j":e1+e2,"end_hold":d-g<0.||d>60.||g>10.});
    if q["detail"] == true {
        v["record"] = m
    }
    Ok(v)
}
