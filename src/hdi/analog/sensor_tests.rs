use super::*;

fn sample() -> Value {
    let mut q: Value =
        serde_json::from_str(include_str!("../../../examples/acceptance/sensor.json")).unwrap();
    q["stage"] = json!("netlist");
    q
}

#[test]
fn typed_inputs_bind_to_distinct_ports_and_preserve_precision_mode() {
    let v = run(&sample(), None).unwrap();
    assert_eq!(v["ok"], true);
    assert_eq!(v["qualified"], false);
    assert_eq!(v["mode"]["pga_hex"], "A0");
    assert_eq!(records().unwrap().interfaces["mode"]["pga_hex"], "60");
    let nets = &v["schematic"]["nets"];
    for n in [1, 3] {
        assert_eq!(
            nets[format!("IN{n}")],
            json!([format!("J{n}.1"), format!("XS{n}.1"), format!("R{n}.1")])
        );
        assert!(nets[format!("RAW{n}")].is_null());
    }
    for n in [2, 4] {
        assert_eq!(
            nets[format!("RAW{n}")],
            json!([format!("J{n}.1"), format!("XT{n}.1")])
        );
        let row = &v["frontend"][n - 1];
        let candidate = row["evaluated"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|c| c["feasible"] == true)
            .min_by(|l, r| {
                l["max_error_fraction"]
                    .as_f64()
                    .unwrap()
                    .total_cmp(&r["max_error_fraction"].as_f64().unwrap())
            })
            .unwrap();
        assert_eq!(&row["selected"], candidate);
    }
}

#[test]
fn excitation_is_external_and_resistor_heat_is_counted_once() {
    let v = run(&sample(), None).unwrap();
    let conditions = &v["recommended_conditions"];
    let loads = conditions["loads"].as_array().unwrap();
    for (i, row) in v["frontend"].as_array().unwrap().iter().enumerate() {
        let n = i + 1;
        let t = &row["selected"];
        let parts = if t["kind"] == "loop_4_20ma" {
            vec![("XS", "shunt_max_w")]
        } else {
            vec![("XT", "top_max_w"), ("XB", "bottom_max_w")]
        };
        let input = json!([format!("J{n}.1"), format!("J{n}.2")]);
        let local = loads
            .iter()
            .filter(|l| l["source"] == input)
            .collect::<Vec<_>>();
        assert_eq!(local.len(), 1);
        assert_eq!(local[0]["amps"], t["stimulus_a"]);
        for (prefix, key) in parts {
            let heat: f64 = [1, 2]
                .into_iter()
                .map(|p| {
                    conditions["watts"][format!("{prefix}{n}.{p}")]
                        .as_f64()
                        .unwrap()
                })
                .sum();
            assert_eq!(Some(heat), t[key].as_f64());
        }
    }
}

#[test]
fn unresolved_stimuli_do_not_become_qualified_designs() {
    for (channel, key, value) in [(0, "compliance_v", 2.), (1, "min_input_ohm", 200000.)] {
        let mut q = sample();
        q["inputs"][channel][key] = json!(value);
        let a = run(&q, None).unwrap();
        assert_eq!(a["ok"], false);
        assert_eq!(a["status"], "sensor_constraints");
        assert!(a["frontend"][channel]["selected"].is_null());
        assert!(a["schematic"].is_null());
    }
    let mut q = sample();
    q["max_error_fraction"] = json!(0.0001);
    assert_eq!(
        run(&q, None).unwrap()["problems"].as_array().unwrap().len(),
        4
    );
}

#[test]
fn unsupported_contracts_and_mux_rate_are_rejected() {
    for (key, value) in [
        ("isolated", json!(true)),
        ("rate_hz", json!(27.)),
        ("inputs", json!([])),
        ("inputs", json!(vec![sample()["inputs"][0].clone(); 5])),
        (
            "inputs",
            json!([{"kind":"voltage_0_10v","min_input_ohm":10,"source_ohm":-1}]),
        ),
        (
            "inputs",
            json!([{"kind":"loop_4_20ma","compliance_v":4,"overload_ma":30}]),
        ),
    ] {
        let mut q = sample();
        q[key] = value;
        assert!(run(&q, None).is_err(), "{key}");
    }
}
