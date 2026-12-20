//! Resolve local, typed module instances with the existing hierarchy compiler.
//! Only an intent crosses the boundary. No inline definitions, placements or copper.
use super::*;
pub(in crate::hdi) mod access;
mod declaration;
mod leaf;
pub(in crate::hdi) use leaf::binding_key;
pub(in crate::hdi) mod physical;
pub(in crate::hdi) mod pins;
pub(in crate::hdi) mod transfer;
use crate::system::hierarchy;
use assembly::{number, text};

#[cfg(test)]
fn resolve(instances: &Value) -> V {
    resolve_with_mechanics(instances, &mut Set::new())
}

fn resolve_with_mechanics(instances: &Value, mechanical: &mut Set<String>) -> V {
    let list = instances.as_array().ok_or("E_MODULE instances")?;
    require((2..=128).contains(&list.len()), "instance count 2..128")?;
    let mut ids = Set::new();
    let mut parts = vec![];
    let mut definitions = json!({});
    let mut globals = Set::new();
    let mut children = vec![];
    let mut controller = None;
    let mut extension = None;
    for instance in list {
        let id = text(instance, "id")?;
        if !ids.insert(crate::lang::ident(id)?) {
            return Err(format!("E_MODULE duplicate instance {id}"));
        }
        if instance.get("mpn").is_some() {
            parts.push(leaf::part(instance, &mut globals)?);
            if let Some(mux) = instance.get("mux") {
                require(
                    controller
                        .replace((text(instance, "mpn")?.to_owned(), mux.clone()))
                        .is_none(),
                    "one pin-mapped controller",
                )?;
            }
            continue;
        }
        require(children.len() < 16, "module count exceeds 16")?;
        require(
            instance.as_object().is_some_and(|o| {
                o.keys().all(|k| {
                    matches!(
                        k.as_str(),
                        "id" | "module" | "requires" | "bind" | "params" | "mux"
                    )
                })
            }),
            "module declaration",
        )?;
        let name = text(instance, "module")?;
        let mut def = hierarchy::library(name, text(instance, "requires")?)?;
        declaration::parameters(instance, &def)?;
        // Only library leaves containing actual mechanical features may
        // have neither pins nor a component owner beside a host provider.
        if def["holes"].as_array().is_some_and(|a| !a.is_empty())
            && def["ports"].as_object().is_some_and(|o| o.is_empty())
            && def["parts"].as_array().is_some_and(Vec::is_empty)
            && def["instances"].as_array().is_none_or(Vec::is_empty)
        {
            mechanical.insert(id.to_owned());
        }
        let mut child = instance.clone();
        let mux = child.as_object_mut().unwrap().remove("mux");
        let mut target = None;
        for p in def["parts"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|p| p["mux"] == true)
        {
            require(
                target.replace(text(p, "mpn")?.to_owned()).is_none(),
                "one pin-mapped controller",
            )?;
        }
        if let Some(mpn) = target {
            require(
                controller
                    .replace((mpn, mux.ok_or("E_MUX pin groups required")?))
                    .is_none(),
                "one pin-mapped controller",
            )?;
        } else if let Some(groups) = mux {
            require(
                def["constraints"]["provider"] == "mcu_design"
                    && extension.replace(groups).is_none(),
                "mux requires one controller",
            )?;
        }
        child["prefix"] = json!(format!("{id}_"));
        let ports = child["bind"].as_object_mut().ok_or_else(|| {
            declaration::port(instance, "bind", "expected port map", def["ports"].clone())
        })?;
        if let Some(v) = def["constraints"].get("vector").cloned() {
            let key = text(&v, "name")?;
            let wires: Vec<String> = parse(&ports.remove(key).unwrap_or_default())
                .map_err(|_| declaration::port(instance, key, "expected port vector", v.clone()))?;
            let range = parse::<usize>(&v["min"])?..=parse::<usize>(&v["max"])?;
            if !range.contains(&wires.len()) || wires.len() > 32 {
                return Err(declaration::port(
                    instance,
                    key,
                    "port vector width",
                    v.clone(),
                ));
            }
            for (i, net) in wires.into_iter().enumerate() {
                let pin = format!("{key}{}", i + 1);
                require(
                    ports.insert(pin.clone(), json!(net)).is_none()
                        && def["ports"].get(&pin).is_none(),
                    "duplicate vector port",
                )?;
                def["ports"][pin] = v["role"].clone();
            }
        }
        for wire in ports.values() {
            globals.insert(crate::lang::ident(
                wire.as_str().ok_or("E_MODULE scalar binding")?,
            )?);
        }
        require(
            definitions.get(name).is_none_or(|d| *d == def),
            "incompatible module definitions",
        )?;
        definitions[name] = def;
        children.push(child);
    }
    // A versioned peripheral can request extra controller ports. The
    // controller must still explicitly bind them, regardless of order.
    let mut extensions = Map::new();
    for def in definitions.as_object().unwrap().values() {
        if let Some(ports) = def["constraints"]["host_ports"].as_object() {
            for (k, v) in ports {
                require(
                    extensions
                        .insert(k.clone(), v.clone())
                        .is_none_or(|old| old == *v),
                    "peripheral host port type",
                )?;
            }
        }
    }
    for host in definitions
        .as_object_mut()
        .unwrap()
        .values_mut()
        .filter(|d| d["constraints"]["provider"] == "mcu_design")
    {
        for (k, v) in &extensions {
            require(host["ports"].get(k).is_none(), "controller port collision")?;
            host["ports"][k] = v.clone();
        }
    }
    declaration::bindings(&children, &definitions)?;
    definitions["project_root"] = json!({"id":"project_root","version":"1.0.0","parts":parts,"ports":{},"globals":globals,"instances":children});
    let mut root = json!({"module":"project_root","definitions":definitions});
    let selected = if let Some((mpn, spec)) = controller {
        require(
            definitions
                .as_object()
                .unwrap()
                .values()
                .all(|m| m["constraints"].get("provider").is_none()),
            "conflicting controller providers",
        )?;
        Some(pins::apply(&mut root, &spec, &mpn)?)
    } else {
        None
    };
    let ir = hierarchy::Circuit::compile(&root)?;
    let mut v = ir.net();
    if let Some(mux) = selected {
        v["mux"] = mux;
    }
    if let Some(groups) = extension {
        v["attachment_mux"] = groups;
    }
    if v.get("attachment_mux").is_some()
        || list.iter().any(|row| row.get("mpn").is_some())
        || ir.bom.values().any(|p| {
            p["pins"]
                .as_object()
                .is_some_and(|m| m.len() == 2 && m.values().any(|v| v["net"] == "VCC"))
        })
        || ir
            .instances
            .values()
            .all(|i| i["constraints"].get("provider").is_none())
    {
        v["roles"] = json!(ir.roles);
        v["bypass"] = json!(ir.anchors);
    }
    Ok(v)
}

fn parameters(v: &Value) -> V {
    let mut params = v["parameters"].clone();
    params
        .as_object_mut()
        .ok_or("E_MODULE parameters")?
        .remove("i");
    Ok(params)
}

pub(super) fn compile(
    instances: &Value,
    size: [u64; 2],
    layers: usize,
    policy: &Value,
) -> Res<(Value, Value, Value)> {
    if !matches!(layers, 2 | 4) || !size.iter().all(|x| (12000..=200000).contains(x)) {
        return Err(format!(
            "E_MODULE_BOARD layers={layers} size_um={size:?} expected 2 or 4 layers and 12000..200000 um per side"
        ));
    }
    let mut mechanical = Set::new();
    let ir = resolve_with_mechanics(instances, &mut mechanical)?;
    let scope = &ir["hierarchy"]["instances"];
    if scope
        .as_object()
        .ok_or("E_MODULE hierarchy")?
        .values()
        .all(|i| i["constraints"].get("provider").is_none())
    {
        return physical::compile(instances, size, layers, ir);
    }
    physical::check_mounts(&ir, parse(&json!(size))?, layers)?;
    let mut passive = vec![];
    let mut controller = None;
    let mut inputs = vec![];
    let mut bus = None;
    for row in instances.as_array().ok_or("E_MODULE instances")? {
        let path = format!("root/{}[0]", text(row, "id")?);
        if row.get("mpn").is_some() {
            let id = text(row, "id")?;
            if ir["owner"][id] != "root" {
                return Err(format!("E_UNSUPPORTED {id} conflicting physical owner"));
            }
            if ir.get("attachment_mux").is_none() {
                require(
                    row.get("roles").is_none()
                        && row.get("bypass").is_none()
                        && row.get("mux").is_none(),
                    "rail branch cannot override pin roles or supply anchors",
                )?;
                passive.push(id);
            }
            continue;
        }
        let leaf = &scope[&path];
        match leaf["constraints"]["provider"].as_str() {
            Some("mcu_design") => {
                require(controller.replace(leaf).is_none(), "multiple controllers")?
            }
            Some("analog_capture") => inputs.push((path, leaf)),
            Some("can_phy") => {
                require(
                    bus.replace((text(row, "id")?, path, leaf)).is_none(),
                    "multiple CAN transceivers",
                )?;
            }
            None if leaf["module"] == "header" => {
                let binding = &leaf["nets"];
                require(
                    binding["GND"] == "GND"
                        && binding["P"] != binding["Q"]
                        && binding["P"] != "GND"
                        && binding["Q"] != "GND",
                    "invalid header binding",
                )?;
            }
            None if leaf["module"] == "probe" => {}
            None if mechanical.contains(text(row, "id")?) => {}
            None if ir.get("attachment_mux").is_some() => {
                require(
                    ir["owner"]
                        .as_object()
                        .is_some_and(|parts| parts.values().any(|v| v == &path)),
                    "missing or unsupported physical attachment",
                )?;
            }
            None => {
                let owned = ir["owner"]
                    .as_object()
                    .ok_or("E_MODULE owners")?
                    .iter()
                    .filter(|(_, v)| *v == &path)
                    .map(|(k, _)| k.as_str())
                    .collect::<Vec<_>>();
                require(!owned.is_empty(), "unbound physical module")?;
                passive.extend(owned);
            }
            _ => {
                return Err(format!(
                    "E_UNSUPPORTED unbound physical provider {}",
                    leaf["module"]
                ));
            }
        }
    }
    let host = controller.ok_or("E_MISSING SPI controller")?;
    let ports = &host["nets"];
    let n = inputs.len() * 2;
    let buses = host["constraints"]
        .get("spi_buses")
        .map(parse::<usize>)
        .transpose()?
        .unwrap_or(1);
    require(
        (1..=2).contains(&buses)
            && (2 * buses..=4 * buses).contains(&n)
            && ports
                .as_object()
                .is_some_and(|o| o.len() == 2 + 2 * buses + n + if bus.is_some() { 3 } else { 0 })
            && ports["VIN"] == "VIN"
            && ports["GND"] == "GND",
        "shared rails or select count",
    )?;
    let mut digital = parameters(host)?;
    let external = digital
        .as_object_mut()
        .ok_or("E_MODULE controller")?
        .remove("external_rail");
    let mut used = Set::from(["VIN", "GND", "VREF", "VCC"]);
    if external.as_ref().is_some_and(|v| v == "independent") {
        used.insert("VEXT");
        require(
            ir["nets"].get("VEXT").is_none(),
            "external output name reserved",
        )?;
    }
    let mut outputs = Set::new();
    let mut bindings = json!({});
    let mut groups = Vec::new();
    let mut receivers = vec![0; buses];
    for bank in 0..buses {
        for role in ["SCLK", "SDATA"] {
            let k = analog::bank_id(role, bank);
            require(used.insert(text(ports, &k)?), "shorted SPI bus")?;
            bindings[&k] = ports[&k].clone();
        }
    }
    for i in 1..=n {
        let cs = text(ports, &format!("CS{i}"))?;
        require(used.insert(cs) && outputs.insert(cs), "select conflict")?;
    }
    let mut analog = parameters(inputs[0].1)?;
    let mut owners = vec![];
    for (index, (path, bank)) in inputs.iter().enumerate() {
        let nets = &bank["nets"];
        require(
            parameters(bank)? == analog,
            "shared reference and schedule require identical channel parameters",
        )?;
        for key in ["VIN", "GND"] {
            if nets[key] != ports[key] {
                return Err(format!("E_CONFLICT disconnected {key}"));
            }
        }
        if buses == 1
            && let Some(key) = ["SCLK", "SDATA"]
                .into_iter()
                .find(|k| nets[*k] != ports[*k])
        {
            return Err(format!("E_CONFLICT disconnected {key}"));
        }
        let group = (0..buses).find(|&i| ["SCLK", "SDATA"].iter()
            .all(|k| nets[*k] == ports[analog::bank_id(k,i)])).ok_or_else(||
            format!("E_MODULE_NET terminal={path} bind SCLK and SDATA to the same declared host bus, got {} and {}", nets["SCLK"], nets["SDATA"]))?;
        receivers[group] += 2;
        groups.extend([group, group]);
        for j in 1..=2 {
            let k = index * 2 + j;
            let cs = text(nets, &format!("CS{j}"))?;
            let raw = text(nets, &format!("IN{j}"))?;
            require(
                outputs.remove(cs) && used.insert(raw),
                "undriven or duplicate channel port",
            )?;
            bindings[format!("CS{k}")] = json!(cs);
            bindings[format!("IN{k}")] = json!(raw);
            owners.push(json!({"instance":path,"channel":j,"index":k}));
        }
    }

    let rate = number(&analog, "rate_hz")?;
    let stop = number(&analog, "stop_hz")?;
    let pass = number(&analog, "pass_hz")?;
    if stop > rate / 2. || pass >= stop {
        return Err(format!(
            "E_MODULE_SAMPLE terminal={}.params rate_hz={rate} pass_hz={pass} stop_hz={stop} nyquist_hz={} expected pass_hz < stop_hz <= rate_hz/2",
            inputs[0].0,
            rate / 2.
        ));
    }
    if let Some(index) = receivers.iter().position(|&n| !(2..=4).contains(&n)) {
        return Err(format!(
            "E_MODULE_NET net={} {} converters on receive bus. Bind one or two complete pairs per bus and redistribute the remaining channels",
            text(ports, &analog::bank_id("SDATA", index))?,
            receivers[index]
        ));
    }
    for (x, y) in [
        ("rail_v", "logic_v"),
        ("supply_v", "supply_v"),
        ("input_tolerance", "input_tolerance"),
    ] {
        if (number(&digital, x)? - number(&analog, y)?).abs() > 1e-9 {
            return Err(format!("E_CONFLICT shared {x} vs {y}"));
        }
    }
    for k in ["ambient_c", "max_rise_c", "max_drop_fraction", "board"] {
        digital[k] = if k == "ambient_c" {
            policy[k].clone()
        } else {
            policy["mcu"][k].clone()
        };
    }
    digital["board"]["size"] = json!(size.map(|x| format!("{}.{:03}mm", x / 1000, x % 1000)));
    digital["board"]["layers"] = json!(layers);
    digital["op"] = json!("mcu_design");
    digital["detail"] = json!(true);
    let p = analog.as_object_mut().ok_or("E_MODULE ADC parameters")?;
    let lo = p.remove("input_min_v").ok_or("E_MODULE input minimum")?;
    let hi = p.remove("input_max_v").ok_or("E_MODULE input maximum")?;
    analog["input_v"] = json!([lo, hi]);
    analog["channels"] = json!(n);
    analog["op"] = json!("analog_capture");
    analog["layers"] = json!(layers);
    analog["size_um"] = json!(size);
    analog["ambient_c"] = policy["ambient_c"].clone();
    analog["detail"] = json!(true);
    analog["adc_choice"] = json!("auto");
    analog["stage"] = json!("netlist");
    let loads = transfer::shunt::loads(&ir, &digital)?;
    let members = transfer::shunt::members(&loads)?;
    for id in passive {
        if !members.contains(id) {
            return Err(format!(
                "E_UNSUPPORTED {id} requires an explicit carrier peripheral mux or a complete modeled VCC to GND resistor path"
            ));
        }
    }
    let mut graph =
        json!({"instances":instances,"ir":ir,"host":ports,"bind":bindings,"channels":owners});
    if buses > 1 {
        graph["spi_groups"] = json!(groups);
    }
    if loads.as_object().is_some_and(|m| !m.is_empty()) {
        graph["rail_shunts"] = loads;
    }
    if let Some(rail) = external {
        graph["external_rail"] = rail;
    }
    if let Some((id, path, can)) = bus {
        let n = &can["nets"];
        require(
            n["GND"] == ports["GND"]
                && n["VCC"] == "VCC"
                && ports["VCC"] == n["VCC"]
                && n["TXD"] == ports["CAN_TX"]
                && n["RXD"] == ports["CAN_RX"],
            "CAN logic or rail binding",
        )?;
        for k in ["TXD", "RXD", "H", "L"] {
            require(used.insert(text(n, k)?), "CAN port short or alias")?;
        }
        let connectors: Vec<_> = instances
            .as_array()
            .unwrap()
            .iter()
            .filter(|v| {
                v["module"] == "header" && v["bind"]["P"] == n["H"] && v["bind"]["Q"] == n["L"]
            })
            .collect();
        require(connectors.len() == 1, "one CAN H/L/GND header required")?;
        graph["can"] = json!({"id":id,"path":path,"header":connectors[0]["id"]});
    }
    let mut spec = json!({"op":"mixed_capture","size_um":size,"layers":layers,"composition":graph,"digital":digital,"analog":analog});
    if layers == 2 {
        spec["material"] = material(&spec)?;
    }
    Ok((
        spec,
        ir["hierarchy"].clone(),
        json!({"ambient_c":policy["ambient_c"],"host":policy["mcu"]}),
    ))
}

pub(in crate::hdi) fn material(spec: &Value) -> V {
    select_material(spec).map_err(|reason| {
        if spec.get("copper_um").is_some() {
            format!(
                "E_MODULE_BOARD copper_um={} laminate_entry={} {reason}",
                spec["copper_um"], spec["laminate_entry"]
            )
        } else {
            reason
        }
    })
}

fn select_material(spec: &Value) -> V {
    let entry = spec.get("laminate_entry").map(parse::<u64>).transpose()?;
    let m = if spec["layers"] == 2 {
        require(entry.is_none(), "two-face stock selected by copper pair")?;
        board::two_layer::with_copper(spec.get("copper_um"))?.clone()
    } else if let Some(layers) = spec.get("copper_um")
        && *layers != json!([35, 35, 35, 35])
    {
        assembly::heavy::four(layers)?
    } else {
        let id = match entry {
            Some(id) => id,
            None => {
                assembly::stock::stocks()?
                    .first()
                    .ok_or("E_PROJECT material")?
                    .1
            }
        };
        assembly::stock::stock(id)?
    };
    require(
        entry.is_none_or(|id| m["laminate"]["entry"] == id)
            && spec
                .get("copper_um")
                .is_none_or(|cu| *cu == m["laminate"]["copper_um"]),
        "laminate entry and foil mismatch",
    )?;
    Ok(m)
}

pub(in crate::hdi) fn constrain(spec: &mut Value, common: &Value) -> Res<()> {
    if spec["op"] == "module_assembly" {
        carrier::project::check_conditions(common, spec)?;
        if spec.get("copper_um").is_some() {
            require(
                spec["layers"] == 2 || (spec["layers"] == 4 && spec["plane_policy"] == "bypass"),
                "copper schedule requires two faces or four-layer plane selection",
            )?;
            spec["material"] = material(spec)?;
        }
        spec["common"] = common.clone();
        return Ok(());
    }
    carrier::project::check_conditions(common, &spec["digital"])?;
    for (field, limit) in [
        ("max_rise_c", "max_temperature_rise_c"),
        ("max_drop_fraction", "dc_path_drop_fraction_max"),
    ] {
        require(
            number(common, limit)? <= number(&spec["digital"], field)?,
            "outside module screening range",
        )?;
        spec["digital"][field] = common[limit].clone();
    }
    let material = material(spec)?;
    let [line, gap] = if spec["layers"] == 2 {
        board::two_layer::line_gap(&material, [150, 150])?
    } else if let Some(pair) = material.get("line_gap_um") {
        parse::<[i32; 2]>(pair)?
    } else {
        [150, 150]
    };
    let rules = json!({"size":spec["size_um"],"line":line,"gap":gap,"min_finished_um":250,"copper":material["laminate"]["copper_um"]});
    if spec.get("layers").is_none() {
        spec["layers"] = json!(4);
    }
    carrier::project::check_rules(common, spec, &rules)?;
    spec["material"] = material;
    spec["surface_policy"] = json!({"spread_max_um":1600,"version":1});
    spec["common"] = common.clone();
    Ok(())
}

pub(in crate::hdi) fn rebuild(q: &Value) -> V {
    let policy: Value = serde_json::from_str(POLICY).map_err(|e| e.to_string())?;
    let (mut spec, _, _) = compile(
        &q["composition"]["instances"],
        parse(&q["size_um"])?,
        parse(&q["layers"])?,
        &policy,
    )?;
    if q.get("plane_policy").is_none() {
        // Preserve the original deck of archived four-layer assemblies.
        spec.as_object_mut().unwrap().remove("plane_policy");
    }
    if let Some(t) = q.get("electrical") {
        transfer::apply(&mut spec, t)?;
    }
    if let Some(c) = q.get("common") {
        for key in ["copper_um", "laminate_entry"] {
            if let Some(x) = q.get(key) {
                spec[key] = x.clone();
            }
        }
        constrain(&mut spec, c)?;
        // Archived module boards predate the optional wide-copper search.
        if q.get("surface_policy").is_none() && q["composition"].get("can").is_none() {
            spec.as_object_mut().unwrap().remove("surface_policy");
        }
    }
    if let Some(v) = q.get("access") {
        access::apply(&mut spec, v)?;
    }
    spec["detail"] = json!(true);
    Ok(spec)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn input() -> Value {
        let mut v: Value =
            serde_json::from_str(include_str!("../../../examples/composition/request.json"))
                .unwrap();
        v["brief"]["stage"] = json!("compile");
        v
    }
    #[test]
    fn provider_and_passive_module_keep_the_same_mechanical_intent() {
        let mut q = input();
        let rows = q["brief"]["instances"].as_array_mut().unwrap();
        rows.push(json!({"id":"anchor","module":"mount","requires":"=1.0.0","bind":{},"params":{"x":4500,"y":4100}}));
        rows.push(json!({"id":"R","mpn":"CRCW08054K70FKEA","bind":{"1":"VCC","2":"GND"}}));
        let report = super::super::run(&q["brief"], None).unwrap();
        let graph = &report["spec"]["composition"];
        assert!(graph["rail_shunts"]["R"].is_object());
        assert_eq!(graph["ir"]["holes"][0]["at"], json!([4500, 4100]));
        let mut board = json!({"size":[64000,48000],"rules":{}});
        physical::install_mounts(&mut board, &graph["ir"], 4).unwrap();
        assert_eq!(board["npth"], json!([[[4500, 4100], 3200]]));
        assert_eq!(board["rules"]["no_body"][1][0], 4);
        assert!(physical::install_mounts(&mut board, &graph["ir"], 4).is_err());
        let holes = q["brief"]["instances"].as_array_mut().unwrap();
        let fix = holes.iter_mut().find(|r| r["id"] == "anchor").unwrap();
        fix["params"]["x"] = json!(3000);
        let error = super::super::run(&q["brief"], None).unwrap_err();
        assert!(error.starts_with("E_MODULE_MOUNT"), "{error}");
    }

    #[test]
    fn no_unbound_catalog_part_can_disappear_into_a_provider() {
        let mut q = input();
        q["brief"]["instances"]
            .as_array_mut()
            .unwrap()
            .push(json!({"id":"R","mpn":"CRCW08054K70FKEA","bind":{"1":"VCC","2":"GND"}}));
        let report = super::super::run(&q["brief"], None).unwrap();
        assert_eq!(
            report["spec"]["composition"]["rail_shunts"]["R"]["sink"],
            json!(["R.1", "R.2"])
        );
        let part = q["brief"]["instances"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap();
        part["bind"]["1"] = json!("VIN");
        let error = super::super::run(&q["brief"], None).unwrap_err();
        assert!(error.contains("explicit carrier peripheral mux"), "{error}");
    }

    #[test]
    fn reusable_bank_and_swapped_bus() {
        let mut req = input();
        let i = &mut req["brief"]["instances"];
        i[0]["bind"]["CS"] = json!(["south", "north", "CS3", "CS4"]);
        i[1]["bind"]["CS"] = json!(["north", "south"]);
        i[1]["params"]["rate_hz"] = json!({"value":20000,"unit":"Hz"});
        let mut extra = i[1].clone();
        extra["id"] = json!("more");
        extra["bind"]["CS"] = json!(["CS3", "CS4"]);
        extra["bind"]["IN1"] = json!("SENSE_A");
        extra["bind"]["IN2"] = json!("SENSE_B");
        i.as_array_mut().unwrap().push(extra);
        i.as_array_mut()
            .unwrap()
            .push(json!({"id":"sense","module":"probe","requires":"=1.0.0","bind":{"P":"north"}}));
        let mut q = super::super::run(&req["brief"], None).unwrap()["spec"].clone();
        assert_eq!(q["analog"]["channels"], 4);
        assert_eq!(q["composition"]["host"]["CS1"], "south");
        assert_eq!(q["composition"]["bind"]["CS1"], "north");
        assert_eq!(q["composition"]["bind"]["IN4"], "SENSE_B");
        assert_eq!(q["composition"]["ir"]["test"], json!(["north"]));
        constrain(&mut q, &req["common"]).unwrap();
        q["detail"] = json!(true);
        assert_eq!(rebuild(&q).unwrap(), q);
        req["common"]["minimum_trace_gap_mm"] = json!([0.16, 0.15]);
        assert!(constrain(&mut q, &req["common"]).is_err());
    }
    #[test]
    fn two_face_material_survives_constraint_and_rebuild() {
        let mut req = input();
        req["brief"]["layers"] = json!(2);
        let mut spec = super::super::run(&req["brief"], None).unwrap()["spec"].clone();
        constrain(&mut spec, &req["common"]).unwrap();
        spec["detail"] = json!(true);
        assert_eq!(spec["layers"], 2);
        assert_eq!(&spec["material"], board::two_layer::selection().unwrap());
        assert_eq!(spec, rebuild(&spec).unwrap());
        spec["laminate_entry"] = json!(1);
        assert!(rebuild(&spec).is_err());
        for foil in [35, 70] {
            req["brief"]["copper_um"] = json!([foil, foil]);
            let mut s = super::super::run(&req["brief"], None).unwrap()["spec"].clone();
            assert_eq!(
                s["material"]["laminate"]["copper_um"],
                req["brief"]["copper_um"]
            );
            constrain(&mut s, &req["common"]).unwrap();
            assert_eq!(
                s["material"]["laminate"]["copper_um"],
                req["brief"]["copper_um"]
            );
            s["detail"] = json!(true);
            assert_eq!(rebuild(&s).unwrap(), s);
            let mut stricter = req["common"].clone();
            stricter["minimum_trace_gap_mm"] = json!([0.18, 0.18]);
            assert_eq!(constrain(&mut s, &stricter).is_ok(), foil == 70);
            stricter["minimum_trace_gap_mm"] = json!([0.181, 0.18]);
            assert!(constrain(&mut s, &stricter).is_err());
        }
        for schedule in [
            json!([35, 35, 35, 35]),
            json!([105, 105]),
            json!([35, 70]),
            Value::Null,
        ] {
            req["brief"]["copper_um"] = schedule;
            assert!(super::super::run(&req["brief"], None).is_err());
        }
    }

    #[test]
    fn copper_declaration_roundtrips_with_the_material_and_hole_rules() {
        let mut req = input();
        for schedule in [
            json!([70, 35, 35, 70]),
            json!([70, 70, 70, 70]),
            json!([35, 35, 35, 35]),
        ] {
            req["brief"]["copper_um"] = schedule.clone();
            let mut spec = super::super::run(&req["brief"], None).unwrap()["spec"].clone();
            assert_eq!(spec["material"]["laminate"]["copper_um"], schedule);
            constrain(&mut spec, &req["common"]).unwrap();
            assert_eq!(spec["material"]["laminate"]["copper_um"], schedule);
            spec["detail"] = json!(true);
            assert_eq!(rebuild(&spec).unwrap(), spec);
            spec["material"]["drill_design"]["through_um"][2] = json!(600);
            assert_ne!(rebuild(&spec).unwrap(), spec);
        }
        for bad in [json!([70, 35, 35, 35]), json!([70, 70]), Value::Null] {
            req["brief"]["copper_um"] = bad;
            assert!(super::super::run(&req["brief"], None).is_err());
        }
    }

    #[test]
    fn independent_output_requires_a_versioned_declaration() {
        let mut req = input();
        req["brief"]["instances"][0]["params"]["external_rail"] = json!("independent");
        assert!(super::super::run(&req["brief"], None).is_err());
        req["brief"]["instances"][0]["requires"] = json!("=1.1.0");
        let mut q = super::super::run(&req["brief"], None).unwrap()["spec"].clone();
        assert_eq!(q["composition"]["external_rail"], "independent");
        assert!(q["digital"].get("external_rail").is_none());
        constrain(&mut q, &req["common"]).unwrap();
        q["detail"] = json!(true);
        assert_eq!(rebuild(&q).unwrap(), q);
        for value in ["parallel", "shared + independent"] {
            req["brief"]["instances"][0]["params"]["external_rail"] = json!(value);
            assert!(super::super::run(&req["brief"], None).is_err());
        }
        req["brief"]["instances"][0]["params"]["external_rail"] = json!("independent");
        req["brief"]["instances"][1]["bind"]["IN1"] = json!("VEXT");
        assert!(super::super::run(&req["brief"], None).is_err());
    }

    #[test]
    fn refuse_disconnected_stale_or_ambiguous_graph() {
        for (path, value) in [
            ("/0/bind/CS/0", json!("CS2")),
            ("/1/bind/IN1", json!("IN2")),
            ("/1/bind/SDATA", json!("orphan")),
            ("/1/requires", json!("=9.0.0")),
            ("/1/params/rate_hz", json!({"value":20000,"unit":"V"})),
            ("/1/id", json!("cpu")),
        ] {
            let mut q = input();
            *q["brief"]["instances"].pointer_mut(path).unwrap() = value;
            assert!(super::super::run(&q["brief"], None).is_err(), "{path}");
        }
        let mut q = input();
        q["brief"]["instances"][0]["at"] = json!([0, 0]);
        assert!(super::super::run(&q["brief"], None).is_err());
    }
}
