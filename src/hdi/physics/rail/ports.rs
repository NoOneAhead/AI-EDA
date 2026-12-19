//! Small-signal ports evaluated at exactly the final DC conductances.
use super::*;

pub(in crate::hdi) struct Profile<'a> {
    pub source: [&'a [&'a str]; 2],
    pub ports: &'a [[&'a str; 2]],
}

impl Profile<'_> {
    pub(super) fn reduce(&self, nets: &Map<String, Driven>, temp: &[f64]) -> V {
        let n = self.ports.len();
        require((1..=8).contains(&n), "port matrix budget")?;
        let mut z = vec![vec![0.; n]; n];
        let mut evidence = vec![];
        for (side, source) in self.source.iter().enumerate() {
            require(!source.is_empty(), "empty port reference")?;
            let (name, g) = nets
                .iter()
                .find(|(_, g)| g.graph.ports.contains_key(source[0]))
                .ok_or("E_PORT source")?;
            let g = &g.graph;
            let edges = g.edges(temp)?;
            let node = |pin: &str| {
                g.ports
                    .get(pin)
                    .copied()
                    .ok_or_else(|| format!("E_PORT {pin} not in {name}"))
            };
            let reference: Vec<_> = source.iter().map(|k| node(k)).collect::<Result<_, _>>()?;
            let ix: Vec<_> = self
                .ports
                .iter()
                .map(|p| node(p[side]))
                .collect::<Result<_, _>>()?;
            for (col, &a) in ix.iter().enumerate() {
                let (v, kcl, power_error, stats) = column(g.rhs.len(), &edges, a, &reference)?;
                for (row, &b) in ix.iter().enumerate() {
                    z[row][col] += v[b];
                }
                evidence.push(json!({"net":name,"port":self.ports[col][side],
                    "kcl_a":kcl,"energy_error_w":power_error,"solver":stats}));
            }
        }
        let mut skew = 0f64;
        for (i, row) in z.iter().enumerate() {
            for (j, &r) in row.iter().enumerate() {
                skew = skew.max((r - z[j][i]).abs());
            }
        }
        require(skew < 1e-7, "multiport reciprocity")?;
        Ok(
            json!({"source":self.source,"ports":self.ports,"ohm":z,"reciprocity_ohm":skew,
             "checks":evidence,"conditions":"DC small signal at converged temperatures. Equal source weights, fixed temperature and regulator impedance excluded."}),
        )
    }
}

// One ampere between an observation point and the weighted return.
// Keep the same balance checks for final ports and routing estimates.
fn column(
    size: usize,
    edges: &[(usize, usize, f64)],
    a: usize,
    reference: &[usize],
) -> Res<(Vec<f64>, f64, f64, Value)> {
    let mut rhs = vec![0.; size];
    rhs[a] += 1.;
    for &id in reference {
        rhs[id] -= 1. / reference.len() as f64;
    }
    let (mut v, stats) =
        crate::physics::layered_solve(rhs.clone(), vec![0.; size], edges, Some(0))?;
    let avg = reference.iter().map(|&i| v[i]).sum::<f64>() / reference.len() as f64;
    let mut watts = 0.;
    for &(i, j, y) in edges {
        let drop = v[i] - v[j];
        rhs[i] -= drop * y;
        rhs[j] += drop * y;
        watts += drop * drop * y;
    }
    let kcl = rhs.into_iter().map(f64::abs).fold(0., f64::max);
    let power_error = (watts - (v[a] - avg)).abs();
    require(kcl < 1e-7 && power_error < 1e-8, "multiport balance")?;
    for x in &mut v {
        *x -= avg;
    }
    Ok((v, kcl, power_error, stats))
}

// A local ordering criterion for a complete non-plane conductor. No
// board load assumptions. The single temperature cell per layer is
// isothermal and does not replace the segment or barrel network.
pub(in crate::hdi) fn pair_ohms(b: &Board, r: &Run) -> Res<Vec<f64>> {
    let n = b.nets[&r.net].len();
    require(
        (2..=64).contains(&n) && b.plane(&r.net).is_none(),
        "local rail scope",
    )?;
    let mesh = Mesh {
        refine: 1,
        pitch: b.d.size.0.max(b.d.size.1),
        nx: 1,
        ny: 1,
    };
    let g = Net::assemble(b, std::slice::from_ref(r), &r.net, &mesh)?;
    let edges = g.edges(&vec![20.; b.n()])?;
    let pins = g.ports.values().copied().collect::<Vec<_>>();
    require(pins.len() == n, "local rail ports")?;
    pair_matrix(g.rhs.len(), &edges, &pins)
}

// Face copper to the nearest barrel touching a declared plane. Keep the
// two faces separate and reuse the rail graph's half-micron intersections.
// This measures lead length only, excluding spreading in the sheet itself.
pub(in crate::hdi) fn plane_leads(b: &Board, r: &Run) -> Res<Vec<f64>> {
    let pins = &b.nets[&r.net];
    require(
        b.plane(&r.net).is_some() && r.lines.len() <= 900 && r.vias.len() <= 900,
        "plane lead scope",
    )?;
    let pads = pins
        .iter()
        .map(|&i| (b.pins[i].at, b.pins[i].l))
        .collect::<Vec<_>>();
    let layers: Set<_> = pads.iter().map(|p| p.1).collect();
    let mut sources = vec![];
    for (k, v) in b.barrels(std::slice::from_ref(r)) {
        if k != r.net
            || !b
                .d
                .planes
                .iter()
                .any(|(l, net)| net == k && (v.first..=v.last).contains(l))
        {
            continue;
        }
        for &l in layers.range(v.first..=v.last) {
            sources.push((v.at, l));
        }
    }
    lead_lengths(r, &pads, &sources)
}

fn lead_lengths(r: &Run, pads: &[Point], sources: &[Point]) -> Res<Vec<f64>> {
    use std::{cmp::Reverse, collections::BinaryHeap};
    let mut graph = Net::default();
    let ports = pads.iter().map(|&p| graph.id(p)).collect::<Vec<_>>();
    let roots = sources.iter().map(|&p| graph.id(p)).collect::<Vec<_>>();
    let segments = graph.segments(r)?;
    let mut adj = vec![vec![]; graph.node.len()];
    for (a, z) in segments {
        let len = (a.0.d2(z.0) as f64).sqrt() * 0.5;
        let (i, j) = (graph.node[&a], graph.node[&z]);
        adj[i].push((j, len));
        adj[j].push((i, len));
    }
    let mut queue = BinaryHeap::new();
    let mut best = vec![f64::INFINITY; adj.len()];
    for id in roots {
        best[id] = 0.;
        queue.push(Reverse((0_u64, id)));
    }
    // IEEE-754 bits order the nonnegative finite distances exactly.
    while let Some(Reverse((bits, i))) = queue.pop() {
        if bits != best[i].to_bits() {
            continue;
        }
        for &(j, d) in &adj[i] {
            let via = best[i] + d;
            if via < best[j] {
                best[j] = via;
                queue.push(Reverse((via.to_bits(), j)));
            }
        }
    }
    let lengths = ports.iter().map(|&i| best[i]).collect::<Vec<_>>();
    require(
        lengths.iter().all(|x| x.is_finite()),
        "no face path to a plane barrel",
    )?;
    Ok(lengths)
}

#[cfg(test)]
#[test]
fn surface_distance_splits_overlaps_and_keeps_faces_separate() {
    let route = Run {
        lines: vec![
            (Pt(0, 0), Pt(5, 5), 1),
            (Pt(4, 4), Pt(0, 0), 1),
            (Pt(0, 5), Pt(5, 0), 1),
            (Pt(0, 0), Pt(5, 0), 4),
        ],
        ..Default::default()
    };
    let pads = [(Pt(0, 5), 1), (Pt(3, 3), 1), (Pt(5, 0), 4)];
    let sources = [(Pt(0, 0), 1), (Pt(4, 4), 1), (Pt(0, 0), 4)];
    let lengths = lead_lengths(&route, &pads, &sources).unwrap();
    assert!((lengths[0] - 4. * std::f64::consts::SQRT_2).abs() < 1e-9);
    assert!((lengths[1] - std::f64::consts::SQRT_2).abs() < 1e-9);
    assert_eq!(lengths[2], 5.);
    assert!(lead_lengths(&route, &pads, &sources[..2]).is_err());
}

fn pair_matrix(size: usize, edges: &[(usize, usize, f64)], pins: &[usize]) -> Res<Vec<f64>> {
    let mut cols = vec![vec![0.; pins.len()]];
    for &id in &pins[1..] {
        let (v, ..) = column(size, edges, id, &pins[..1])?;
        cols.push(pins.iter().map(|&p| v[p]).collect());
    }
    let mut pairs = vec![];
    for (i, a) in cols.iter().enumerate() {
        for (j, z) in cols.iter().enumerate().skip(i + 1) {
            let value = a[i] + z[j] - a[j] - z[i];
            require(
                (a[j] - z[i]).abs() < 1e-7 && value.is_finite() && value >= -1e-9,
                "local rail reciprocity",
            )?;
            pairs.push(value.max(0.));
        }
    }
    Ok(pairs)
}

#[cfg(test)]
#[test]
fn three_port_reference_and_bypass() {
    let mut edges = vec![(0, 1, 2.), (1, 2, 1.)];
    let r = pair_matrix(3, &edges, &[0, 1, 2]).unwrap();
    for (got, want) in r.iter().zip([0.5, 1.5, 1.]) {
        assert!((got - want).abs() < 1e-9);
    }
    edges.push((0, 2, 2.));
    let r = pair_matrix(3, &edges, &[2, 0, 1]).unwrap();
    for (got, want) in r.iter().zip([0.375, 0.5, 0.375]) {
        assert!((got - want).abs() < 1e-9);
    }
}
