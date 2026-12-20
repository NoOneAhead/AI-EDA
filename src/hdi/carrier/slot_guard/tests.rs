use super::bridge::{Budget, inspect};
use crate::model::{Pt, Shape};

fn tee(width: i32, turn: i32) -> Vec<Shape> {
    // Translate the neck to the origin. The two closest joins at x=0
    // are concealed by the stem. The outer joins must both stay visible.
    let rot = |p: Pt| p.rotate(turn);
    let rect = |y, w, h| {
        Shape::rect(
            rot(Pt(0, y)),
            if turn % 180 == 0 { Pt(w, h) } else { Pt(h, w) },
        )
    };
    let line = |a, b, w| Shape::stroke(rot(a), rot(b), w);
    vec![
        rect(-887, 900, 1200),
        rect(888, 300, 1200),
        line(Pt(0, -887), Pt(0, -64), 250),
        line(Pt(0, -64), Pt(0, 65), 400),
        line(Pt(0, 65), Pt(0, 888), 250),
        line(Pt(0, 0), Pt(1000, 0), width),
        Shape::circle(rot(Pt(1000, 0)), 740),
    ]
}

#[test]
fn t_branch_both_slots_survive_occluded_first_join() {
    for turn in [0, 90, 180, 270] {
        let mut all = tee(400, turn);
        for _ in 0..2 {
            let mut hits = inspect(&all, 150, &mut Budget::default()).unwrap();
            hits.sort_by(|a, b| a.open_um.total_cmp(&b.open_um));
            assert_eq!(hits.len(), 2);
            for (hit, expected) in hits.iter().zip([87., 88.]) {
                assert_eq!(hit.open_um, expected);
                assert_eq!(hit.gap_um, expected);
                assert_eq!(hit.chord.len(), 2);
                assert_ne!(hit.pair[0], hit.pair[1]);
            }
            all.reverse()
        }
        assert!(
            inspect(&tee(250, turn), 150, &mut Budget::default())
                .unwrap()
                .is_empty()
        );
    }
}

#[test]
fn narrow_opening_between_two_bridges() {
    let a = Shape::stroke(Pt(0, 0), Pt(2000, 0), 200);
    let b = a.shifted(Pt(0, 300));
    let p = Shape::rect(Pt(500, 150), Pt(1000, 400));
    let q = Shape::rect(Pt(1501, 150), Pt(1000, 400));
    let hits = inspect(&[a, b, p, q], 150, &mut Budget::default()).unwrap();
    assert!(hits.iter().any(|h| h.pair == [0, 1] && h.open_um == 100.));
    assert!(
        inspect(
            &[a, b, p, q.shifted(Pt(-1, 0))],
            150,
            &mut Budget::default()
        )
        .unwrap()
        .is_empty()
    );
}

#[test]
fn union_coverage_does_not_double_count() {
    let a = Shape::circle(Pt(0, 0), 200);
    let b = Shape::circle(Pt(300, 0), 200);
    let p = Shape::rect(Pt(120, 0), Pt(60, 100));
    let q = Shape::rect(Pt(180, 0), Pt(60, 100));
    let hits = inspect(&[a, b, p, p, q], 150, &mut Budget::default()).unwrap();
    assert!(hits.is_empty());
    let hits = inspect(&[a, b, p, p], 150, &mut Budget::default()).unwrap();
    assert!(hits.iter().any(|h| h.pair == [0, 1] && h.open_um == 50.));
}

#[test]
fn exact_threshold_half_grid_and_round_caps() {
    let a = Shape::circle(Pt(0, 0), 200);
    let b = a.shifted(Pt(350, 0));
    assert!(
        inspect(&[a, b], 150, &mut Budget::default())
            .unwrap()
            .is_empty()
    );
    assert!(
        inspect(&[a, b.shifted(Pt(-150, 0))], 150, &mut Budget::default())
            .unwrap()
            .is_empty()
    );
    for sign in [-1, 1] {
        let p = Shape::stroke(Pt(0, 0), Pt(1000, 1000 * sign), 100);
        let q = Shape::circle(Pt(400, 631 * sign), 100);
        let h = inspect(&[p, q], 150, &mut Budget::default()).unwrap();
        assert_eq!(h.len(), 1);
        assert!((h[0].open_um - (231. / 2_f64.sqrt() - 100.)).abs() < 1e-8);
    }
}

#[test]
fn never_accept_unresolved_or_exhausted() {
    assert!(inspect(&[], 0, &mut Budget::default()).is_err());
    let mut b = Budget {
        pairs: 200_000,
        ..Budget::default()
    };
    assert!(inspect(&tee(400, 0), 150, &mut b).is_err());
    let mut b = Budget {
        clips: 2_000_000,
        ..Budget::default()
    };
    assert!(inspect(&tee(400, 0), 150, &mut b).is_err());
}

#[test]
fn touching_parallel_contacts_hide_diagonal_parent_pair() {
    // A diagonal shortest join moves over a seam between two tangent shafts.
    // Their intersection point on the join moves too.
    let s = [
        Shape::stroke(Pt(1125, -675), Pt(250, 200), 250),
        Shape::stroke(Pt(0, 0), Pt(250, -250), 250),
        Shape::stroke(Pt(250, 200), Pt(250, -250), 250),
        Shape::stroke(Pt(0, 375), Pt(0, 0), 250),
        Shape::rect(Pt(250, 200), Pt(700, 250)),
        Shape::rect(Pt(250, -250), Pt(700, 250)),
        Shape::stroke(Pt(750, -250), Pt(250, -250), 340),
    ];
    let mut costs = Budget::default();
    let found = inspect(&s, 150, &mut costs).unwrap();
    assert!(!found.iter().any(|v| v.pair == [0, 1]));
    assert!(costs.clips < 30_000);
}

#[test]
fn non_dyadic_seam_is_provably_covered() {
    let p = Shape::stroke(Pt(0, 0), Pt(1000, 0), 100);
    let a = Shape::rect(Pt(247, 100), Pt(494, 130));
    let b = Shape::rect(Pt(748, 100), Pt(508, 130));
    for (off, visible) in [(0, false), (1, true), (-1, false)] {
        let list = [p, p.shifted(Pt(0, 200)), a, b.shifted(Pt(off, 0))];
        let h = inspect(&list, 150, &mut Budget::default()).unwrap();
        assert_eq!(h.iter().any(|v| v.pair == [0, 1]), visible);
    }
}
#[test]
fn proposals_cannot_trade_a_slit_for_a_cavity_or_move_it_elsewhere() {
    use super::Openings;
    let one = (1, Pt(100, 200));
    let two = (4, Pt(300, 400));
    let old = Openings {
        slits: vec![one, two],
        ..Default::default()
    };
    assert!(
        !Openings {
            slits: vec![],
            cavities: vec![one],
            ..Default::default()
        }
        .improves(&old)
    );
    assert!(
        !Openings {
            slits: vec![(4, one.1)],
            ..Default::default()
        }
        .improves(&old)
    );
    assert!(
        Openings {
            slits: vec![two],
            ..Default::default()
        }
        .improves(&old)
    );
    assert!(Openings::default().improves(&old));
}

#[test]
fn widening_must_cover_the_entire_void_not_just_the_seed() {
    use super::Openings;
    let seed = (1, Pt(20, 40));
    let mut old = Openings::default();
    old.cavities.push(seed);
    old.cells.insert(seed, vec![seed.1, Pt(80, 78)]);
    let cleared = Openings::default();
    let stroke = |w| Shape::stroke(Pt(0, 0), Pt(100, 0), w);
    assert!(!cleared.fills_removed(&old, 1, stroke(100)));
    assert!(!cleared.fills_removed(&old, 1, stroke(160)));
    assert!(!cleared.fills_removed(&old, 4, stroke(170)));
    assert!(cleared.fills_removed(&old, 1, stroke(170)));
}
#[test]
fn an_end_cap_tangent_to_a_slot_is_not_full_coverage() {
    use super::Openings;
    let old = Openings {
        slits: vec![(1, Pt(0, 100))],
        ..Default::default()
    };
    let after = Openings::default();
    let cap = |width| Shape::stroke(Pt(0, 0), Pt(800, 0), width);
    assert!(!after.fills_removed(&old, 1, cap(200)));
    assert!(!after.fills_removed(&old, 1, cap(204)));
    assert!(!after.fills_removed(&old, 2, cap(210)));
    assert!(after.fills_removed(&old, 1, cap(210)));
}
