use super::*;
// Connectivity, module ownership and verification targets come from the very
// same part instances that produce the board. Unknown fields stay null.
pub fn build(p: &V, fw: &V, board: &V, a: &V) -> V {
    let mut modules = json!({});
    let mut edges = vec![];
    let mut ownership = Map::new();
    for (id, d) in board["bom"].as_object().unwrap() {
        let key = s(&board["owner"][id]).to_owned();
        ownership.insert(id.to_string(), key.clone());
        modules[&key]["parts"][id] = json!(d["mpn"]);
    }
    let mut ports: Map<String, Set<String>> = Map::new();
    let mut nc = 0;
    let mut count = 0;
    for (id, d) in board["bom"].as_object().unwrap() {
        let own = &ownership[id];
        for (label, p) in d["pins"].as_object().unwrap() {
            let number = p["pad"].as_u64().unwrap();
            let net = s(&p["net"]);
            let name =
                if d["pins"].as_object().unwrap().len() == 2 || s(&d["mpn"]).starts_with("TSW-") {
                    number.to_string()
                } else {
                    label.clone()
                };
            let uid = format!(
                "{}/{}",
                board["identity"][id].as_str().unwrap_or(id),
                number
            );
            let row = json!({"id":uid,"part":id,"name":label,"pad":number,"terminal":format!("{id}.{name}"),"nc":net=="-"});
            let group = &mut modules[own]["ports"][net];
            if group.is_null() {
                *group = json!([])
            }
            group.as_array_mut().unwrap().push(row);
            if net == "-" {
                nc += 1
            } else {
                count += 1;
                ports.entry(net.into()).or_default().insert(own.clone());
            }
        }
    }
    for (net, endpoints) in ports {
        if endpoints.len() > 1 {
            edges.push(json!({"net":net,"modules":endpoints,"test":list(&board["test"]).contains(&json!(net))}))
        }
    }
    if p["schema"] != "product/1" {
        return json!({"port_schema":"endpoints/2","connected":count,"nc":nc,"modules":modules,"owner":ownership,"edges":edges,"test":board["test"],"mechanical":board["holes"],"firmware":fw});
    }
    for (k, m) in modules.as_object_mut().unwrap() {
        let function = k.split('/').next_back().unwrap();
        let analog = k.starts_with("analog");
        let (rail, current) = match function {
            "reference" => ("VIN", a["power"]["vref_in_a"].clone()),
            "regulator" => ("VIN", a["power"]["modes"]["peak"]["vin_a"].clone()),
            "core" => ("VCC", json!(0.05)),
            "RS485" => ("VCC", json!(0.075)),
            "amplifier" => ("VCC", json!(0.0005)),
            _ => ("passive", V::Null),
        };
        m["contract"] = json!({"ground":"GND","rail":rail,"v":match rail{"VIN"=>Some(5.),"VCC"=>Some(3.3),_=>None},"allocation_a":current,"input_ohm":(function=="input").then_some(47033),"output_ohm":(function=="driver").then_some(380),"amplitude_v":if analog{a["adc"]["chain"]["range_v"].clone()}else{V::Null},"bandwidth_hz":analog.then_some(&a["adc"]["chain"]["cutoff_hz"]),"system_sps":p["sps"],"ambient_c":p["limits"]["ambient_c"],"zone_by_part":true,"loading":"scenario only, see analysis","model":"unknown unless quantified","test":"net probes + functional plan"});
    }
    json!({"port_schema":"endpoints/2","connected":count,"nc":nc,"product":p["id"],"system":"scanner","subsystems":["power","analog","digital","mechanical","test"],"modules":modules,"owner":ownership,"edges":edges,
 "fault_paths":[["VIN","VREF","all biases","ADC","codes"],["VIN","VCC","VDDA","codes"],["clock","trigger","DMA","UART","bus"],["input","clamp","op amp","RC","ADC","DMA"],["mounts","case","probe access"]],
 "mechanical":board["holes"],"test":board["test"],"power_tree":a["power"]["tree"],"clock":fw["clock"],"control":["TIM3","ADC1","DMA1","USART","DIR"],"data":fw["adc"],"evidence":["net/bom","net/nets","analysis","fw","verification"]})
}

// Reconcile both projections, independent of insertion order. Old owner records
// still carry the group even if a pin has been overwritten.
pub fn migrate(r: &V) -> Res<V> {
    let mut b = r["net"].clone();
    ensure(r["ir"]["owner"].is_object(), "ownership")?;
    let devices = b["bom"].as_object().ok_or("E_MIGRATION bom")?;
    for (id, d) in devices {
        ensure(r["ir"]["owner"][id].is_string(), "missing owner")?;
        let pins = d["pins"].as_object().ok_or("E_MIGRATION pins")?;
        let numbers = pins
            .values()
            .filter_map(|p| p["pad"].as_u64())
            .collect::<Set<_>>();
        ensure(
            !pins.is_empty()
                && numbers.iter().copied().eq(1..=pins.len() as u64)
                && pins.values().all(|p| !s(&p["net"]).is_empty()),
            "invalid pads",
        )?;
    }
    b["owner"] = r["ir"]["owner"].clone();
    let ir = build(&r["product"], &r["fw"], &b, &r["analysis"]);
    reconcile(&ir, &b)?;
    Ok(ir)
}
pub fn reconcile(ir: &V, b: &V) -> Res<()> {
    let mut flat = Map::<String, Vec<String>>::new();
    let mut seen = Set::new();
    for m in ir["modules"].as_object().ok_or("E_IR modules")?.values() {
        for (net, rows) in m["ports"].as_object().ok_or("E_IR ports")? {
            for row in list(rows) {
                ensure(seen.insert(s(&row["id"])), "duplicate pin identity")?;
                if net != "-" {
                    flat.entry(net.clone())
                        .or_default()
                        .push(s(&row["terminal"]).to_owned());
                }
            }
        }
    }
    let mut expected: Map<String, Vec<String>> =
        serde_json::from_value(b["nets"].clone()).map_err(err)?;
    for pins in flat.values_mut().chain(expected.values_mut()) {
        pins.sort()
    }
    ensure(flat == expected, "module projections disagree with netlist")
}
