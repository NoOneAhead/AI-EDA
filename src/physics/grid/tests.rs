use super::*;

fn mesh(width: usize, fem: bool) -> Grid {
    let plane = 11 * width;
    let mut g = Grid::new(plane * 3);
    for i in 0..g.rhs.len() {
        if i % width != 0 {
            // Same row, reverse orientation, unequal conductances.
            for w in [2.7, 0.09, 0.7, 3.1] {
                g.edge(i - 1, i, w);
                g.edge(i, i - 1, w / 17.);
            }
        }
        if (i % plane) >= width {
            g.edge(i - width, i, 0.007 * (i % 8 + 1) as f64)
        }
        if i >= plane {
            g.edge(i, i - plane, 0.5)
        }
        if i > width && i % 101 == 0 {
            g.edge(i, i - width - 1, if fem { -0.0002 } else { 0.02 })
        }
        g.shunt[i] = 0.003;
        g.rhs[i] = (i % 13) as f64 * 0.011;
    }
    for i in [0, 5, width * 4 + 2, g.rhs.len() - 1] {
        g.fix(i, 0.15).unwrap()
    }
    g
}

#[test]
fn ordered_runs_match_generic_forward_backward_and_full_residual() {
    for width in [8, 9, 12, 21, 39] {
        for fem in [false, true] {
            let g = mesh(width, fem);
            let fast = g.factor(fem).unwrap();
            let mut fallback = g.factor(fem).unwrap();
            let n = g.rhs.len();
            if width > 12 {
                for k in [0, 2, 3] {
                    assert!(fast.strips.iter().any(|s| s.degree == k));
                }
            }
            fallback.strips = vec![Strip {
                start: 0,
                end: n,
                degree: 0,
            }];
            let warm = vec![0.031; n];
            for initial in [None, Some(warm.as_slice())] {
                let a = g.iterate(&fast, initial, 1e-10, 4000).unwrap();
                let b = g.iterate(&fallback, initial, 1e-10, 4000).unwrap();
                assert_eq!(a.stats(), b.stats());
                assert!(a.error <= 1e-10);
                assert!(a.x.iter().zip(b.x).all(|(x, y)| x.to_bits() == y.to_bits()));
            }
        }
    }
}

#[test]
fn packed_rows_preserve_multiplicity_and_column_order() {
    let g = mesh(19, false);
    let f = g.factor(false).unwrap();
    // Independent per-row assembly, including parallel edges and fixed cells.
    let mut expected = vec![Vec::new(); g.rhs.len()];
    for &Link { a, b, g: weight } in &g.edges {
        if g.fixed[a].is_none() && g.fixed[b].is_none() {
            expected[a.max(b)].push(Entry {
                j: a.min(b),
                v: -weight,
            });
        }
    }
    for (i, mut row) in expected.into_iter().enumerate() {
        row.sort_unstable_by_key(|e| e.j);
        let mut reduced = Vec::<Entry>::new();
        for e in row {
            if let Some(prev) = reduced.last_mut().filter(|a| a.j == e.j) {
                prev.v += e.v;
            } else {
                reduced.push(e);
            }
        }
        let actual = &f.lower[f.ptr[i]..f.ptr[i + 1]];
        assert_eq!(reduced.len(), actual.len());
        for (j, (a, b)) in actual.iter().zip(reduced).enumerate() {
            assert_eq!(f.cols[f.ptr[i] + j] as usize, b.j);
            assert_eq!(a.to_bits(), b.v.to_bits());
        }
    }
}

#[test]
fn malformed_or_disconnected_cannot_pass_on_fast_path() {
    let mut g = mesh(18, false);
    let cache = g.cache().unwrap();
    g.edges[2].g *= 1.001;
    assert!(g.cached(&cache, None, 1e-10, 4000).is_err());
    g.edges[2].g = f64::NAN;
    assert!(g.factor(false).is_err());
    let mut isolated = Grid::new(3);
    isolated.fix(0, 0.).unwrap();
    isolated.edge(1, 2, 1.);
    assert!(isolated.cache().is_err());
    isolated.edge(0, 3, 1.);
    assert!(isolated.cache().is_err());
    let mut a = mesh(24, false);
    a.rhs[9] = f64::NAN;
    assert!(a.solve(None, 1e-10, 4000).is_err());
}

#[test]
fn packed_columns_distinguish_indices_across_16_bit_boundary() {
    let high = 1 << 16;
    let mut g = Grid::new(high + 2);
    g.shunt.fill(1.);
    // A truncated column turns this edge into a second edge to cell zero.
    g.edge(0, high + 1, 1.);
    g.edge(high, high + 1, 1.25);
    g.edge(high + 1, high, 0.75);
    g.rhs[high] = 8.;
    g.rhs[high + 1] = -1.;
    let f = g.factor(false).unwrap();
    assert_eq!(f.cols, [0, high as u32]);
    assert_eq!(f.lower, [-1., -2.]);
    let s = g.iterate(&f, None, 1e-12, 20).unwrap();
    for (i, expected) in [(0, 1.), (high, 4.), (high + 1, 2.)] {
        assert!((s.x[i] - expected).abs() < 1e-11);
    }
    assert!(s.x[1..high].iter().all(|x| *x == 0.));
    assert!(s.error <= 1e-12);
}
