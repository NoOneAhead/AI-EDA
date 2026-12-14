//! Geometric path envelope on the same constrained copper triangulation.
//! Internal component spans close the projected contour, without fictitious PCB conductors.
use super::*;
use std::{cmp::Reverse, collections::BinaryHeap};
type Vertex = (Pt, usize);
struct Graph {
    points: Vec<Vertex>,
    edges: Vec<Vec<(usize, u64)>>,
    pins: BTreeMap<String, usize>,
}
impl Graph {
    fn build(m: Mesh, b: &Board) -> Self {
        let mut pts = vec![(Pt(0, 0), 0); m.nodes];
        for tri in &m.triangles {
            for (id, v) in tri.ix.iter().zip(tri.p) {
                pts[*id] = (Pt(v.x.round() as i32, v.y.round() as i32), tri.layer)
            }
        }
        for ((l, p), i) in m.contacts {
            pts[i] = (p, l)
        }
        let mut edges = vec![vec![]; m.nodes];
        let mut add = |i: usize, j: usize| {
            if i != j {
                let d = if pts[i].1 == pts[j].1 {
                    ((pts[i].0.d2(pts[j].0) as f64).sqrt() * 100.).round() as u64
                } else {
                    b.stack
                        .distance(pts[i].1.min(pts[j].1), pts[i].1.max(pts[j].1))
                        as u64
                        * 100
                };
                edges[i].push((j, d));
                edges[j].push((i, d));
            }
        };
        for t in &m.triangles {
            for i in 0..3 {
                add(t.ix[i], t.ix[(i + 1) % 3])
            }
        }
        for e in m.barrels {
            add(e.a, e.b)
        }
        Self {
            points: pts,
            edges,
            pins: m.ports,
        }
    }
    fn trace(&self, a: &str, b: &str) -> Res<(Vec<Vertex>, u64)> {
        let (x, y) = (self.pins[a], self.pins[b]);
        let mut cost = vec![u64::MAX; self.points.len()];
        let mut pred = vec![0usize; self.points.len()];
        let mut queue = BinaryHeap::new();
        queue.push(Reverse((0, x)));
        cost[x] = 0;
        while let Some(Reverse((d, i))) = queue.pop() {
            if d != cost[i] {
                continue;
            }
            if i == y {
                let mut path = vec![self.points[y]];
                let mut t = y;
                while t != x {
                    t = pred[t];
                    path.push(self.points[t])
                }
                path.reverse();
                return Ok((path, d));
            }
            for &(j, w) in &self.edges[i] {
                if cost[j] > d + w {
                    cost[j] = d + w;
                    pred[j] = i;
                    queue.push(Reverse((cost[j], j)));
                }
            }
        }
        Err(invalid("no copper path"))
    }
}
pub(in crate::physics) fn run(d: &Design, q: &Value) -> V {
    let b = &d.board;
    let mut nets = BTreeMap::<String, BTreeSet<String>>::new();
    let mut tasks = vec![];
    for c in list(q, "loops", 64)? {
        let mut paths = vec![];
        for z in list(c, "paths", 24)? {
            let [x, y]: [String; 2] =
                serde_json::from_value(z.clone()).map_err(|_| invalid("loop pins"))?;
            let p = ir::port(b, &x)?;
            let r = ir::port(b, &y)?;
            if p.net != r.net || p.id == r.id {
                return Err(invalid("loop conductor endpoints"));
            }
            nets.entry(p.net.clone())
                .or_default()
                .extend([p.id.clone(), r.id.clone()]);
            paths.push((&p.net, &p.id, &r.id))
        }
        for (a, z) in paths.iter().zip(paths.iter().cycle().skip(1)) {
            if a.2.split('.').next() != z.1.split('.').next() {
                return Err(invalid("unclosed component loop"));
            }
        }
        tasks.push((string(c, "kind")?, paths))
    }
    let mut map = BTreeMap::new();
    let job = json!({"port_diameter_um":160,"seed_um":1});
    let mut nodes = 0;
    for (n, sites) in nets {
        let m = Mesh::build(d, &n, &sites, 1000., 1., &job)?;
        nodes += m.nodes;
        if nodes > 500000 {
            return Err(invalid("loop graph limit"));
        }
        map.insert(n, Graph::build(m, b));
    }
    let mut rows = vec![];
    for (k, paths) in tasks {
        let mut poly = vec![];
        let mut length = 0;
        let mut changes = 0;
        let mut segments = vec![];
        for (n, a, b) in paths {
            let (line, total) = map[n].trace(a, b)?;
            changes += line.windows(2).filter(|v| v[0].1 != v[1].1).count();
            length += total;
            poly.extend(line.iter().map(|(p, _)| *p));
            if q["detail"] == true {
                segments.push(json!([n, a, b, line]));
            }
        }
        let area = poly
            .iter()
            .zip(poly.iter().cycle().skip(1))
            .map(|(a, b)| a.0 as i128 * b.1 as i128 - a.1 as i128 * b.0 as i128)
            .sum::<i128>()
            .abs() as f64
            * 0.5e-6;
        let mut row = json!({"kind":k,"projected_mm2":area,"copper_path_mm":length as f64/1e5,"layer_steps":changes});
        if q["detail"] == true {
            row["paths"] = json!(segments)
        }
        rows.push(row);
    }
    Ok(json!(rows))
}
