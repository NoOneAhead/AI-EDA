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
    let active = port.get("attachment").is_some();
    require(
        (!active || ctrl["mpn"] == port["attachment"]["mpn"])
            && models["format"] == "peripheral-loads/1",
        "peripheral data identity",
    )?;
    let [low, high]: [f64; 2] = parse(&ctrl["vi_ttl_fraction"])?;
    let drop = number(ctrl, "vo_drop_v")?;
    let mut signals = Set::new();
    let mut bus = Set::new();
    let mut pairs = Set::new();
    let mut devices = json!({});
    let mut loads = vec![];
    let mut outputs = Map::new();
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
            if role == "input" {
                let ground = &pins[text(model, "return")?];
                let terminal = format!("{id}.{}", parse::<usize>(&pins[pin]["pad"])?);
                let ret = format!("{id}.{}", parse::<usize>(&ground["pad"])?);
                let limit = number(model, "io_ma")?;
                require(
                    limit > 0. && outputs.insert(net, (terminal, ret, limit)).is_none(),
                    "ambiguous peripheral output",
                )?;
            }
            let key = signal.as_str().ok_or("E_MODULE logic key")?;
            if let Some(prior) = local.insert(key, net) {
                require(prior == net, "split control line")?;
            } else {
                require(signals.insert(net), "shared peripheral logic")?;
            }
        }
        let mut pair = Set::new();
        for pin in parse::<Vec<String>>(&model["bus"])? {
            let net = text(&pins[pin], "net")?;
            require(
                !c.a.nets.contains_key(net) && bus.insert(net),
                "peripheral bus alias",
            )?;
            pair.insert(net);
        }
        require(pair.len() == 2 && pairs.insert(pair), "peripheral bus pair")?;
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
        if active {
            !loads.is_empty()
                && port["attachment"]["signals"]
                    .as_object()
                    .is_some_and(|x| x.len() == signals.len())
        } else {
            loads.is_empty() && signals.is_empty()
        },
        "unused host group",
    )?;
    // Derive the passive topology from the physical pins, never from a
    // common hierarchy owner. A flat declaration can own unrelated loads.
    let mut terminated = Set::new();
    let mut biased = Set::new();
    let mut rail = vec![];
    let mut pullups = Map::new();
    let mut headers = pairs.clone();
    let mut allowed = Set::from(["GND", "VCC"]);
    allowed.extend(signals);
    allowed.extend(bus);
    if let Some(can) = q["composition"].get("can") {
        let wires = &ir["hierarchy"]["instances"][text(can, "path")?]["nets"];
        let lines = [text(wires, "H")?, text(wires, "L")?];
        headers.insert(Set::from(lines));
        allowed.extend(lines);
    }
    for (id, mpn) in &a.bom {
        if devices.get(id).is_some()
            || links
                .iter()
                .any(|(cap, _, _, _)| cap.split_once('.').is_some_and(|x| x.0 == id))
        {
            continue;
        }
        let pins = ir["bom"][id]["pins"]
            .as_object()
            .ok_or("E_MODULE passive pins")?;
        let nets = pins
            .values()
            .map(|pin| text(pin, "net"))
            .collect::<Res<Set<_>>>()?;
        let rule = &models["passives"][mpn];
        let unsupported = |role: &str| {
            format!(
                "E_MODULE_MODEL terminal={id}.1 unsupported or repeated peripheral {role} {mpn} on {nets:?}"
            )
        };
        if let Some(load) = q["composition"]["rail_shunts"].get(id) {
            require(
                load["mpn"] == *mpn && pins.len() == 2 && nets == Set::from(["VCC", "GND"]),
                "rail load identity",
            )?;
            rail.push(json!({"sink":load["sink"],"amps":load["amps"]}));
        } else if pins.len() == 2 && nets.len() == 2 && pairs.contains(&nets) {
            if rule["role"] != "termination" || !terminated.insert(nets.clone()) {
                return Err(unsupported("termination"));
            }
        } else if pins.len() == 2
            && nets.len() == 2
            && nets.contains("GND")
            && rule["role"] == "pulldown"
        {
            let net = nets
                .iter()
                .copied()
                .find(|n| *n != "GND")
                .ok_or("E_MODULE bias net")?;
            if port["attachment"]["signals"][net] != rule["signal"]
                || port["roles"][net]["role"] != "output"
                || !biased.insert(net)
            {
                return Err(unsupported("bias"));
            }
        } else if pins.len() == 2 && nets.len() == 2 && nets.contains("VCC") {
            // A local pull-up can feed a low output. Keep the VCC terminal
            // on the resistor and use the actual output device's return.
            let net = nets
                .iter()
                .copied()
                .find(|n| *n != "VCC")
                .ok_or("E_MODULE bias net")?;
            let Some((output, ret, limit)) = outputs.get(net) else {
                return Err(unsupported("pullup without a sink"));
            };
            if !biased.insert(net) {
                return Err(unsupported("bias"));
            }
            let contact = |name: &str| -> Res<String> {
                let pin = pins
                    .values()
                    .find(|p| p["net"] == name)
                    .ok_or("E_MODULE pullup pad")?;
                Ok(format!("{id}.{}", parse::<usize>(&pin["pad"])?))
            };
            let mut load = brief::modules::transfer::shunt::resistor_load(
                &ir["bom"][id],
                [contact("VCC")?, ret.clone()],
                hi,
            )?;
            if number(&load, "amps")? * 1000. > *limit {
                return Err(format!(
                    "E_MODULE_POWER terminal={id} net={net} pullup exceeds output sink test current {limit} mA"
                ));
            }
            load["signal"] = json!({"net":net,"path":[contact(net)?,output],"test_ma":limit,
                "scope":"Low output scenario only. Signal drop, input leakage, other loads and switching unverified."});
            rail.push(json!({"sink":load["sink"],"amps":load["amps"]}));
            pullups.insert(id.clone(), load);
        } else if crate::catalog::query(mpn, None)?["parameters"]["type"] == "connector"
            && headers
                .iter()
                .any(|pair| nets == pair.iter().copied().chain(["GND"]).collect())
        {
            continue;
        } else {
            return Err(unsupported("load"));
        }
    }
    if let Some(loads) = q["composition"].get("rail_shunts") {
        require(
            loads
                .as_object()
                .is_some_and(|m| m.len() + pullups.len() == rail.len() && !m.is_empty()),
            "missing rail shunt",
        )?;
        port["rail_shunts"] = loads.clone();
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
    if active {
        if !pullups.is_empty() {
            port["attachment"]["pullups"] = json!(pullups);
        }
        port["attachment"]["devices"] = devices;
        port["attachment"]["loads"] = json!(loads);
    }
    loads.extend(rail);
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

    #[test]
    fn output_bias_binds_output_return_and_rejects_overload() {
        let mut q = serde_json::from_str::<Value>(include_str!(
            "../../../../examples/composition/attached.json"
        ))
        .unwrap()["brief"]
            .clone();
        q["stage"] = json!("compile");
        let resistor = json!({"id":"Rtest","mpn":"CRCW080510K0FKEA","bind":{"1":"RX","2":"VCC"}});
        q["instances"]
            .as_array_mut()
            .unwrap()
            .push(resistor.clone());
        let req = brief::run(&q, None).unwrap()["spec"].clone();
        let old = controller(&req).unwrap();
        let lib = library().unwrap();
        let attempt = |request: &Value| -> Res<(Circuit, Value)> {
            let spec = brief::run(request, None)?["spec"].clone();
            compile(&spec, &old, &old["options"][0], &lib)
        };
        let (c, d) = attempt(&q).unwrap();
        let load = &d["port"]["attachment"]["pullups"]["Rtest"];
        assert_eq!(load["sink"], json!(["Rtest.2", "phy_U3.5"]));
        assert_eq!(load["signal"]["path"], json!(["Rtest.1", "phy_U3.1"]));
        assert!(number(load, "amps").unwrap() > 0.0003);
        assert_eq!(c.interface["module_loads"][3]["sink"], load["sink"]);
        let mut repeated = q.clone();
        let mut other = resistor;
        other["id"] = json!("Rother");
        repeated["instances"].as_array_mut().unwrap().push(other);
        assert!(attempt(&repeated).is_err());
        let mut wrong = q.clone();
        wrong["instances"]
            .as_array_mut()
            .unwrap()
            .last_mut()
            .unwrap()["bind"]["1"] = json!("TX");
        assert!(attempt(&wrong).is_err());
        q["instances"].as_array_mut().unwrap().last_mut().unwrap()["mpn"] =
            json!("CRCW0805330RFKEA");
        assert!(
            attempt(&q)
                .err()
                .is_some_and(|e| e.contains("output sink test current"))
        );
    }

    fn with_shunt(attached: bool, mpn: &str) -> Res<Value> {
        let input = if attached {
            include_str!("../../../../examples/composition/attached.json")
        } else {
            include_str!("../../../../examples/composition/request.json")
        };
        let mut q = serde_json::from_str::<Value>(input).unwrap()["brief"].clone();
        q["stage"] = json!("compile");
        q["instances"]
            .as_array_mut()
            .unwrap()
            .push(json!({"id":"Raux","mpn":mpn,"bind":{"1":"GND","2":"VCC"}}));
        Ok(brief::run(&q, None)?["spec"].clone())
    }

    #[test]
    fn rail_resistor_is_a_real_load_with_and_without_an_extra_host_peripheral() {
        for attached in [false, true] {
            let q = with_shunt(attached, "CRCW08051K00FKEA").unwrap();
            let old = controller(&q).unwrap();
            let (c, mut d) = compile(&q, &old, &old["options"][0], &library().unwrap()).unwrap();
            screen(&mut d, &c, &old).unwrap();
            let load = &d["port"]["rail_shunts"]["Raux"];
            let part = c.a.parts.iter().find(|p| p["id"] == "Raux").unwrap();
            assert_eq!(part["package"]["kind"], "0805");
            assert_eq!(part["package"]["sites"][0][3], json!([-975, 0]));
            for key in [
                "sink",
                "amps",
                "power_w",
                "model_sha256",
                "p70",
                "mpn",
                "remove",
            ] {
                let mut bad = q.clone();
                if key == "remove" {
                    bad["composition"]
                        .as_object_mut()
                        .unwrap()
                        .remove("rail_shunts");
                } else {
                    bad["composition"]["rail_shunts"]["Raux"][key] = json!(0);
                }
                assert!(
                    compile(&bad, &old, &old["options"][0], &library().unwrap()).is_err(),
                    "{key}"
                );
            }
            let high = 3.3 * 1.03;
            let amps = high / 990.;
            assert_eq!(load["sink"], json!(["Raux.2", "Raux.1"]));
            assert_eq!(load["p70"]["mode"], "standard");
            assert!((load["amps"].as_f64().unwrap() - amps).abs() < 1e-12);
            assert_eq!(d["port"].get("attachment").is_some(), attached);
            for p in d["mixed_cases"]["cases"].as_array().unwrap() {
                let powers = &p["conditions"];
                let mut rows = powers["loads"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .filter(|r| r["sink"] == load["sink"]);
                assert_eq!(rows.next().unwrap()["amps"], load["amps"]);
                assert!(rows.next().is_none());
                for pad in ["Raux.1", "Raux.2"] {
                    assert!(
                        (powers["watts"][pad].as_f64().unwrap() - amps * high / 2.).abs() < 1e-12
                    );
                }
            }
        }
    }

    #[test]
    fn unmodeled_and_overloaded_shunts_never_become_terminations() {
        for (mpn, why) in [
            ("CRCW0805120RFKEA", "missing resistor model"),
            ("CRCW080533R0FKEA", "standard_p70_w="),
            ("C2012X7R2A104K125AA", "bypass anchor"),
        ] {
            for attached in [true, false] {
                let err = with_shunt(attached, mpn).unwrap_err();
                assert!(err.contains(why) && err.contains("Raux.2"), "{err}");
            }
        }
    }
}
