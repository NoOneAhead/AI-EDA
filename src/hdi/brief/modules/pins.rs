//! Select whole peripheral groups from the same device tables as the intent compiler.
use super::*;
use crate::design;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Group {
    kind: String,
    unit: String,
    config: Option<String>,
    bind: Map<String, String>,
    role: Option<String>,
}

pub(in crate::hdi) fn apply(root: &mut Value, spec: &Value, mpn: &str) -> V {
    let table = design::table("mux", mpn)?;
    let caps = design::table("mux_caps", mpn)?;
    let groups: Vec<Group> = parse(spec)?;
    require(
        (1..=24).contains(&groups.len()) && table["id"] == mpn && caps["id"] == mpn,
        "controller mux identity",
    )?;
    let mut taken = Set::new();
    let mut pins = Set::new();
    let mut mapping = json!({});
    let mut directions = json!({});
    let mut selected = vec![];
    for g in groups {
        let kind = g.kind.as_str();
        require(
            taken.insert(g.unit.clone())
                && matches!(kind, "uart" | "gpio" | "debug" | "boot")
                && (kind == "gpio" || g.role.is_none()),
            "peripheral unit conflict or direction",
        )?;
        let (pads, config) = if kind == "boot" {
            require(
                g.config.is_none()
                    && caps["boot"]
                        .as_array()
                        .is_some_and(|a| a.contains(&json!(g.unit))),
                "undeclared strap",
            )?;
            (vec![g.unit.clone()], json!("input strap"))
        } else {
            let candidates: Vec<_> = table["groups"][kind]
                .as_array()
                .ok_or("E_MUX group")?
                .iter()
                .filter(|v| {
                    v["unit"] == g.unit && g.config.as_ref().is_none_or(|k| v["config"] == *k)
                })
                .collect();
            require(candidates.len() == 1, "mux selection absent or ambiguous")?;
            (
                parse(&candidates[0]["pins"])?,
                candidates[0]["config"].clone(),
            )
        };
        let modes = design::pin_modes(kind);
        require(
            modes.len() == g.bind.len() && modes.len() == pads.len(),
            "mux arity",
        )?;
        for ((signal, default), pin) in modes.into_iter().zip(&pads) {
            let net = g.bind.get(signal).ok_or("E_MUX signal name")?;
            let role = if kind == "boot" {
                "input"
            } else {
                g.role.as_deref().unwrap_or(default)
            };
            require(
                matches!(role, "input" | "output" | "io")
                    && pins.insert(pin.clone())
                    && mapping.get(net).is_none()
                    && root["definitions"]["project_root"]["globals"]
                        .as_array()
                        .is_some_and(|a| a.contains(&json!(net))),
                "mux pin conflict, unbound net or direction",
            )?;
            mapping[net] = json!(pin);
            directions[net] = json!(role);
        }
        selected.push(json!({"kind":kind,"unit":g.unit,"config":config,"pins":pads,"bind":g.bind}));
    }
    root["mux"] = mapping;
    root["directions"] = directions;
    Ok(json!({"mpn":mpn,"sha256":table["sha256"],"capabilities":caps["sha256"],"groups":selected}))
}
