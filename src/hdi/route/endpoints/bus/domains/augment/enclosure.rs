//! Prove disconnection only for the final, single-layer cover search.
//! A change of copper or permission to add a via invalidates the proof.
use super::*;
use std::collections::VecDeque;

const LIMIT: usize = 128;

#[derive(Serialize)]
pub(super) struct Check {
    pin: String,
    layer: usize,
    cell_um: i32,
    cells: usize,
    pub(super) closed: bool,
    snapshot: String,
}

pub(super) fn check(w: &World, m: &mut Meter, r: &Run, next: &[Run]) -> Option<Check> {
    let b = w.b;
    let h = b.d.grid;
    if h <= 0 || m.left(&r.net) < LIMIT {
        return None;
    }
    let [i] = *orphans(b, r).as_slice() else {
        return None;
    };
    let p = &b.pins[i];
    if !p.array || (p.l != 1 && p.l != b.n()) {
        return None;
    }
    let tips = face_tips(b, r, p.l);
    let gap = b.spacing(&r.net);
    let margin = if b.d.rules.clearance.is_empty() {
        b.d.gap
    } else {
        2000
    };
    let (closed, cells) = flood(p.at, h, &tips, |a, z| {
        w.near(Shape::stroke(a, z, b.d.line), p.l, margin)
            .any(|(_, mark)| {
                mark.k != r.net && blocks(a, z, mark.s, b.d.line, gap.max(b.spacing(&mark.k)))
            })
    });
    m.spend(&r.net, cells);
    Some(Check {
        pin: p.id.clone(),
        layer: p.l,
        cell_um: 2 * h,
        cells,
        closed,
        snapshot: hash(&json!([next, r]).to_string()),
    })
}

// Each obstacle and its open clearance offset are convex. Endpoints strictly
// inside the SAME offset certify the entire side. A tangent stays open.
fn blocks(a: Pt, z: Pt, obstacle: Shape, width: i32, gap: i32) -> bool {
    [a, z]
        .into_iter()
        .all(|p| Shape::circle(p, width).too_close(obstacle, gap))
}

fn flood(start: Pt, h: i32, tips: &[Pt], blocked: impl Fn(Pt, Pt) -> bool) -> (bool, usize) {
    let mut queue = VecDeque::from([start]);
    let mut seen = Set::from([start]);
    let mut cells = 0;
    while let Some(Pt(x, y)) = queue.pop_front() {
        if cells == LIMIT {
            return (false, cells);
        }
        cells += 1;
        if tips
            .iter()
            .any(|&Pt(u, v)| (x - u).abs() <= h && (y - v).abs() <= h)
        {
            return (false, cells);
        }
        // A traversable corner also opens each incident side, so crossing at
        // a vertex cannot escape the four-neighbour component undetected.
        for (dx, dy) in [(1, 0), (-1, 0), (0, 1), (0, -1)] {
            let q = Pt(x + 2 * h * dx, y + 2 * h * dy);
            if seen.contains(&q) {
                continue;
            }
            let a = Pt(x + h * (dx + dy), y + h * (dy + dx));
            let z = Pt(x + h * (dx - dy), y + h * (dy - dx));
            if !blocked(a, z) {
                seen.insert(q);
                queue.push_back(q);
            }
        }
    }
    (true, cells)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strict_clearance_to_one_obstacle_required() {
        let a = Pt(-100, 0);
        let z = Pt(100, 0);
        for p in [a, z] {
            assert!(!blocks(a, z, Shape::circle(p, 100), 100, 50));
        }
        let wall = Shape::stroke(Pt(-100, 150), Pt(100, 150), 100);
        assert!(!blocks(a, z, wall, 100, 50));
        assert!(blocks(a, z, wall, 100, 51));
    }

    #[test]
    fn retain_boundary_targets_and_uncertainty() {
        let p = Pt(500, 600);
        let open = |_, _| false;
        assert_eq!(flood(p, 100, &[], open), (false, LIMIT));
        let wall = |a: Pt, z: Pt| a.0 != 600 || z.0 != 600 || a.1 == z.1;
        assert_eq!(flood(p, 100, &[Pt(801, 600)], wall), (true, 2));
        assert_eq!(flood(p, 100, &[Pt(800, 700)], wall), (false, 2));
        assert_eq!(flood(p, 100, &[Pt(600, 600)], wall), (false, 1));
    }
}
