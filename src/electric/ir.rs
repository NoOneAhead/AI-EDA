use super::*;
use matrix::G;
pub fn num(x: &Value, unit: &str) -> Res<f64> {
    quantity(x, unit, false)
}
pub(crate) fn decimal_quantity(x: &Value, unit: &str) -> Res<f64> {
    quantity(x, unit, true)
}
fn quantity(x: &Value, unit: &str, decimal: bool) -> Res<f64> {
    let err = || format!("E_UNIT expected finite {unit}, got {x}");
    let v = if let Some(v) = x.as_f64() {
        v
    } else {
        let s = x.as_str().ok_or_else(err)?.trim();
        let mut i = 0;
        let mut exp = false;
        for (k, c) in s.char_indices() {
            if c.is_ascii_digit() || matches!(c, '+' | '-' | '.') {
                i = k + 1
            } else if !exp
                && matches!(c, 'e' | 'E')
                && s.as_bytes()
                    .get(k + 1)
                    .is_some_and(|c| c.is_ascii_digit() || matches!(*c, b'+' | b'-'))
            {
                exp = true;
                i = k + 1
            } else {
                break;
            }
        }
        let suffix = s[i..].trim().replace('Ω', "Ohm");
        let suffix = if unit == "Ohm" && suffix == "R" {
            "Ohm"
        } else {
            &suffix
        };
        let (shift, mult) = match suffix.strip_suffix(unit).unwrap_or(suffix) {
            "" => (0, 1e0),
            "T" => (12, 1e12),
            "G" => (9, 1e9),
            "M" | "meg" => (6, 1e6),
            "k" | "K" => (3, 1e3),
            "m" => (-3, 1e-3),
            "u" | "μ" | "µ" => (-6, 1e-6),
            "n" => (-9, 1e-9),
            "p" => (-12, 1e-12),
            "f" => (-15, 1e-15),
            _ => return Err(err()),
        };
        let base = s[..i].parse::<f64>().map_err(|_| err())?;
        if decimal && shift != 0 {
            let (mantissa, exponent) = match s[..i].split_once(['e', 'E']) {
                Some((m, e)) => (m, e.parse::<i32>().map_err(|_| err())?),
                None => (&s[..i], 0),
            };
            let power = exponent.checked_add(shift).ok_or_else(err)?;
            format!("{mantissa}e{power}")
                .parse::<f64>()
                .map_err(|_| err())?
        } else {
            base * mult
        }
    };
    if !v.is_finite() || v.abs() > 1e30 || (v != 0. && v.abs() < 1e-30) {
        return Err(err());
    }
    Ok(v)
}
pub fn val(obj: &Value, key: &str, u: &str, default: f64) -> Res<f64> {
    obj.get(key).map_or(Ok(default), |v| num(v, u))
}
pub fn positive(v: f64) -> Res<f64> {
    if v > 0. {
        Ok(v)
    } else {
        Err("E_RANGE positive value required".into())
    }
}
pub fn count(q: &Value, k: &str, d: usize, max: usize) -> Res<usize> {
    q.get(k).map_or(Ok(d), |v| {
        v.as_u64()
            .filter(|n| (1..=max as u64).contains(n))
            .map(|n| n as usize)
            .ok_or_else(|| format!("E_LIMIT {k} 1..{max}"))
    })
}
pub fn name(v: &Value) -> Res<&str> {
    v.as_str()
        .filter(|s| !s.is_empty() && s.len() <= 192)
        .ok_or_else(|| "E_MODEL expected name".into())
}
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Kind {
    R,
    C,
    L,
    V,
    I,
    E,
    Vccs,
    Switch,
    Diode,
    Led,
    Amp,
    Ldo,
    Load,
    Input,
    Output,
}
use Kind::*;
impl Kind {
    pub fn parse(s: &str) -> Res<Self> {
        Ok(match s {
            "R" => R,
            "C" => C,
            "L" => L,
            "V" => V,
            "I" => I,
            "E" | "vcvs" => E,
            "G" | "vccs" => Vccs,
            "S" | "switch" => Switch,
            "D" | "diode" => Diode,
            "LED" => Led,
            "amp" => Amp,
            "ldo" => Ldo,
            "load" => Load,
            "in" => Input,
            "out" => Output,
            _ => return Err(format!("E_UNSUPPORTED model {s}")),
        })
    }
    pub fn unit(self) -> &'static str {
        match self {
            R | Input => "Ohm",
            C => "F",
            L => "H",
            V | Ldo | Output => "V",
            I | Load | Diode | Led => "A",
            Vccs => "S",
            _ => "",
        }
    }
    pub fn source(self) -> bool {
        matches!(self, V | Output | E | Amp | Ldo | L | Switch)
    }
}
#[derive(Clone)]
pub struct Part {
    pub id: String,
    pub kind: Kind,
    pub p: usize,
    pub n: usize,
    pub a: usize,
    pub b: usize,
    pub row: usize,
    pub v: f64,
    pub aux: f64,
    pub opt: Value,
}
#[derive(Clone)]
pub struct Circuit {
    pub index: BTreeMap<String, usize>,
    pub labels: Vec<String>,
    pub nodes: usize,
    pub parts: Vec<Part>,
    pub temp: f64,
    pub ground: String,
}
// Hierarchical instances bind named ports. All other local names are private.
fn flatten(
    root: &Value,
    block: &Value,
    prefix: &str,
    map: &BTreeMap<String, String>,
    depth: usize,
    out: &mut Vec<Value>,
) -> Res<()> {
    if depth > 12 {
        return Err("E_LIMIT hierarchy depth".into());
    }
    let resolve = |v: &Value| -> Res<String> {
        let id = name(v)?;
        if id == root["ground"].as_str().unwrap_or("0") {
            return Ok(id.into());
        }
        Ok(map
            .get(id)
            .cloned()
            .unwrap_or_else(|| format!("{prefix}{id}")))
    };
    for x in block["parts"].as_array().ok_or("E_MODEL missing parts")? {
        if out.len() >= 8192 {
            return Err("E_LIMIT expanded branches".into());
        }
        let mut y = if let Some(xs) = x.as_array() {
            if !(5..=6).contains(&xs.len()) || xs.get(5).is_some_and(|v| !v.is_object()) {
                return Err("E_MODEL [id,type,p,n,value,options?]".into());
            }
            let mut z = xs.get(5).cloned().unwrap_or(json!({}));
            for (k, v) in ["id", "type", "p", "n", "value"].iter().zip(xs) {
                z[*k] = v.clone()
            }
            z
        } else {
            x.clone()
        };
        // Top-level terminals already have their final names. Avoid copying them
        // again, but validate every supplied name before binding.
        if depth == 0 && y.get("use").is_none() {
            name(&y["id"])?;
            for key in ["p", "n", "cp", "cn"] {
                if let Some(value) = y.get(key) {
                    name(value)?;
                }
            }
            out.push(y);
            continue;
        }
        let id = format!("{prefix}{}", name(&y["id"])?);
        if let Some(s) = y.get("use") {
            let def = &root["subcircuits"][name(s)?];
            if def["parts"].as_array().is_none_or(Vec::is_empty) {
                return Err("E_MODEL empty subcircuit".into());
            }
            let mut binding = BTreeMap::new();
            for p in def["ports"].as_array().ok_or("E_MODEL subcircuit ports")? {
                let k = name(p)?;
                binding.insert(k.into(), resolve(&y["ports"][k])?);
            }
            flatten(root, def, &format!("{id}/"), &binding, depth + 1, out)?;
            continue;
        }
        y["id"] = json!(id);
        for k in ["p", "n", "cp", "cn"] {
            if y.get(k).is_some() {
                y[k] = json!(resolve(&y[k])?)
            }
        }
        out.push(y)
    }
    Ok(())
}
pub fn expanded(root: &Value) -> Res<Vec<Value>> {
    let mut raw = vec![];
    flatten(root, root, "", &BTreeMap::new(), 0, &mut raw)?;
    Ok(raw)
}
impl Circuit {
    pub fn node(&self, s: &str) -> Res<usize> {
        self.index
            .get(s)
            .copied()
            .ok_or_else(|| format!("E_NODE {s}"))
    }
    pub fn build(root: &Value) -> Res<Self> {
        Self::from_parts(root, study::prepare(root)?)
    }
    pub fn from_parts(root: &Value, parts: Vec<Value>) -> Res<Self> {
        let ground = root
            .get("ground")
            .map(name)
            .transpose()?
            .unwrap_or("0")
            .to_owned();
        let temp = val(root, "temp_c", "C", 25.)?;
        if !(-273.15..=1000.).contains(&temp) || temp == -273.15 {
            return Err("E_RANGE temperature".into());
        }
        let mut c = Self {
            index: BTreeMap::new(),
            labels: vec![],
            nodes: 0,
            parts: vec![],
            temp,
            ground,
        };
        let mut ids = std::collections::BTreeSet::new();
        for o in parts {
            let id = name(&o["id"])?.to_string();
            if !ids.insert(id.clone()) {
                return Err(format!("E_DUPLICATE {id}"));
            }
            let kind = Kind::parse(name(&o["type"])?)?;
            let mut add = |x: &Value| -> Res<usize> {
                let s = name(x)?;
                Ok(*c.index.entry(s.into()).or_insert_with(|| {
                    if s == c.ground {
                        G
                    } else {
                        c.labels.push(s.into());
                        c.labels.len() - 1
                    }
                }))
            };
            let p = add(&o["p"])?;
            let n = add(&o["n"])?;
            let a = if matches!(kind, E | Vccs | Amp | Ldo) {
                add(&o["cp"])?
            } else {
                G
            };
            let b = if matches!(kind, E | Vccs | Amp) {
                add(&o["cn"])?
            } else {
                n
            };
            if matches!(kind, Diode | Led) && o.get("n_factor").is_none() {
                return Err(format!("E_MISSING {id} n_factor"));
            }
            if matches!(kind, Ldo) && (o.get("iq").is_none() || o.get("dropout").is_none()) {
                return Err(format!("E_MISSING {id} iq or dropout"));
            }
            if kind == Output && o.get("rout").is_none() {
                return Err(format!("E_MISSING {id} rout"));
            }
            if o.get("value").is_none() {
                return Err(format!("E_MISSING {id} value"));
            }
            if o.get("ic").is_some() && !matches!(kind, L | C) {
                return Err(format!("E_UNSUPPORTED {id} ic"));
            }
            let (v, aux) = parameters(&id, kind, &o, temp)?;
            c.parts.push(Part {
                id,
                kind,
                p,
                n,
                a,
                b,
                row: G,
                v,
                aux,
                opt: o,
            });
        }
        if !c.index.contains_key(&c.ground) {
            return Err(format!("E_GROUND missing {}", c.ground));
        }
        c.nodes = c.labels.len();
        for d in &mut c.parts {
            if d.kind.source() || d.kind == C && d.opt.get("ic").is_some() {
                d.row = c.labels.len();
                c.labels.push(format!("I({})", d.id));
            }
        }
        if c.nodes == 0 || c.labels.len() > 8192 {
            return Err("E_LIMIT node/branch count".into());
        }
        Ok(c)
    }
}

fn parameters(id: &str, kind: Kind, o: &Value, temp: f64) -> Res<(f64, f64)> {
    let mut v = num(&o["value"], kind.unit()).map_err(|s| format!("{s} at {id}"))?;
    let mut aux = 0.;
    match kind {
        R | Input | C | L | Amp => {
            positive(v)?;
            v *= 1. + val(o, "tc", "", 0.)? * (temp - val(o, "tnom_c", "C", 25.)?);
            if kind == C {
                v *= positive(val(o, "bias_factor", "", 1.)?)?
            }
            positive(v)?;
        }
        Led | Diode => {
            positive(v)?;
            aux = positive(num(&o["n_factor"], "")?)? * 8.617333262145e-5 * (temp + 273.15);
        }
        Ldo => {
            positive(v)?;
            aux = num(&o["iq"], "A")?;
            if aux < 0. || num(&o["dropout"], "V")? < 0. {
                return Err("E_RANGE LDO".into());
            }
        }
        Output => {
            aux = positive(num(&o["rout"], "Ohm")?)?;
        }
        Switch if v != 0. && v != 1. => return Err("E_MODEL switch state 0 or 1".into()),
        _ => (),
    }
    if !v.is_finite() {
        return Err("E_NUMERIC model overflow".into());
    }
    Ok((v, aux))
}
impl Circuit {
    /// Rebind an expanded, flat IR without renumbering or resolving terminals.
    pub fn rebind(&self, root: &Value, list: &[Value]) -> Res<Option<Self>> {
        if list.len() != self.parts.len()
            || root.get("ground").map(name).transpose()?.unwrap_or("0") != self.ground
        {
            return Ok(None);
        }
        let temp = val(root, "temp_c", "C", 25.)?;
        if temp <= -273.15 || temp > 1000. {
            return Err("E_RANGE temperature".into());
        }
        let mut c = self.clone();
        for (d, o) in c.parts.iter_mut().zip(list) {
            if temp == self.temp && d.opt == *o {
                continue;
            }
            if ["id", "type", "p", "n", "cp", "cn", "mpn"]
                .iter()
                .any(|k| d.opt[*k] != o[*k])
                || d.opt.get("ic").is_some() != o.get("ic").is_some()
            {
                return Ok(None);
            }
            (d.v, d.aux) = parameters(&d.id, d.kind, o, temp)?;
            d.opt = o.clone();
        }
        c.temp = temp;
        Ok(Some(c))
    }
}
