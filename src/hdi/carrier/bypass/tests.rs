use super::*;

#[test]
fn directed_gaps_keep_explicit_junctions() {
    let p = |i| Pt(7000 - i, 1000 + i);
    let mut r = Run {
        lines: vec![
            (p(6000), p(5000), 1),
            (p(2500), p(4000), 1),
            (p(1000), p(0), 1),
            (p(1000), p(1500), 1),
            (p(0), p(6000), 4),
            (p(0), Pt(7000, 2500), 1),
        ],
        ..Run::default()
    };
    let missing = gaps(&r, p(0), p(6000)).unwrap();
    assert_eq!(missing, vec![(p(1500), p(2500)), (p(4000), p(5000))]);
    r.lines.extend(missing.into_iter().map(|(a, b)| (a, b, 1)));
    assert!(gaps(&r, p(6000), p(0)).unwrap().is_empty());
    assert!(gaps(&r, p(500), p(6000)).is_err());
    assert!(gaps(&r, p(0), Pt(6900, 2400)).is_err());
}

// Two independently fed loads, initially connected by a long top-side path.
// The existing source branch has a short horizontal portion at one end.
pub(in crate::hdi::carrier) fn coupon() -> (Board, Vec<Run>, Value) {
    let mut parts = vec![];
    for (id, x, y, net, role) in [
        ("P", 3000, 4000, "rail", "source"),
        ("Q", 17000, 4000, "rail", "power"),
        ("A", 4000, 8000, "rail", "passive"),
        ("B", 8000, 8000, "rail", "power"),
        ("V", 3000, 13000, "return", "source"),
        ("Z", 17000, 13000, "return", "ground"),
    ] {
        parts.push(
            json!({"id":id, "mpn":"singlePad", "at":[x,y], "bind":{"1":net},
            "package":{"kind":"1pad","body":[1200,1200],"height":600,"court":100,"tolerance":100,
              "source":{"basis":"synthetic"}, "sites":[["1",net,role,[0,0],"m"]],
              "lands":{"m":{"size":[800,800],"mask":[900,900],"paste":[700,700]}}}}),
        );
    }
    let d = json!({"parts":parts,"line":150,"gap":150,"grid":100,"size":[20000,16000],
        "copper":[35,35,35,35],"dielectric":[180,1100,180],"planes":{},"process":"ML23",
        "ground":"return","rules":{"width_um":{"rail":600},"power":{"neck_max_um":600,
        "paths":[{"net":"rail","terminals":["P.1","Q.1"],"vias":1}]}}});
    let board = Board::compile(parse(&d).unwrap(), &library().unwrap()).unwrap();
    let runs = parse(&json!([
        {"net":"rail","width_um":{"3":150,"4":150,"5":150},"lines":[
         [[3000,4000],[5000,4000],1], [[5000,4000],[8000,4000],1], [[8000,4000],[17000,4000],1],
         [[4000,8000],[5000,8000],1], [[5000,8000],[5000,4000],1], [[8000,4000],[8000,8000],1]]},
        {"net":"return","lines":[[[3000,13000],[6500,13000],1],[[6500,13000],[17000,13000],1]]}
    ]))
    .unwrap();
    (board, runs, json!([["A.1", "B.1", 4000, 4200]]))
}

#[test]
fn appends_only_missing_width_and_is_idempotent() {
    let (b, mut r, rules) = coupon();
    let old = r.clone();
    assert!(fanout::check_bypass(&b, &r, &rules).is_err());
    let first = append(&b, &mut r, &rules).unwrap();
    assert_eq!(first["bypass"][0]["upper_um"], 4000);
    assert_eq!(first["edits"].as_array().unwrap().len(), 1);
    assert_eq!(first["trunks"]["ok"], true);
    assert_eq!(r[0].lines.pop(), Some((Pt(5000, 8000), Pt(8000, 8000), 1)));
    assert_eq!(r[0].width_um.remove(&6), Some(b.d.line));
    assert!(r == old);
    append(&b, &mut r, &rules).unwrap();
    let again = append(&b, &mut r, &rules).unwrap();
    assert_eq!(again["edits"], json!([]));
    assert_eq!(again["before_sha256"], first["after_sha256"]);
    assert_eq!(again["after_sha256"], first["after_sha256"]);
}

#[test]
fn conflicts_and_bad_late_constraints_rollback() {
    let (mut b, mut r, rules) = coupon();
    let old = r.clone();
    let bad = json!([rules[0], ["A.1", "B.1", 4000, 3999]]);
    assert!(append(&b, &mut r, &bad).is_err() && r == old);
    b.d.locked.insert("rail".into());
    assert!(append(&b, &mut r, &rules).is_err() && r == old);
    b.d.locked.clear();
    r[1].lines.push((Pt(6500, 13000), Pt(6500, 7000), 1));
    let blocked = r.clone();
    assert!(b.verify(&r).unwrap().is_empty());
    assert!(append(&b, &mut r, &rules).is_err() && r == blocked);
    r[1].lines.pop();
    r[0].width_um.insert(1, b.d.line);
    let weak = r.clone();
    assert!(append(&b, &mut r, &rules).is_err() && r == weak);
}
