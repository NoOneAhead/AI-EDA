use super::*;

fn sample() -> Value {
    let make = |id: &str| {
        json!({"id":id,"mpn":"test","bind":{"1":"A","2":"B"},
        "package":{"source":{"scope":"test coupon"},"kind":"coupon","height":1000,
        "tolerance":0,"court":100,"body":[5400,4000],"body_offset":[0,2000],
        "lands":{"p":{"size":[500,600],"mask":[560,660],"paste":[500,600],"rect":true}},
        "sites":[["1","A","passive",[-500,1800],"p"],["2","B","passive",[500,1800],"p"]] }})
    };
    json!({"op":"arrange","placement":{"edge":{"J1":[["top",0,0]],"J2":[["bottom",0,180]]},
        "npth":[["J1",[2000,2000],600]],"near":[["J1.1","J2.2",19000]]},
        "board":{"size":[22000,20000],"grid":100,"line":150,"gap":150,"process":"ML23",
        "copper":[18,18,18,18],"dielectric":[80,1000,80],"ground":"GND","planes":{},
        "parts":[make("J1"),make("J2")],"overhang":{"J1":["top",100],"J2":["bottom",100]}}})
}

#[test]
fn a_solder_opening_must_not_contact_the_other_body_at_tolerance() {
    // The nominal pad has 10 um of space. Both courtyards and both pairs
    // of solder openings are disjoint, but J1 has 50 um of body tolerance.
    let mut b = arrange(&sample()).unwrap()["board"].clone();
    b["rules"] = json!({"guard_mounts":true});
    b["overhang"] = json!({});
    b["mounts"] = json!([]);
    b["parts"][0]["at"] = json!([10000, 4000]);
    b["parts"][0]["package"]["tolerance"] = json!(50);
    b["parts"][1]["rot"] = json!(0);
    b["parts"][1]["at"] = json!([10000, 9000]);
    b["parts"][1]["package"]["sites"][0][3] = json!([-500, -360]);
    let lib = library().unwrap();
    let mut d: Deck = parse(&b).unwrap();
    Board::compile(d.clone(), &lib).unwrap();
    d.parts[1].at.1 = 8700;
    for _ in 0..2 {
        let error = Board::compile(d.clone(), &lib).err().unwrap();
        assert!(error.contains("J1 covers solder opening J2.1"), "{error}");
        d.parts.reverse();
    }
}

#[test]
fn placement_errors_name_the_pair_and_strict_grid_separation() {
    let mut d: Deck = parse(&arrange(&sample()).unwrap()["board"]).unwrap();
    let lib = library().unwrap();
    let reject = |deck: &Deck| Board::compile(deck.clone(), &lib).err().unwrap();
    d.overhang.clear();
    for (part, y) in d.parts.iter_mut().zip([4000, 8150]) {
        part.at = Pt(10000, y);
        part.rot = 0;
    }
    let msg = reject(&d);
    assert!(
        msg.contains("parts=J1,J2 layer=1 overlap_um=[5600,50]"),
        "{msg}"
    );
    assert!(msg.contains("first_relative_to_second_um=[[-5700,0],[0,-100]]"));
    d.parts[1].at.1 += 50;
    assert!(reject(&d).contains("overlap_um=[5600,0]"));
    d.parts[0].at.1 -= 100;
    // This pair now clears, but the declared connector edge is still binding.
    assert!(reject(&d).contains("edge J1"));
    d.max_height = Some(999);
    assert!(reject(&d).contains("height part=J1 height_um=1000 max_um=999"));
    d.max_height = None;
    d.parts[1].id = d.parts[0].id.clone();
    assert!(reject(&d).contains("duplicate part id=J1"));
    d.parts[0].at.0 = 100;
    assert!(reject(&d).contains("courtyard outside part=J1"));
}

#[test]
fn distance_replays_pad_and_origin_bounds() {
    let mut q = sample();
    q["board"]["parts"][0]["bottom"] = json!(true);
    q["board"]["rules"]["distance"] =
        json!([["J1.1", "J2", 18000, 19500], ["J1.1", "J2.2", 16400, 18000]]);
    let p = arrange(&q).unwrap();
    let d: Deck = parse(&p["board"]).unwrap();
    let lib = library().unwrap();
    let b = Board::compile(d.clone(), &lib).unwrap();
    let a = b.pins.iter().find(|p| p.id == "J1.1").unwrap();
    let dist = (a.at.d2(d.parts[1].at) as f64).sqrt();
    for (x, y, lo, hi) in [
        ("J1.1", "J2", dist as i32 + 1, 19500),
        ("J1.1", "J2", 0, dist.ceil() as i32 - 1),
        ("J1.1", "J2.9", 0, 19500),
        ("J1.1", "J1.1", 0, 19500),
        ("J1", "J2", -1, 21000),
        ("J1", "J2", 21000, 20000),
    ] {
        let mut bad = d.clone();
        bad.rules.distance[0] = (x.into(), y.into(), lo, hi);
        assert!(Board::compile(bad, &lib).is_err());
    }
}
#[test]
fn owned_holes_survive_roundtrip_and_respect_mirror() {
    let mut q = sample();
    q["board"]["parts"][0]["bottom"] = json!(true);
    let p = arrange(&q).unwrap();
    let deck: Deck = parse(&p["board"]).unwrap();
    let a = deck.parts[0].at;
    assert_eq!(a.1, 0);
    assert_eq!(deck.parts[1].at.1, 20000);
    assert_eq!(p["mounts"], json!([[[a.0 - 2000, 2000], 600]]));
    let lib = library().unwrap();
    let b = Board::compile(deck.clone(), &lib).unwrap();
    assert_eq!(b.holes.len(), 1);
    assert_eq!(b.key, p["key"]);
    let mut clash = deck.clone();
    clash.npth = b.holes;
    assert!(Board::compile(clash, &lib).is_err());
    let mut bad = deck.clone();
    bad.parts[0].at.1 += 100;
    assert!(Board::compile(bad, &lib).is_err());
    let mut bad = deck.clone();
    bad.rules.near[0].2 = 1000;
    assert!(Board::compile(bad, &lib).is_err());
    let mut bad = deck.clone();
    bad.overhang.clear();
    assert!(Board::compile(bad, &lib).is_err());
    let mut bad = deck;
    bad.mounts[0].1 = Pt(500, 1800);
    assert!(Board::compile(bad, &lib).is_err());
}

#[test]
fn locked_anchors_and_invalid_constraints_fail_closed() {
    let mut q = sample();
    q["placement"]["fixed"] = json!(["J1"]);
    assert!(arrange(&q).unwrap_err().contains("missing at"));
    q["board"]["parts"][0]["at"] = json!([7800, 0]);
    let r = arrange(&q).unwrap();
    assert_eq!(r["board"]["parts"][0]["at"], json!([7800, 0]));
    q["board"]["locked"] = json!(["A"]);
    assert!(arrange(&q).unwrap_err().contains("missing at"));
    let mut q = sample();
    q["placement"]["npth"] = json!([["J1", [-500, 1800], 650]]);
    assert!(arrange(&q).unwrap_err().contains("mount-to-pad"));
    let mut q = sample();
    q["board"]["parts"][0]["package"]["lands"]["p"]["mask"] = json!([940, 660]);
    assert!(arrange(&q).unwrap_err().contains("mask bridge"));
    let mut q = sample();
    q["placement"]["budget"] = json!(1);
    assert!(arrange(&q).unwrap_err().contains("E_BUDGET"));
}

#[test]
fn placement_applies_explicit_mask_web_before_expanding_the_beam() {
    let mut q = sample();
    q["board"]["parts"][0]["package"]["lands"]["p"]["mask"] = json!([918, 660]);
    // The package has 82 um of web, enough for stock but not a 100 um rule.
    assert!(arrange(&q).is_ok());
    q["board"]["rules"]["mask_dam_um"] = json!(82);
    assert!(arrange(&q).is_ok());
    q["placement"]["budget"] = json!(1);
    q["board"]["rules"]["mask_dam_um"] = json!(100);
    let e = arrange(&q).unwrap_err();
    assert!(
        e.contains("mask bridge") && e.contains("minimum=100um"),
        "{e}"
    );
    for bad in [79, 5001] {
        q["board"]["rules"]["mask_dam_um"] = json!(bad);
        assert!(arrange(&q).unwrap_err().contains("mask dam"));
    }
}

#[test]
fn alternate_edges_preserve_keepout_and_window() {
    let mut q = sample();
    q["placement"]["edge"]["J2"] = json!([["bottom", 0, 180], ["bottom", 1500, 180]]);
    q["board"]["rules"] = json!({"window":{"J2":[[1000,13000],[21000,19900]]},
        "no_body":[[1,[11000,17500],[1200,3200],0]]});
    let r = arrange(&q).unwrap();
    assert_eq!(r["board"]["parts"][1]["at"][1], 18500);
    let x = r["board"]["parts"][1]["at"][0].as_i64().unwrap();
    assert!(x.abs_diff(11000) > 3400);
}

#[test]
fn bore_contract_survives_placement_and_readback() {
    let mut input = sample();
    input["board"]["through_um"] = json!([340, 300, 600]);
    input["board"]["min_finished_um"] = json!(250);
    let d = arrange(&input).unwrap()["board"].take();
    let pcb = Board::compile(parse(&d).unwrap(), &library().unwrap()).unwrap();
    let via = pcb.via(Pt(5000, 5000), None);
    assert_eq!(
        (via.tool, via.finished, via.land, via.plate),
        (340, 300, 600, 20)
    );
    pcb.validate(&via).unwrap();
    let mut small = via.clone();
    small.tool = 240;
    small.finished = 200;
    small.land = 400;
    assert!(
        pcb.validate(&small)
            .unwrap_err()
            .contains("minimum finished bore")
    );
    let mut foreign = via.clone();
    foreign.tool = 320;
    foreign.finished = 280;
    let bad = json!({"op":"check","board":d,"routes":[{"net":"A","vias":[foreign]}]});
    assert!(
        query(&bad, None)
            .unwrap_err()
            .contains("through via contract")
    );
    input["board"]["through_um"] = json!([240, 200, 400]);
    assert!(arrange(&input).is_err());
}

fn paired_passives() -> Value {
    let mut q = sample();
    q["placement"] = json!({});
    q["board"].as_object_mut().unwrap().remove("overhang");
    for part in q["board"]["parts"].as_array_mut().unwrap() {
        let p = &mut part["package"];
        p.as_object_mut().unwrap().remove("body_offset");
        p["sites"] = json!([
            ["1", "A", "passive", [-500, 0], "p"],
            ["2", "B", "passive", [500, 0], "p"]
        ]);
    }
    q["board"]["parts"][0]["package"]["body"] = json!([5400, 3000]);
    q
}

#[test]
fn equal_patterns_share_candidates_but_keep_real_package_and_height() {
    let mut q = paired_passives();
    q["board"]["parts"][0]["package"]["height"] = json!(1300);
    q["board"]["rules"]["rotation"] = json!({"J1":[90], "J2":[0]});
    let v = arrange(&q).unwrap();
    assert_eq!(v["order"], json!(["J1", "J2"]));
    assert_eq!(
        v["board"]["parts"][0]["package"]["body"],
        json!([5400, 3000])
    );
    assert_eq!(v["board"]["parts"][0]["package"]["height"], 1300);
    for (field, size) in [
        ("mask", [600, 660]),
        ("paste", [460, 580]),
        ("size", [520, 620]),
    ] {
        let mut unlike = q.clone();
        unlike["board"]["parts"][0]["package"]["lands"]["p"][field] = json!(size);
        assert_eq!(arrange(&unlike).unwrap()["order"], json!(["J2", "J1"]));
    }
}

#[test]
fn tight_seats_are_legal_only_with_the_fitted_body() {
    let mut q = paired_passives();
    q["placement"]["fixed"] = json!(["J1", "J2"]);
    q["board"]["parts"][0]["at"] = json!([5000, 5000]);
    q["board"]["parts"][1]["at"] = json!([5000, 8900]);
    assert_eq!(
        arrange(&q).unwrap()["board"]["parts"][1]["at"],
        json!([5000, 8900])
    );
    q["board"]["parts"][0]["package"]["body"] = json!([5400, 4000]);
    assert!(
        arrange(&q)
            .unwrap_err()
            .contains("exhausted geometric candidates")
    );
}

#[test]
fn retaining_an_instance_can_remap_signals_but_not_move_a_land() {
    let before = arrange(&sample()).unwrap()["board"]["parts"].clone();
    let mut changed = before.clone();
    changed[0]["bind"]["1"] = json!("NEW_SIGNAL");
    changed[0]["package"]["sites"][0][2] = json!("input");
    // This guard checks geometry. The ordinary assembly and ERC passes must
    // independently approve the new pin role and the electrical binding.
    assert_eq!(check_retained(&before, &changed, &Set::new()).unwrap(), 2);
    for (field, value) in [
        ("/0/mpn", json!("placeholder")),
        ("/0/at/1", json!(13001)),
        ("/0/rot", json!(270)),
        ("/0/bottom", json!(true)),
        ("/0/package/sites/0/0", json!("9")),
        ("/0/package/sites/0/3/0", json!(1000)),
        ("/0/package/lands/p/size/1", json!(1100)),
        ("/0/package/body/0", json!(2400)),
    ] {
        let mut bad = changed.clone();
        *bad.pointer_mut(field).unwrap() = value;
        assert!(
            check_retained(&before, &bad, &Set::new()).is_err(),
            "{field}"
        );
    }
    let mut renamed = sample();
    for part in renamed["board"]["parts"].as_array_mut().unwrap() {
        part["id"] = json!(format!("changed_{}", part["id"].as_str().unwrap()));
    }
    assert!(retain_poses(&before, &mut renamed, &Set::new()).is_err());
}
