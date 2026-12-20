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
    let mut members = Set::new();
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
    if let Some(shunts) = q["composition"].get("rail_shunts") {
        members = brief::modules::transfer::shunt::members(shunts)?;
        require(
            !members.is_empty() && members.iter().all(|id| a.bom.contains_key(*id)),
            "missing rail member",
        )?;
        for load in shunts.as_object().ok_or("E_MODULE rail branches")?.values() {
            // 'compile' has rebuilt the model and traversal from the sealed
            // parts. Check the extra junctions against the carrier as well.
            if let Some(nodes) = load["junctions"].as_object() {
                for (net, terminals) in nodes {
                    let pads = a
                        .nets
                        .get(net)
                        .ok_or("E_MODULE missing branched junction")?;
                    let actual = terminals
                        .as_object()
                        .ok_or("E_MODULE missing rail terminals")?;
                    if c.a.nets.contains_key(net)
                        || !allowed.insert(net)
                        || actual.len() != pads.len()
                        || !pads.iter().all(|pin| actual.contains_key(pin))
                    {
                        return Err(format!(
                            "E_MODULE_NET net={net} private resistor junction overlaps another network"
                        ));
                    }
                }
                rail.push(load.clone());
                continue;
            }
            let mut item = json!({"sink":load["sink"],"amps":load["amps"]});
            if let Some(parts) = load["series"].as_array() {
                for link in parts.windows(2) {
                    let junction = link[0]["nets"][1].as_str().ok_or("E_MODULE junction")?;
                    let pads = &a.nets.get(junction).ok_or("E_MODULE missing junction")?;
                    if c.a.nets.contains_key(junction)
                        || !allowed.insert(junction)
                        || pads.len() != 2
                    {
                        return Err(format!(
                            "E_MODULE_NET net={junction} private series junction collides with a carrier or another path"
                        ));
                    }
                }
                item["series"] = json!(parts);
            }
            rail.push(item);
        }
        port["rail_shunts"] = shunts.clone();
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
        if members.contains(id.as_str()) {
            require(pins.len() == 2 && nets.len() == 2, "rail load identity")?;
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
        assert!(d["port"].get("buses").is_none());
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

    fn series(attached: bool, junction: &str, reverse: bool) -> Res<Value> {
        let input = if attached {
            include_str!("../../../../examples/composition/attached.json")
        } else {
            include_str!("../../../../examples/composition/request.json")
        };
        let mut q = serde_json::from_str::<Value>(input).unwrap()["brief"].clone();
        q["stage"] = json!("compile");
        let pair = if reverse { ["2", "1"] } else { ["1", "2"] };
        for (id, a, b) in [("Rtail", junction, "GND"), ("feed", "VCC", junction)] {
            q["instances"]
                .as_array_mut()
                .unwrap()
                .push(json!({"id":id,"mpn":"CRCW08051K00FKEA","bind":{(pair[0]):a,(pair[1]):b}}));
        }
        Ok(brief::run(&q, None)?["spec"].clone())
    }

    fn rail_fork(edges: &[(&str, &str, &str, &str)]) -> Res<Value> {
        let mut q = serde_json::from_str::<Value>(include_str!(
            "../../../../examples/composition/request.json"
        ))
        .unwrap()["brief"]
            .clone();
        q["stage"] = json!("compile");
        for (id, a, b, value) in edges {
            q["instances"].as_array_mut().unwrap().push(json!({"id":id,
                "mpn":format!("CRCW0805{value}FKEA"),"bind":{"1":a,"2":b}}));
        }
        Ok(brief::run(&q, None)?["spec"].clone())
    }

    #[test]
    fn charged_network_uses_each_supply_pad_and_balanced_internal_injections() {
        let edges = [
            ("RA", "VCC", "X", "1K00"),
            ("RB", "X", "GND", "1K00"),
            ("RC", "GND", "X", "1K00"),
            ("RD", "VCC", "Y", "1K00"),
            ("RE", "GND", "Y", "1K00"),
            ("RF", "X", "Y", "1K00"),
        ];
        for n in [3, 6] {
            let q = rail_fork(&edges[..n]).unwrap();
            let old = controller(&q).unwrap();
            let option = &old["options"][0];
            let lib = library().unwrap();
            let (c, mut d) = compile(&q, &old, option, &lib).unwrap();
            screen(&mut d, &c, &old).unwrap();
            let row = &d["port"]["rail_shunts"]["RA"];
            assert_eq!(row["vertices"], 1u32 << n);
            let high = number(row, "rail_max_v").unwrap();
            let load = number(row, "amps").unwrap();
            // With six equal arms, 4X-Y=VCC and 3Y-X=VCC. X=4/11 VCC, Y=5/11 VCC.
            let expected = if n == 3 { 2. / 3. } else { 13. / 11. };
            assert!((load - expected * high / 990.).abs() < 1e-12, "{n} {load}");
            assert_eq!(
                row["loads"].as_array().unwrap().len(),
                if n == 3 { 2 } else { 6 }
            );
            for case in d["mixed_cases"]["cases"].as_array().unwrap() {
                let cond = &case["conditions"];
                let mut sum = 0.;
                for port in row["loads"].as_array().unwrap() {
                    let actual = cond["loads"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .find(|v| v["sink"] == port["sink"])
                        .unwrap();
                    assert_eq!(actual["amps"], port["amps"]);
                    sum += number(port, "amps").unwrap();
                }
                assert!((sum - load).abs() < 1e-12);
                for node in row["junctions"].as_object().unwrap().values() {
                    let mut balance = 0.;
                    for (key, v) in node.as_object().unwrap() {
                        assert_eq!(cond["bias_injections_a"][key], *v);
                        balance += v.as_f64().unwrap();
                    }
                    assert!(balance.abs() < 1e-12);
                }
                for e in row["network"].as_array().unwrap() {
                    for pad in e["pads"].as_array().unwrap() {
                        assert!(
                            (number(&cond["watts"], pad.as_str().unwrap()).unwrap() * 2.
                                - number(e, "max_power_w").unwrap())
                            .abs()
                                < 1e-12
                        );
                    }
                }
            }
            for key in ["junctions", "network", "vertices", "loads"] {
                let mut bad = q.clone();
                bad["composition"]["rail_shunts"]["RA"][key] = json!(0);
                assert!(compile(&bad, &old, option, &lib).is_err());
            }
        }
    }

    #[test]
    fn bridge_can_reverse_inside_tolerance_and_is_never_ignored_for_heat() {
        let q = rail_fork(&[
            ("a", "VCC", "X", "1K00"),
            ("b", "X", "GND", "1K00"),
            ("c", "VCC", "Y", "1K00"),
            ("d", "GND", "Y", "1K00"),
            ("e", "X", "Y", "1K00"),
        ])
        .unwrap();
        let bridge = &q["composition"]["rail_shunts"]["a"]["network"][4];
        assert!(number(bridge, "current_a").unwrap().abs() < 1e-16);
        assert!(number(bridge, "max_power_w").unwrap() > 1e-7);
        for (value, msg) in [("33R0", "E_MODULE_POWER"), ("120R", "E_MODULE_MODEL")] {
            let e = rail_fork(&[
                ("a", "VCC", "X", value),
                ("b", "X", "GND", value),
                ("c", "GND", "X", value),
            ])
            .unwrap_err();
            assert!(e.contains(msg), "{e}");
        }
    }

    #[test]
    fn two_resistors_use_one_rail_load_and_one_balanced_internal_path() {
        for attached in [false, true] {
            let q = series(attached, "private", attached).unwrap();
            let old = controller(&q).unwrap();
            let option = &old["options"][0];
            let lib = library().unwrap();
            let (c, mut d) = compile(&q, &old, option, &lib).unwrap();
            screen(&mut d, &c, &old).unwrap();
            let load = &d["port"]["rail_shunts"]["feed"];
            let [s, t, up, dn] = if attached {
                ["feed.2", "Rtail.1", "feed.1", "Rtail.2"]
            } else {
                ["feed.1", "Rtail.2", "feed.2", "Rtail.1"]
            };
            assert_eq!(load["sink"], json!([s, t]));
            let high = number(load, "rail_max_v").unwrap();
            let current = high / 1980.;
            assert!((number(load, "amps").unwrap() - current).abs() < 1e-12);
            let cases = &d["mixed_cases"];
            assert_eq!(
                cases["limits"]["series_links"],
                json!([{"sink":[s,t],"links":[[up,dn]]}])
            );
            for case in cases["cases"].as_array().unwrap() {
                let cond = &case["conditions"];
                assert_eq!(
                    cond["loads"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .filter(|v| v["sink"] == load["sink"])
                        .count(),
                    1
                );
                assert_eq!(
                    cond["bias_injections_a"],
                    json!({(up):current,(dn): -current})
                );
                for pad in [s, t, up, dn] {
                    assert!(
                        (number(&cond["watts"], pad).unwrap() - high * current / 4.).abs() < 1e-12
                    );
                }
            }
            for key in ["max_power_w", "tolerance", "nets", "pads", "model_sha256"] {
                let mut forged = q.clone();
                forged["composition"]["rail_shunts"]["feed"]["series"][1][key] = json!(0);
                assert!(compile(&forged, &old, option, &lib).is_err(), "{key}");
            }
        }
    }

    #[test]
    fn private_series_junctions_must_not_hide_a_control_signal() {
        for name in ["GND", "VIN", "VREF", "VCC", "SDATA", "SCLK"] {
            if let Ok(q) = series(false, name, false) {
                let old = controller(&q).unwrap();
                assert!(
                    compile(&q, &old, &old["options"][0], &library().unwrap()).is_err(),
                    "{name}"
                );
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
