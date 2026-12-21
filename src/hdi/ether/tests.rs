use super::*;
#[test]
fn io_conflicts() {
    let input: Value =
        serde_json::from_str(include_str!("../../../examples/acceptance/ether.json")).unwrap();
    let q = parse(&input).unwrap();
    let b = load().unwrap();
    let m = &b.interfaces["mcu"];
    let io = mux::assign(m, &q).unwrap();
    assert_eq!(io.mux["assigned"].as_object().unwrap().len(), 26);
    assert_ne!(io.pin("CR"), io.pin("DM"));
    assert_ne!(io.pin("CT"), io.pin("DP"));
}

fn request() -> Value {
    serde_json::from_str(include_str!("../../../examples/acceptance/ether.json")).unwrap()
}

#[test]
fn signed_package_and_removable_termination_are_project_bound() {
    let mut q = request();
    q["detail"] = json!(true);
    let old = run(&q).unwrap();
    // The integrated MagJack remains reproducible with its original
    // book, including the signed package and termination revision.
    let d = assemble(parse(&q).unwrap(), true, load().unwrap()).unwrap();
    for k in ["bom", "nets", "nc", "mux"] {
        assert_eq!(old["schematic"][k], d["schematic"][k]);
    }
    for k in ["accessory", "accessory_count"] {
        assert!(old["schematic"].get(k).is_none());
    }
    let c = Book::read("can485", "Can485Parts/1").unwrap();
    assert_eq!(
        d["schematic"]["accessory"],
        c.interfaces["termination"]["accessory"]
    );
    assert_eq!(d["schematic"]["accessory_count"], 1);
    let rev = &d["package_revisions"][d["schematic"]["bom"]["UC"].as_str().unwrap()];
    assert!(rev.is_string());
    let p = d["request"]["board"]["parts"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == "UC")
        .unwrap();
    assert_eq!(p["package"]["source"]["footprint_revision"], *rev);
}

#[test]
fn discrete_line_preserves_can_and_bonds_only_the_ac_returns() {
    let mut q = request();
    q["detail"] = json!(true);
    let old = run(&q).unwrap();
    let v = run_mode(&q, true).unwrap();
    let s = &v["schematic"];
    let iface = &v["review"]["line_interface"];
    assert_eq!(s["mux"], old["schematic"]["mux"]);
    for net in ["CANH", "CANL", "TERM", "DM", "DP"] {
        assert_eq!(s["nets"][net], old["schematic"]["nets"][net]);
    }
    assert_eq!(s["accessory_count"], 1);
    assert_eq!(s["bom"]["TETH"], iface["transformer"]);
    assert_eq!(s["bom"]["JETH"], iface["connector"]);
    assert_ne!(s["bom"]["JETH"], old["schematic"]["bom"]["JETH"]);
    assert!(s["nets"].get("SHIELD").is_none());
    let contacts: Set<String> = parse(&s["nets"]["CHASSIS"]).unwrap();
    assert_eq!(
        contacts,
        ["JCH.1", "JCH.2", "CCB1.2", "CCB2.2"]
            .map(String::from)
            .into()
    );
    let board = &v["request"]["board"];
    assert_eq!(
        board["rules"]["priority"],
        json!({"REF50":2,"TXD0":1,"TXD1":1,"TXEN":1})
    );
    let pairs = board["coupled"].as_array().unwrap();
    assert_eq!(pairs.len(), 5);
    for pair in &pairs[3..] {
        assert_eq!(pair["transitions"], 0);
    }
    assert!(
        v["request"]["placement"]["npth"]
            .as_array()
            .unwrap()
            .is_empty()
    );
}

#[test]
fn unavailable_af_and_silent_conflicts_stop() {
    let q = parse(&request()).unwrap();
    let b = load().unwrap();
    let mut m = b.interfaces["mcu"].clone();
    for (_, p) in m["balls"].as_object_mut().unwrap().iter_mut() {
        if !p["functions"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x == "USB_OTG_FS_DM")
        {
            p["functions"]
                .as_array_mut()
                .unwrap()
                .retain(|v| v != "CAN1_RX");
        }
    }
    assert!(mux::assign(&m, &q).is_err());
    let mut m = b.interfaces["mcu"].clone();
    for (_, p) in m["balls"].as_object_mut().unwrap().iter_mut() {
        p["af"] = json!({});
    }
    assert!(mux::assign(&m, &q).is_err());
}

#[test]
fn strict_interface_envelope() {
    for (k, bad) in [
        ("layers", json!(4)),
        ("channels", json!(9)),
        ("sps", json!(0)),
        ("can_bps", json!(0)),
        ("can_bps", json!(1_000_001)),
        ("usb_mbps", json!(480)),
        ("ethernet_mbps", json!(1000)),
        ("swd", json!(false)),
        ("placement_policy", json!("unvalidated")),
        ("usb_port", json!("host")),
        ("min_balls", json!(217)),
        ("ambient_c", json!([-40, 45])),
        ("source_max_ohm", json!(-1.)),
        ("unrecognized", json!(1)),
    ] {
        let mut req = request();
        req[k] = bad;
        assert!(run(&req).is_err(), "{k}");
    }
}

#[test]
fn ordinary_and_high_source_sensitivity_preserve_evidence() {
    let mut req = request();
    let a = run(&req).unwrap();
    assert_eq!(a["adc"]["raw_nominal_ok"], false);
    assert_eq!(a["adc"]["conditional_ok"], true);
    assert_eq!(
        a["review"]["clocks"]["rmii"]["zero_skew_screen"]["rxd"]["hold_ns"],
        1.
    );
    for field in ["measured", "placed", "release", "qualified", "routed"] {
        assert_eq!(a[field], false);
    }
    req["source_max_ohm"] = json!(1000.);
    let b = run(&req).unwrap();
    assert_eq!(b["adc"]["conditional_ok"], false);
    assert_eq!(a["request"], b["request"]);
    req["source_max_ohm"] = json!(0.);
    req["sps"] = json!(5000);
    assert_eq!(run(&req).unwrap()["adc"]["conditional_ok"], false);
    req["sps"] = json!(1000);
    req["channels"] = json!(4);
    req["can_bps"] = json!(500000);
    let r = run(&req).unwrap();
    assert!(r["schematic"]["nets"].get("ADC5").is_none());
    assert_eq!(r["review"]["clocks"]["can"]["prescaler"], 4);
}

#[test]
fn inspect_plating_and_terminal_injection() {
    let req = request();
    let q: Request = parse(&req).unwrap();
    let mut b = load().unwrap();
    let d = power::load(&mut b, &q).unwrap();
    let mut s = System {
        book: &b,
        a: Assembly::default(),
        i: &b.interfaces,
        near: vec![],
        groups: vec![],
        keepout: json!({}),
    };
    let m = &b.interfaces["mcu"];
    let io = mux::assign(m, &q).unwrap();
    mux::add(&mut s.a, m, &io).unwrap();
    power::build(&mut s, &d).unwrap();
    modules::build(&mut s, &q, &io).unwrap();
    let lib = library().unwrap();
    let req = s.payload(&q, &io, &lib, &Map::new()).unwrap();
    review::validate(&s, &req, &lib).unwrap();
    for (owner, path, value) in [
        ("UPHY", "/package/lands/25/vip_um", json!([])),
        ("JETH", "/package/lands/1/pth_um", Value::Null),
        ("LA", "/bind/2", json!("V33")),
        ("JPWR", "/package/sites/0/2", json!("passive")),
        ("JUSB", "/bind/2", json!("DP")),
        ("U1", "/mpn", json!("unrelated")),
    ] {
        let mut modified = req.clone();
        let part = modified["board"]["parts"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .find(|p| p["id"] == owner)
            .unwrap();
        *part.pointer_mut(path).unwrap() = value;
        assert!(
            review::validate(&s, &modified, &lib).is_err(),
            "{owner} {path}"
        );
    }
}

#[test]
fn micro_b_keeps_mechanical_lands_and_exclusion() {
    let mut req = request();
    req["usb_port"] = json!("micro_b");
    req["placement_policy"] = json!("edge");
    let r = run(&req).unwrap();
    let p = r["request"]["board"]["parts"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == "JUSB")
        .unwrap();
    assert_eq!(p["package"]["sites"].as_array().unwrap().len(), 11);
    assert_eq!(
        p["package"]["route_exclusion_um"].as_array().unwrap().len(),
        1
    );
    for ph in ["4", "8", "9"] {
        assert!(p["bind"].get(ph).is_none())
    }
    for ph in ["5", "6", "7", "10", "11"] {
        assert_eq!(p["bind"][ph], "GND")
    }
    assert!(
        r["request"]["board"]["parts"]
            .as_array()
            .unwrap()
            .iter()
            .all(|p| p.get("at").is_none())
    );
}
