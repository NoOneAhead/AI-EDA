//! A second, independently regulated output at the designated load port.
//! This is an alternative power tree, never parallel regulator operation.
use super::*;

pub(super) fn split(c: &Circuit, old: &Value, b: &Book) -> Res<Circuit> {
    let (reg, _) = owners(c, old)?;
    let [p, g] = external(old)?;
    let (header, pin) = p.split_once('.').ok_or("E_SUPPLY external terminal")?;
    let idx = pin
        .parse::<usize>()
        .ok()
        .and_then(|n| n.checked_sub(1))
        .ok_or("E_SUPPLY header ordinal")?;
    let mut headers = old["design"]["trace"]["headers"].clone();
    require(
        headers["supply"]["id"] == header
            && headers["supply"]["pins"][idx] == "VCC"
            && c.symbol_net(&p)? == "VCC"
            && c.symbol_net(&g)? == "GND",
        "external terminal pair",
    )?;
    headers["supply"]["pins"][idx] = json!("VEXT");
    let mut d = copy(c);
    let header_part =
        d.a.parts
            .iter_mut()
            .find(|k| k["id"] == header)
            .ok_or("E_SUPPLY source header")?;
    require(
        header_part["bind"][pin] == "VCC" && !d.a.nets.contains_key("VEXT"),
        "external binding",
    )?;
    header_part["bind"][pin] = json!("VEXT");
    d.a.nets
        .get_mut("VCC")
        .ok_or("E_SUPPLY VCC")?
        .retain(|k| k != &p);

    d.a.nets.insert("VEXT".into(), vec![p.clone()]);
    let cfg = &b.interfaces;
    let regulator_key = ["base", "candidate"]
        .into_iter()
        .find(|k| cfg[*k] == c.a.bom[reg])
        .ok_or("E_SUPPLY unregistered regulator")?;
    let mut add = |prefix: &str, key: &str, nets: &[&str], roles: &[&str]| -> Res<String> {
        let id = (1..=128)
            .map(|n| format!("{prefix}{n}"))
            .find(|k| !d.a.bom.contains_key(k))
            .ok_or("E_SUPPLY reference")?;
        let mpn = text(cfg, key)?;
        let rec = b.get(mpn)?;
        rec.screen(150, 80, 250)?;
        require(rec.functions.len() == roles.len(), "generated pin count")?;
        d.a.add(b, &id, mpn, Assignment::ordered(nets))?;
        // The base card gets its final courtyard from the registered
        // footprint revision after the original envelope is checked.
        if key == "candidate" {
            let part = d.a.parts.last_mut().ok_or("E_SUPPLY external LDO")?;
            part["package"]["court"] = json!(400);
        }
        for (i, f) in rec.functions.iter().enumerate() {
            let terminal = format!("{id}.{}", i + 1);
            require(
                d.map.insert(terminal.clone(), terminal.clone()).is_none()
                    && d.map
                        .insert(format!("{id}.{f}"), terminal.clone())
                        .is_none()
                    && d.roles.insert(terminal, roles[i].into()).is_none(),
                "external role collision",
            )?;
        }
        d.interface["ratings"][&id] =
            json!({"mpn":mpn,"parameters":rec.parameters,"limits":rec.limits,"source":rec.source});
        d.moves
            .push(json!({"id":id,"old":null,"new":mpn,"purpose":"separate external output"}));
        Ok(id)
    };
    let aux = add(
        "U",
        regulator_key,
        &["VIN", "GND", "VIN", "", "VEXT"],
        &["power_in", "ground_in", "input", "nc", "source(3.3V)"],
    )?;
    let passive = &["passive", "passive"];
    let ci = add("C", "bulk", &["VIN", "GND"], passive)?;
    let co = add("C", "bulk", &["VEXT", "GND"], passive)?;
    let load = add("R", "preload", &["VEXT", "GND"], passive)?;
    d.bypass
        .push((format!("{ci}.1"), format!("{aux}.1"), 3000, 4000));
    d.bypass
        .push((format!("{co}.1"), format!("{aux}.5"), 3000, 4000));
    d.interface["headers_override"] = headers;
    d.interface["split"] = json!({"reg":aux,"local":reg,"port":[p,g],"preload":load,"new":[aux,ci,co,load],"cin":ci,"cout":co,"net":"VEXT",
 "scope":"External supply only on the dedicated pair. VCC on digital headers is a voltage reference, not a second output. Common ground. Do not tie outputs or drive an unpowered board."});
    Ok(d)
}

pub(super) fn assign(q: &mut Value, c: &Circuit) -> Res<()> {
    let d = &c.interface["split"];
    if d.is_null() {
        return Ok(());
    }
    let rules = &mut q["board"]["rules"];
    rules["width_um"]["VEXT"] = rules["width_um"]["VCC"].clone();
    rules["power"]["paths"]
        .as_array_mut()
        .ok_or("E_SUPPLY paths")?
        .push(json!({"net":"VEXT","terminals":c.a.nets["VEXT"],"vias":1}));
    // Generic spacing policy: keep converters apart without crossing
    // the power connector's reachable portion of the board.
    let side = parse::<Pt>(&q["board"]["size"])?;
    let separation = side.0.min(side.1) * 11 / 40;
    let lead = text(d, "reg")?;
    let bias = text(d, "preload")?;
    let dist = json!([d["local"], lead, separation, 64000]);
    q["board"]["rules"]["distance"] = json!([dist]);
    let near = q["placement"]["near"]
        .as_array_mut()
        .ok_or("E_SUPPLY near")?;
    near.push(json!([
        format!("{lead}.5"),
        d["port"][0],
        separation * 3 / 2
    ]));
    near.push(json!([format!("{bias}.1"), format!("{lead}.5"), 7500]));
    Ok(())
}

// Remove only the precise source-side assignment being transferred. The
// physical external pair and the full specified current reappear on VEXT.
pub(super) fn local_request(old: &Value, d: &Value) -> V {
    let mut q = old.clone();
    let endpoints = q["power"]["endpoints"]
        .as_array_mut()
        .ok_or("E_SUPPLY corners")?;
    for x in endpoints {
        let loads = x["request"]["rails"][1]["loads"]
            .as_array_mut()
            .ok_or("E_SUPPLY loads")?;
        let index = loads
            .iter()
            .position(|t| t["pin"] == d["port"][0] && t["return"] == d["port"][1])
            .ok_or("E_SUPPLY switched load")?;
        let row = loads.remove(index);
        require(
            (number(&row, "amps")? * 1e3 - number(&old["intent"], "external_ma")?).abs() < 1e-9,
            "external current",
        )?;
    }
    Ok(q)
}

pub(super) fn distribute(
    c: &Circuit,
    r: &Value,
    w: &mut Value,
    loads: &mut Vec<Value>,
    bias_ma: f64,
    iq: f64,
) -> Res<(f64, f64)> {
    let d = &c.interface["split"];
    let aux = text(d, "reg")?;
    require(
        c.interface["ratings"][aux] == c.interface["ratings"][text(d, "local")?],
        "both supply ratings",
    )?;
    let external = number(r, "external_ma")? * 1e-3;
    let bias = bias_ma * 1e-3;
    let v = number(&loads[1], "voltage_v")?;
    let vin = number(&loads[0], "voltage_v")?;
    let load = external + bias;
    let power = (vin - v) * load + vin * iq;
    let pre = text(d, "preload")?;
    let feed = format!("{aux}.5");
    let ground = format!("{aux}.2");
    let input = format!("{aux}.1");
    let source = [feed.clone(), ground.clone()];
    for pin in [&feed, &ground, &input] {
        w[pin] = json!(power / 3.);
    }
    w[format!("{pre}.1")] =
        json!(bias * number(r, "rail_v")? * (1. + number(r, "output_tolerance")?));
    let [p, g]: [String; 2] = parse(&d["port"])?;
    require(
        c.symbol_net(&p)? == "VEXT"
            && c.symbol_net(&g)? == "GND"
            && c.symbol_net(&format!("{aux}.OUT"))? == "VEXT"
            && c.symbol_net(&format!("{aux}.IN"))? == "VIN"
            && c.symbol_net(&format!("{aux}.EN"))? == "VIN"
            && c.symbol_net(&format!("{pre}.1"))? == "VEXT"
            && c.symbol_net(&format!("{pre}.2"))? == "GND",
        "external island",
    )?;
    loads.insert(
        1,
        json!({"source":loads[0]["source"],"sink":[input,ground],"amps":load+iq,"voltage_v":vin}),
    );
    loads.push(json!({"source":source,"sink":[p,g],"voltage_v":v,"amps":external}));
    loads.push(json!({"source":source,"sink":[format!("{pre}.1"),format!("{pre}.2")],"voltage_v":v,"amps":bias}));
    Ok((load, power))
}

// Reuse a checked E-series member already present in the actual circuit.
// Only passives between the rail and an MCU open-drain net are eligible.
pub(super) fn pull(c: &Circuit, old: &Value) -> Res<Circuit> {
    let (_, mcu) = owners(c, old)?;
    let mut out = copy(c);
    let mut pins = Set::new();
    for signals in c.a.nets.values() {
        if !signals.iter().any(|pin| {
            pin.split_once('.').is_some_and(|(owner, _)| owner == mcu)
                && c.roles.get(pin).is_some_and(|role| role == "open_drain")
        }) {
            continue;
        }
        for pin in signals {
            let id = pin.split_once('.').ok_or("E_SUPPLY pin")?.0;
            if c.a.bom[id] == text(&old["pull"], "mpn")?
                && c.symbol_net(&format!("{id}.1"))? == "VCC"
            {
                pins.insert(id.to_owned());
            }
        }
    }
    require(pins.len() == 2, "I2C pair")?;
    let cfg = &c.interface["ratings"];
    let old_r = number(&old["pull"], "ohm")?;
    let cap = number(&old["intent"], "bus_pf")?;
    let mut ranked = vec![];
    for p in &c.a.parts {
        let id = text(p, "id")?;
        let mpn = text(p, "mpn")?;
        if mpn.starts_with("CRCW0805") && mpn.ends_with("FKEA") && p["package"]["kind"] == "R0805" {
            let Some(v) = cfg[id]["parameters"]["value"]
                .as_str()
                .and_then(|s| s.strip_suffix('k'))
                .and_then(|s| s.parse::<f64>().ok())
            else {
                continue;
            };
            let r = v * 1e3;
            let [min_t, max_t]: [f64; 2] =
                parse(&old["intent"]["ambient_c"]).map_err(|e| format!("E_SUPPLY limits {e}"))?;
            let dt = (min_t - 20.)
                .abs()
                .max((max_t + number(&old["intent"], "max_rise_c")? - 20.).abs())
                * 100e-6;
            let high = number(&old["intent"], "rail_v")?
                * (1. + number(&old["intent"], "output_tolerance")?);
            let min_r = r * 0.99 * (1. - dt);
            let tr = (7f64 / 3.).ln() * r * 1.01 * (1. + dt) * cap * 1e-3;
            if r < old_r
                && (high - 0.4) / min_r <= 0.003
                && tr <= number(&old["pull"], "rise_limit_ns")?
            {
                ranked.push((r, id, p));
            }
        }
    }
    ranked.sort_by(|a, b| b.0.total_cmp(&a.0));
    let &(r, source, p) = ranked.first().ok_or("E_SUPPLY no tighter resistor")?;
    let new = text(p, "mpn")?;
    for id in &pins {
        let part = out
            .a
            .parts
            .iter_mut()
            .find(|k| k["id"] == *id)
            .ok_or("E_SUPPLY resistor")?;
        require(
            part["package"]["lands"] == p["package"]["lands"]
                && part["package"]["sites"] == p["package"]["sites"]
                && cfg[source]["mpn"] == new,
            "compatible pull footprint",
        )?;
        part["package"] = p["package"].clone();
        part["mpn"] = json!(new);
        out.interface["ratings"][id] = cfg[source].clone();
        let previous = out.a.bom.insert(id.clone(), new.to_owned());
        out.moves
            .push(json!({"id":id,"old":previous,"new":new,"purpose":"I2C edge budget"}));
    }
    out.interface["pull_override"] =
        json!({"ids":pins,"mpn":new,"ohm":r,"previous_ohm":old_r,"source":cfg[source]["source"]});
    Ok(out)
}

// Rebuild both logical endpoint load lists with the selected resistance.
// The pull current is enclosed by a continuously asserted low rail here.
pub(super) fn current_request(c: &Circuit, old: &Value, spec: &Value) -> V {
    let mut q = old.clone();
    let resistance = number(spec, "ohm")?;
    let tolerance = number(&old["pull"], "tolerance")?;
    require(
        tolerance == 0.01 && resistance > 0.,
        "selected pull tolerance",
    )?;
    q["pull"]["ohm"] = json!(resistance);
    q["pull"]["mpn"] = spec["mpn"].clone();
    let mut sources = Set::new();
    for id in parse::<Vec<String>>(&spec["ids"])? {
        sources.insert(id);
    }
    for endpoint in q["power"]["endpoints"]
        .as_array_mut()
        .ok_or("E_SUPPLY endpoints")?
    {
        let r = &mut endpoint["request"];
        let mut updated = 0;
        let (id, _) = owners(c, old)?;
        let high = number(&old["intent"], "rail_v")?
            * (1. + number(&c.interface["ratings"][id]["limits"], "output_tolerance")?);
        for row in r["rails"][1]["loads"]
            .as_array_mut()
            .ok_or("E_SUPPLY branch")?
        {
            let id = text(row, "pin")?.split_once('.').ok_or("E_SUPPLY term")?.0;
            if sources.contains(id) {
                let amps = high / (resistance * (1. - tolerance));
                row["amps"] = json!(amps);
                updated += 1;
            }
        }
        require(updated == sources.len(), "pull-up current map")?;
    }
    Ok(q)
}

// Both the logic-only compiler and the routed request carry the trace.
// A routed request can additionally mirror the external pair at its root.
fn external(old: &Value) -> Res<[String; 2]> {
    let v = &old["design"]["trace"]["extras"]["external"];
    let pair: [String; 2] = parse(v).map_err(|e| format!("E_SUPPLY external {e}"))?;
    require(
        old.get("external").is_none_or(|a| a == v) && pair[0] != pair[1],
        "conflicting external supply ports",
    )?;
    Ok(pair)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn take_ports_from_the_logic_trace_and_reject_a_stale_routed_copy() {
        let mut q = json!({"design":{"trace":{"extras":{"external":["K.5","K.6"]}}}});
        assert_eq!(external(&q).unwrap(), ["K.5", "K.6"]);
        q["external"] = json!(["K.5", "K.6"]);
        assert!(external(&q).is_ok());
        q["external"] = json!(["K.6", "K.5"]);
        assert!(external(&q).is_err());
        q["design"]["trace"]["extras"] = Value::Null;
        assert!(external(&q).is_err());
    }
}
