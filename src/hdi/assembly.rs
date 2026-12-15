//! Generate a package, schematic terminals and a PCB binding from the same
//! ordinal pin assignment. Missing pins are errors, not implicit NCs.
use super::*;
#[derive(Deserialize)]
pub(super) struct Record {
    pub package: String,
    pub origin: String,
    pub source: String,
    pub functions: Vec<String>,
    roles: Vec<String>,
    pub pads_um: Vec<[i32; 4]>,
    pub npth_um: Vec<[i32; 3]>,
    pub body_um: [i32; 2],
    height_um: i32,
    #[serde(alias = "mask_clearance_um")]
    mask_clearance_min_um: Option<i32>,
    mask_clearance_max_um: Option<i32>,
    ep: Option<Exposed>,
    pub parameters: Value,
    pub limits: Value,
}
#[derive(Deserialize)]
struct Exposed {
    pin: usize,
    mask_clearance_min_um: i32,
    paste_square_um: i32,
    paste_pitch_um: i32,
    paste_array: [usize; 2],
}
#[derive(Deserialize)]
pub(super) struct Book {
    schema: String,
    units: String,
    pub parts: Map<String, Record>,
    pub interfaces: Value,
}
impl Book {
    pub fn read(name: &str, schema: &str) -> Res<Self> {
        let dir = crate::catalog::root()?.join(name);
        let s = fs::read_to_string(dir.join("parts.json")).map_err(|e| format!("E_BOOK {e}"))?;
        require(
            fs::read_to_string(dir.join("parts.sha256"))
                .unwrap_or_default()
                .trim()
                == hash(&s),
            "parts digest",
        )?;
        let b: Self = serde_json::from_str(&s).map_err(|e| format!("E_BOOK {e}"))?;
        require(b.schema == schema && b.units == "um", "parts schema")?;
        for a in b.parts.values() {
            require(
                !a.pads_um.is_empty()
                    && a.pads_um.len() == a.roles.len()
                    && a.functions.len() == a.roles.len()
                    && a.pads_um.iter().all(|&[x, y, w, h]| {
                        x.abs_diff(0) < 100000 && y.abs_diff(0) < 100000 && between(w) && between(h)
                    })
                    && a.npth_um.iter().all(|&[x, y, d]| {
                        x.abs_diff(0) < 100000 && y.abs_diff(0) < 100000 && between(d)
                    })
                    && a.body_um.into_iter().all(between)
                    && (0..=500).contains(&a.mask())
                    && a.mask_clearance_max_um.is_none_or(|max| a.mask() <= max)
                    && a.ep.as_ref().is_none_or(|ep| {
                        ep.paste_array == [2, 2]
                            && between(ep.paste_pitch_um)
                            && between(ep.paste_square_um)
                            && (1..=a.roles.len()).contains(&ep.pin)
                    }),
                "part shape or ordinal",
            )?;
        }
        Ok(b)
    }
    pub fn get(&self, mpn: &str) -> Res<&Record> {
        self.parts.get(mpn).ok_or_else(|| format!("E_BOOK {mpn}"))
    }
    pub fn passive(&self, key: &str, value: &Value, min_v: f64) -> Res<&str> {
        self.parts
            .iter()
            .filter(|(_, a)| {
                value.is_number()
                    && a.parameters[key] == *value
                    && a.limits["rated_v"].as_f64().is_some_and(|v| v >= min_v)
            })
            .min_by_key(|(_, a)| a.body_um[0] * a.body_um[1])
            .map(|(k, _)| k.as_str())
            .ok_or_else(|| format!("E_BOOK no {key} {value} for {min_v} V"))
    }
}
impl Record {
    fn mask(&self) -> i32 {
        self.ep
            .as_ref()
            .map(|e| e.mask_clearance_min_um)
            .or(self.mask_clearance_min_um)
            .unwrap_or(30)
    }
    /// Local process exclusions before placement, same rectangular envelope as CAM.
    pub fn screen(&self, gap: i32, web: i32, drill: i32) -> Res<()> {
        let mut pads = vec![];
        let m = 2 * self.mask();
        for &[x, y, w, h] in &self.pads_um {
            let p = Shape::rect(Pt(x, y), Pt(w, h));
            let open = Shape::rect(Pt(x, y), Pt(w + m, h + m));
            for &(old, mask) in &pads {
                require(!p.too_close(old, gap), "copper gap")?;
                require(!open.too_close(mask, web), "mask web")?;
            }
            for &[a, b, d] in &self.npth_um {
                require(
                    !p.too_close(Shape::circle(Pt(a, b), d), drill),
                    "NPTH copper",
                )?;
            }
            pads.push((p, open));
        }
        Ok(())
    }
}
#[derive(Default)]
pub(super) struct Assignment(Map<usize, String>);
impl Assignment {
    pub fn pin(&mut self, i: usize, n: &str) -> Res<()> {
        require(
            i > 0 && self.0.insert(i, n.into()).is_none(),
            "zero or duplicate pin",
        )
    }
    pub fn group(&mut self, list: &[usize], n: &str) -> Res<()> {
        for &i in list {
            self.pin(i, n)?
        }
        Ok(())
    }
    pub fn ordered(list: &[&str]) -> Self {
        Self(
            list.iter()
                .enumerate()
                .map(|(i, n)| (i + 1, n.to_string()))
                .collect(),
        )
    }
}
#[derive(Default)]
pub(super) struct Assembly {
    pub parts: Vec<Value>,
    pub nets: Map<String, Vec<String>>,
    pub bom: Map<String, String>,
    pub nc: Vec<String>,
    pub mounts: Vec<Value>,
}
impl Assembly {
    pub fn add(&mut self, book: &Book, id: &str, mpn: &str, pins: Assignment) -> Res<()> {
        let a = book.get(mpn)?;
        require(
            !self.bom.contains_key(id) && a.roles.len() == pins.0.len(),
            "duplicate part or incomplete mapping",
        )?;
        let mut sites = vec![];
        let mut lands = json!({});
        let mut bind = json!({});
        for (i, &[x, y, w, h]) in a.pads_um.iter().enumerate() {
            let net = pins.0.get(&(i + 1)).ok_or("E_BOOK missing pin")?;
            let label = (i + 1).to_string();
            let term = format!("{id}.{label}");
            let role = a.roles[i].as_str();
            let r = if net.is_empty() {
                self.nc.push(term);
                if role == "nc" { "nc" } else { "unused" }
            } else {
                require(role != "nc", "mandatory NC connected")?;
                self.nets.entry(net.clone()).or_default().push(term);
                bind[&label] = json!(net);
                match role {
                    "ground" => "source",
                    "ground_in" => "ground",
                    "io" => "signal",
                    "power_in" => "power",
                    s if s.starts_with("source(") => "source",
                    _ => role,
                }
            };
            let m = 2 * a.mask();
            let mut land = json!({"rect":true,"size":[w,h],"paste":[w,h],"mask":[w+m,h+m]});
            if let Some(ep) = a.ep.as_ref().filter(|e| e.pin == i + 1) {
                let delta = ep.paste_pitch_um / 2;
                land["paste"] = json!([ep.paste_square_um, ep.paste_square_um]);
                land["paste_offsets"] = json!([
                    [-delta, -delta],
                    [-delta, delta],
                    [delta, -delta],
                    [delta, delta]
                ]);
            }
            lands[&label] = land;
            sites.push(json!([label, a.functions[i], r, [x, y], label]));
        }
        let mut p = json!({"kind":a.package,"body":a.body_um,"height":a.height_um,"tolerance":50,"court":200,
            "source":{"ref":a.source},"sites":sites,"lands":lands});
        match a.origin.as_str() {
            "pcb_edge_center" => p["body_offset"] = json!([0, a.body_um[1] / 2]),
            "center" => (),
            _ => return Err("E_BOOK origin".into()),
        }
        for &[x, y, d] in &a.npth_um {
            self.mounts.push(json!([id, [x, y], d]));
        }
        self.bom.insert(id.into(), mpn.into());
        self.parts
            .push(json!({"id":id,"mpn":mpn,"bind":bind,"package":p}));
        Ok(())
    }
}
