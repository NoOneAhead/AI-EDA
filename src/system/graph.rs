use super::*;
// Connectivity, module ownership and verification targets come from the very
// same part instances that produce the board. Unknown fields stay null.
pub fn build(p: &V, fw: &V, board: &V, a: &V) -> V {
    let mut modules = json!({});
    let mut edges = vec![];
    let mut ownership = Map::new();
    for (id, d) in board["bom"].as_object().unwrap() {
        let key = if let Some((root, role)) = id.split_once('_') {
            let f = match role {
                "J" => "input",
                "D" | "RP" => "protection",
                "RH" | "RL" | "CM" => "bias",
                "RF" | "CF" | "RI" => "filter",
                "RD" | "CD" => "driver",
                _ => "amplifier",
            };
            format!("analog/{root}/{f}")
        } else {
            match id.as_str() {
                "V1" | "CR" | "CS" => "analog/reference",
                "J1" | "CP" | "CQ" | "U2" => "power/regulator",
                "U3" | "CB" | "R6" | "RT" | "J3" => "digital/RS485",
                "S1" | "R1" | "C8" => "digital/reset",
                "J2" => "digital/SWD",
                "D1" | "R4" => "power/indicator",
                "D2" | "R5" => "digital/indicator",
                "R2" | "R3" => "digital/boot",
                _ => "digital/core",
            }
            .into()
        };
        ownership.insert(id.to_string(), key.clone());
        modules[&key]["parts"][id] = json!(d["mpn"]);
    }
    let mut ports: Map<String, Set<String>> = Map::new();
    for (net, pads) in board["nets"].as_object().unwrap() {
        for pad in list(pads) {
            let (k, pin) = s(pad).split_once('.').unwrap();
            let own = &ownership[k];
            modules[own]["ports"][net][k] = json!(pin);
            ports.entry(net.clone()).or_default().insert(own.clone());
        }
    }
    for (net, endpoints) in ports {
        if endpoints.len() > 1 {
            edges.push(json!({"net":net,"modules":endpoints,"test":list(&board["test"]).contains(&json!(net))}))
        }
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
    json!({"product":p["id"],"system":"scanner","subsystems":["power","analog","digital","mechanical","test"],"modules":modules,"owner":ownership,"edges":edges,
 "fault_paths":[["VIN","VREF","all biases","ADC","codes"],["VIN","VCC","VDDA","codes"],["clock","trigger","DMA","UART","bus"],["input","clamp","op amp","RC","ADC","DMA"],["mounts","case","probe access"]],
 "mechanical":board["holes"],"test":board["test"],"power_tree":a["power"]["tree"],"clock":fw["clock"],"control":["TIM3","ADC1","DMA1","USART","DIR"],"data":fw["adc"],"evidence":["net/bom","net/nets","analysis","fw","verification"]})
}
