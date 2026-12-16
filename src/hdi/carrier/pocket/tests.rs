use super::*;

fn slot(gap: i32) -> Vec<Shape> {
    let pitch = 200 + gap;
    vec![
        Shape::stroke(Pt(0, 0), Pt(600, 0), 200),
        Shape::stroke(Pt(0, pitch), Pt(600, pitch), 200),
        Shape::stroke(Pt(0, 0), Pt(0, pitch), 200),
        Shape::stroke(Pt(600, 0), Pt(600, pitch), 200),
    ]
}

#[test]
fn enclosed_slot_and_open_channel_differ() {
    let mut c = Cost::default();
    let mut shapes = slot(28);
    let origin = seeds(shapes[0], shapes[1])[0];
    let (cells, diam) = enclosed(&shapes, origin, [shapes[0], shapes[1]], &mut c)
        .unwrap()
        .unwrap();
    assert!(cells > 0 && (28.0..=40.0).contains(&diam));
    shapes.pop();
    assert!(
        enclosed(&shapes, origin, [shapes[0], shapes[1]], &mut c)
            .unwrap()
            .is_none()
    );
}

#[test]
fn already_covered_and_wide_are_rejected() {
    let mut c = Cost::default();
    let mut shapes = slot(32);
    let origin = seeds(shapes[0], shapes[1])[0];
    shapes.push(Shape::rect(origin, Pt(500, 60)));
    assert!(
        enclosed(&shapes, origin, [shapes[0], shapes[1]], &mut c)
            .unwrap()
            .is_none()
    );
    let wide = slot(180);
    let origin = seeds(wide[0], wide[1])[0];
    assert!(
        enclosed(&wide, origin, [wide[0], wide[1]], &mut c)
            .unwrap()
            .is_none()
    );
    assert!(seeds(wide[0], wide[2]).is_empty());
    assert!(seeds(wide[0], Shape::stroke(Pt(650, 100), Pt(700, 100), 40)).is_empty());
}

#[test]
fn mirrored_diagonal_and_unequal_widths() {
    for sign in [-1, 1] {
        let a = Shape::stroke(Pt(0, 0), Pt(600, sign * 600), 180);
        let b = Shape::stroke(Pt(0, sign * 300), Pt(600, sign * 900), 160);
        let seed = seeds(a, b)[0];
        let dot = Shape::circle(seed, 0);
        assert!(!a.touches(dot) && !b.touches(dot));
        assert!((a.clearance(dot) - b.clearance(dot)).abs() <= 1.5);
        assert!(seeds(a, Shape::stroke(Pt(0, 0), Pt(-600, sign * 600), 100)).is_empty());
    }
}

#[test]
fn budget_exhaustion_is_not_a_witness() {
    let mut c = Cost {
        visits: MAX_VISITS,
        ..Cost::default()
    };
    let items = slot(24);
    let seed = seeds(items[0], items[1])[0];
    assert!(enclosed(&items, seed, [items[0], items[1]], &mut c).is_err());
}

#[test]
fn both_ends_and_width_ownership_survive() {
    let a = Pt(90, 180);
    for z in [Pt(490, 580), Pt(-310, 580), Pt(90, 680), Pt(590, 180)] {
        let r = Run {
            lines: vec![(a, z, 4)],
            width_um: Map::from([(0, 260)]),
            ..Run::default()
        };
        for side in 0..2 {
            let path = offset(a, z, 50, side).unwrap();
            assert_eq!((path[0], path[3]), (a, z));
            let next = edit(&r, 0, path);
            assert_eq!(next.lines.len(), 3);
            assert_eq!(next.width_um.len(), 3);
            for (i, &(x, y, layer)) in next.lines.iter().enumerate() {
                assert_eq!((x, y), (path[i], path[i + 1]));
                assert_eq!(layer, 4);
                assert_ne!(x, y);
                assert!(x.0 == y.0 || x.1 == y.1 || x.0.abs_diff(y.0) == x.1.abs_diff(y.1));
                assert_eq!(next.width_um[&i], 260);
            }
        }
        assert!(offset(a, z, 500, 0).is_none());
        assert!(offset(a, z, 0, 0).is_none());
        assert!(offset(a, z, 20, 2).is_none());
    }
}

#[test]
fn strict_slot_limit_and_open_end() {
    for gap in [125, 126, 127, 128] {
        let mut shapes = slot(gap);
        let strokes = [shapes[0], shapes[1]];
        let origin = seeds(strokes[0], strokes[1])[0];
        for dx in 0..STEP {
            let seed = origin.plus(Pt(dx, 0));
            let mut c = Cost::default();
            let witness = enclosed(&shapes, seed, strokes, &mut c).unwrap();
            assert_eq!(witness.is_some(), gap < 127, "gap={gap}, dx={dx}");
            if let Some((_, diameter)) = witness {
                assert!(diameter >= f64::from(gap) && diameter < LIMIT);
            }
        }
        shapes.pop();
        let mut c = Cost::default();
        assert!(
            enclosed(&shapes, origin, strokes, &mut c)
                .unwrap()
                .is_none()
        );
    }
}

#[test]
fn corner_bound_is_conservative_inside_copper_and_beyond_caps() {
    let shapes = slot(125);
    let pair = [shapes[0], shapes[1]];
    // Across the lower edge, one corner is 2 um inside the first stroke.
    // Clamping gives (0+127)/2 instead of the unsound (-2+127)/2.
    assert!(corner_bound(pair, Pt(300, 100)) >= 63.5);
    assert!(corner_bound(pair, Pt(300, 162)) < LIMIT * 0.5);
    assert!(corner_bound(pair, Pt(700, 162)) > LIMIT * 0.5);
}
