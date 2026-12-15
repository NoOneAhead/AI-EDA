use super::*;

fn case() -> Value {
    let mut v: Value =
        serde_json::from_str(include_str!("../../../examples/acceptance/bga.json")).unwrap();
    v["detail"] = json!(true);
    v["stage"] = json!("netlist");
    v
}
#[test]
fn registered_package_revision_keeps_legacy_binding_and_validates_replay() {
    let mpn = "TLV75533PDBVR";
    let rev = "DBV0005A-01";
    let mut q = case();
    let previous = run(&q, None).unwrap();
    q["package_revisions"] = json!({mpn:rev});
    let updated = run(&q, None).unwrap();
    assert_eq!(updated["schematic"], previous["schematic"]);
    assert_eq!(updated["mux"], previous["mux"]);
    let find = |v: &Value| {
        v["request"]["board"]["parts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|part| part["mpn"] == mpn)
            .unwrap()
            .clone()
    };
    let old = find(&previous);
    let new = find(&updated);
    assert!(old.get("package").is_none());
    assert_eq!(old["bind"], new["bind"]);
    let package: Package = parse(&new["package"]).unwrap();
    assert_eq!(package.source["footprint_revision"], rev);
    let mut lib = library().unwrap();
    let original: Package = parse(&lib["entries"][mpn]).unwrap();
    revision::validate(&lib, mpn, &package).unwrap();
    assert!(revision::validate(&lib, mpn, &original).is_err());
    for (old, new) in original.sites.iter().zip(&package.sites) {
        assert_eq!((&old.0, old.3), (&new.0, new.3));
        let land = &package.lands[&new.4];
        assert_eq!(land.size, original.lands[&old.4].size);
        assert_eq!(land.mask, Pt(1200, 700));
        assert_eq!(land.paste, Pt(1100, 600));
    }
    for (path, value) in [
        ("/lands/1/paste/0", json!(1080)),
        ("/lands/2/mask/1", json!(660)),
        ("/sites/0/3/1", json!(940)),
        ("/sites/1/2", json!("source")),
        ("/court", json!(200)),
        ("/source/footprint_revision", json!("unknown")),
    ] {
        let mut bad = json!(package);
        *bad.pointer_mut(path).unwrap() = value;
        assert!(revision::validate(&lib, mpn, &parse(&bad).unwrap()).is_err());
    }
    assert!(revision::validate(&lib, "OTHER", &package).is_err());
    lib["entries"][mpn]["court"] = json!(401);
    assert!(revision::validate(&lib, mpn, &package).is_err());
    let mut placed = q.clone();
    placed["stage"] = json!("place");
    let new_placement = run(&placed, None).unwrap();
    placed.as_object_mut().unwrap().remove("package_revisions");
    let old_placement = run(&placed, None).unwrap();
    assert_ne!(new_placement["key"], old_placement["key"]);
    for value in [
        json!({mpn:"unknown"}),
        json!({"UNKNOWN":rev}),
        json!({mpn:rev,"UNKNOWN":rev}),
    ] {
        q["package_revisions"] = value;
        assert!(run(&q, None).is_err());
    }
}

fn catalog() -> Book {
    Book::read("bga", "BgaParts/1").unwrap()
}
#[test]
fn simultaneous_af_and_unplaced_geometry() {
    let v = run(&case(), None).unwrap();
    let pins = v["mux"].as_object().unwrap();
    let ids: Set<_> = pins.values().map(|k| k["ball"].as_str().unwrap()).collect();
    assert_eq!(ids.len(), pins.len());
    assert_eq!(ids.len(), 1 + 2 + 4 + 8 + 16);
    assert!(
        pins.values()
            .all(|k| !matches!(k["pin"].as_str().unwrap(), "PA15" | "PB3" | "PB4" | "PC13"))
    );
    assert!(
        v["request"]["board"]["parts"]
            .as_array()
            .unwrap()
            .iter()
            .all(|p| p.get("at").is_none())
    );
    assert_eq!(v["decoupling"].as_array().unwrap().len(), 20);
    assert_eq!(v["selected"]["spi_sensitivity_hz"], json!([19.2e6, 20.8e6]));
    assert_eq!(v["acceptance"], "unknown");
}

#[test]
fn reject_excess_requirements_and_direct_export() {
    for (k, n) in [
        ("layers", json!(6)),
        ("min_balls", json!(145)),
        ("max_pitch_um", json!(700)),
        ("min_flash_kib", json!(2048)),
        ("spi_hz", json!(25_000_000)),
        ("supply_v", json!(3.3)),
        ("supply_v", json!(3.7)),
        ("input_tolerance", json!(0.11)),
        ("max_drop_fraction", json!(0.03)),
        ("swd", json!(false)),
        ("uart", json!(3)),
        ("gpio", json!(17)),
        ("extra", json!(true)),
    ] {
        let mut q = case();
        q[k] = n;
        assert!(run(&q, None).is_err(), "{k}");
    }
    let mut q = case();
    q["stage"] = json!("route");
    assert!(run(&q, Some(Path::new("."))).is_err());
}

#[test]
fn reject_missing_function_or_power_policy() {
    let mut b = catalog();
    for pin in b.interfaces["mcu"]["balls"]
        .as_object_mut()
        .unwrap()
        .values_mut()
    {
        pin["af"].as_object_mut().unwrap().remove("SPI2_MISO");
    }
    assert!(io::compile(&b).is_err());
    let mut b = catalog();
    b.interfaces["mcu"]["required"]["H5"] = json!("V33");
    assert!(io::compile(&b).is_err());
    let mut b = catalog();
    b.interfaces["mcu"]["balls"]["D11"]["name"] = json!("not_the_documented_pin");
    assert!(io::compile(&b).is_err());
    let mut b = catalog();
    let mux = io::compile(&b).unwrap();
    b.interfaces["power"]["need_per_ball"]["VDD"] = Value::Null;
    assert!(build(&b, &mux).is_err());
    b.interfaces["power"]["need_per_ball"]["VDD"] = json!([]);
    assert!(build(&b, &mux).is_err());
}

#[test]
fn distinct_rail_conditions_preserve_scale() {
    let v = run(&case(), None).unwrap();
    for (domains, work, high) in [
        ("power_domains", "recommended_conditions", false),
        ("sensitivity_domains", "sensitivity_conditions", true),
    ] {
        let list = v[domains].as_array().unwrap();
        let usb = list.iter().find(|d| d["name"] == "VDDUSB").unwrap();
        assert_eq!(usb["current_a"].as_f64().unwrap() > 0., high);
        let vin = list.iter().find(|d| d["name"] == "VIN").unwrap()["current_a"]
            .as_f64()
            .unwrap();
        let watts: f64 = v[work]["watts"]
            .as_object()
            .unwrap()
            .values()
            .map(|k| k.as_f64().unwrap())
            .sum();
        assert!((watts - vin * v["selected"]["input_v"][1].as_f64().unwrap()).abs() < 1e-12);
        assert_eq!(v[work]["max_drop_fraction"], case()["max_drop_fraction"]);
    }
}
