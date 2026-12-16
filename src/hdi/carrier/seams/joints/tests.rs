use super::*;
use crate::hdi::carrier::bypass::tests::coupon;

#[test]
fn tip_rounds_outward_and_requires_a_nearby_cell_on_the_finite_diagonal() {
    // On x=1000 the lower edge of y=x-700 lies at 300-100*sqrt(2).
    // The 100 um radius of the stem therefore leaves 58.5786... um.
    for swap in [false, true] {
        for dir in [-1, 1] {
            let point = |x: i32, y: i32| {
                let p = if swap { Pt(y, dir * x) } else { Pt(dir * x, y) };
                p.plus(Pt(5000, 5000))
            };
            let pad = Shape::rect(point(1400, 200), Pt(800, 800));
            let stem = Shape::stroke(point(2200, 0), point(0, 0), 200);
            let diag = Shape::stroke(point(1200, 500), point(700, 0), 200);
            let sample = [point(999, 156)];
            let dot = Shape::circle(sample[0], 0);
            assert!(![pad, stem, diag].iter().any(|s| s.touches(dot)));
            assert_eq!(tip(pad, diag, stem, &sample, 56), Some(59));
            assert_eq!(tip(pad, diag, stem, &sample, 60), None);
            assert_eq!(tip(pad, diag, stem, &[point(987, 140)], 40), None);
            let clipped = Shape::stroke(point(700, 0), point(800, 100), 200);
            assert_eq!(tip(pad, clipped, stem, &sample, 56), None);
        }
    }
}

fn stem() -> (Run, Shape) {
    let a = Pt(7000, 9000);
    let z = Pt(7000, 11000);
    let run = Run {
        net: "rail".into(),
        lines: vec![
            (a, z, 1),
            (a, Pt(8200, 9000), 1),
            (Pt(6000, 9000), a, 1),
            (Pt(6200, 11000), z, 1),
            (a, Pt(7600, 9000), 4),
        ],
        width_um: (0..4).map(|i| (i, 150)).collect(),
        ..Run::default()
    };
    (run, Shape::rect(Pt(7500, 10000), Pt(800, 800)))
}

#[test]
fn slide_preserves_all_explicit_incidents_and_does_not_touch_other_layers() {
    let (b, _, _) = coupon();
    let (r, pad) = stem();
    let (a, z, _) = r.lines[0];
    let delta = Pt(25 + 2 * b.proc.etch + 1, 0);
    let (trial, log) = slide(&b, &r, 0, pad, 25).unwrap();
    assert_eq!(log["ids"], json!([0, 1, 2, 3]));
    assert_eq!(log["delta_um"], json!(delta));
    let mut expected = r.clone();
    let first = a.plus(delta);
    let last = z.plus(delta);
    expected.lines[0] = (first, last, 1);
    expected.lines[1].0 = first;
    expected.lines[2].1 = first;
    expected.lines[3].1 = last;
    assert!(trial == expected);
    assert!(pad.touches(Shape::stroke(first, last, b.trace_width(&trial, 0))));
}

#[test]
fn slide_rejects_trunks_anchored_ends_and_collapsed_neighbours() {
    let (b, _, _) = coupon();
    let (r, pad) = stem();
    let blocked = |v: &Run| slide(&b, v, 0, pad, 25).is_none();
    let a = r.lines[0].0;
    let mut test = r.clone();
    test.width_um.remove(&1);
    assert!(blocked(&test));
    test = r.clone();
    test.lines[1].1 = a.plus(Pt(25 + 2 * b.proc.etch + 1, 0));
    assert!(blocked(&test));
    test = r.clone();
    test.lines[1].1 = a.plus(Pt(20, 0));
    assert!(blocked(&test));
    test = r.clone();
    test.lines
        .push((a.minus(Pt(300, 0)), a.plus(Pt(300, 0)), 1));
    assert!(blocked(&test));
    test = r.clone();
    test.vias.push(
        parse(&json!({"drill":"through","at":a,"first":1,"last":4,
        "tool":260,"finished":220,"plate":20,"land":500,"anti":800}))
        .unwrap(),
    );
    assert!(blocked(&test));
    assert!(slide(&b, &r, 0, pad, 0).is_none());
    assert!(slide(&b, &r, 0, pad, b.d.gap + 1).is_none());
    let mut collapse = r.clone();
    collapse
        .width_um
        .insert(0, b.width(&r.net) - 2 * (25 + 2 * b.proc.etch + 1));
    assert!(expand(&b, &collapse, 0, 25, "land").is_none());
    let (trial, log) = expand(&b, &r, 0, 25, "land").unwrap();
    let target = b.trace_width(&r, 0) + 2 * (25 + 2 * b.proc.etch + 1);
    assert_eq!(log["to_um"], target);
    let mut expected = r.clone();
    expected.width_um.insert(0, target);
    assert!(trial == expected);
}

#[test]
fn strap_splits_the_actual_via_legs_and_rejects_long_or_floating_slots() {
    let (b, _, _) = coupon();
    let (a, z) = (Pt(4000, 5000), Pt(4000, 5680));
    let leg = Pt(600, 0);
    let mut r = Run {
        net: "rail".into(),
        lines: vec![(a, a.plus(leg), 1), (z.plus(leg), z, 1)],
        ..Run::default()
    };
    for end in [a, z] {
        r.vias.push(
            parse(&json!({"drill":"through","at":end,"first":1,"last":4,
            "tool":260,"finished":220,"plate":20,"land":500,"anti":800}))
            .unwrap(),
        );
    }
    let (trial, entry) = strap(&b, &r, 0, 1).unwrap();
    let p = a.plus(Pt(200, 0));
    let q = z.plus(Pt(200, 0));
    assert_eq!(entry["gap_um"], 80);
    assert_eq!(
        trial.lines,
        vec![
            (p, a.plus(leg), 1),
            (z.plus(leg), q, 1),
            (a, p, 1),
            (z, q, 1),
            (p, q, 1)
        ]
    );
    assert!(trial.vias == r.vias);
    let mut short = r.clone();
    short.lines[0].1 = a.plus(Pt(200, 0));
    let (simple, log) = strap(&b, &short, 0, 1).unwrap();
    assert_eq!(log["advance_um"], 0);
    short.lines.push((a, z, 1));
    assert!(simple == short);
    let mut long = r.clone();
    long.lines[0].1 = a.plus(Pt(900, 0));
    long.lines[1].0 = z.plus(Pt(900, 0));
    assert!(strap(&b, &long, 0, 1).is_none());
    r.vias.pop();
    assert!(strap(&b, &r, 0, 1).is_none());
}

#[test]
fn unsegmented_tee_must_not_be_pulled_apart_by_a_slide() {
    let (b, _, _) = coupon();
    let (mut r, _) = stem();
    let pad = Shape::rect(Pt(7624, 10000), Pt(800, 800));
    let arm = (Pt(6000, 10000), Pt(7000, 10000), 1);
    let i = r.lines.len();
    r.lines.push(arm);
    r.width_um.insert(i, 150);
    let (a, z, _) = r.lines[0];
    let arm_shape = Shape::stroke(arm.0, arm.1, b.trace_width(&r, i));
    let original = Shape::stroke(a, z, b.trace_width(&r, 0));
    assert_eq!(original.clearance(pad), 149.0);
    assert!(original.touches(arm_shape));
    let shifted = original.shifted(Pt(149 + 2 * b.proc.etch + 1, 0));
    assert!(!shifted.touches(arm_shape));
    assert!(slide(&b, &r, 0, pad, 149).is_none());
}
