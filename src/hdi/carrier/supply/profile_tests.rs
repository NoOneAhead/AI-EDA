use super::*;

fn fixture() -> (Circuit, Value) {
    let mut c = Circuit {
        a: Assembly::default(),
        map: Map::new(),
        roles: Map::new(),
        moves: vec![],
        bypass: vec![],
        interface: json!({}),
    };
    c.a.bom.insert("IC9".into(), "STM32F072C8T6".into());
    for (name, no, net) in [
        ("VBAT", 1, "VCC"),
        ("VDDA", 9, "VCC"),
        ("VSSA", 8, "GND"),
        ("VDD_1", 24, "VCC"),
        ("VSS_1", 23, "GND"),
        ("VDD_2", 48, "VCC"),
        ("VSS_3", 47, "GND"),
        ("VDDIO2", 36, "VCC"),
        ("VSS_2", 35, "GND"),
        ("PA9", 30, "A"),
        ("PA2", 12, "B"),
        ("PB6", 42, "C"),
        ("PA8", 29, "STATUS_N"),
    ] {
        let p = format!("IC9.{no}");
        c.map.insert(format!("IC9.{name}"), p.clone());
        c.map.insert(p.clone(), p.clone());
        c.a.nets.entry(net.into()).or_default().push(p);
    }
    let mut t = json!({"mux":{"mpn":"STM32F072C8T6","controller":"IC9"},"headers":{}});
    let mut selected = vec![];
    for (id, signal, net, name, no, role) in [
        ("X8", "TX", "A", "PA9", 30, "output"),
        ("X3", "TX", "B", "PA2", 12, "output"),
        ("X4", "SCL", "C", "PB6", 42, "open_drain"),
    ] {
        for (i, n) in [(1, net), (2, "GND")] {
            let p = format!("{id}.{i}");
            c.map.insert(p.clone(), p.clone());
            c.a.nets.entry(n.into()).or_default().push(p);
        }
        c.roles.insert(format!("IC9.{no}"), role.into());
        t["headers"][id] = json!({"id":id,"pins":[net,"GND"]});
        selected.push(json!({"header":id,"assignments":{(signal):{"pin":name,"pad":no,"header_pin":1,"net":net,"role":role}}}));
    }
    c.roles.insert("IC9.29".into(), "output".into());
    for (id, net) in [("RB", "C"), ("RS", "LIGHT")] {
        c.a.bom.insert(id.into(), "CRCW08051K80FKEA".into());
        for (n, x) in [(1, "VCC"), (2, net)] {
            let p = format!("{id}.{n}");
            c.map.insert(p.clone(), p.clone());
            c.a.nets.entry(x.into()).or_default().push(p);
        }
    }
    for (label, n, x) in [("A", 1, "LIGHT"), ("K", 2, "STATUS_N")] {
        let p = format!("D1.{n}");
        c.map.insert(format!("D1.{label}"), p.clone());
        c.a.nets.entry(x.into()).or_default().push(p);
    }
    t["extras"] = json!({"series":"RS","led":"D1","gpio":"PA8"});
    t["mux"]["selected"] = json!(selected);
    (c, json!({"design":{"trace":t}}))
}

#[test]
fn power_groups_are_bound_to_exact_parts_and_mux_pads() {
    let (mut c, mut old) = fixture();
    let b = library(&c, &old).unwrap();
    let profile = &b.interfaces["controller"];
    assert_eq!(profile["ivdd_absolute_ma"], 120);
    assert_eq!(b.interfaces["contacts"]["nrst_ohm"], json!([25000, 55000]));
    assert!(b.interfaces["contacts"].get("nrst_v").is_none());
    let g = profile::groups(&c, &old, profile).unwrap();
    assert_eq!(g["outputs"].as_array().unwrap().len(), 2);
    assert_eq!(g["outputs"][0]["feed_sample"], "IC9.36");
    assert_eq!(g["outputs"][1]["feed_sample"], "IC9.24");
    assert_eq!(g["signals"][2]["role"], "open_drain");
    assert_eq!(g["pairs"]["VDDIO2"], json!(["IC9.36", "IC9.35"]));
    assert!(g["actual_operating_upper_ma"].is_null());
    c.map.insert("IC9.VDDIO2".into(), "IC9.48".into());
    assert!(profile::groups(&c, &old, profile).is_err());
    c.map.insert("IC9.VDDIO2".into(), "IC9.36".into());
    old["design"]["trace"]["mux"]["selected"][0]["assignments"]["TX"]["pad"] = json!(29);
    assert!(profile::groups(&c, &old, profile).is_err());
    old["design"]["trace"]["mux"]["mpn"] = json!("unknown");
    assert!(library(&c, &old).is_err());
    c.a.bom.insert("IC9".into(), "unknown".into());
    assert!(library(&c, &old).is_err());
}

#[test]
fn equal_board_capacitance_does_not_hide_a_missing_io_bypass() {
    let (c, old) = fixture();
    let b = library(&c, &old).unwrap();
    let ctrl = &b.interfaces["controller"];
    let mut hints: Vec<_> = [
        (9, 0.01),
        (9, 1.),
        (24, 0.1),
        (48, 0.1),
        (48, 0.1),
        (48, 4.7),
        (36, 0.1),
        (36, 4.7),
    ]
    .iter()
    .map(|(n, x)| json!({"supply":format!("IC9.{n}"),"nominal_uf":x}))
    .collect();
    assert!(profile::bypass(&c, ctrl, "IC9", &hints).unwrap());
    hints[7]["supply"] = json!("IC9.48");
    assert!(!profile::bypass(&c, ctrl, "IC9", &hints).unwrap());
    hints.pop();
    assert!(!profile::bypass(&c, ctrl, "IC9", &hints).unwrap());
}

#[test]
fn electrical_and_thermal_samples_count_analog_and_io_once() {
    let (c, old) = fixture();
    let b = library(&c, &old).unwrap();
    let ctrl = &b.interfaces["controller"];
    let g = profile::groups(&c, &old, ctrl).unwrap();
    let trials = samples::trials(ctrl, &g, 10.).unwrap();
    assert!(trials.iter().all(|x| !x.tag.contains("72")));
    let t = trials.iter().find(|x| x.tag == "io_hse_32_stress").unwrap();
    let ma = 18.6 + 0.136 + 8.5 + 16.;
    assert!((t.core_ma - ma).abs() < 1e-8);
    let mut q = json!({"watts":{"IC9.1":1.0,"R4.1":0.001}});
    let mut loads = vec![
        json!({"sink":["X1.1","X1.2"]}),
        json!({"source":["L.5","L.2"],"sink":["IC9.1","IC9.23"],"voltage_v":3.2,"amps":ma*1e-3}),
    ];
    for id in ["RS.1", "RB.1"] {
        loads
            .push(json!({"source":["L.5","L.2"],"sink":[id,"IC9.8"],"voltage_v":3.2,"amps":0.001}));
    }
    samples::assign(t, &g, &mut q, &mut loads, 3.4).unwrap();
    assert_eq!(loads[1]["sink"], json!(["RS.1", "IC9.35"]));
    assert_eq!(loads[2]["sink"], json!(["RB.1", "IC9.23"]));
    let w = &q["watts"];
    assert_eq!(w["R4.1"], 0.001);
    assert!(w.get("IC9.1").is_none());
    let total: f64 = w
        .as_object()
        .unwrap()
        .values()
        .map(|v| v.as_f64().unwrap())
        .sum();
    assert!((total - 0.001 - ma * 3.4e-3).abs() < 1e-10);
    assert!((number(w, "IC9.9").unwrap() - 0.136 * 3.4e-3).abs() < 1e-10);
    assert_eq!(loads[7]["sink"], json!(["IC9.36", "X8.2"]));
    assert_eq!(loads[8]["sink"], json!(["IC9.24", "X3.2"]));
    let mut missing = loads.clone();
    missing.remove(1);
    assert!(samples::assign(t, &g, &mut q, &mut missing, 3.4).is_err());
    loads[3]["amps"] = json!(0.1);
    assert!(samples::assign(t, &g, &mut q, &mut loads, 3.4).is_err());
}

#[test]
fn boot_reference_moves_both_ends_for_current_profiles() {
    for mpn in ["STM32F103C8T6", "STM32F072C8T6"] {
        let (mut c, mut old) = fixture();
        c.a.bom.insert("IC9".into(), mpn.into());
        c.interface["contact_legs"] = json!([{}, {}]);
        old["design"]["trace"]["mux"]["mpn"] = json!(mpn);
        old["intent"] =
            json!({"rail_v":3.3,"output_tolerance":0.03,"max_rise_c":30,"ambient_c":[0,45]});
        let b = library(&c, &old).unwrap();
        let answer = contacts::screen(&c, &old, &b).unwrap();
        let path = 330. * 1.01 * 1.0055 + 1.1;
        let bottom = 2200. * 0.99 * 0.9945;
        let expected = 3.201 * bottom / (bottom + path) - 0.05 - path * 1e-6;
        assert!((number(&answer, "boot_high_v").unwrap() - expected).abs() < 1e-10);
        let delta = number(&answer["boot_reference"], "correction_mv").unwrap();
        assert!((delta + 50. * path / (path + bottom)).abs() < 1e-10);
        assert_eq!(answer["boot_reference"]["input_floor_verified"], false);
        assert!(number(&answer["boot_reference"], "idle_min_v").unwrap() < 0.);
    }
}
