//! Signal-only alternatives for logic headers on a separately regulated board.
//! Keep the dedicated external rail and direct debug voltage reference.
use super::*;

fn function(a: &Value) -> Option<&'static str> {
    let signals = a.as_object()?;
    if signals.len() != 2 {
        return None;
    }
    let assigned = |pin: &str, role: &str| a[pin]["role"] == role;
    if assigned("RX", "input") && assigned("TX", "output") {
        Some("uart")
    } else if assigned("SCL", "open_drain") && assigned("SDA", "open_drain") {
        Some("i2c")
    } else {
        None
    }
}

fn eligible(
    c: &Circuit,
    block: &Value,
    header: &Value,
    required: &Set<String>,
) -> Res<Option<usize>> {
    let a = &block["assignments"];
    if function(a).is_none() {
        return Ok(None);
    }
    let id = text(block, "header")?;
    require(header["id"] == id, "header owner")?;
    let pins = header["pins"].as_array().ok_or("E_HEADER pins")?;
    let mut refs = Vec::new();
    let mut pads = Set::new();
    for z in a.as_object().ok_or("E_HEADER assignments")?.values() {
        let p: usize = parse(&z["header_pin"])?;
        require(
            p > 0 && p <= pins.len() && pads.insert(p) && pins[p - 1] == z["net"],
            "header function",
        )?;
    }
    for (i, value) in pins.iter().enumerate() {
        let pad = format!("{id}.{}", i + 1);
        require(
            c.symbol_net(&pad)? == value.as_str().ok_or("E_HEADER binding")?,
            "header terminal",
        )?;
        if value == "VCC" {
            if required.contains(&pad) || c.roles.get(&pad).is_none_or(|v| v != "passive") {
                return Ok(None);
            }
            refs.push(i);
        } else if value != "GND" && !pads.contains(&(i + 1)) {
            return Ok(None);
        }
    }
    Ok((refs.len() == 1 && pins.iter().any(|v| v == "GND")).then(|| refs[0]))
}

// Caller keeps the original as a separate, unchanged candidate. Supply
// analysis, placement, routing and manufacturing checks must run again.
pub(super) fn signal_only(c: &Circuit, old: &Value) -> Res<Option<Circuit>> {
    if !c.interface["split"].is_object() {
        return Ok(None);
    }
    let mut required = Set::new();
    for e in old["power"]["endpoints"]
        .as_array()
        .ok_or("E_HEADER endpoints")?
    {
        for rail in e["request"]["rails"].as_array().ok_or("E_HEADER rails")? {
            for load in rail["loads"].as_array().ok_or("E_HEADER loads")? {
                required.insert(c.ordinal(text(load, "pin")?)?.to_owned());
            }
        }
    }
    let mut d = copy(c);
    let mut omitted = Vec::new();
    let mut retained = false;
    let headers = &c.interface["headers_override"];
    for item in old["design"]["trace"]["mux"]["selected"]
        .as_array()
        .ok_or("E_HEADER mux")?
    {
        let id = text(item, "header")?;
        let key = text(item, "interface")?;
        let header = &headers[key];
        let Some(i) = eligible(c, item, header, &required)? else {
            if item["assignments"]["SWDIO"].is_object()
                && header["pins"]
                    .as_array()
                    .is_some_and(|p| p.iter().any(|v| v == "VCC"))
            {
                retained = true;
            }
            continue;
        };
        let label = (i + 1).to_string();
        let pad = format!("{id}.{label}");
        let part =
            d.a.parts
                .iter_mut()
                .find(|p| p["id"] == id)
                .ok_or("E_HEADER part")?;
        let site = part["package"]["sites"]
            .as_array_mut()
            .ok_or("E_HEADER package")?
            .iter_mut()
            .find(|p| p[0] == label)
            .ok_or("E_HEADER site")?;
        require(site[2] == "passive", "header supply role")?;
        site[2] = json!("unused");
        let bind = part["bind"].as_object_mut().ok_or("E_HEADER terminals")?;
        require(bind.remove(&label) == Some(json!("VCC")), "logic reference")?;
        let supply = d.a.nets.get_mut("VCC").ok_or("E_HEADER VCC")?;
        let count = supply.len();
        supply.retain(|p| p != &pad);
        require(
            !d.a.nc.contains(&pad) && supply.len() + 1 == count,
            "reference collision",
        )?;
        d.a.nc.push(pad.clone());
        d.interface["headers_override"][key]["pins"][i] = json!("");
        d.moves.push(json!({"id":id,"pin":label,"from":"VCC","to":"NC","purpose":"signal_only_header","interface":key}));
        omitted.push(pad);
    }
    if !retained || omitted.is_empty() {
        return Ok(None);
    }
    omitted.sort();
    d.interface["split"]["signal_only"] = json!(omitted);
    d.interface["split"]["scope"] = json!(
        "Power is available on the dedicated external pair. Signal-only headers retain ground and data. The debug reference remains directly connected to the logic rail. No reverse injection."
    );
    Ok(Some(d))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn reject_debug_or_mixed_headers() {
        assert_eq!(
            function(&json!({"TX":{"role":"output"},"RX":{"role":"input"}})),
            Some("uart")
        );
        assert_eq!(
            function(&json!({"SCL":{"role":"open_drain"},"SDA":{"role":"open_drain"}})),
            Some("i2c")
        );
        for x in [
            json!({"SWDIO":{"role":"io"},"SWCLK":{"role":"input"}}),
            json!({"RX":{"role":"input"},"TX":{"role":"input"}}),
            json!({"SCL":{"role":"open_drain"},"SDA":{"role":"open_drain"},"IRQ":{"role":"input"}}),
        ] {
            assert_eq!(function(&x), None);
        }
    }
}
