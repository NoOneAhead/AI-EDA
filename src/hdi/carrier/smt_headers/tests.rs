use super::*;

fn pair(n: usize, land: i32) -> (Board, Circuit, Value) {
    let lib = library().unwrap();
    let mut rows = vec![];
    let mut assembly = Assembly::default();
    let mut aliases = Map::new();
    let mut roles = Map::new();
    let mut windows = json!({});
    for (j, name) in ["HX", "HY"].iter().enumerate() {
        let mut sites = vec![];
        let mut lands = json!({});
        let mut bind = json!({});
        let mpn = format!("TSW-1{n:02}-07-G-D");
        for i in 0..2 * n {
            let unused = i + 1 == 2 * n;
            let key = (i + 1).to_string();
            let role = if unused { "unused" } else { "passive" };
            let term = format!("{name}.{key}");
            if unused {
                assembly.nc.push(term.clone());
            } else {
                let net = format!("WIRE{i}");
                assembly
                    .nets
                    .entry(net.clone())
                    .or_default()
                    .push(term.clone());
                bind[&key] = json!(net);
            }
            aliases.insert(term.clone(), term.clone());
            aliases.insert(format!("{name}.P{key}"), term.clone());
            roles.insert(term, role.to_owned());
            let xy = Pt(
                (2 * (i / 2) as i32 + 1 - n as i32) * 1270,
                if i % 2 == 0 { 1270 } else { -1270 },
            );
            sites.push(json!([key, format!("P{key}"), role, xy, key]));
            lands[&key] = json!({"rect":false,"size":[1800,1800],"mask":[1900,1900],
                "paste":[0,0],"paste_offsets":[],"pth_um":[1060,1020,20]});
        }
        let body = [n * 2540 + 900, 5400];
        let mut part = json!({"id":name,"mpn":mpn,"bind":bind,"package":{"kind":"TEST",
            "body":body,"height":9000,"tolerance":50,"court":200,"source":{"ref":"analytical"},
            "sites":sites,"lands":lands}});
        assembly.parts.push(part.clone());
        assembly.bom.insert((*name).to_owned(), mpn);
        let shift = j * 16000;
        part["at"] = json!([shift + 8000, 8000]);
        windows[*name] = json!([[shift, 0], [shift + 16000, 16000]]);
        rows.push(part);
    }
    let deck = json!({"size":[32000,16000],"grid":250,"line":150,"gap":150,"process":"ML23",
        "through_um":[390,350,land],"min_finished_um":250,"copper":[35,35,35,35],
        "dielectric":[93,230,93],"planes":{},"ground":"GND","parts":rows,
        "rules":{"window":windows,"edge_um":400}});
    let b = Board::compile(parse(&deck).unwrap(), &lib).unwrap();
    let c = Circuit {
        a: assembly,
        map: aliases,
        roles,
        moves: vec![],
        bypass: vec![],
        interface: json!({"ratings":{},"headers_override":{"data":{"id":"HX"}}}),
    };
    (b, c, lib)
}

fn offer(b: &Board, lib: &Value) -> Value {
    propose(b, &json!([]), &Value::Null, &Value::Null, lib).unwrap()
}

#[test]
fn paired_contacts_survive_wider_via_lands_and_moved_tails() {
    for (n, diameter) in [(2, 650), (3, 710), (2, 740)] {
        let (b, c, lib) = pair(n, diameter);
        let key = b.key.clone();
        let p = offer(&b, &lib);
        assert_eq!(p["ok"], true, "{p}");
        assert_eq!(p["board"]["through_um"][2], diameter);
        assert_eq!(p["mating"]["HX"].as_array().unwrap().len(), 2 * n);
        let next = Board::compile(parse(&p["board"]).unwrap(), &lib).unwrap();
        assert!(next.fixed_barrels().is_empty());
        assert_eq!(b.fixed_barrels().len(), 4 * n);
        assert_eq!(next.nets, b.nets);
        assert_eq!(b.key, key);
        assert_ne!(next.key, key);
        let replacement = rebind(&c, &p).unwrap();
        assert_eq!(replacement.a.nc, c.a.nc);
        assert_eq!(replacement.roles, c.roles);
        assert_eq!(replacement.map, c.map);
        assert_eq!(
            replacement.interface["headers_override"],
            c.interface["headers_override"]
        );
        assert_ne!(replacement.a.bom, c.a.bom);
        assert_eq!(offer(&b, &lib), p);
    }
}

#[test]
fn rejects_mirrors_stale_nc_and_rating_substitution() {
    let (b, mut c, lib) = pair(2, 650);
    let p = offer(&b, &lib);
    let mut forged = p.clone();
    forged["board"]["parts"][0]["package"]["sites"][1][3] = json!([1270, 2525]);
    assert!(rebind(&c, &forged).is_err());
    forged = p.clone();
    forged["ratings"]["HX"]["limits"]["verified_array_current_a"] = json!(3);
    assert!(rebind(&c, &forged).is_err());
    c.a.nc.clear();
    assert!(rebind(&c, &p).is_err());
}

#[test]
fn preserve_frozen_pins_and_input_on_failure() {
    let (mut b, _, lib) = pair(2, 650);
    b.d.locked.insert("WIRE0".into());
    let before = json!(b.d);
    let p = offer(&b, &lib);
    assert_eq!(p["ok"], false);
    assert_eq!(p["retained_original"], true);
    assert_eq!(json!(b.d), before);
    b.d.locked.clear();
    b.d.rules.fixed.insert("HX".into());
    assert_eq!(offer(&b, &lib)["ok"], false);
}

#[test]
fn reject_false_reference_geometry_and_protected_bypass() {
    let (mut b, _, lib) = pair(2, 650);
    let guard = json!([["HX.1", "HY.1", 20000, 30000]]);
    assert_eq!(
        propose(&b, &guard, &Value::Null, &Value::Null, &lib).unwrap()["ok"],
        false
    );
    b.d.parts[0].package.as_mut().unwrap().sites[0].3.1 *= -1;
    assert_eq!(offer(&b, &lib)["ok"], false);
}
