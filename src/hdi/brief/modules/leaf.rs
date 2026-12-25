//! Lower a catalog part to a leaf of the existing hierarchy. Only pad bindings,
//! external connector roles and explicit decoupling relationships cross the API.
use super::*;
use crate::{erc::Role, lang::ident};

fn pad_index(d: &crate::catalog::Device, id: &str, key: &str) -> Res<usize> {
    let mpn = &d.mpn;
    d.pins
        .iter()
        .position(|(name, _)| name == key)
        .or_else(|| {
            key.parse::<usize>()
                .ok()
                .filter(|n| (1..=d.pins.len()).contains(n) && n.to_string() == key)
                .map(|n| n - 1)
        })
        .ok_or_else(|| {
            format!(
                "E_MODULE {id}.{key} unknown pad on {mpn}, use names or 1..{}",
                d.pins.len()
            )
        })
}

/// A change may name the same physical pad by either accepted spelling.
/// Retain the original key so edit replay agrees with a literal cold rebuild.
pub(in crate::hdi) fn binding_key(item: &Value, requested: &str) -> Res<String> {
    let id = text(item, "id")?;
    let d = crate::catalog::load(text(item, "mpn")?, false).map_err(|e| format!("{e} at {id}"))?;
    let i = pad_index(&d, id, requested)?;
    let bound = item["bind"]
        .as_object()
        .ok_or_else(|| format!("E_MODULE {id}.bind expected pad map"))?;
    let name = &d.pins[i].0;
    let number = (i + 1).to_string();
    let by_number = bound.contains_key(&number) && pad_index(&d, id, &number)? == i;
    if name != &number && bound.contains_key(name) && by_number {
        return Err(format!(
            "E_MODULE {id}.{name} duplicate binding of pad {number}"
        ));
    }
    if by_number {
        Ok(number)
    } else if bound.contains_key(name) {
        Ok(name.clone())
    } else {
        Ok(requested.to_owned())
    }
}

pub(super) fn part(item: &Value, globals: &mut Set<String>) -> V {
    let id = text(item, "id")?;
    let mpn = text(item, "mpn")?;
    for k in item
        .as_object()
        .ok_or("E_MODULE device declaration")?
        .keys()
    {
        if !matches!(
            k.as_str(),
            "id" | "mpn" | "bind" | "roles" | "bypass" | "mux"
        ) {
            return Err(format!("E_MODULE {id}.{k} not allowed on a catalog part"));
        }
    }
    let d = crate::catalog::load(mpn, false).map_err(|e| format!("{e} at {id}"))?;
    let pad = |key: &str| pad_index(&d, id, key);
    let mut pins = vec![None; d.pins.len()];
    for (key, value) in item["bind"]
        .as_object()
        .ok_or_else(|| format!("E_MODULE {id}.bind expected pad map"))?
    {
        let i = pad(key)?;
        let net = value
            .as_str()
            .ok_or_else(|| format!("E_MODULE {id}.{key} expected net name or -"))?;
        if pins[i].replace(net).is_some() {
            return Err(format!(
                "E_MODULE {id}.{key} duplicate binding of pad {}",
                i + 1
            ));
        }
        if net != "-" {
            globals.insert(ident(net)?);
        }
    }
    for (i, net) in pins.iter().enumerate() {
        if net.is_none() {
            return Err(format!(
                "E_MODULE {id}.{} missing pad {} on {mpn}, bind a net or explicit -",
                d.pins[i].0,
                i + 1
            ));
        }
    }
    let mut leaf = json!({"ref":id,"mpn":mpn,"pins":pins});
    if let Some(roles) = item.get("roles") {
        let roles = roles
            .as_object()
            .filter(|r| !r.is_empty())
            .ok_or("E_MODULE expected connector roles")?;
        for (key, role) in roles {
            let i = pad(key)?;
            let k = (i + 1).to_string();
            let declared = Role::parse(role.as_str().ok_or("E_MODULE connector role")?)?;
            let ptype = d.raw["parameters"]["type"].as_str();
            let connector_ok = ptype == Some("connector")
                && matches!(declared, Role::Ground | Role::Source(_) | Role::Output);
            let power_stage_ok = matches!(ptype, Some("inductor" | "resistor" | "diode" | "schottky"))
                && matches!(declared, Role::Source(_));
            if d.pins[i].1 != Role::Passive
                || pins[i] == Some("-")
                || leaf["roles"].get(&k).is_some()
                || !(connector_ok || power_stage_ok)
            {
                return Err(format!(
                    "E_MODULE {id}.{key} expected one connected external source, ground or output"
                ));
            }
            leaf["roles"][&k] = role.clone();
        }
    }
    if let Some(anchor) = item.get("bypass") {
        let (target, pin) = anchor
            .as_str()
            .and_then(|a| a.split_once('.'))
            .ok_or("E_BYPASS expected reference.pin")?;
        ident(target)?;
        if let Ok(n) = pin.parse::<usize>() {
            require(n > 0 && n.to_string() == pin, "noncanonical bypass pad")?;
        } else {
            ident(pin)?;
        }
        leaf["bypass"] = anchor.clone();
    }
    if item.get("mux").is_some() {
        require(
            d.pins.iter().any(|(_, role)| *role == Role::Gpio),
            "mux requires a GPIO device",
        )?;
        leaf["mux"] = json!(true);
    }
    Ok(leaf)
}
