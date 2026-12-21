use super::*;
use crate::hdi::carrier::bypass::tests::coupon;

#[test]
fn removed_detour_is_pruned_before_length_and_reach_are_reported() {
    // The short path remains valid. The far side of the rectangle exceeds
    // REACH, and removing it must remove both now-unanchored vertical runs.
    let (a, b, c, d) = (Pt(10, 10), Pt(110, 10), Pt(210, 10), Pt(310, 10));
    let e = b.plus(Pt(0, REACH as i32));
    let f = c.plus(Pt(0, REACH as i32));
    let lines = vec![(a, b), (c, b), (d, c), (b, e), (e, f), (f, c)];
    for path in [lines.clone(), lines.into_iter().rev().collect()] {
        let plan = graph::bound(path, Set::from([d, a])).unwrap();
        assert_eq!(plan.lines, vec![(a, d)]);
        assert_eq!(plan.roots, Set::from([a, d]));
        assert_eq!(plan.length(), 300);
        assert_eq!(plan.longest, 300);
    }
}

#[test]
fn only_explicit_junctions_and_recorded_barrels_may_touch() {
    let (b, mut runs, _) = coupon();
    let w = 600;
    let a = Pt(4000, 13000);
    let z = Pt(7000, 13000);
    let m = Pt(5500, 13000);
    let q = m.plus(Pt(0, 1600));
    let plan = |lines, roots| Plan {
        lines,
        roots,
        longest: 0,
    };
    let plain = plan(vec![(a, z)], Set::new());
    let crossing = plan(vec![(a, z), (m, q)], Set::new());
    let split = plan(vec![(a, m), (m, z), (m, q)], Set::new());
    let overlap = plan(vec![(a, z), (a, m)], Set::new());
    assert!(separated(&b, &runs, &plain, w));
    assert!(!separated(&b, &runs, &crossing, w));
    assert!(separated(&b, &runs, &split, w));
    assert!(!separated(&b, &runs, &overlap, w));
    for (offset, accepted) in [(0, true), (-1, false)] {
        let delta = Pt(0, w + b.d.gap + offset);
        let twin = plan(vec![(z, a), (a.plus(delta), z.plus(delta))], Set::new());
        assert_eq!(separated(&b, &runs, &twin, w), accepted);
    }
    let via = parse(&json!({"drill":"through","at":m,"first":1,"last":4,
        "tool":260,"finished":220,"plate":20,"land":500,"anti":800}))
    .unwrap();
    runs[1].vias.push(via);
    assert!(!separated(&b, &runs, &split, w));
    let endpoint = plan(vec![(m, z)], Set::from([m]));
    let implicit = plan(vec![(a, z)], Set::from([m]));
    assert!(separated(&b, &runs, &endpoint, w));
    assert!(!separated(&b, &runs, &implicit, w));
}

#[test]
fn one_anchor_or_an_existing_return_prevents_a_new_field() {
    let (b, mut runs, _) = coupon();
    let ret = b.d.ground.as_str();
    let k = runs.iter().position(|r| r.net == ret).unwrap();
    let add_via = |at| {
        parse(&json!({"drill":"through","at":at,"first":1,"last":4,
                "tool":260,"finished":220,"plate":20,"land":500,"anti":800}))
        .unwrap()
    };
    runs[k].vias.push(add_via(Pt(5000, 13000)));
    assert!(scan::Field::new(&b, &runs, 3).is_err());
    runs[k].vias.push(add_via(Pt(15000, 13000)));
    let field = scan::Field::new(&b, &runs, 3).unwrap();
    assert_eq!(field.origins().len(), 2);
    runs[k].lines.push((Pt(5000, 13000), Pt(15000, 13000), 3));
    assert!(scan::Field::new(&b, &runs, 3).is_err());
    assert!(scan::Field::new(&b, &runs, 2).is_ok());
}

#[test]
fn strokes_preserve_gaps_crossings_and_t_junctions() {
    let (a, b, c, d, e, f) = (Pt(0, 0), Pt(1, 0), Pt(2, 0), Pt(3, 0), Pt(4, 0), Pt(5, 0));
    let (g, h, j) = (Pt(1, -2), Pt(1, 2), Pt(2, 2));
    let edges = vec![(b, c), (a, b), (g, b), (b, h), (c, j), (c, d), (e, f)];
    let expected = vec![(a, d), (g, h), (c, j), (e, f)];
    assert_eq!(graph::strokes(&edges), expected);
    assert_eq!(graph::strokes(&expected), expected);
}
