use super::*;

fn sample() -> Value {
    let mut v: Value =
        serde_json::from_str(include_str!("../../../../examples/acceptance/usb.json")).unwrap();
    v["stage"] = json!("netlist");
    v["detail"] = json!(true);
    v
}

#[test]
fn project_window_keeps_legacy_sink_and_rebuilds_real_mounts() {
    let q = sample();
    let original = run(&q, None).unwrap();
    let fresh = synthesize(&q, None, PortPolicy::BoardOnly).unwrap();
    assert_eq!(original["electrical"]["connector"], "126-221-160018-H8G");
    assert!(original["electrical"].get("receptacle").is_none());
    assert_eq!(original["placement"]["npth"], json!([]));
    let e = &fresh["electrical"];
    assert_eq!(e["connector"], "USB4216-03-A");
    assert_eq!(e["receptacle"]["qualified"], false);
    assert_eq!(e["receptacle"]["stock_verified"], false);
    assert!(
        e["rejected"]["USB4110-GF-A"]
            .as_str()
            .unwrap()
            .contains("NPTH")
    );
    assert!(
        e["rejected"]["126-221-160018-H8G"]
            .as_str()
            .unwrap()
            .contains("mask")
    );
    assert_eq!(fresh["link"], original["link"]);
    let mut original_pair = original["board"]["coupled"][0].clone();
    let mut pair = fresh["board"]["coupled"][0].clone();
    // The remote contacts follow the chosen IC. All user constraints and
    // the two orientation-duplicate connector contacts must survive.
    assert_eq!(pair["pins"][1].take(), json!(["U1.15", "U1.16"]));
    original_pair["pins"][1].take();
    assert_eq!(pair, original_pair);
    assert_eq!(e["topology"], "bus_ldo_io");
    assert_eq!(e["current_limit"], "unknown");
    assert_eq!(fresh["board"]["planes"], json!({"2":"GND","3":"GND"}));
    assert_eq!(
        fresh["board"]["through_um"],
        fresh["stock"]["drill_design"]["through_um"]
    );
    let bridge = fresh["board"]["parts"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["mpn"] == e["bridge"])
        .unwrap();
    for (pin, net) in [
        ("4", "VDD"),
        ("7", "GND"),
        ("14", "PWREN"),
        ("17", "VDD"),
        ("20", "VBUS"),
        ("25", "GND"),
        ("26", "GND"),
    ] {
        assert_eq!(bridge["bind"][pin], net);
    }
    assert_ne!(original["electrical"]["bridge"], e["bridge"]);
    let mut board = fresh["board"].clone();
    let i = board["parts"]
        .as_array()
        .unwrap()
        .iter()
        .position(|p| p["mpn"] == e["connector"])
        .unwrap();
    let id = board["parts"][i]["id"].clone();
    assert_eq!(fresh["bom"][id.as_str().unwrap()], e["connector"]);
    assert_eq!(
        fresh["placement"]["npth"],
        json!([[id, [-3000, 5400], 650], [id, [3000, 5400], 650]])
    );
    let part = &board["parts"][i]["package"];
    assert_eq!(part["lands"]["7"]["size"], json!([300, 1150]));
    assert_eq!(part["lands"]["7"]["mask"], json!([400, 1250]));
    // Transfer the mount list exactly as arrange does. No solver or fake pose.
    board["mounts"] = fresh["placement"]["npth"].clone();
    board["npth"] = json!([]);
    board["parts"][i]["bottom"] = json!(false);
    check_assembly(&board, e).unwrap();
    for n in 0..6 {
        let mut bad = board.clone();
        match n {
            0 => bad["mounts"][1][1][0] = json!(2999),
            1 => bad["mounts"] = json!([]),
            2 => bad["parts"][i]["bind"]["6"] = json!("DM"),
            3 => bad["parts"][i]["package"]["lands"]["7"]["mask"] = json!([402, 1252]),
            4 => bad["mounts"][0][0] = json!("different-owner"),
            _ => bad["npth"] = json!([[[1, 1], 650]]),
        }
        assert!(check_assembly(&bad, e).is_err());
    }
}

#[test]
fn legacy_connector_order_and_unique_controller_profile() {
    let request: Request = parse(&sample()).unwrap();
    let (_, raw) = Book::document("usb_parts", "UsbParts/1").unwrap();
    let mut data: Value = serde_json::from_str(&raw).unwrap();
    data["interfaces"]["usbc_sink"]["alternatives"]
        .as_array_mut()
        .unwrap()
        .reverse();
    let book = Book::decode(&data.to_string(), "UsbParts/1").unwrap();
    let (_, _, legacy) = build(&request, &book, false).unwrap();
    let (_, _, project) = build(&request, &book, true).unwrap();
    assert_eq!(legacy["connector"], "126-221-160018-H8G");
    assert_eq!(legacy["bridge"], "CP2102N-A02-GQFN28");
    assert_eq!(project["connector"], "USB4216-03-A");
    data["interfaces"]["usb_uart_alias"] = data["interfaces"]["usb_uart_28"].clone();
    let dup = Book::decode(&data.to_string(), "UsbParts/1").unwrap();
    assert!(build(&request, &dup, false).is_err());
}

#[test]
fn project_window_rejects_unsupported_profile_and_never_falls_back() {
    let mut q = sample();
    q["project_window"] = json!("top-smt/1");
    assert!(run(&q, None).is_err());
    let request: Request = parse(&sample()).unwrap();
    let (_, raw) = Book::document("usb_parts", "UsbParts/1").unwrap();
    let base: Value = serde_json::from_str(&raw).unwrap();
    for n in 0..6 {
        let mut bad = base.clone();
        let m = &mut bad["parts"]["USB4216-03-A"];
        match n {
            0 => m["npth_um"] = json!([]),
            1 => m["roles"][5] = json!("input"),
            2 => m["mask_clearance_um"] = json!(51),
            3 => m["limits"]["connector_voltage_v"] = json!(4.),
            4 => m["parameters"]["pcb_thickness_um"] = json!(800),
            _ => m["rating_sha256"] = json!("?"),
        }
        let data = bad.to_string();
        let book = Book::decode(&data, "UsbParts/1").unwrap();
        let attempt =
            build(&request, &book, true).and_then(|(_, job, mut e)| record(&job, &mut e, &data));
        assert!(attempt.is_err(), "mutation {n}");
    }
    let mut old = base;
    old["interfaces"]["usbc_sink"]
        .as_object_mut()
        .unwrap()
        .remove("project_window");
    let unmarked = Book::decode(&old.to_string(), "UsbParts/1").unwrap();
    assert!(enabled(&unmarked, true).is_err());
    old["parts"].as_object_mut().unwrap().remove("USB4216-03-A");
    old["interfaces"]["usbc_sink"]["alternatives"]
        .as_array_mut()
        .unwrap()
        .pop();
    let fallback = Book::decode(&old.to_string(), "UsbParts/1").unwrap();
    assert!(!enabled(&fallback, true).unwrap());
    old["interfaces"]["usbc_sink"]["project_window"] = json!("unreviewed");
    let wrong = Book::decode(&old.to_string(), "UsbParts/1").unwrap();
    assert!(enabled(&wrong, true).is_err());
}

#[test]
fn cable_requires_an_exact_mate_and_isolated_cc_contacts() {
    let q = sample();
    let direct = synthesize(&q, None, PortPolicy::BoardOnly).unwrap();
    let a = generate(&q, None, true).unwrap();
    let e = &a["electrical"];
    assert_eq!(e["receptacle"]["window"], "cabled-smt/1");
    assert_eq!(direct["link"], a["link"]);
    assert_eq!(a["placement"]["npth"], json!([]));
    let mut b = a["board"].clone();
    assert_eq!(b["coupled"][0]["pins"][0], json!(["J1.2", "J1.3"]));
    assert_ne!(e["connector"], direct["electrical"]["connector"]);
    assert_eq!(a["stock"]["laminate"]["entry"], 20);
    let w = panel::kit(e, &b).unwrap();
    assert_eq!(
        w["connected"],
        json!({"1":"GND","2":"DP","3":"DM","6":"VBUS"})
    );
    assert_eq!(w["rd_ohm"], json!([5100, 5100]));
    assert_eq!(w["mates"], "J1");
    assert_eq!(
        panel::bom(&w).unwrap(),
        "ref,part,quantity,mates\nW1,Adafruit 6153,1,J1\n"
    );
    let d = json!({"required_cable":w});
    panel::validate_kit(&d, &b).unwrap();
    assert!(panel::validate_kit(&json!({}), &b).is_err());
    let mut erased = b.clone();
    for p in erased["parts"].as_array_mut().unwrap() {
        p["package"]["source"]
            .as_object_mut()
            .unwrap()
            .remove("accessory_catalog");
    }
    assert!(panel::validate_kit(&json!({}), &erased).is_err());
    for n in 0..8 {
        let mut altered = d.clone();
        let k = &mut altered["required_cable"];
        match n {
            0 => k["mates"] = json!("J2"),
            1 => k["wire_order"].as_array_mut().unwrap().swap(1, 2),
            2 => k["rd_ohm"][1] = json!(0),
            3 => k["reverse"] = k["primary"].clone(),
            4 => k["connected"]["4"] = json!("GND"),
            5 => k["catalog_sha256"] = json!(""),
            6 => k["accessory_count"] = json!(0),
            _ => k["drawing_sha256"] = json!("?"),
        }
        assert!(panel::validate_kit(&altered, &b).is_err(), "case {n}");
    }
    let p = b["parts"]
        .as_array_mut()
        .unwrap()
        .iter_mut()
        .find(|v| v["id"] == "J1")
        .unwrap();
    p["bind"]["4"] = json!("CC2");
    let mut both = d.clone();
    both["required_cable"]["connected"] = p["bind"].clone();
    assert!(panel::validate_kit(&d, &b).is_err());
    assert!(panel::validate_kit(&both, &b).is_err());
}

#[test]
fn use_the_full_laminate_range_and_foil_rules() {
    assert!(stock::compatible([800, 900], 150, 150).is_err());
    assert!(stock::compatible([800, 1600], 110, 110).is_err());
    assert_eq!(
        stock::compatible([800, 1600], 150, 150).unwrap()["laminate"]["entry"],
        20
    );
    assert_eq!(
        stock::compatible([800, 1200], 150, 150).unwrap()["laminate"]["entry"],
        23
    );
}
