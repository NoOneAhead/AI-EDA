//! One checked UTF-8 file per orderable part. No database or scanning on lookup.
use crate::{erc::Role, footprint::Pattern, lang, model::*};
use serde_json::{Value, json};
use std::{collections::BTreeSet, env, fs, path::PathBuf, sync::Arc};

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Decoupling {
    pub power: String,
    pub ground: String,
    pub value: String,
    pub center: i32,
    pub trace: i32,
}
#[derive(Debug, Eq, PartialEq)]
pub struct Device {
    pub mpn: String,
    pub package: String,
    pub pattern: Pattern,
    pub pins: Vec<(String, Role)>,
    pub range_mv: Option<(u32, u32)>,
    pub bypass: Vec<Decoupling>,
    pub raw: Value,
    pub digest: String,
    pub indexed: bool,
    pub provisional: bool,
}
fn provisional_root() -> Option<PathBuf> {
    env::var_os("AIEDA_PROVISIONAL_DIR")
        .filter(|v| !v.is_empty())
        .map(PathBuf::from)
}
pub(crate) fn root() -> Res<PathBuf> {
    if let Some(p) = env::var_os("AIEDA_LIBRARY") {
        return Ok(PathBuf::from(p));
    }
    if let Some(p) = env::var_os("CARGO_MANIFEST_DIR") {
        let lib = PathBuf::from(p).join("library");
        if lib.is_dir() {
            return Ok(lib);
        }
    }
    let exe = env::current_exe().map_err(|e| format!("E_LIBRARY {e}"))?;
    for dir in exe.ancestors().skip(1).take(4) {
        let path = dir.join("library");
        if path.is_dir() {
            return Ok(path);
        }
    }
    Err("E_LIBRARY set AIEDA_LIBRARY or install library near executable".into())
}
fn field<'a>(v: &'a Value, k: &str) -> Res<&'a str> {
    v[k].as_str()
        .filter(|s| !s.trim().is_empty())
        .ok_or_else(|| format!("E_DEVICE missing {k}"))
}
fn uint(v: &Value, max: u32) -> Res<u32> {
    v.as_u64()
        .filter(|n| (1..=u64::from(max)).contains(n))
        .map(|n| n as u32)
        .ok_or_else(|| format!("E_DEVICE expected 1..{max}"))
}
pub fn list() -> Res<Value> {
    let mut names = vec![];
    for f in fs::read_dir(root()?).map_err(|e| format!("E_LIBRARY {e}"))? {
        let file = f.map_err(|e| format!("E_LIBRARY {e}"))?.file_name();
        if let Some(m) = file.to_str().and_then(|s| s.strip_suffix(".json")) {
            names.push(m.to_string())
        }
    }
    names.sort();
    Ok(json!({"status":"ok","devices":names}))
}
fn path(mpn: &str) -> Res<PathBuf> {
    if mpn.len() > 40
        || !mpn
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_alphanumeric)
        || !mpn
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"._-+".contains(&c))
    {
        return Err("E_DEVICE invalid part number".into());
    }
    Ok(root()?.join(format!("{mpn}.json")))
}
pub fn load(mpn: &str, seal: bool) -> Res<Arc<Device>> {
    let mut file = path(mpn)?;
    let mut projection = None;
    let mut provisional = false;
    if !file.try_exists().map_err(|e| e.to_string())? && !seal {
        let opt = root()?.join("options/devices").join(format!("{mpn}.json"));
        let system = root()?.join("system/devices").join(format!("{mpn}.json"));
        let power = root()?.join("power/devices").join(format!("{mpn}.json"));
        file = if power.is_file() {
            power
        } else if system.is_file() {
            system
        } else if opt.is_file() {
            opt
        } else {
            if let Some(s) = crate::components::projection(mpn, "devices")? {
                projection = Some(s);
                file
            } else {
                match crate::knowledge::projection(mpn, "devices") {
                    Ok(p) => p,
                    Err(k_err) => {
                        if let Some(pdir) = provisional_root() {
                            let cand = pdir.join(format!("{mpn}.json"));
                            if cand.is_file() {
                                provisional = true;
                                cand
                            } else {
                                return Err(format!("E_DEVICE {mpn} {k_err}"));
                            }
                        } else {
                            return Err(format!("E_DEVICE {mpn} {k_err}"));
                        }
                    }
                }
            }
        };
    }
    let err = |e| format!("E_DEVICE {mpn} {e}");
    if projection.is_none() && fs::metadata(&file).map_err(err)?.len() > 131072 {
        return Err("E_DEVICE model exceeds 128 KiB".into());
    }
    let projected = projection.is_some();
    let data = match projection {
        Some(s) => s,
        None => fs::read_to_string(&file).map_err(err)?,
    };
    let hash = crate::fab::hash(&data);
    let sum = file.with_extension("sha256");
    if !seal && !projected {
        let expected = fs::read_to_string(&sum).map_err(|e| {
            if provisional {
                format!("E_DIGEST provisional device {mpn} requires matching .sha256 sidecar ({e})")
            } else {
                err(e)
            }
        })?;
        if expected.trim() != hash {
            return Err(if provisional {
                format!("E_DIGEST provisional device {mpn} digest mismatch, reseal .sha256")
            } else {
                format!("E_DIGEST device {mpn} changed, review and reseal")
            });
        }
    }
    let raw: Value = serde_json::from_str(&data).map_err(|e| format!("E_DEVICE {mpn} {e}"))?;
    if raw["format"] != 1
        || raw["mpn"] != mpn
        || raw["sources"].as_array().is_none_or(|a| {
            a.is_empty()
                || a.iter()
                    .any(|s| s.as_str().is_none_or(|s| s.trim().is_empty()))
        })
    {
        return Err(format!(
            "E_DEVICE format, source or identity mismatch {mpn}"
        ));
    }
    if provisional {
        if raw["provisional"] != true {
            return Err(format!(
                "E_DEVICE provisional card {mpn} must set \"provisional\": true"
            ));
        }
        let body = raw["body_um"]
            .as_array()
            .filter(|a| a.len() == 2)
            .ok_or_else(|| format!("E_DEVICE provisional card {mpn} requires body_um [w,h]"))?;
        for dim in body {
            let v = uint(dim, 100_000)?;
            if v < 200 {
                return Err(format!(
                    "E_DEVICE provisional card {mpn} body_um must be 200..=100000"
                ));
            }
        }
        let h = uint(&raw["height_um"], 50_000)?;
        if h < 100 {
            return Err(format!(
                "E_DEVICE provisional card {mpn} height_um must be 100..=50000"
            ));
        }
    }
    field(&raw, "manufacturer")?;
    field(&raw, "revision")?;
    let package = lang::ident(field(&raw, "package")?)?;
    let pattern = Pattern::parse(field(&raw, "geometry")?)?;
    if let Some(value) = raw["parameters"].get("value") {
        lang::quoted(&value.to_string())?;
    }
    if matches!(
        package.as_str(),
        "C0402" | "C0805" | "R0805" | "R0603" | "C0603" | "C1206" | "C1210"
    ) && (pattern.count() != 2 || raw["parameters"]["value"].as_str().is_none())
    {
        return Err("E_DEVICE discrete profile requires two pins and value".into());
    }
    let mut pins = vec![];
    let mut names = BTreeSet::new();
    for p in raw["pins"].as_array().ok_or("E_DEVICE expected pins")? {
        let name = lang::ident(field(p, "name")?)?;
        if p["number"].as_u64() != Some(1 + pins.len() as u64) || !names.insert(name.clone()) {
            return Err("E_DEVICE expected unique names and consecutive pad numbers".into());
        }
        let role = match field(p, "role")? {
            "gpio" => Role::Gpio,
            "nc" => Role::Nc,
            "cap_out" => Role::CapOut,
            s => Role::parse(s)?,
        };
        pins.push((name, role));
    }
    if pins.len() != pattern.count() {
        return Err(format!("E_DEVICE {mpn} pin/footprint count mismatch"));
    }
    let range_mv = if let Some(r) = raw.get("supply_mv") {
        let lo = uint(&r[0], 60000)?;
        let hi = uint(&r[1], 60000)?;
        if lo > hi || r.as_array().is_none_or(|a| a.len() != 2) {
            return Err("E_DEVICE invalid supply range".into());
        }
        Some((lo, hi))
    } else {
        None
    };
    if pins.iter().any(|(_, r)| *r == Role::PowerIn) && range_mv.is_none() {
        return Err("E_DEVICE power input requires supply_mv".into());
    }
    if let Some(func) = raw.get("functions") {
        for (name, description) in func.as_object().ok_or("E_DEVICE functions object")? {
            if !names.contains(name) || !description.is_string() {
                return Err("E_DEVICE invalid pin function".into());
            }
        }
    }
    let mut bypass = vec![];
    let limits = raw["constraints"]
        .as_object()
        .ok_or("E_DEVICE constraints object")?;
    for (key, data) in limits {
        let items = data
            .as_array()
            .ok_or("E_DEVICE expected constraint array")?;
        for c in items {
            match key.as_str() {
                "bypass" => {
                    let power = field(c, "pin")?.to_string();
                    let ground = field(c, "return")?.to_string();
                    if !pins.iter().any(|(n, r)| {
                        *n == power && matches!(r, Role::PowerIn | Role::Source(_) | Role::CapOut)
                    }) || !pins
                        .iter()
                        .any(|(n, r)| *n == ground && *r == Role::GroundIn)
                    {
                        return Err("E_DEVICE invalid bypass pins".into());
                    }
                    bypass.push(Decoupling {
                        power,
                        ground,
                        value: field(c, "value")?.into(),
                        center: uint(&c["center_um"], 50000)? as i32,
                        trace: uint(&c["trace_um"], 100000)? as i32,
                    })
                }
                "tie" => {
                    if c.as_array().is_none_or(|x| {
                        x.len() != 2
                            || x.iter()
                                .any(|v| v.as_str().is_none_or(|k| !names.contains(k)))
                    }) {
                        return Err("E_DEVICE tie needs two valid pins".into());
                    }
                }
                _ => return Err(format!("E_DEVICE unsupported constraint {key}")),
            }
        }
        if !matches!(key.as_str(), "bypass" | "tie") {
            return Err(format!("E_DEVICE unsupported constraint {key}"));
        }
    }
    if seal {
        fs::write(sum, format!("{hash}\n")).map_err(err)?
    }
    Ok(Arc::new(Device {
        mpn: mpn.into(),
        package,
        pattern,
        pins,
        range_mv,
        bypass,
        raw,
        digest: hash,
        indexed: projected,
        provisional,
    }))
}
pub fn query(mpn: &str, select: Option<&str>) -> Res<Value> {
    let d = load(mpn, false)?;
    let mut answer = match select {
        None => d.raw.clone(),
        Some(s) if s.starts_with("pin.") => {
            let pin = &s[4..];
            let i = d
                .pins
                .iter()
                .position(|(n, _)| n == pin)
                .or_else(|| pin.parse::<usize>().ok()?.checked_sub(1))
                .filter(|&i| i < d.pins.len())
                .ok_or("E_PIN unknown device terminal")?;
            json!({"pin":d.raw["pins"][i],"function":d.raw["functions"][&d.pins[i].0]})
        }
        Some(s) => json!({"field":s,"value":d.raw.get(s).ok_or("E_DEVICE unknown field")?}),
    };
    answer["mpn"] = json!(mpn);
    answer["revision"] = d.raw["revision"].clone();
    answer["sha256"] = json!(d.digest);
    if d.provisional {
        answer["provisional"] = json!(true);
        answer["library_tier"] = json!("provisional");
    }
    Ok(answer)
}
