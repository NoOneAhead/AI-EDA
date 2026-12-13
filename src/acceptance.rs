use crate::{engine::Snapshot, footprint::preview, model::*, *};
use serde_json::json;

const FOUR: &str = include_str!("../examples/filter4.board");
const STM: &str = include_str!("../examples/stm32.board");
const BUS: &str = r#"board bus = rect(22mm,12mm) | layers(2)
A = part("TP") | at(2mm,4mm)
B = part("TP") | at(20mm,4mm)
C = part("TP") | at(2mm,6mm)
D = part("TP") | at(20mm,6mm)
net P = [A.1,B.1]
net N = [C.1,D.1]
class pair signal width=0.3mm gap=0.3mm = P,N
hard diff P,N max=0.25mm spacing=2mm
soft=4 length N max=17mm
"#;
fn solve(s: &str) -> Res<Snapshot> {
    Snapshot::build(s.to_string(), None)
}

#[test]
fn paired_limits_and_soft_cost() {
    let s = solve(BUS).unwrap();
    assert_eq!(s.d.board.width("N"), 300);
    assert_eq!(s.summary()["constraints"]["soft_penalty_um"], 4000);
    for (a, z, err) in [
        ("spacing=2mm", "spacing=1.8mm", "E_CONSTRAINT"),
        ("soft=4", "hard", "E_CONSTRAINT"),
        ("20mm,6mm", "19mm,6mm", "E_CONSTRAINT"),
        ("P,N max", "P,P max", "E_RULE"),
        ("gap=0.3mm", "gap=1mm", "E_GAP"),
        ("P,N max", "P,F max", "E_RULE"),
        ("spacing=2mm", "spacing=0.5mm", "E_DIFF"),
    ] {
        let msg = solve(&BUS.replace(a, z)).unwrap_err();
        assert!(msg.contains(err), "{msg}");
    }
}
#[test]
fn keepout_rejects_placement_and_blocks_copper() {
    assert!(
        solve(&format!("{BUS}keepout place 1mm,1mm,4mm,5mm"))
            .unwrap_err()
            .contains("E_KEEP_PLACE")
    );
    assert!(
        solve(&format!("{BUS}keepout route 9mm,0mm,10mm,12mm"))
            .unwrap_err()
            .contains("E_ROUTE")
    );
    let source = BUS.replace(
        "hard diff P,N max=0.25mm spacing=2mm",
        "keepout route 7mm,3mm,9mm,5mm",
    );
    let s = solve(&source).unwrap();
    assert!(s.d.routes["P"].length() > 18000);
}
#[test]
fn parametric_films_and_numbering() {
    for (family, spec, count) in [
        ("soic", "8,1.27mm,5.4mm,1.55mm,0.6mm", 8),
        ("tssop", "16,0.65mm,5.8mm,1.4mm,0.36mm", 16),
        ("lqfp", "48,0.5mm,8.5mm,1.2mm,0.3mm", 48),
        ("sot", "5,0.95mm,2.6mm,1.1mm,0.6mm", 5),
        ("chip", "2mm,0.9mm,1.2mm", 2),
        ("header", "2,6,2.54mm,1.8mm,1.02mm", 12),
        ("qfn", "16,0.5mm,3mm,0.8mm,0.25mm,1.6mm", 17),
    ] {
        let spec = format!("{family}({spec})");
        let p = preview(&spec, "0").unwrap();
        let a = preview(&spec, "90").unwrap();
        assert_eq!(p["pads"].as_array().unwrap().len(), count);
        for i in 0..count {
            let v = &p["pads"][i];
            let xy = &v["copper"][0];
            assert_eq!(
                a["pads"][i]["copper"][0],
                json!([-xy[1].as_i64().unwrap(), xy[0], xy[3], xy[2]])
            );
            assert_eq!(v["mask"][0][2], xy[2].as_i64().unwrap() + 100);
            if family == "header" {
                assert_eq!(v["drill"], 1020);
                assert_eq!(v["paste"], json!([]))
            }
        }
        if family == "qfn" {
            assert_eq!(p["pads"][16]["paste"].as_array().unwrap().len(), 4)
        }
        if family == "sot" {
            assert_eq!(p["pads"][3]["copper"][0], json!([1300, -950, 1100, 600]))
        }
    }
    assert_eq!(
        preview("chip(3.4mm,0.8mm,1.7mm) reverse", "0").unwrap()["pads"][0]["copper"][0][0],
        1700
    );
    for spec in [
        "chip(1mm,1mm,1mm)",
        "header(2,4,2mm,1.1mm,1mm)",
        "lqfp(46,0.5mm,8.5mm,1.2mm,0.3mm)",
        "qfn(16,0.5mm,2mm,0.8mm,0.25mm,1.6mm)",
    ] {
        assert!(preview(spec, "0").is_err())
    }
}
#[test]
fn real_mcu_and_faults() {
    let b = lang::parse(STM).unwrap();
    assert_eq!((b.parts.len(), b.nets.len(), b.pads.len()), (41, 45, 165));
    assert_eq!(b.electrical.devices.len(), 41);
    assert_eq!(b.electrical.status(), "pass");
    assert_eq!(b.electrical.links.len(), 9);
    assert_eq!(b.electrical.resolve("U1.PB6"), "U1.42");
    assert_eq!(b.electrical.resolve("U1.PA14"), "U1.37");
    for (a, z, err) in [
        ("source(5V)", "source(6V)", "E_ERC_VOLTAGE"),
        ("C8.1]", "C9.1]", "E_DUP_PIN"),
        (
            "C1 = device(\"C2012X7R2A104K125AA",
            "C1 = device(\"C2012X7R1C105K125AA",
            "E_ERC_BYPASS",
        ),
        ("U1.VBAT,C1.1", "U2.NC,C1.1", "E_ERC_NC"),
        ("R6.1,R7.1", "R6.2,R7.1", "E_DUP_PIN"),
        ("J5.4 = output", "J5.4 = input", "E_ERC_FLOAT"),
    ] {
        let mut bad = STM.replace(a, z);
        if a.starts_with("U1.VBAT") {
            bad = bad.replace("PC15,U2.NC", "PC15,U1.VBAT")
        }
        let msg = lang::parse(&bad).unwrap_err();
        assert!(msg.contains(err), "{a}: {msg}")
    }
}
#[test]
fn local_matches_cold_invariants_and_reflood() {
    let source = format!("{FOUR}\npour GND = bottom");
    let mut s = solve(&source).unwrap();
    for x in [14000, 12600, 13400, 12000] {
        let t = s.edit(&json!([{"id":"R1","at_um":[x,18000]}])).unwrap();
        assert_eq!(t.d.reused, 7);
        assert_eq!(t.d.work.mode, "local");
        assert_eq!(t.d.work.rerouted.len(), 2);
        for (n, r) in &s.d.routes {
            if !matches!(n.as_str(), "IN1" | "OUT1") {
                assert_eq!(t.d.routes[n], *r)
            }
        }
        let full = solve(&t.code).unwrap();
        assert_eq!(full.d.board, t.d.board);
        assert_eq!(
            full.d.board.electrical.status(),
            t.d.board.electrical.status()
        );
        check::design(&t.d).unwrap();
        check::design(&full.d).unwrap();
        let cold = fill::build(&t.d.board, &t.d.routes, None, &mut Work::default()).unwrap();
        assert_eq!(t.d.fill, cold.0);
        assert!(t.d.work.cached_rows > 0);
        s = t;
    }
}
#[test]
fn physical_changes_can_invalidate_unrelated_routes() {
    let src = r#"board crossing = rect(20mm,20mm) | layers(2)
A = part("TP") | at(2mm,10mm)
B = part("TP") | at(18mm,10mm)
C = part("TP") | at(8mm,4mm)
D = part("TP") | at(12mm,4mm)
net AB = [A.1,B.1]
net CD = [C.1,D.1]"#;
    let s = solve(src).unwrap();
    let t = s.edit(&json!([{"id":"C","at_um":[8000,10000]}])).unwrap();
    assert_eq!(t.d.reused, 0);
    assert_ne!(t.d.routes["AB"], s.d.routes["AB"]);
    assert!(s.edit(&json!([{"id":"C","at_um":[2000,10000]}])).is_err());
    assert!(s.edit(&json!([{"id":"C","at_um":[2100,10000]}])).is_err());
    check::design(&s.d).unwrap();
}
#[test]
fn preserve_branches_and_validate_cached_artwork() {
    let src = r#"board line = rect(22mm,10mm) | layers(2)
A = part("TP") | at(2mm,4mm)
B = part("TP") | at(10mm,4mm)
C = part("TP") | at(20mm,4mm)
net ABC = [A.1,B.1,C.1]"#;
    let s = solve(src).unwrap();
    let mut next = s.edit(&json!([{"id":"B","at_um":[10000,5000]}])).unwrap();
    assert_eq!(next.d.work.spliced, ["ABC"]);
    assert_eq!(next.d.work.same_segments, 2);
    next.d.routes.get_mut("ABC").unwrap().lines.clear();
    assert!(check::design(&next.d).is_err());
}

#[test]
fn blocked_local_edit_rips_only_the_nearby_barrier() {
    // AB spans the accessible width. Moving D above AB makes a detour
    // impossible on one layer until AB itself is rerouted. EF can stay.
    let src = r#"board adapt = rect(20mm,20mm) | layers(2)
rules vias=off
A = part("TP") | at(1mm,6mm)
B = part("TP") | at(19mm,6mm)
C = part("TP") | at(8mm,2mm)
D = part("TP") | at(12mm,2mm)
E = part("TP") | at(5mm,17mm)
F = part("TP") | at(14mm,17mm)
net AB = [A.1,B.1]
net CD = [C.1,D.1]
net EF = [E.1,F.1]"#;
    let start = solve(src).unwrap();
    let change = json!([{"id":"D","at_um":[12000,10000]}]);
    let local = start.edit(&change).unwrap();
    assert_eq!(local.d.work.mode, "local");
    assert_eq!(local.d.work.attempts, 2);
    assert_eq!(local.d.work.ripped, 1);
    assert_eq!(local.d.reused, 1);
    assert_eq!(local.d.routes["EF"], start.d.routes["EF"]);
    assert_ne!(local.d.routes["AB"], start.d.routes["AB"]);
    assert!(local.d.routes.values().all(|r| r.vias.is_empty()));
    assert_eq!(start.edit(&change).unwrap().d.routes, local.d.routes);
    check::design(&local.d).unwrap();

    // A hard length bound removes the last legal detour. A failed
    // expanded solve and a fresh build must both reject the change.
    let locked = solve(&format!("{src}\nhard length AB max=18mm")).unwrap();
    assert!(locked.edit(&change).is_err());
    assert!(solve(&format!("{}hard length AB max=18mm", local.code)).is_err());
    assert_eq!(locked.d.routes, start.d.routes);
    check::design(&locked.d).unwrap();
}

const SIX: &str = include_str!("../examples/coupon6.board");
const EIGHT: &str = include_str!("../examples/coupon8.board");

#[test]
fn dynamic_stack_and_special_vias_fail_closed() {
    let d = solve(EIGHT).unwrap().d;
    assert_eq!(d.board.stack.count(), 8);
    assert_eq!(d.board.stack.height(), 1600);
    assert_eq!(d.board.stack.distance(1, 8), 1565);
    assert_eq!(d.routes["V"].vias.len(), 2);
    assert!(d.routes["V"].lines.iter().any(|v| v.2 == 6));
    assert_eq!(d.routes["GND"].vias.len(), 9);
    assert_eq!(
        solve(&BUS.replace("layers(2)", "layers(10)"))
            .unwrap()
            .d
            .board
            .stack
            .count(),
        10
    );
    for s in [
        "via blind L1 L2",
        "via buried",
        "via micro",
        "layer L7 signal",
        "dielectric L6 er=4.3",
        "layer L5 power net=GND",
        "path H layers=L2",
        "zone PWR L1 neck=0.101mm",
        "zone PWR L1 polygon=2mm,2mm;8mm,8mm;8mm,2mm;2mm,8mm",
    ] {
        assert!(solve(&format!("{SIX}\n{s}")).is_err(), "{s}")
    }
    assert!(solve(&SIX.replace("max_vias=2", "max_vias=1")).is_err());
    assert!(
        solve(&SIX.replace("rules ", "rules nodes=1 "))
            .unwrap_err()
            .contains("E_BUDGET")
    );
    for m in ["quick", "balanced", "deep"] {
        solve(&SIX.replace("rules ", &format!("rules strategy={m} "))).unwrap();
    }
}
#[test]
fn remote_plane_split_is_not_implicit_connectivity() {
    let mut d = solve(SIX).unwrap().d;
    d.routes.get_mut("GND").unwrap().vias.push(Pt(10000, 10000));
    d.regions.retain(|q| q.spec.layer != 5);
    assert!(
        check::physical(&d.board, &d.routes, &d.regions)
            .unwrap_err()
            .contains("E_VIA_OPEN")
    );
    let cut = "\nkeepout pour L3 9mm,0mm,11mm,20mm";
    assert!(
        solve(&format!("{SIX}{cut}"))
            .unwrap_err()
            .contains("E_OPEN")
    );
    // Broken GND on L2 has another real path through L5.
    let split = format!("{SIX}\nkeepout pour L2 9mm,0mm,11mm,20mm");
    let s = solve(&split).unwrap();
    assert!(
        quality::report(&s.d)["return"]["interrupted"]
            .as_u64()
            .unwrap()
            > 0
    );
    assert!(
        solve(&format!("{split}\npath H ref=L2"))
            .unwrap_err()
            .contains("E_REFERENCE")
    );
    let d = solve(&format!("{SIX}\nkeepout pour L3 17mm,0mm,18mm,20mm"))
        .unwrap()
        .d;
    let region = d.regions.iter().find(|r| r.spec.layer == 3).unwrap();
    assert!(region.removed > 0 && region.rects.iter().all(|s| s.hi.0 <= 17000));
}
#[test]
fn strict_reference_checks_ground_stitching() {
    let src = SIX.replace("max_vias=2", "max_vias=2 ref=L2 return=1.2mm");
    let s = solve(&src).unwrap();
    for &p in &s.d.routes["V"].vias {
        assert!(
            s.d.routes["GND"]
                .vias
                .iter()
                .any(|q| q.d2(p) <= 1200 * 1200)
        )
    }
    assert!(
        solve(&src.replace("stitch GND 6mm", ""))
            .unwrap_err()
            .contains("E_RETURN")
    )
}
#[test]
fn multilayer_local_reclip_and_rollback() {
    let base = solve(EIGHT).unwrap();
    let update = json!([{"id":"B2","at_um":[10800,1000]}]);
    let t = base.edit(&update).unwrap();
    assert!(t.d.reused > 0 && t.d.work.cached_rows > 0);
    let cold = solve(&t.code).unwrap();
    assert_eq!(cold.d.board, t.d.board);
    for s in [&cold, &t] {
        check::design(&s.d).unwrap();
        let fresh = zones::build(&s.d.board, &s.d.routes, None, &mut Work::default()).unwrap();
        assert_eq!(fresh, s.d.regions);
    }
    assert_eq!(base.d.routes["H"], t.d.routes["H"]);
    assert!(
        base.edit(&json!([{"id":"B2","at_um":[1000,10000]}]))
            .is_err()
    );
    assert_eq!(solve(EIGHT).unwrap().d.routes, base.d.routes);
    assert_eq!(base.edit(&update).unwrap().d.routes, t.d.routes)
}
#[test]
fn active_tuning_requires_real_geometry_and_a_paired_transition() {
    let raw = BUS
        .replace("20mm,6mm", "18mm,6mm")
        .replace(",6mm", ",7mm")
        .replace("spacing=2mm", "spacing=4mm");
    assert!(solve(&raw).is_err());
    let src = raw.replace("A = part", "rules strategy=balanced\nA = part");
    let mut s = solve(&src).unwrap();
    let n = &s.d.routes["N"];
    assert!(n.lines.len() >= 5 && n.length() >= 17750);
    s.d.routes.get_mut("P").unwrap().vias.push(Pt(6000, 4000));
    assert!(s.d.board.constraints.evaluate(&s.d.routes).is_err());
    let match_only = src.replace("diff P,N max=0.25mm spacing=4mm", "match P,N max=0.25mm");
    assert!(solve(&match_only).unwrap().d.routes["N"].lines.len() >= 5)
}
#[test]
fn randomized_distance_and_clearance_monotonicity() {
    let mut state = 0xcafe_u32;
    let mut random = || {
        state = state.wrapping_mul(1664525).wrapping_add(1013904223);
        (state % 40000) as i32
    };
    for _ in 0..5000 {
        let (a, p) = (Pt(random(), random()), Pt(random(), random()));
        let dx = random() % 6000 - 3000;
        let z = a.plus(Pt(dx, if random() % 2 == 0 { dx } else { -dx }));
        let (s, c) = (Shape::stroke(a, z, 200), Shape::circle(p, 600));
        let gap = random() % 2000;
        let Pt(x, y) = z.minus(a);
        let Pt(u, v) = p.minus(a);
        let t = if a == z {
            0.
        } else {
            ((u * x + v * y) as f64 / (x * x + y * y) as f64).clamp(0., 1.)
        };
        let distance = (u as f64 - t * x as f64).hypot(v as f64 - t * y as f64);
        assert_eq!(s.too_close(c, gap), distance < 400. + gap as f64 - 1e-7);
        assert_eq!(s.touches(c), c.touches(s));
        assert!(!s.too_close(c, gap) || s.too_close(c, gap + 1))
    }
}
