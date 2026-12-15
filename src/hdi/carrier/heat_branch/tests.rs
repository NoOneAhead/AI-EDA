use super::*;

#[test]
fn collars_follow_mask_and_round_cap() {
    let mask = [Pt(1000, 1300), Pt(400, 1300)];
    for turn in [0, 90, 180, 270] {
        let a = Pt(2500, 3000);
        let z = Pt(2500, 4775);
        let mut masks = mask;
        if turn % 180 != 0 {
            masks = masks.map(|Pt(x, y)| Pt(y, x))
        }
        let want = [a, Pt(2500, 3823), Pt(2500, 3952), z].map(|p| p.rotate(turn));
        let got = neck::shape(want[0], want[3], masks, 15, 250, 400);
        assert_eq!(got, Some(want));
        assert_eq!(neck::length(want[1], want[2]), 129);
        let mut backwards = want;
        backwards.reverse();
        masks.reverse();
        assert_eq!(
            neck::shape(want[3], want[0], masks, 15, 250, 400),
            Some(backwards)
        );
    }
}

#[test]
fn short_diagonal_and_nonwidening_are_excluded() {
    let calc = |at, w| neck::shape(Pt(0, 0), at, [Pt(600, 600); 2], 15, 250, w);
    assert!(calc(Pt(80, 0), 400).is_none());
    assert!(calc(Pt(2200, 2200), 400).is_none());
    assert!(calc(Pt(2200, 0), 250).is_none());
    assert!(calc(Pt(2200, 0), 220).is_none());
    assert!(calc(Pt(2200, 0), 400).is_some());
}

#[test]
fn side_offset_is_perpendicular_and_preserves_midpoint() {
    for (a, z, expected) in [
        (Pt(0, 3), Pt(0, 132), Pt(0, 67)),
        (Pt(-132, -3), Pt(-3, -3), Pt(-68, -3)),
    ] {
        let mid = side::midpoint(a, z);
        assert_eq!(mid, expected);
        assert_eq!(mid, side::midpoint(z, a));
        for d in [-250, 250] {
            let end = side::offset(a, z, d);
            assert_eq!(mid.d2(end), i64::from(d * d));
            let Pt(dx, dy) = end.minus(mid);
            let Pt(s, t) = z.minus(a);
            assert_eq!(dx * s + dy * t, 0)
        }
    }
}

#[test]
fn impossible_or_unbounded_process_is_not_accepted() {
    let mut b = Limits {
        arms: 3,
        steps: 32,
        checks: 12,
    };
    let mut p = Policy {
        width_um: 400,
        mask_shift_um: 15,
        via_mask_um: 100,
    };
    assert!(limits(&b, &p).is_ok());
    b.checks = 65;
    assert!(limits(&b, &p).is_err());
    b.checks = 0; // reported as exhausted, never silently expanded
    assert!(limits(&b, &p).is_ok());
    p.width_um = 401;
    assert!(limits(&b, &p).is_err());
    p.width_um = 400;
    p.mask_shift_um = 101;
    assert!(limits(&b, &p).is_err());
}

#[test]
fn registration_envelope_protects_both_axes() {
    let s = Shape::rect(Pt(500, 750), Pt(300, 600));
    let larger = envelope(s, 15);
    assert_eq!(larger.lo, Pt(335, 435));
    assert_eq!(larger.hi, Pt(665, 1065));
    let round = envelope(Shape::circle(Pt(0, 0), 250), 15);
    assert!(round.touches(Shape::circle(Pt(140, 140), 0)));
}
