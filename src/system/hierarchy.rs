//! Bounded local module compiler. Explicit IDs are independent of display names.
use super::*;
use crate::{fab::hash, lang::ident};
use std::{rc::Rc, sync::Arc};
type Names = Map<String, String>;
fn ver(x: &str) -> Res<[u32; 3]> {
    let parts = x
        .split('.')
        .map(|t| t.parse::<u32>().map_err(err))
        .collect::<Res<Vec<_>>>()?;
    parts.try_into().map_err(|_| err("version x.y.z"))
}
fn accepts(v: &str, req: &str) -> Res<bool> {
    let a = ver(v)?;
    let b = ver(req.trim_start_matches(['^', '=']))?;
    Ok(if req.starts_with('^') {
        a >= b && a[0] == b[0] && (b[0] > 0 || a[1] == b[1] && (b[1] > 0 || a == b))
    } else {
        a == b
    })
}
fn field(v: &V, k: &str) -> Res<String> {
    ident(s(&v[k]))
}
/// Enumerate identities only. Details and builds both use library() below.
pub fn versions() -> Res<Map<String, Vec<String>>> {
    let mut index = Map::new();
    for entry in fs::read_dir(catalog::root()?.join("modules")).map_err(err)? {
        let dir = entry.map_err(err)?;
        if !dir.file_type().map_err(err)?.is_dir() {
            continue;
        }
        let id = ident(&dir.file_name().to_string_lossy())?;
        let mut versions = Vec::new();
        for file in fs::read_dir(dir.path()).map_err(err)? {
            let path = file.map_err(err)?.path();
            if path.extension().is_some_and(|e| e == "json") {
                let name = path
                    .file_stem()
                    .and_then(|s| s.to_str())
                    .ok_or("E_MODULE file")?;
                versions.push((ver(name)?, name.to_owned()));
            }
        }
        if !versions.is_empty() {
            versions.sort();
            index.insert(id, versions.into_iter().map(|(_, s)| s).collect());
        }
    }
    Ok(index)
}
pub fn library(id: &str, req: &str) -> Res<V> {
    let dir = catalog::root()?.join("modules").join(ident(id)?);
    let mut files = vec![];
    for d in fs::read_dir(dir).map_err(err)? {
        let path = d.map_err(err)?.path();
        if path.extension().is_some_and(|e| e == "json") {
            let key = path
                .file_stem()
                .and_then(|x| x.to_str())
                .ok_or("E_MODULE file")?;
            if accepts(key, req)? {
                files.push((ver(key)?, path));
            }
        }
    }
    let (version, path) = files
        .into_iter()
        .max()
        .ok_or_else(|| err(format!("no compatible {id}@{req}")))?;
    ensure(
        fs::metadata(&path).map_err(err)?.len() <= 1 << 20,
        "module size",
    )?;
    let v: V = serde_json::from_slice(&fs::read(path).map_err(err)?).map_err(err)?;
    ensure(
        v["id"] == id && ver(s(&v["version"]))? == version,
        "repository mismatch",
    )?;
    Ok(v)
}
fn subst(text: &str, env: &V) -> Res<String> {
    let mut out = String::new();
    let mut rest = text;
    while let Some((before, tail)) = rest.split_once('{') {
        let (k, t) = tail.split_once('}').ok_or("E_TEMPLATE braces")?;
        out.push_str(before);
        let x = env.get(k).ok_or_else(|| err(format!("unknown {{{k}}}")))?;
        if let Some(v) = x.as_str() {
            out.push_str(v)
        } else {
            out.push_str(&x.to_string())
        }
        rest = t;
        ensure(out.len() < 256, "template length")?;
    }
    out.push_str(rest);
    Ok(out)
}
fn expr(v: &V, env: &V) -> Res<V> {
    if let Some(k) = s(v).strip_prefix('$') {
        return env
            .get(k)
            .cloned()
            .ok_or_else(|| err(format!("unbound parameter {k}")));
    }
    if let Some(k) = v.as_str() {
        return Ok(json!(subst(k, env)?));
    }
    if let Some(op) = v.get("op") {
        let x = expr(&v["a"], env)?;
        let y = expr(&v["b"], env)?;
        if op == "eq" {
            return Ok(json!(x == y));
        }
        let value = |z: &V| {
            z.as_f64()
                .or_else(|| z["value"].as_f64())
                .ok_or("E_UNIT numeric expression")
        };
        let a = value(&x)?;
        let b = value(&y)?;
        let unit = s(&x["unit"]);
        let z = match s(op) {
            "add" if unit == s(&y["unit"]) => a + b,
            "sub" if unit == s(&y["unit"]) => a - b,
            "mul" if y.is_number() => a * b,
            "div" if y.is_number() && b != 0. => a / b,
            _ => return Err(err("unit or operator mismatch")),
        };
        ensure(z.is_finite(), "non-finite expression")?;
        return Ok(if !unit.is_empty() {
            json!({"value":z,"unit":unit})
        } else if z.fract() == 0. && z.abs() < 1e12 {
            json!(z as i64)
        } else {
            json!(z)
        });
    }
    Ok(v.clone())
}
pub(crate) fn param(spec: &V, raw: &V) -> Res<V> {
    let mut x = raw.clone();
    if let Some(unit) = spec.get("unit") {
        if raw.is_object() {
            ensure(&raw["unit"] == unit, "unit mismatch")?;
            x = raw["value"].clone()
        }
        ensure(x.is_number(), "quantity")?;
    }
    let d = &spec["default"];
    ensure(
        (d.is_number()
            && x.is_number()
            && spec.get("min").is_none_or(|k| num(&x) >= num(k))
            && spec.get("max").is_none_or(|k| num(&x) <= num(k)))
            || (d.is_string() && x.is_string())
            || (d.is_boolean() && x.is_boolean()),
        "parameter type or range",
    )?;
    ensure(
        spec.get("choices").is_none_or(|k| list(k).contains(&x)),
        "parameter choice",
    )?;
    Ok(x)
}
#[derive(Default)]
pub struct Circuit {
    pub bom: Map<String, V>,
    pub nets: Map<String, Vec<String>>,
    pub nc: Vec<String>,
    pub roles: Vec<(String, String)>,
    pub anchors: Vec<(String, String)>,
    pub parts: Vec<String>,
    pub test: Vec<String>,
    pub owner: Names,
    pub identity: Names,
    pub instances: Map<String, V>,
    pub locks: Map<String, V>,
    pub holes: Vec<V>,
    defs: Map<String, Rc<V>>,
    devices: Map<String, Arc<catalog::Device>>,
    active: Set<String>,
    ids: Set<String>,
    drivers: Names,
    kinds: Names,
}
struct Frame {
    path: String,
    prefix: String,
    group: String,
    bindings: Names,
    params: V,
    index: usize,
    area: Option<[f64; 4]>,
}
impl Circuit {
    fn resolve(&mut self, q: &V, id: &str, req: &str) -> Res<Rc<V>> {
        if let Some(m) = self.defs.get(id) {
            ensure(
                accepts(s(&m["version"]), req)?,
                "conflicting module versions",
            )?;
            return Ok(m.clone());
        }
        ident(id)?;
        let pin = &q["lock"][id];
        let selector = pin["version"].as_str().unwrap_or(req);
        let v = if let Some(x) = q["definitions"].get(id) {
            x.clone()
        } else {
            library(id, selector)?
        };
        ensure(
            v["id"] == id && accepts(s(&v["version"]), req)?,
            "module identity/version",
        )?;
        ensure(
            v["ports"].is_object()
                && v["parts"].is_array()
                && v.get("instances").is_none_or(V::is_array),
            "ports, parts and instances",
        )?;
        let entry = json!({"version":v["version"],"digest":hash(&v.to_string()),"deprecated":v["deprecated"]==true});
        if q.get("lock").is_some() {
            ensure(&entry == pin, "module lock mismatch")?
        }
        self.locks.insert(id.into(), entry);
        let m = Rc::new(v);
        self.defs.insert(id.into(), m.clone());
        Ok(m)
    }
    fn walk(&mut self, q: &V, id: &str, req: &str, f: Frame) -> Res<()> {
        let m = self.resolve(q, id, req)?;
        ensure(
            self.active.len() < 40 && self.active.insert(id.into()),
            "recursive module",
        )?;
        ensure(
            self.instances.len() < 16384
                && f.path.len() < 512
                && !self.instances.contains_key(&f.path),
            "instance budget or duplicate path",
        )?;
        let mut env = json!({"i":f.index});
        if let Some(params) = m["params"].as_object() {
            for (k, v) in params {
                ident(k)?;
                ensure(k != "i", "index is reserved")?;
                env[k] = param(v, f.params.get(k).unwrap_or(&v["default"]))
                    .map_err(|e| format!("{e} at {}.{k}", f.path))?;
            }
        }
        for k in f.params.as_object().ok_or("E_MODULE params")?.keys() {
            ensure(m["params"].get(k).is_some(), "undeclared parameter")?
        }
        let mut scope = f.bindings;
        let ports = m["ports"].as_object().unwrap();
        let root = self.active.len() == 1;
        if root && scope.is_empty() {
            scope.extend(ports.keys().map(|k| (k.clone(), k.clone())));
        }
        ensure(scope.len() == ports.len(), "port arity")?;
        for (k, t) in ports {
            ident(k)?;
            let wire = scope
                .get(k)
                .ok_or_else(|| err(format!("unbound {}.{k}", f.path)))?;
            ident(wire)?;
            ensure(
                matches!(s(t), "rail" | "ground" | "io" | "analog" | "out" | "in"),
                "port type",
            )?;
            if t == "out" && m["parts"].as_array().is_some_and(|a| !a.is_empty()) {
                ensure(
                    self.drivers.insert(wire.clone(), f.path.clone()).is_none(),
                    "output conflict",
                )?
            }
            if t != "io" {
                let kind = if t == "ground" {
                    "gnd"
                } else if t == "rail" {
                    "v"
                } else {
                    "signal"
                };
                ensure(
                    self.kinds
                        .insert(wire.clone(), kind.into())
                        .is_none_or(|k| k == kind),
                    "incompatible power binding",
                )?;
            }
        }
        ensure(
            root || m.get("globals").is_none(),
            "only root can declare global nets",
        )?;
        for k in list(&m["globals"]) {
            let k = ident(s(k))?;
            ensure(scope.insert(k.clone(), k).is_none(), "duplicate global")?;
        }
        for bus in list(&m["buses"]) {
            let name = field(bus, "name")?;
            let n = expr(&bus["count"], &env)?
                .as_u64()
                .filter(|x| (1..=4096).contains(x))
                .ok_or("E_BUS count")?;
            for j in 0..n {
                let k = format!("{name}{j}");
                ensure(
                    scope
                        .insert(k.clone(), ident(&format!("{}{k}", f.prefix))?)
                        .is_none(),
                    "duplicate bus",
                )?;
            }
        }
        for k in list(&m["local"]) {
            let k = ident(s(k))?;
            let private = format!("L{}", &hash(&format!("{}/{k}", f.path))[..20]);
            ensure(scope.insert(k, private).is_none(), "duplicate local")?;
        }
        self.instances.insert(f.path.clone(),json!({"module":id,"version":m["version"],"parameters":env,"nets":scope,"name":m["name"],"region":f.area,"scope":m["scope"],"firmware":m["firmware"],"test":m["test"],"constraints":m["constraints"],"power_w":m["power_w"]}));
        let wire = |x: &str| -> Res<String> {
            if x == "-" {
                return Ok("-".into());
            }
            let k = subst(x, &env)?;
            scope
                .get(&k)
                .cloned()
                .ok_or_else(|| err(format!("illegal binding {}.{k}", f.path)))
        };
        for x in list(&m["test"]) {
            let k = wire(s(x))?;
            if !self.test.contains(&k) {
                self.test.push(k)
            }
        }
        for h in list(&m["holes"]) {
            ensure(list(&h["at"]).len() == 2, "hole coordinates")?;
            let at = list(&h["at"])
                .iter()
                .map(|x| expr(x, &env))
                .collect::<Res<Vec<_>>>()?;
            self.holes.push(json!({"id":format!("H{}",self.holes.len()),"type":"NPTH","at":at,"diameter":h["diameter"],"guard":h["guard"]}));
        }
        for p in list(&m["parts"]) {
            ensure(self.parts.len() < 32768, "component budget")?;
            let name = ident(&format!("{}{}", f.prefix, subst(s(&p["ref"]), &env)?))?;
            ensure(!self.bom.contains_key(&name), "duplicate reference")?;
            let key = expr(&p["mpn"], &env)?;
            let mpn = s(&key);
            if !self.devices.contains_key(mpn) {
                self.devices.insert(mpn.into(), catalog::load(mpn, false)?);
            }
            let d = &self.devices[mpn];
            let mut wires = list(&p["pins"])
                .iter()
                .map(|k| wire(s(k)))
                .collect::<Res<Vec<_>>>()?;
            ensure(d.pins.len() == wires.len(), &format!("pin count {name}"))?;
            if p["mux"] == true {
                for (net, pin) in q["mux"].as_object().ok_or("E_FIRMWARE mux map")? {
                    let at = d
                        .pins
                        .iter()
                        .position(|(k, _)| k == s(pin))
                        .ok_or("E_FIRMWARE unavailable pin")?;
                    ensure(
                        wires[at] == "-"
                            && (if root {
                                // Only the resolved module declares globals. An outer
                                // request cannot invent a new net through the mux map.
                                m["globals"]
                                    .as_array()
                                    .is_some_and(|g| g.contains(&json!(net)))
                            } else {
                                self.instances["root"]["nets"].get(net).is_some()
                            }),
                        "mux conflict or unknown net",
                    )?;
                    wires[at] = ident(net)?;
                    let role = q["directions"][net].as_str().unwrap_or("input");
                    ident(role)?;
                    self.roles
                        .push((format!("{name}.{}", s(pin)), role.to_owned()));
                }
            }
            let mut pins = Map::new();
            for (i, ((label, _), net)) in d.pins.iter().zip(wires).enumerate() {
                let alias = if d.pins.len() == 2 || mpn.starts_with("TSW-") {
                    (i + 1).to_string()
                } else {
                    label.clone()
                };
                let terminal = format!("{name}.{alias}");
                if net == "-" {
                    self.nc.push(terminal)
                } else {
                    self.nets.entry(net.clone()).or_default().push(terminal)
                }
                pins.insert(label, json!({"pad":i+1,"net":net}));
            }
            if let Some(roles) = p["roles"].as_object() {
                for (pad, raw) in roles {
                    let val = expr(raw, &env)?;
                    let v = &val;
                    ensure(
                        pad.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
                            && s(v)
                                .bytes()
                                .all(|c| c.is_ascii_alphanumeric() || b"_.()".contains(&c)),
                        "pin role",
                    )?;
                    self.roles.push((format!("{name}.{pad}"), s(v).to_owned()))
                }
            }
            if let Some(v) = p["bypass"].as_str() {
                let (a, b) = v.split_once('.').ok_or("E_BYPASS format")?;
                self.anchors.push((
                    format!("{name}.1"),
                    format!(
                        "{}{}.{}",
                        f.prefix,
                        ident(a)?,
                        if b.parse::<u16>().is_ok() {
                            b.to_owned()
                        } else {
                            ident(b)?
                        }
                    ),
                ))
            }
            let uid = ident(&subst(p["id"].as_str().unwrap_or(s(&p["ref"])), &env)?)?;
            let stable = format!("{}/{uid}", f.path);
            ensure(self.ids.insert(stable.clone()), "duplicate stable identity")?;
            self.owner.insert(name.clone(), f.group.clone());
            self.identity.insert(name.clone(), stable);
            self.parts.push(name.clone());
            let z = subst(p["zone"].as_str().unwrap_or("local"), &env)?;
            self.bom.insert(
                name,
                json!({"mpn":mpn,"sha256":d.digest,"zone":z,"pins":pins}),
            );
        }
        for child in list(&m["instances"]) {
            if let Some(v) = child.get("when")
                && !expr(v, &env)?.as_bool().ok_or("E_MODULE when")?
            {
                continue;
            }
            let key = field(child, "id")?;
            let count = expr(child.get("count").unwrap_or(&json!(1)), &env)?
                .as_u64()
                .filter(|n| (1..=4096).contains(n))
                .ok_or("E_MODULE repetition")? as usize;
            for j in 0..count {
                let mut nested = env.clone();
                let index = if child.get("count").is_some() {
                    j
                } else {
                    f.index
                };
                nested["i"] = json!(index);
                let path = format!("{}/{key}[{j}]", f.path);
                let prefix = match child["prefix"].as_str() {
                    Some(k) => format!("{}{}", f.prefix, subst(k, &nested)?),
                    None => format!("I{}_", &hash(&path)[..10]),
                };
                let mut bindings = Names::new();
                for (k, w) in child["bind"].as_object().ok_or("E_MODULE bind")? {
                    bindings.insert(k.clone(), wire(&subst(s(w), &nested)?)?);
                }
                let mut params = json!({});
                if let Some(v) = child["params"].as_object() {
                    for (k, x) in v {
                        params[k] = expr(x, &nested)?
                    }
                }
                let next = field(child, "module")?;
                let sel = child["requires"].as_str().ok_or("E_MODULE requires")?;
                let area = if let Some(boxes) = child.get("box") {
                    let [x, y, u, v] = f.area.unwrap_or([0., 0., 1., 1.]);
                    let [a, b, c, d]: [f64; 4] =
                        serde_json::from_value(boxes.clone()).map_err(err)?;
                    ensure(
                        0. <= a && a < c && c <= 1. && 0. <= b && b < d && d <= 1.,
                        "region",
                    )?;
                    Some([
                        x + a * (u - x),
                        y + b * (v - y),
                        x + c * (u - x),
                        y + d * (v - y),
                    ])
                } else {
                    f.area
                };
                let group = match child["owner"].as_str() {
                    Some(g) => subst(g, &nested)?,
                    None => path.clone(),
                };
                self.walk(
                    q,
                    &next,
                    sel,
                    Frame {
                        path,
                        prefix,
                        group,
                        bindings,
                        params,
                        index,
                        area,
                    },
                )?;
            }
        }
        self.active.remove(id);
        Ok(())
    }
    pub fn compile(q: &V) -> Res<Self> {
        let mut c = Self::default();
        if let Some(names) = q["firmware"]["units"].as_array() {
            let path = catalog::root()?.join("mux/STM32F103C8T6.json");
            let table: V = serde_json::from_slice(&fs::read(path).map_err(err)?).map_err(err)?;
            let mut claimed = Set::new();
            for u in names {
                let (kind, signals) = match s(u) {
                    "USART1" => ("uart", "TX RX"),
                    "USART2" => ("uart", "TX2 RX2"),
                    "I2C1" => ("i2c", "SCL SDA"),
                    "SPI1" => ("spi", "SCK MOSI MISO CS"),
                    "SWD" => {
                        ensure(
                            q["mux"]["SWDIO"] == "PA13" && q["mux"]["SWCLK"] == "PA14",
                            "SWD assignment",
                        )?;
                        continue;
                    }
                    _ => return Err(err("unqualified peripheral")),
                };
                let pins = signals
                    .split_whitespace()
                    .map(|k| &q["mux"][k])
                    .collect::<Vec<_>>();
                ensure(
                    claimed.insert(s(u))
                        && list(&table["groups"][kind])
                            .iter()
                            .any(|v| v["unit"] == *u && v["pins"] == json!(pins)),
                    "peripheral conflict or mapping",
                )?;
            }
        }
        let root = field(q, "module")?;
        let params = q.get("params").cloned().unwrap_or(json!({}));
        let bindings =
            serde_json::from_value(q.get("bind").cloned().unwrap_or(json!({}))).map_err(err)?;
        c.walk(
            q,
            &root,
            q["requires"].as_str().unwrap_or("^1.0.0"),
            Frame {
                path: "root".into(),
                prefix: String::new(),
                group: "root".into(),
                bindings,
                params,
                index: 0,
                area: None,
            },
        )?;
        if let Some(lock) = q.get("lock") {
            ensure(lock == &json!(c.locks), "unused lock entry")?
        }
        Ok(c)
    }
    pub fn net(&self) -> V {
        json!({"owner":self.owner,"identity":self.identity,"bom":self.bom,"nets":self.nets,"test":self.test,"holes":self.holes,"nc":self.nc,
        "hierarchy":{"schema":"hierarchy/1","instances":self.instances,"lock":self.locks}})
    }
    pub fn render(&self, zones: &Names, src: &mut String) -> Res<()> {
        use std::fmt::Write;
        for id in &self.parts {
            let d = &self.bom[id];
            let path = self.identity[id].rsplit_once('/').unwrap().0;
            let area = zones
                .get(path)
                .or_else(|| zones.get(s(&d["zone"])))
                .ok_or("E_MODULE missing placement zone")?;
            writeln!(src, "{id} = device(\"{}\") | auto({area})", s(&d["mpn"])).unwrap()
        }
        for (pin, target) in &self.anchors {
            writeln!(src, "bypass {pin} = {target}").unwrap()
        }
        for (pin, role) in &self.roles {
            writeln!(src, "pin {pin} = {role}").unwrap()
        }
        for (k, pins) in &self.nets {
            writeln!(src, "net {k} = [{}]", pins.join(",")).unwrap()
        }
        if !self.nc.is_empty() {
            writeln!(src, "nc = [{}]", self.nc.join(",")).unwrap()
        }
        Ok(())
    }
}
