//! Move an endpoint to the midpoint of the actual pad ring on the
//! original stroke. A stub inside the barrel has no surface anchor.
//! Dimensions are [tool diameter, pad diameter], in integer micrometres.
pub(super) fn adjust(
    original: [[i32; 2]; 2],
    pads: [Option<[i32; 2]>; 2],
) -> Option<[[i32; 2]; 2]> {
    let [a, b] = original;
    let distance = f64::from(b[0] - a[0]).hypot(f64::from(b[1] - a[1]));
    let offsets = pads.map(|v| v.map_or(0., |[tool, land]| 0.25 * f64::from(tool + land)));
    if distance <= offsets[0] + offsets[1] + 1. {
        return None;
    }
    let mut ends = original;
    for (j, p) in ends.iter_mut().enumerate() {
        if let Some([tool, land]) = pads[j] {
            if tool <= 0 || land <= tool {
                return None;
            }
            let origin = original[j];
            let other = original[1 - j];
            for d in 0..2 {
                p[d] += (f64::from(other[d] - origin[d]) * offsets[j] / distance).round() as i32;
            }
            let dx = i64::from(p[0] - origin[0]);
            let dy = i64::from(p[1] - origin[1]);
            let diameter2 = 4 * (dx * dx + dy * dy);
            if diameter2 <= i64::from(tool).pow(2) || diameter2 >= i64::from(land).pow(2) {
                return None;
            }
        }
    }
    (ends[0] != ends[1]).then_some(ends)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn short_side_of_barrel_is_never_a_copper_endpoint() {
        let hole = Some([390, 740]);
        for len in [100, 200, 280, 350] {
            let original = [[2700 - len, 2000], [2700, 2000]];
            let contact = adjust(original, [None, hole]);
            assert_eq!(contact.is_some(), len == 350);
            assert_eq!(
                adjust([original[1], original[0]], [hole, None]),
                contact.map(|[a, b]| [b, a])
            );
        }
        assert_eq!(
            adjust([[2350, 2000], [2700, 2000]], [None, hole]),
            Some([[2350, 2000], [2417, 2000]])
        );
    }
    #[test]
    fn two_barrels_need_positive_remaining_stroke_after_rounding() {
        let h = Some([390, 740]);
        assert_eq!(adjust([[0, 0], [500, 0]], [h, h]), None);
        assert_eq!(adjust([[0, 0], [566, 0]], [h, h]), None);
        assert_eq!(
            adjust([[0, 0], [1000, -1000]], [h, h]),
            Some([[200, -200], [800, -800]])
        );
        assert_eq!(adjust([[0, 0], [1000, 0]], [Some([390, 391]), None]), None);
        assert_eq!(adjust([[10, 0], [10, 0]], [None, None]), None);
    }
}
