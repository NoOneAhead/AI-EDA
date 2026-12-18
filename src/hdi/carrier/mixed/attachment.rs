//! Explicitly attach catalog parts to spare host peripherals without reusing
//! the pins or drivers already assigned to headers, CAN or SPI.
use super::*;

pub(super) fn mux(
    q: &Value,
    old: &Value,
    peripheral: &mut Vec<(String, &'static str, String)>,
) -> Res<Option<Value>> {
    let graph = &q["composition"];
    let ir = &graph["ir"];
    let Some(groups) = ir.get("attachment_mux") else {
        return Ok(None);
    };
    let reserved = &old["design"]["trace"]["mux"]["selected"];
    let globals: Vec<_> = ir["nets"].as_object().ok_or("E_MUX nets")?.keys().collect();
    let mut root = json!({"definitions":{"project_root":{"globals":globals}}});
    let mut info = brief::modules::pins::apply(&mut root, groups, text(old, "mcu")?)?;
    let mut mapping = json!({});
    for group in info["groups"].as_array().ok_or("E_MUX groups")? {
        let kind = text(group, "kind")?;
        require(
            matches!(kind, "uart" | "gpio")
                && !reserved
                    .as_array()
                    .ok_or("E_MUX reserved")?
                    .iter()
                    .any(|x| x["unit"] == group["unit"]),
            "peripheral already used by host or unsupported",
        )?;
        for (signal, name) in group["bind"].as_object().ok_or("E_MUX binding")? {
            let net = name.as_str().ok_or("E_MUX net")?;
            let conflicts = |key: &str| {
                graph[key]
                    .as_object()
                    .is_some_and(|m| m.contains_key(net) || m.values().any(|v| v == name))
            };
            require(
                !matches!(net, "VIN" | "VCC" | "GND" | "VREF")
                    && !conflicts("host")
                    && !conflicts("bind"),
                "reserved carrier signal",
            )?;
            let role = match text(&root["directions"], net)? {
                "input" => "input",
                "output" => "output",
                _ => return Err("E_MUX directed peripheral required".into()),
            };
            let pin = text(&root["mux"], net)?;
            peripheral.push((net.to_owned(), role, pin.to_owned()));
            mapping[net] = json!(format!("{kind}.{signal}"));
        }
    }
    info["signals"] = mapping;
    Ok(Some(info))
}

pub(super) fn attach(
    q: &Value,
    c: &mut Circuit,
    plan: &mut Value,
    port: &mut Value,
    revisions: &mut Value,
    lib: &Value,
) -> Res<()> {
    let ir = &q["composition"]["ir"];
    let intent = &q["digital"];
    let v = number(intent, "rail_v")?;
    let tol = number(intent, "output_tolerance")?;
    let (lo, hi) = (v * (1. - tol), v * (1. + tol));
    let (a, links) = brief::modules::physical::assemble_with_ports(
        q,
        Some(((v * 1000.).round() as u32, &c.a.nets)),
    )?;
    let models = crate::system::sealed("peripheral_loads")?;
    let levels = Book::read("mixed_spi", "MixedSPI/1")?;
    let ctrl = &levels.interfaces["controller"];
    require(
        ctrl["mpn"] == port["attachment"]["mpn"] && models["format"] == "peripheral-loads/1",
        "peripheral data identity",
    )?;
    let [low, high]: [f64; 2] = parse(&ctrl["vi_ttl_fraction"])?;
    let drop = number(ctrl, "vo_drop_v")?;
    let mut signals = Set::new();
    let mut bus = Set::new();
    let mut devices = json!({});
    let mut loads = vec![];
    for (id, mpn) in &a.bom {
        let d = crate::catalog::query(mpn, None)?;
        let pins = &ir["bom"][id]["pins"];
        if d["pins"]
            .as_array()
            .is_some_and(|p| p.iter().all(|r| r["role"] == "passive"))
        {
            continue;
        }
        let model = models["devices"]
            .get(mpn)
            .ok_or_else(|| format!("E_MISSING peripheral load model {mpn}"))?;
        let [vmin, vmax]: [f64; 2] = parse(&d["supply_mv"])?;
        let [cold, hot]: [f64; 2] = parse(&intent["ambient_c"])?;
        let [tmin, tmax]: [f64; 2] = parse(&model["ambient_c"])?;
        let margins = [
            lo - drop - number(&d["parameters"], "vih_min_v")?,
            number(&d["parameters"], "vil_max_v")? - drop,
            lo - number(model, "voh_drop_v")? - high * hi,
            low * lo - number(model, "vol_max_v")?,
        ];
        require(
            lo * 1000. >= vmin
                && hi * 1000. <= vmax
                && cold >= tmin
                && hot + number(intent, "max_rise_c")? <= tmax
                && margins.iter().all(|x| *x > 0.),
            "peripheral voltage, temperature or logic margins",
        )?;
        let mut local = Map::new();
        for (pin, signal) in model["logic"].as_object().ok_or("E_MODULE logic")? {
            let net = text(&pins[pin], "net")?;
            let role = &port["roles"][net]["role"];
            let contact = d["pins"]
                .as_array()
                .and_then(|p| p.iter().find(|r| r["name"] == *pin))
                .ok_or("E_MODULE logic pin")?;
            require(
                port["attachment"]["signals"][net] == *signal
                    && ((role == "input" && contact["role"] == "output")
                        || (role == "output" && contact["role"] == "input")),
                "peripheral signal or driver mismatch",
            )?;
            let key = signal.as_str().ok_or("E_MODULE logic key")?;
            if let Some(prior) = local.insert(key, net) {
                require(prior == net, "split control line")?;
            } else {
                require(signals.insert(net), "shared peripheral logic")?;
            }
        }
        for pin in parse::<Vec<String>>(&model["bus"])? {
            let net = text(&pins[pin], "net")?;
            require(
                !c.a.nets.contains_key(net) && bus.insert(net),
                "peripheral bus alias",
            )?;
        }
        let terminal = |key: &str, net: &str| -> Res<String> {
            let pin = &pins[text(model, key)?];
            require(pin["net"] == net, "peripheral supply binding")?;
            Ok(format!("{id}.{}", parse::<usize>(&pin["pad"])?))
        };
        let sink = [terminal("supply", "VCC")?, terminal("return", "GND")?];
        let ma = number(model, "scenario_ma")?;
        require(
            ma > 0. && ma < 1000. && model["loaded_max_ma"].is_null(),
            "conditional load",
        )?;
        loads.push(json!({"sink":sink,"amps":ma*1e-3}));
        devices[id] = json!({"mpn":mpn,"model":model,"supply_v":[lo,hi],"level_margins_v":margins,"verified":false});
    }
    require(
        !loads.is_empty()
            && port["attachment"]["signals"]
                .as_object()
                .is_some_and(|x| x.len() == signals.len()),
        "unused host group",
    )?;
    // Other leaves may terminate an exposed bus, never introduce an
    // unmodelled supply load or bridge two unrelated host signals.
    let mut terminated = Set::new();
    for (id, owner) in ir["owner"].as_object().ok_or("E_MODULE owners")? {
        let path = owner.as_str().ok_or("E_MODULE owner")?;
        if devices
            .as_object()
            .is_some_and(|m| m.keys().any(|key| ir["owner"][key] == *owner))
            || q["composition"]["can"]["header"]
                .as_str()
                .is_some_and(|h| path == format!("root/{h}[0]"))
        {
            continue;
        }
        let pins = ir["bom"][id]["pins"]
            .as_object()
            .ok_or("E_MODULE passive pins")?;
        let pair = pins
            .values()
            .map(|p| text(p, "net"))
            .collect::<Res<Set<_>>>()?;
        require(
            pins.len() == 2 && pair.len() == 2 && pair == bus && terminated.insert(pair),
            "unsupported peripheral termination",
        )?;
    }
    let mut allowed = Set::from(["GND", "VCC"]);
    allowed.extend(signals);
    allowed.extend(bus);
    if let Some(can) = q["composition"].get("can") {
        let wires = &ir["hierarchy"]["instances"][text(can, "path")?]["nets"];
        allowed.extend([text(wires, "H")?, text(wires, "L")?]);
    }
    require(
        a.nets.keys().all(|n| allowed.contains(n.as_str())),
        "undeclared peripheral net",
    )?;
    let near = plan["placement"]["near"]
        .as_array_mut()
        .ok_or("E_MODULE placement")?;
    for (plate, power, distance, trace) in links {
        near.push(json!([plate, power, distance]));
        c.bypass.push((plate, power, distance, trace));
    }
    for (mpn, rev) in revision::automatic_revisions(&a, lib)? {
        require(
            revisions.get(&mpn).is_none_or(|v| v == &rev),
            "peripheral package revision",
        )?;
        revisions[mpn] = json!(rev);
    }
    for (id, mpn) in a.bom {
        require(
            c.a.bom.insert(id, mpn).is_none(),
            "peripheral duplicate reference",
        )?;
    }
    c.a.parts.extend(a.parts);
    c.a.nc.extend(a.nc);
    for (net, pads) in a.nets {
        c.a.nets.entry(net).or_default().extend(pads);
    }
    port["attachment"]["devices"] = devices;
    port["attachment"]["loads"] = json!(loads);
    if c.interface.get("module_loads").is_none() {
        c.interface["module_loads"] = json!([]);
    }
    c.interface["module_loads"]
        .as_array_mut()
        .ok_or("E_MODULE loads")?
        .extend(loads);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request() -> Value {
        let mut input: Value = serde_json::from_str(include_str!(
            "../../../../examples/composition/attached.json"
        ))
        .unwrap();
        input["brief"]["stage"] = json!("compile");
        brief::run(&input["brief"], None).unwrap()["spec"].clone()
    }

    #[test]
    fn controller_extension_checks_pad_ownership_and_loads() {
        let q = request();
        let old = controller(&q).unwrap();
        let lib = library().unwrap();
        let option = &old["options"][0];
        let (c, d) = compile(&q, &old, option, &lib).unwrap();
        assert_eq!(d["port"]["attachment"]["signals"]["TX"], "uart.TX");
        assert_eq!(d["port"]["attachment"]["signals"]["DIR"], "gpio.IO");
        assert_eq!(c.interface["module_loads"].as_array().unwrap().len(), 3);
        assert_eq!(
            c.interface["module_loads"][2]["sink"],
            json!(["phy_U3.8", "phy_U3.5"])
        );
        assert!(
            c.bypass
                .iter()
                .any(|(a, b, _, _)| a == "phy_CB.1" && b == "phy_U3.8")
        );
        for (path, value) in [
            ("/attachment_mux/0/unit", json!("USART1")),
            ("/attachment_mux/1/role", json!("input")),
            ("/attachment_mux/1/unit", json!("PA12")),
            ("/bom/phy_U3/pins/GND/net", json!("VIN")),
            ("/bom/phy_U3/pins/D/pad", json!(3)),
            ("/bypass", json!([])),
        ] {
            let mut bad = q.clone();
            *bad["composition"]["ir"].pointer_mut(path).unwrap() = value;
            assert!(compile(&bad, &old, option, &lib).is_err(), "{path}");
        }
    }
}
