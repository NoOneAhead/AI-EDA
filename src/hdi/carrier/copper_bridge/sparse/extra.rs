use super::*;
use crate::hdi::carrier::{bypass, inner_mesh, seams};

#[test]
fn leg_limits_apply_after_rotation_and_at_the_exact_boundary() {
    let (w, margin, radius) = (800, 200, 300);
    let start = Pt(4000, 4000);
    // Barrel clearance, rather than nominal line width, limits the edge.
    for delta in [Pt(900, 0), Pt(0, -900), Pt(-900, 0), Pt(0, 900)] {
        assert!(leg_guard(&[start, start.plus(delta)], w, margin, radius));
    }
    assert!(!leg_guard(&[start, Pt(4000, 4899)], w, margin, radius));
    let parallel = |dy| {
        let p = start.plus(Pt(900, 0));
        [start, p, p.plus(Pt(0, dy)), start.plus(Pt(0, dy))]
    };
    assert!(leg_guard(&parallel(1000), w, margin, radius));
    assert!(!leg_guard(&parallel(999), w, margin, radius));
    // A repeated bend or fifth point must never enter the search score.
    let [a, p, q, z] = parallel(1000);
    assert!(!leg_guard(&[a, p, p, q], w, margin, radius));
    assert!(!leg_guard(
        &[a, p, q, z, z.plus(Pt(0, 1500))],
        w,
        margin,
        radius
    ));
}

#[test]
fn preflight_errors_cannot_be_reported_as_retained_copper() {
    let (b, mut runs, rules) = bypass::tests::coupon();
    let old = runs.clone();
    // This coupon has a valid trunk but its local bypass is initially too long.
    assert!(add(&b, &mut runs, &rules).is_err());
    assert!(inner_mesh::add(&b, &mut runs, &rules).is_err());
    assert!(seams::joints::repair(&b, &mut runs, &rules).is_err());
    assert!(runs == old);
    bypass::append(&b, &mut runs, &rules).unwrap();
    let repaired = runs.clone();
    let expected = hash(&json!(repaired).to_string());
    // The input now passes validation, but has neither a ground plane nor
    // a declared ground width. Neither optional operation may invent one.
    for out in [
        add(&b, &mut runs, &rules).unwrap(),
        inner_mesh::add(&b, &mut runs, &rules).unwrap(),
    ] {
        assert_eq!(out["status"], "baseline_retained");
        assert_eq!(out["qualified"], false);
        assert!(out["reason"].as_str().is_some_and(|s| s.contains("scope")));
        assert_eq!(out["before_sha256"], expected);
        assert_eq!(out["after_sha256"], expected);
    }
    assert!(runs == repaired);
}
