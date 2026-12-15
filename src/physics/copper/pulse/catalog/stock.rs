//! Passive-only review. The Component IR projections keep their original capability grades.
use super::*;
use serde::{Deserialize, Serialize};

#[derive(Clone, Deserialize, Serialize)]
pub(super) struct Sku {
    pub profile: String,
    pub mpn: String,
    pub value: f64,
    pub tolerance_pct: f64,
    pub rated_v: f64,
    pub rated_w: Option<f64>,
    pub dielectric: Option<String>,
    source: String,
    order_evidence: Option<String>,
    index: Option<Value>,
}
impl Sku {
    pub fn blocked_projection(&self) -> bool {
        self.index
            .as_ref()
            .is_some_and(|i| i["layout"] == "blocked" || i["synthesis"] == "blocked")
    }
    pub fn lower(&self) -> f64 {
        self.value * (1. - self.tolerance_pct / 100.)
    }
    pub fn upper(&self) -> f64 {
        self.value * (1. + self.tolerance_pct / 100.)
    }
    pub fn resistor(&self) -> bool {
        self.rated_w.is_some()
    }
}
#[derive(Deserialize, Serialize)]
pub(super) struct Profile {
    pub package: String,
    pub kind: String,
    manufacturer: String,
    pub geometry: String,
    source: String,
    basis: String,
    index_family: Option<String>,
}
#[derive(Deserialize)]
pub(super) struct Store {
    schema: u32,
    pub profiles: BTreeMap<String, Profile>,
    devices: Vec<Sku>,
    #[serde(skip)]
    pub digest: String,
    #[serde(skip)]
    cache: BTreeMap<(String, u64), Vec<Sku>>,
}
fn component(q: Value) -> V {
    crate::components::query(&q).ok_or_else(|| invalid("component op"))?
}
pub(super) fn same(a: f64, b: f64) -> bool {
    (a - b).abs() <= a.abs() * 1e-12
}
fn check_sku(s: &Sku, g: &Profile) -> Res<()> {
    crate::lang::quoted(&format!("\"{}\"", s.mpn))?;
    if !s.source.starts_with("https://")
        || s.value <= 0.
        || s.rated_v <= 0.
        || !(0.0..100.).contains(&s.tolerance_pct)
        || s.resistor() != (g.kind == "R")
        || s.rated_w.is_some_and(|p| p <= 0.)
        || (!s.resistor() && s.dielectric.is_none())
    {
        return Err(invalid("passive record"));
    }
    Ok(())
}
impl Store {
    pub fn open() -> Res<Self> {
        let path = crate::catalog::root()?.join("selection/passives.json");
        let err = |e| format!("E_LIBRARY selection {e}");
        if std::fs::metadata(&path).map_err(err)?.len() > 1_048_576 {
            return Err(invalid("selection size"));
        }
        let text = std::fs::read_to_string(&path).map_err(err)?;
        let digest = hash(&text);
        if digest
            != std::fs::read_to_string(path.with_extension("sha256"))
                .map_err(err)?
                .trim()
        {
            return Err("E_DIGEST selection".into());
        }
        let mut s: Self =
            serde_json::from_str(&text).map_err(|e| format!("E_LIBRARY selection {e}"))?;
        if s.schema != 1 {
            return Err(invalid("selection schema"));
        }
        for (id, g) in &s.profiles {
            crate::lang::ident(id)?;
            crate::lang::ident(&g.package)?;
            if !g.source.starts_with("https://")
                || g.manufacturer.is_empty()
                || g.basis.is_empty()
                || !matches!(g.kind.as_str(), "R" | "C")
                || !g.geometry.starts_with("chip(")
                || crate::footprint::Pattern::parse(&g.geometry)?.count() != 2
            {
                return Err(invalid("passive profile"));
            }
        }
        let mut seen = BTreeSet::new();
        for d in &s.devices {
            check_sku(
                d,
                s.profiles
                    .get(&d.profile)
                    .ok_or("E_LIBRARY passive profile")?,
            )?;
            if !seen.insert(&d.mpn) {
                return Err(invalid("duplicate MPN"));
            }
        }
        s.digest = digest;
        Ok(s)
    }
    pub fn candidates(&mut self, package: &str, value: f64) -> Res<Vec<Sku>> {
        let key = (package.to_string(), value.to_bits());
        if let Some(c) = self.cache.get(&key) {
            return Ok(c.clone());
        }
        let mut c = self
            .devices
            .iter()
            .filter(|s| self.profiles[&s.profile].package == package && same(s.value, value))
            .cloned()
            .collect::<Vec<_>>();
        for (id, g) in &self.profiles {
            let Some(family) = &g.index_family else {
                continue;
            };
            if g.package != package {
                continue;
            }
            let rows = component(
                json!({"op":"search","family":family,"package":package,"limit":100,
                "where":[{"key":"r_ohm","unit":"Ohm","min":value*(1.-1e-12),"max":value*(1.+1e-12)}]}),
            )?;
            if rows["truncated"] != false {
                return Err("E_LIMIT candidate index".into());
            }
            for r in rows["results"].as_array().ok_or("E_INDEX results")? {
                let mpn = string(r, "mpn")?;
                let p = component(json!({"op":"inspect","detail":true,"mpn":mpn}))?;
                let a = &p["parameters"];
                let source = &p["sources"][0];
                let pins = json!([{"number":1,"name":"A","role":"passive"},{"number":2,"name":"B","role":"passive"}]);
                if p["package"] != package
                    || p["manufacturer"] != g.manufacturer
                    || p["family"] != *family
                    || p["pins"] != pins
                    || source["url"] != g.source
                    || !same(pos(a, "r_ohm")?, value)
                    || crate::footprint::Pattern::parse(string(&p, "geometry")?)?
                        != crate::footprint::Pattern::parse(&g.geometry)?
                {
                    return Err(format!("E_CONFLICT component {mpn}"));
                }
                // Independently decode Vishay 20035 pp. 2-3, including standard P70.
                // Neither a legacy geometry projection nor a synthesis permit is imported.
                let code = mpn
                    .strip_prefix("CRCW0805")
                    .and_then(|s| s.strip_suffix("FKEA"))
                    .filter(|s| s.len() == 4)
                    .ok_or("E_IDENTITY order code")?;
                let scale = if code.contains('K') {
                    1000.
                } else if code.contains('M') {
                    1e6
                } else {
                    1.
                };
                let ohms = code
                    .replace(['K', 'R', 'M'], ".")
                    .parse::<f64>()
                    .map_err(|_| "E_IDENTITY resistance")?
                    * scale;
                if !same(ohms, value)
                    || a["rated_w"] != 0.125
                    || a["rated_v"].as_f64() != Some(150.)
                    || a["tolerance"] != 0.01
                {
                    return Err(format!("E_CONFLICT rating {mpn}"));
                }
                let sku = Sku {
                    profile: id.clone(),
                    mpn: mpn.to_owned(),
                    value: ohms,
                    tolerance_pct: 1.,
                    rated_v: 150.,
                    rated_w: Some(0.125),
                    dielectric: None,
                    source: g.source.clone(),
                    order_evidence: None,
                    index: Some(json!({
                     "uid":p["uid"],"revision":p["revision"],"source":source,"layout":p["capabilities"]["layout"]["status"],
                     "synthesis":p["capabilities"]["synthesis"]["status"],"review":"independent 20035 nominal order-code and two-pad check only"
                    })),
                };
                check_sku(&sku, g)?;
                c.push(sku);
            }
        }
        c.sort_by(|a, b| {
            a.tolerance_pct
                .total_cmp(&b.tolerance_pct)
                .then(a.mpn.cmp(&b.mpn))
        });
        self.cache.insert(key, c.clone());
        Ok(c)
    }
    pub fn kind(&self, package: &str) -> Option<&str> {
        self.profiles
            .values()
            .find(|p| p.package == package)
            .map(|p| p.kind.as_str())
    }
}
fn dimension(text: &str, unit: &str) -> Res<f64> {
    let q = component(json!({"op":"quantity","text":text,"unit":unit,"positive":true}))?;
    if q["tolerance"] != false {
        return Err(invalid("use max_tolerance_pct"));
    }
    pos(&q, "value")
}
pub(super) fn parse(text: &str, kind: &str) -> Res<(f64, f64)> {
    let mut w = text.split_whitespace();
    let x = w.next().ok_or("E_VALUE nominal")?;
    let unit = if kind == "R" { "Ohm" } else { "F" };
    let mut value = if kind == "R" {
        x.strip_suffix('R').unwrap_or(x)
    } else {
        x
    }
    .to_owned();
    if !x.ends_with(unit) && !x.ends_with("ohm") {
        value.push_str(unit)
    }
    let n = dimension(&value, unit)?;
    let mut v = 0.;
    if let Some(r) = w.next() {
        v = dimension(r, "V")?
    }
    if w.next().is_some() {
        return Err(invalid("passive value suffix"));
    }
    Ok((n, v))
}
