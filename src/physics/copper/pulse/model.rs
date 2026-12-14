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
    surface: Vec<[f64; 4]>,
}
impl Mos {
    pub fn load(row: &Value) -> Res<Self> {
        let m = select(row)?;
        let mut surface = vec![];
        if m.get("fit26").is_some() {
            for sample in list(&m["fit26"]["output"], "rows", 8)? {
                let [r, s, p]: [f64; 3] = serde_json::from_value(sample["parameters"].clone())
                    .map_err(|_| invalid("surface"))?;
                if !(0.5..=12.).contains(&p) {
                    return Err(invalid("shape"));
                }
                surface.push([
                    pos(sample, "vgs")?,
                    positive(r, "r")?,
                    positive(s, "sat")?,
                    p,
                ])
            }
            if surface.len() < 2 || surface.windows(2).any(|z| z[1][0] <= z[0][0]) {
                return Err(invalid("gate order"));
            }
        }
        let t = real(row, "temp_c", 25.)?;
        if !(25. ..=125.).contains(&t) {
            return Err(invalid("25..125 C dynamic interpolation"));
        }
        Ok(Self {
            surface,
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
        let mut id = limit * y;
        let mut gd = limit * (1. - y * y) / knee;
        if let Some(first) = self.surface.first()
            && g > first[0] - 0.45
        {
            let i = self
                .surface
                .partition_point(|row| row[0] < g)
                .clamp(1, self.surface.len() - 1);
            let a = self.surface[i - 1];
            let b = self.surface[i];
            let k = ((g - a[0]) / (b[0] - a[0])).clamp(0., 1.);
            let param = |j: usize| a[j] + (b[j] - a[j]) * k;
            let r = rd * param(1) / self.rd[0].at(g);
            let power = param(3);
            let u = (d.abs() / (r * param(2))).powf(power);
            let inv = 1. / (r * (1. + u).powf(1. / power));
            let f = ((g - first[0] + 0.45) / 0.45).clamp(0., 1.);
            let w = f * f * (3. - 2. * f);
            id += w * (d * inv - id);
            gd += w * (inv / (1. + u) - gd);
        }
        (id + d * 1e-10, gd + 1e-10)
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
    let m = select(q)?;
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
    if let Some(grid) = q.get("bias_v") {
        let grid = grid
            .as_array()
            .filter(|u| !u.is_empty() && u.len() <= 4096)
            .ok_or("E_GRID")?;
        let [gd, ds, gs] = caps(&m)?.map(Charge::new);
        let mut rows = vec![];
        for z in grid {
            let [d, g]: [f64; 2] =
                serde_json::from_value(z.clone()).map_err(|_| invalid("drain gate bias"))?;
            if d.abs() > 100. || g.abs() > 30. {
                return Err(invalid("bias range"));
            }
            let (a, r, x) = gd.get(d - g);
            let (b, s, y) = ds.get(d);
            let (c, t, u) = gs.get(g);
            rows.push(json!({"v":[d,g],"q_dgs_c":[a+b,c-a,-b-c],"energy_j":x+y+u,"jac_f":[[r+s,-r,-s],[-r,t+r,-t],[-s,-t,t+s]],"extrapolated":d<0.||d-g<0.||d>60.||g>10.||g<0.}))
        }
        let mut v = json!({"ok":true,"samples":rows.len(),"sha":m["digest"],"scope":"Conservative pair charge approximation to the bias surface. No independent multi-bias frequency or temperature characterization."});
        if q["detail"] == true {
            v["rows"] = json!(rows)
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

fn checked(group: &str, id: &str) -> V {
    if id.is_empty()
        || id.len() > 80
        || !id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_".contains(&b))
    {
        return Err(invalid("record name"));
    }
    let root = crate::catalog::root()?.join("power").join(group);
    let data = std::fs::read_to_string(root.join(format!("{id}.json")))
        .map_err(|_| format!("E_MISSING {group} {id}"))?;
    let digest = hash(&data);
    if std::fs::read_to_string(root.join(format!("{id}.sha256")))
        .unwrap_or_default()
        .trim()
        != digest
    {
        return Err(format!("E_DIGEST {group}"));
    }
    let mut v: Value = serde_json::from_str(&data).map_err(|_| invalid(group))?;
    if v["format"] != 1 {
        return Err(invalid(group));
    }
    v["digest"] = json!(digest);
    Ok(v)
}
pub(super) fn select(q: &Value) -> V {
    let id = string(q, "mpn")?;
    let mut m = record(id)?;
    let mode = if q["compact"].is_null() {
        "legacy"
    } else {
        string(q, "compact")?
    };
    if mode == "legacy" {
        return Ok(m);
    }
    if !matches!(mode, "graph" | "charge") {
        return Err(invalid("compact graph or charge"));
    }
    let a = checked("dynamic26", id)?;
    if a["mpn"] != id || a["base_sha"] != m["digest"] || a["pdf_sha256"] != m["pdf_sha256"] {
        return Err("E_CONFLICT dynamic parent".into());
    }
    let pkg = checked("package26", string(&a, "package")?)?;
    if pkg["package"] != a["package"] {
        return Err("E_CONFLICT package".into());
    }
    m["curves"]["coss"]["fit"] = a["coss"][mode].clone();
    m["digest"] = json!(hash(&json!([a["digest"], pkg["digest"], mode]).to_string()));
    m["fit26"] = a;
    m["package_ir"] = pkg;
    Ok(m)
}
pub(super) fn package(q: &Value, m: &Value) -> V {
    if q.get("package_corner").is_none() {
        if m.get("fit26").is_some() && q["package"]["extra_ohm"].as_f64() != Some(0.) {
            return Err(invalid("Rds already includes package DC"));
        }
        return Ok(q["package"].clone());
    }
    let corner = q["package_corner"]
        .as_u64()
        .filter(|k| *k < 3)
        .ok_or("E_PACKAGE corner")? as usize;
    let mut p = json!({});
    for name in ["source_h", "extra_power_h", "gate_h", "extra_ohm"] {
        p[name] = m["package_ir"]["scenario"][name][corner].clone();
        rf::nonnegative(&p, name)?;
    }
    Ok(p)
}
pub(super) fn audit(q: &Value) -> V {
    let mut a = q.clone();
    if a.get("compact").is_none() {
        a["compact"] = json!("graph")
    }
    let m = select(&a)?;
    if m.get("fit26").is_none() {
        return Err(invalid("model audit"));
    }
    Ok(
        json!({"ok":true,"sha":m["digest"],"source":m["source"],"package":if q["detail"]==true{&m["package_ir"]}else{&m["package_ir"]["package"]},"audit":m["fit26"]["audit"],"recovery":m["fit26"]["recovery"],"missing":m["gaps"],"qualified":false}),
    )
}
