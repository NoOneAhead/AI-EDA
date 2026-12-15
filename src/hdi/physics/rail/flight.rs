//! Two-terminal centreline flight path. Shares the rail segment splitter,
//! including overlap removal and half-micrometre diagonal intersections.
use super::*;

pub(in crate::hdi) struct Flight {
    pub layer_um: Map<usize, f64>,
    pub wall_um: f64,
    pub stub_um: f64,
    pub hops: Vec<(usize, usize)>,
}

impl Flight {
    pub fn total(&self) -> f64 {
        self.layer_um.values().sum::<f64>() + self.wall_um
    }
}
impl Board {
    pub fn flight_length(&self, r: &Run) -> Res<f64> {
        Ok(self.flight(r)?.total())
    }
    pub(in crate::hdi) fn flight(&self, r: &Run) -> Res<Flight> {
        let net = self.nets.get(&r.net).ok_or("E_FLIGHT unknown signal")?;
        require(
            net.len() == 2 && r.probe.is_none() && self.plane(&r.net).is_none(),
            "flight needs two fixed signal endpoints",
        )?;
        require(
            r.lines.len() <= 1600 && r.vias.len() <= 256,
            "flight graph budget",
        )?;
        let mut g = Net::default();
        let mut terminal = |i: usize| {
            let p = &self.pins[i];
            g.id((p.at, p.l))
        };
        let a = terminal(net[0]);
        let z = terminal(net[1]);
        let mut arcs = vec![];
        let mut stub_um = 0.;
        for v in &r.vias {
            require(
                v.first > 0 && v.first < v.last && v.last <= self.n(),
                "flight via span",
            )?;
            for l in v.first..v.last {
                let x = g.id((v.at, l));
                let y = g.id((v.at, l + 1));
                let len = center(self, l, l + 1);
                stub_um += len;
                arcs.push((x, y, l, l + 1, len));
            }
        }
        for (u, v) in g.segments(r)? {
            arcs.push((
                g.node[&u],
                g.node[&v],
                u.1,
                v.1,
                (u.0.d2(v.0) as f64).sqrt() * 0.5,
            ));
        }
        let mut adj = vec![Vec::new(); g.node.len()];
        for (i, &(x, y, ..)) in arcs.iter().enumerate() {
            adj[x].push((y, i));
            adj[y].push((x, i));
        }
        // A tree has one unambiguous path. Reject disconnected traces,
        // off-centre-only pad contacts, loops and horizontal branches.
        let mut parent = vec![None; adj.len()];
        let mut seen = vec![false; adj.len()];
        let mut pending = vec![a];
        seen[a] = true;
        while let Some(i) = pending.pop() {
            for &(j, e) in &adj[i] {
                if !seen[j] {
                    seen[j] = true;
                    parent[j] = Some((i, e));
                    pending.push(j);
                }
            }
        }
        require(
            seen[z] && seen.iter().all(|v| *v),
            "flight centreline disconnected",
        )?;
        require(arcs.len() + 1 == adj.len(), "flight has parallel paths")?;
        let mut f = Flight {
            layer_um: Map::new(),
            wall_um: 0.,
            stub_um,
            hops: vec![],
        };
        let mut used = Set::new();
        let mut cur = z;
        while cur != a {
            let (prev, i) = parent[cur].ok_or("E_FLIGHT missing path")?;
            let (_, _, l, k, len) = arcs[i];
            used.insert(i);
            if l == k {
                *f.layer_um.entry(l).or_default() += len;
            } else {
                f.hops.push((l, k));
                f.wall_um += len;
                f.stub_um -= len;
            }
            cur = prev;
        }
        require(
            arcs.iter()
                .enumerate()
                .all(|(i, e)| e.2 != e.3 || used.contains(&i)),
            "flight has planar branch",
        )?;
        Ok(f)
    }
}
fn center(b: &Board, lo: usize, hi: usize) -> f64 {
    f64::from(b.d.dielectric[lo - 1]) + 0.5 * f64::from(b.d.copper[lo - 1] + b.d.copper[hi - 1])
}
