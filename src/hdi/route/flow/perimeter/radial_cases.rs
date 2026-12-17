use super::radial::{Lane, Limits, stagger};
use crate::model::{Pt, Shape};

const RULES: Limits = Limits {
    line_line: 260,
    via_line: 500,
    via_via: 980,
    grid: 100,
    minimum_depth: 500,
};

fn hole(l: &Lane) -> Shape {
    Shape::circle(Pt(l.column, l.depth), 0)
}

fn arms(l: &Lane) -> [Shape; 2] {
    let [a, m, b] = l.vertices().map(|(x, y)| Pt(x, y));
    [Shape::stroke(a, m, 0), Shape::stroke(m, b, 0)]
}

fn clear(limits: Limits, row: &[Lane]) -> bool {
    for (i, a) in row.iter().enumerate() {
        if a.depth < limits.minimum_depth || (a.column - a.from).abs() > a.depth {
            return false;
        }
        for z in &row[..i] {
            if hole(a).too_close(hole(z), limits.via_via) {
                return false;
            }
            for s in arms(a) {
                if s.too_close(hole(z), limits.via_line) {
                    return false;
                }
                for t in arms(z) {
                    if s.too_close(t, limits.line_line) || t.too_close(hole(a), limits.via_line) {
                        return false;
                    }
                }
            }
        }
    }
    true
}

#[test]
fn opposite_failures_on_adjacent_leads() {
    let good = stagger(&[-200, 200], RULES, false, 0).unwrap();
    assert!(clear(RULES, &good));
    let mut straight = good.clone();
    for lane in &mut straight {
        lane.column = lane.from;
    }
    // Drill spacing is fine, yet the nearer hole clips the far lead.
    assert!(!hole(&straight[0]).too_close(hole(&straight[1]), RULES.via_via));
    assert!(!clear(RULES, &straight));
    let mut shallow = good;
    shallow[1].depth -= RULES.grid;
    // The tracks clear each other, but the plane bridge is lost.
    assert!(clear(
        Limits {
            via_via: 1,
            ..RULES
        },
        &shallow
    ));
    assert!(!clear(RULES, &shallow));
}

#[test]
fn ordered_unequal_ports_both_phases_and_offsets() {
    for grid in [25, 100, 235] {
        let r = Limits { grid, ..RULES };
        for raw in [
            [-713, -345, 23, 711, 1371],
            [-1200, -800, 5, 406, 808],
            [-540, 0, 540, 1080, 1620],
        ] {
            for parity in [false, true] {
                for shift in [-grid, 0, grid] {
                    let plan = stagger(&raw, r, parity, shift).unwrap();
                    assert!(clear(r, &plan));
                    let translated = stagger(&raw.map(|n| n + 713), r, parity, shift).unwrap();
                    for (lane, other) in plan.iter().zip(translated) {
                        assert_eq!(other.from - lane.from, 713);
                        assert_eq!(other.column - lane.column, 713);
                        assert_eq!(other.depth, lane.depth);
                    }
                }
            }
        }
    }
}

#[test]
fn an_outward_pair_is_not_a_parallel_diagonal() {
    // Demonstrates the conservative rejection without requiring the new policy.
    let feasible = [
        Lane {
            from: -150,
            column: -250,
            depth: 500,
        },
        Lane {
            from: 150,
            column: 250,
            depth: 1400,
        },
    ];
    assert!(clear(RULES, &feasible));
    // Same start gap; equal-direction 45-degree leads can overlap the margin.
    let unsafe_pair = [
        Lane {
            from: -150,
            column: 200,
            depth: 600,
        },
        Lane {
            from: 150,
            column: 700,
            depth: 1500,
        },
    ];
    assert!(!clear(RULES, &unsafe_pair));
    // Enable after adopting narrow outward handling:
    // assert_eq!(stagger(&[-150,150],RULES,false,0).unwrap(),feasible);
    assert!(stagger(&[-150, 150], RULES, false, 450).is_none());
}
