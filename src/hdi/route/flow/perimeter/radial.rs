//! Ordered breakout for one package side, in (tangent, outward) coordinates.
//! No placements, pins or nets are moved. Caller transforms back to board
//! coordinates, checks World and charges candidates before committing a row.
#[derive(Clone, Copy, Debug)]
pub struct Limits {
    pub line_line: i32,
    pub via_line: i32,
    pub via_via: i32,
    pub grid: i32,
    pub minimum_depth: i32,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Lane {
    pub from: i32,
    pub column: i32,
    pub depth: i32,
}

impl Lane {
    // Omit duplicate vertices when converting to Run.lines.
    pub fn vertices(self) -> [(i32, i32); 3] {
        [
            (self.from, 0),
            (self.column, (self.column - self.from).abs()),
            (self.column, self.depth),
        ]
    }
}

fn ceil_root(n: i64) -> i64 {
    let q = n.isqrt();
    q + i64::from(q * q < n)
}

// Forward/backward envelopes centre compressed runs, leaving already
// separated intervals unchanged. Midpoint rounding is identical for all
// columns, preserving the integer lower bound on column spacing.
pub fn stagger(ports: &[i32], rules: Limits, far_even: bool, bias: i32) -> Option<Vec<Lane>> {
    let Limits {
        line_line,
        via_line,
        via_via,
        grid,
        minimum_depth,
    } = rules;
    if ports.is_empty()
        || [line_line, via_line, via_via, grid]
            .into_iter()
            .any(|x| x <= 0)
        || minimum_depth < 0
    {
        return None;
    }
    let (line, side, pair, step) = (
        i64::from(line_line),
        i64::from(via_line),
        i64::from(via_via),
        i64::from(grid),
    );
    let pitch = side.max((pair + 1) / 2);
    let round = |n: i64| (n + step - 1) / step * step;
    // Every 45-degree stem is 1-Lipschitz in outward depth. Horizontal
    // pitch >= sqrt(2) * line_line therefore protects all line pairs.
    let min_raster = ceil_root(2 * line * line);
    if pitch < min_raster
        || ports
            .windows(2)
            .any(|w| i64::from(w[1]) - i64::from(w[0]) < min_raster)
    {
        return None;
    }
    let mut columns: Vec<i64> = ports.iter().copied().map(i64::from).collect();
    for j in 1..columns.len() {
        columns[j] = columns[j].max(columns[j - 1].checked_add(pitch)?);
    }
    let mut right = i64::from(*ports.last()?);
    for j in (0..columns.len()).rev() {
        if j + 1 < columns.len() {
            right = i64::from(ports[j]).min(right.checked_sub(pitch)?);
        }
        columns[j] = columns[j]
            .checked_add(right)?
            .div_euclid(2)
            .checked_add(i64::from(bias))?;
    }
    let mut depths = Vec::with_capacity(ports.len());
    let settle = (ceil_root(2 * side * side) - pitch).max(0);
    // A via must clear the two adjacent 45-degree stems as well as their
    // straight tails. At any given radial depth, all farther lanes are on
    // the far side of a nearer one (consider its infinite straight tail).
    for i in 0..columns.len() {
        let mut bound = i64::from(minimum_depth);
        for j in i.saturating_sub(1)..=(i + 1).min(columns.len() - 1) {
            let offset = (columns[j] - i64::from(ports[j])).abs();
            bound = bound.max(offset + if i == j { 0 } else { settle });
        }
        depths.push(round(bound));
    }
    // Same parity is two pitches apart. Only odd/even neighbours need
    // a depth offset; sparse intervals consume no unnecessary radial room.
    for i in (usize::from(!far_even)..columns.len()).step_by(2) {
        for j in [i.checked_sub(1), (i + 1 < columns.len()).then_some(i + 1)]
            .into_iter()
            .flatten()
        {
            let dx = (columns[j] - columns[i]).abs();
            if dx < pair {
                depths[i] = depths[i].max(depths[j] + round(ceil_root(pair * pair - dx * dx)));
            }
        }
    }
    ports
        .iter()
        .enumerate()
        .map(|(i, &from)| {
            Some(Lane {
                from,
                column: columns[i].try_into().ok()?,
                depth: depths[i].try_into().ok()?,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    const LIMITS: Limits = Limits {
        line_line: 260,
        via_line: 500,
        via_via: 980,
        grid: 100,
        minimum_depth: 500,
    };

    #[test]
    fn expands_crowded_row_and_staggers() {
        let a = stagger(&[-600, -200, 200, 600], LIMITS, false, 0).unwrap();
        let b = stagger(&[-600, -200, 200, 600], LIMITS, true, 0).unwrap();
        assert_eq!(
            a.iter().map(|l| l.column).collect::<Vec<_>>(),
            [-750, -250, 250, 750]
        );
        assert_eq!(
            a.iter().map(|l| l.depth).collect::<Vec<_>>(),
            [500, 1400, 500, 1400]
        );
        assert_eq!(
            b.iter().map(|l| l.depth).collect::<Vec<_>>(),
            [1400, 500, 1400, 500]
        );
        assert_eq!(a[0].vertices(), [(-600, 0), (-750, 150), (-750, 500)]);
    }

    #[test]
    fn sparse_and_rejected_inputs() {
        let a = stagger(&[-1000, 0, 1100], LIMITS, false, 0).unwrap();
        assert!(a.iter().all(|l| l.column == l.from && l.depth == 500));
        assert!(stagger(&[1, 350], LIMITS, true, 0).is_none());
        assert!(stagger(&[100, 100], LIMITS, true, 0).is_none());
        assert!(stagger(&[i32::MAX - 400, i32::MAX], LIMITS, true, 0).is_none());
        assert!(stagger(&[0, 400], Limits { grid: 0, ..LIMITS }, true, 0).is_none());
    }
}
