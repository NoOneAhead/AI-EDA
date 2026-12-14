use super::*;
pub(super) struct Material {
    pub digest: String,
    pub data: Value,
    pub rho: f64,
    pub alpha: f64,
    pub temp: f64,
}
impl Material {
    pub fn load(q: &Value) -> Res<Self> {
        let dir = crate::catalog::root()?.join("materials");
        let id = if q.get("library").is_none() {
            "standard"
        } else {
            string(q, "library")?
        };
        if id.len() > 64
            || !id
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
        {
            return Err(invalid("library"));
        }
        let read = |ext: &str| {
            std::fs::read_to_string(dir.join(format!("{id}.{ext}")))
                .map_err(|_| format!("E_MISSING material {id}.{ext}"))
        };
        let text = read("json")?;
        let digest = hash(&text);
        if digest != read("sha256")?.trim() {
            return Err("E_DIGEST material".into());
        }
        let data: Value = serde_json::from_str(&text).map_err(|_| invalid("material library"))?;
        if data["format"] != 1 || !data["revision"].is_string() {
            return Err(invalid("material version"));
        }
        let temp = real(q, "temp_c", 20.)?;
        if !(-100.0..=250.).contains(&temp) {
            return Err(invalid("temp_c screening range"));
        }
        let mut m = Self {
            digest,
            data,
            rho: 0.,
            alpha: 0.,
            temp,
        };
        m.rho = m.at("copper", "rho", q)?;
        m.alpha = m.at("copper", "alpha", q)?;
        m.resistivity(temp)?;
        Ok(m)
    }
    pub fn resistivity(&self, t: f64) -> Res<f64> {
        positive(self.rho * (1. + self.alpha * (t - 20.)), "resistivity")
    }
    pub fn at(&self, id: &str, k: &str, q: &Value) -> Res<f64> {
        let rec = &self.data["materials"][id];
        string(rec, "source")?;
        if let Some(tab) = rec[k].get("table") {
            let axis = string(&rec[k], "axis")?;
            let x = match axis {
                "temp_c" => self.temp,
                "frequency_hz" => num(q, axis)?,
                _ => return Err(invalid("table axis")),
            };
            let mut prev: Option<(f64, f64)> = None;
            let mut found = None;
            for row in tab.as_array().ok_or("E_MODEL material table")? {
                let u = row[0].as_f64().ok_or("E_MODEL abscissa")?;
                let v = row[1].as_f64().ok_or("E_MODEL ordinate")?;
                if let Some((a, b)) = prev {
                    if u <= a {
                        return Err(invalid("table order"));
                    }
                    if (a..=u).contains(&x) {
                        found = Some(b + (v - b) * (x - a) / (u - a))
                    }
                }
                prev = Some((u, v))
            }
            return found.ok_or_else(|| invalid("material extrapolation"));
        }
        num(rec, k).map_err(|_| format!("E_MISSING material {id}.{k}"))
    }
    pub fn report(&self, q: &Value) -> V {
        let rho = self.resistivity(self.temp)?;
        let mut r = json!({"level":1,"metrics":{"rho_ohm_m":rho,"sigma_s_m":1./rho},"temp_c":self.temp,"scope":self.data["scope"],"revision":self.data["revision"]});
        if q.get("property").is_some() {
            r["value"] = json!(self.at(string(q, "material")?, string(q, "property")?, q)?)
        } else {
            r["library"] = self.data.clone()
        }
        Ok(r)
    }
}
pub(super) type Holes = BTreeMap<Pt, i32>;
pub(super) fn holes(d: &Design, n: &str) -> Holes {
    let mut h = Holes::new();
    for &idx in &d.board.nets[n] {
        let p = &d.board.pads[idx];
        if p.drill > 0 {
            h.insert(p.at, p.drill);
        }
    }
    if let Some(rt) = d.routes.get(n) {
        for &p in &rt.vias {
            h.insert(p, d.board.through().drill);
        }
    }
    h
}
pub(super) fn shapes(d: &Design, n: &str, l: usize) -> Vec<Shape> {
    let b = &d.board;
    let mut a = Vec::new();
    for &i in &b.nets[n] {
        let p = &b.pads[i];
        if overlaps(p.layers(), l) {
            a.push(p.shape())
        }
    }
    if let Some(rt) = d.routes.get(n) {
        a.extend(
            rt.copper(b, n)
                .filter_map(|(s, k)| overlaps(k, l).then_some(s)),
        )
    }
    for z in &d.regions {
        if z.spec.layer == l && z.spec.net == n {
            a.extend(&z.rects)
        }
    }
    if b.pour.as_ref().is_some_and(|(v, k)| v == n && *k == l) {
        a.extend(
            d.fill
                .iter()
                .map(|&(a, z)| Shape::stroke(a, z, b.rules.width)),
        )
    }
    a
}
pub(super) fn port<'a>(b: &'a Board, id: &str) -> Res<&'a Pad> {
    let p = b.pad(&b.electrical.resolve(id))?;
    if !b.nets.contains_key(&p.net) {
        return Err(format!("E_PIN unconnected {id}"));
    }
    Ok(p)
}
pub(super) fn describe(d: &Design, q: &Value, m: &Material) -> V {
    let b = &d.board;
    let s = &b.stack;
    let mut totals = Vec::new();
    for net in b.nets.keys() {
        if q.get("net").is_some() && string(q, "net")? != net {
            continue;
        }
        let mut layers = vec![];
        for l in 1..=s.count() {
            let items = shapes(d, net, l);
            if !items.is_empty() {
                let mut row = json!({"layer":l,"mid_z_um":s.distance(1,l),"objects":items.len()});
                if q["detail"] == true {
                    row["copper"] = json!(
                        items
                            .iter()
                            .map(|s| {
                                let (a, b) = s.ends();
                                json!([point(a), point(b), s.radius])
                            })
                            .collect::<Vec<_>>()
                    )
                }
                layers.push(row)
            }
        }
        totals.push(json!({"net":net,"layers":layers,"ports":b.nets[net].iter().map(|&i|{let p=&b.pads[i];json!([p.id,point(p.at),point(p.size),p.drill])}).collect::<Vec<_>>(),"holes":holes(d,net).iter().map(|(p,d)|json!([point(*p),d])).collect::<Vec<_>>() }))
    }
    if totals.is_empty() {
        return Err(invalid("net"));
    }
    let mut r = json!({"level":0,"scope":"Physical IR 1, um from L1 centre, z into stack, rectangles r=0 or swept disks, unknown body height","stack":s.report(),"size_um":point(b.size),"plating_um":q["plating_um"],"temperature_c":m.temp,"nets":totals.len(),"parts":b.parts.len()});
    if q["detail"] == true || q.get("net").is_some() {
        r["geometry"] = Value::Array(totals);
        r["bodies"] = json!(
            b.parts
                .iter()
                .map(|p| {
                    let k = crate::footprint::geometry(p).1;
                    json!([p.id, point(k.lo), point(k.hi), p.rot])
                })
                .collect::<Vec<_>>()
        )
    }
    Ok(r)
}
pub(super) fn barrel(length: f64, drill: f64, t: f64, rho: f64) -> f64 {
    rho * 1e6 * length / (PI * t * (t + drill))
}
