use super::*;
use crate::{
    catalog::{self, Device},
    electric::ir::num,
};
use std::sync::Arc;

pub fn read(dir: &str, id: &str) -> Res<Value> {
    if id.is_empty()
        || id.len() > 60
        || !id
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"_-".contains(&c))
    {
        return Err("E_TOPOLOGY identifier".into());
    }
    let root = catalog::root()?;
    let mut p = root.join(dir).join(format!("{id}.json"));
    // Optional controllers must not alter the stock fingerprint of an
    // unrelated design. Bind their mux exactly like their device cards.
    if dir == "mux"
        && root
            .join("options/controllers")
            .join(format!("{id}.json"))
            .is_file()
    {
        if p.try_exists().map_err(io)? {
            return Err(format!("E_CONFLICT multiple mux records {id}"));
        }
        p = root.join("options").join(dir).join(format!("{id}.json"));
    }
    let data = fs::read_to_string(&p).map_err(|_| format!("E_MISSING {dir}/{id}"))?;
    let digest = hash(&data);
    if data.len() > 131072
        || fs::read_to_string(p.with_extension("sha256"))
            .unwrap_or_default()
            .trim()
            != digest
    {
        return Err(format!("E_DIGEST {dir}/{id}"));
    }
    let mut v: Value = serde_json::from_str(&data).map_err(|e| format!("E_TOPOLOGY {id} {e}"))?;
    if v["format"] != 1 || v["id"] != id || v["revision"].as_str().is_none_or(str::is_empty) {
        return Err(format!("E_TOPOLOGY identity {id}"));
    }
    v["sha256"] = json!(digest);
    Ok(v)
}
pub fn template(id: &str) -> Res<Value> {
    let v = read("topologies", id)?;
    let err = || format!("E_TOPOLOGY invalid graph {id}");
    for k in [
        "function", "layout", "scope", "relation", "failure", "source",
    ] {
        if v[k].as_str().is_none_or(str::is_empty) {
            return Err(err());
        }
    }
    let mut labels = BTreeSet::new();
    let mut used = BTreeSet::new();
    let roles = strings(&v["roles"])?;
    let models = strings(&v["models"])?;
    let ports = v["ports"].as_object().ok_or_else(err)?;
    let graph = v["graph"].as_array().ok_or_else(err)?;
    if graph.is_empty() || graph.len() > 32 || ports.is_empty() || strings(&v["tests"])?.is_empty()
    {
        return Err(err());
    }
    for row in graph {
        let s = strings(row)?;
        let role = s.first().ok_or_else(err)?;
        let n = match role.as_str() {
            "R" | "C" | "L" | "D" | "XTAL" | "SW" | "MCU" => 2,
            "A" | "REG" | "PAIR" => 3,
            "ADJ" | "HEADER" => 4,
            _ => return Err(err()),
        };
        if s.len() != 2 + n
            || !roles.contains(role)
            || !models.contains(role)
            || !labels.insert(s[1].clone())
            || matches!(role.as_str(), "R" | "C" | "L") && v["free"][&s[1]] != *role
        {
            return Err(err());
        }
        for name in &s[2..] {
            if !name.starts_with('_') && !ports.contains_key(name)
                || name.len() > 36
                || !name.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
            {
                return Err(err());
            }
            used.insert(name.clone());
        }
    }
    for (k, p) in ports {
        if !used.contains(k) || !matches!(p.as_str(), Some("signal" | "rail" | "reference" | "out"))
        {
            return Err(err());
        }
    }
    Ok(v)
}
pub fn audit() -> Res<Value> {
    let mut ids = vec![];
    for f in fs::read_dir(catalog::root()?.join("topologies")).map_err(io)? {
        let f = f.map_err(io)?.path();
        if f.extension().and_then(|s| s.to_str()) == Some("json") {
            let id = f.file_stem().unwrap().to_string_lossy();
            if id != "grammar" {
                template(&id)?;
                ids.push(id.into_owned())
            }
        }
    }
    ids.sort();
    let grammar = read("topologies", "grammar")?;
    for a in grammar["rules"]
        .as_object()
        .ok_or("E_TOPOLOGY grammar")?
        .values()
    {
        for rule in a.as_array().ok_or("E_TOPOLOGY rules")? {
            Graph::new(&strings(rule)?)?;
        }
    }
    Ok(json!({"status":"checked","topologies":ids,"grammar":grammar}))
}
#[derive(Clone)]
pub struct Elem {
    pub kind: char,
    pub label: String,
    pub nodes: [usize; 3],
}
#[derive(Clone)]
pub struct Graph {
    pub names: Vec<String>,
    pub elements: Vec<Elem>,
    pub rule: Vec<String>,
    pub key: String,
    pub origins: Value,
}
pub const GND: usize = 0;
pub const INPUT: usize = 1;
pub const OUTPUT: usize = 2;
pub const REF: usize = 3;
impl Graph {
    pub fn new(rule: &[String]) -> Res<Self> {
        if rule.is_empty() || rule.len() > 6 {
            return Err("E_TOPOLOGY cascade length".into());
        }
        let mut names = vec!["GND".to_owned(), "IN".into(), "OUT".into(), "REF".into()];
        let mut elements = vec![];
        let mut origins = json!({});
        for (i, id) in rule.iter().enumerate() {
            let t = template(id)?;
            origins[id] = json!([t["revision"], t["sha256"]]);
            let ports = &t["ports"];
            if ports["i"] != "signal"
                || ports["o"] != "out"
                || ports.as_object().unwrap().iter().any(|(k, v)| {
                    !matches!(
                        (k.as_str(), v.as_str()),
                        ("i", Some("signal"))
                            | ("o", Some("out"))
                            | ("g", Some("rail"))
                            | ("ref", Some("reference"))
                    )
                })
            {
                return Err(format!("E_PORT incompatible {id}"));
            }
            for row in t["graph"].as_array().unwrap() {
                let p = strings(row)?;
                if !matches!(p[0].as_str(), "R" | "C" | "A") {
                    return Err(format!("E_UNSUPPORTED role {}", p[0]));
                }
                let mut nodes = [0; 3];
                for (j, s) in p[2..].iter().enumerate() {
                    let net = match s.as_str() {
                        "i" if i == 0 => "IN".into(),
                        "i" => format!("N{i}"),
                        "o" if i + 1 == rule.len() => "OUT".into(),
                        "o" => format!("N{}", i + 1),
                        "g" => "GND".into(),
                        "ref" => "REF".into(),
                        _ => format!("S{i}{s}"),
                    };
                    nodes[j] = names.iter().position(|k| k == &net).unwrap_or_else(|| {
                        names.push(net);
                        names.len() - 1
                    });
                }
                if nodes[0] == nodes[1] || p[0] == "A" && nodes[2] < 2 {
                    return Err("E_TOPOLOGY short or invalid driver".into());
                }
                elements.push(Elem {
                    kind: p[0].chars().next().unwrap(),
                    label: format!("{i}/{id}/{}", p[1]),
                    nodes,
                });
            }
        }
        if names.len() > 10 || elements.len() > 12 {
            return Err("E_LIMIT graph size".into());
        }
        let mut drivers = BTreeSet::new();
        for a in elements.iter().filter(|e| e.kind == 'A') {
            if !drivers.insert(a.nodes[2]) {
                return Err("E_TOPOLOGY driver conflict".into());
            }
        }
        let mut g = Self {
            names,
            elements,
            rule: rule.to_vec(),
            key: String::new(),
            origins,
        };
        g.key = g.canonical();
        Ok(g)
    }
    // Only internal nets are permutable. Compare entire colored edge multisets, preserving op-amp polarity.
    pub fn canonical(&self) -> String {
        fn visit(
            g: &Graph,
            p: &mut [usize],
            i: usize,
            best: &mut Vec<(char, usize, usize, usize)>,
        ) {
            if i == p.len() {
                let mut rows: Vec<_> = g
                    .elements
                    .iter()
                    .map(|e| {
                        let [a, b, c] = e.nodes;
                        let (a, b) = (p[a], p[b]);
                        if e.kind == 'A' {
                            ('A', a, b, p[c])
                        } else {
                            (e.kind, a.min(b), a.max(b), 0)
                        }
                    })
                    .collect();
                rows.sort_unstable();
                if best.is_empty() || rows < *best {
                    *best = rows
                }
                return;
            }
            for j in i..p.len() {
                p.swap(i, j);
                visit(g, p, i + 1, best);
                p.swap(i, j)
            }
        }
        let mut best = vec![];
        visit(
            self,
            &mut (0..self.names.len()).collect::<Vec<_>>(),
            4,
            &mut best,
        );
        hash(&format!("{best:?}"))
    }
    pub fn active(&self) -> usize {
        self.elements.iter().filter(|e| e.kind == 'A').count()
    }
    pub fn reference(&self) -> bool {
        self.elements.iter().any(|e| e.nodes.contains(&REF))
    }
}

#[derive(Clone)]
pub struct Part {
    pub dev: Arc<Device>,
    pub model: Value,
    pub role: String,
    pub value: f64,
    pub tol: f64,
    pub rank: usize,
}
impl Part {
    pub fn id(&self) -> &str {
        &self.dev.mpn
    }
}
pub struct Stock {
    pub all: Vec<Part>,
    pub rejects: Value,
    pub digest: String,
}
impl Stock {
    pub fn load(x: &Value) -> Res<Self> {
        Self::with_devices(x, &[])
    }

    pub(super) fn with_devices(x: &Value, additions: &[String]) -> Res<Self> {
        let mut all = vec![];
        let mut rejects = json!({});
        let mut seals = json!({});
        let allow = strings(&x["allow"])?;
        let forbid = strings(&x["forbid"])?;
        let pref = strings(&x["prefer"])?;
        let used = strings(&x["used"])?;
        let packages = strings(&x["packages"])?;
        let exclude = strings(&x["exclude"])?;
        let life = strings(&x["lifecycle"])?;
        let mut names = strings(&catalog::list()?["devices"])?;
        for id in additions {
            if names.contains(id) {
                return Err(format!("E_CONFLICT repeated stock {id}"));
            }
            names.push(id.clone());
        }
        if x.get("catalog").is_some() {
            if x["catalog"] != "qualified" {
                return Err("E_ARGUMENT expected qualified catalog".into());
            }
            let ids = crate::knowledge::additions()?;
            if ids.iter().any(|id| names.contains(id)) {
                return Err("E_CONFLICT multiple versions of MPN".into());
            }
            names.extend(ids);
        }
        if let Some(id) = x["reference"].as_str()
            && !names.iter().any(|s| s == id)
        {
            names.push(id.into())
        }
        for id in names {
            let dev = catalog::load(&id, false)?;
            let mut m = electric::board::model(&id)?.unwrap_or(Value::Null);
            if catalog::root()?
                .join("roles")
                .join(format!("{id}.json"))
                .is_file()
            {
                if m.is_null() {
                    return Err(format!("E_MISSING electrical {id}"));
                }
                m["screen"] = read("roles", &id)?;
            }
            seals[&id] = json!([dev.digest, m["sha256"], m["screen"]["sha256"]]);
            let role = match dev.package.as_str() {
                "R0805" => "R",
                "C0805" | "C0402" => "C",
                _ if dev.raw["parameters"]["type"] == "connector" => "connector",
                _ if dev.pins.iter().any(|(_, r)| *r == crate::erc::Role::Gpio) => "mcu",
                _ if dev.raw["parameters"]["type"] == "reference" => "reference",
                _ if m["branches"][0]["type"] == "ldo" => "ldo",
                _ if m["branches"][0]["type"] == "amp" => "amp",
                _ if !m["led"].is_null() => "led",
                _ if m["branches"][0]["type"] == "D" => "diode",
                _ => dev.raw["parameters"]["type"].as_str().unwrap_or("other"),
            }
            .to_string();
            let p = &m["parameters"];
            let raw = &dev.raw["parameters"];
            let mut reason = None;
            if x.get("allow").is_some() && !allow.contains(&id)
                || forbid
                    .iter()
                    .any(|s| [&id, &role, &dev.package].contains(&s))
                || !packages.is_empty() && !packages.contains(&dev.package)
                || exclude
                    .iter()
                    .any(|k| p.get(k).or_else(|| raw.get(k)).is_some())
            {
                reason = Some("filter")
            }
            if !life.is_empty() && !life.iter().any(|s| dev.raw["lifecycle"] == *s) {
                reason = Some("lifecycle unavailable or excluded")
            }
            if let Some(map) = x["require"].as_object() {
                for (k, v) in map {
                    let (r, key) = k.split_once('.').unwrap_or((&role, k));
                    if r != role {
                        continue;
                    }
                    let Some(n) = p
                        .get(key)
                        .or_else(|| raw.get(key))
                        .or_else(|| m["screen"]["parameters"].get(key))
                        .and_then(Value::as_f64)
                    else {
                        reason = Some("missing property");
                        continue;
                    };
                    let (lo, hi) = if v.is_array() {
                        (num(&v[0], "")?, num(&v[1], "")?)
                    } else {
                        (num(v, "")?, num(v, "")?)
                    };
                    if n < lo || n > hi {
                        reason = Some("property range")
                    }
                }
            }
            let discrete = role == "C" || role == "R";
            let value = if discrete {
                num(&raw["value"], if role == "C" { "F" } else { "Ohm" })?
            } else {
                0.
            };
            if discrete
                && (p["nominal"] != raw["value"]
                    || p["tolerance"]
                        .as_f64()
                        .is_none_or(|t| !(0.0..1.).contains(&t))
                    || p["rated_v"].as_f64().is_none()
                    || value <= 0.)
            {
                reason = Some("missing passive model")
            }
            if let Some(reason) = reason {
                rejects[&id] = json!(reason);
                continue;
            }
            let rank = pref
                .iter()
                .position(|v| *v == id)
                .unwrap_or(pref.len() + usize::from(!used.contains(&id)));
            let tol = p["tolerance"].as_f64().unwrap_or_default();
            all.push(Part {
                dev,
                model: m,
                role,
                value,
                tol,
                rank,
            })
        }
        all.sort_by_key(|p| p.rank);
        Ok(Self {
            all,
            rejects,
            digest: hash(&seals.to_string()),
        })
    }
    pub fn find(&self, role: &str, test: impl Fn(&Part) -> bool) -> Res<&Part> {
        self.all
            .iter()
            .find(|p| p.role == role && test(p))
            .ok_or_else(|| format!("E_MISSING no eligible {role}"))
    }
    pub fn get(&self, id: &str) -> Res<&Part> {
        self.all
            .iter()
            .find(|p| p.id() == id)
            .ok_or_else(|| format!("E_MISSING {id}"))
    }
    pub fn exact(&self, role: &str, x: f64, rail: f64) -> Res<&Part> {
        self.find(role, |p| {
            (p.value / x - 1.).abs() < 1e-7
                && p.model["parameters"]["rated_v"]
                    .as_f64()
                    .is_some_and(|v| v >= rail)
        })
        .map_err(|_| format!("E_MISSING {role}={x}"))
    }
}
