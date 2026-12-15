//! Reconstruct the center graph from the submitted copper, never from the
//! search tree. Each barrel has a unit-capacity throat shared by all layers.
use super::*;
type Point = (Pt, usize);
#[derive(Default)]
struct Graph {
    coords: Map<Point, usize>,
    edges: Vec<Vec<(usize, usize)>>,
    cap: Vec<usize>,
}
impl Graph {
    fn add(&mut self) -> usize {
        self.edges.push(vec![]);
        self.edges.len() - 1
    }
    fn at(&mut self, p: Point) -> usize {
        if let Some(&n) = self.coords.get(&p) {
            return n;
        }
        let n = self.add();
        self.coords.insert(p, n);
        n
    }
    fn arc(&mut self, a: usize, z: usize, capacity: usize) {
        let i = self.cap.len();
        self.cap.extend([capacity, 0]);
        self.edges[a].push((z, i));
        self.edges[z].push((a, i + 1));
    }
    fn link(&mut self, a: usize, z: usize, n: usize) {
        self.arc(a, z, n);
        self.arc(z, a, n);
    }
    fn barrel(&mut self, v: &Via, limit: usize, capacity: usize) {
        let a = self.add();
        let z = self.add();
        self.arc(a, z, capacity);
        for l in v.layers().filter(|l| !v.nfp.contains(l)) {
            let i = self.at((v.at, l));
            self.arc(i, a, limit);
            self.arc(z, i, limit);
        }
    }
    fn flow(&self, source: usize, sink: usize, limit: usize) -> usize {
        if source == sink {
            return limit;
        }
        let mut cap = self.cap.clone();
        for amount in 0..limit {
            let mut from = vec![None; self.edges.len()];
            let mut queue = vec![source];
            let mut ix = 0;
            while ix < queue.len() && from[sink].is_none() {
                let p = queue[ix];
                ix += 1;
                for &(q, i) in &self.edges[p] {
                    if cap[i] != 0 && q != source && from[q].is_none() {
                        from[q] = Some((p, i));
                        queue.push(q);
                    }
                }
            }
            if from[sink].is_none() {
                return amount;
            }
            let mut node = sink;
            while node != source {
                let (prev, i) = from[node].unwrap();
                cap[i] -= 1;
                cap[i ^ 1] += 1;
                node = prev;
            }
        }
        limit
    }
}
pub(super) fn one(b: &Board, p: &PathSpec, r: &Run, neck: i32) -> V {
    let k = &p.net;
    let target = b.width(k);
    let pins = p.pins(b);
    let mut graph = Graph::default();
    let mut lengths = [0.0; 2];
    let mut wide = Set::new();
    let mut thin = vec![];
    let mut used = Set::new();
    for (i, &(a, z, l)) in r.lines.iter().enumerate() {
        let w = b.trace_width(r, i);
        let d = (a.d2(z) as f64).sqrt();
        if w >= target {
            let u = graph.at((a, l));
            let v = graph.at((z, l));
            graph.link(u, v, p.vias);
            lengths[0] += d;
            wide.extend([(a, l), (z, l)]);
            used.insert(l);
        } else {
            lengths[1] += d;
            thin.push((i, a, z, l, w, d));
        }
    }
    let mut centers = Set::new();
    for v in &r.vias {
        require(
            centers.insert(v.at) && v.drill == Drill::Through && v.backdrill.is_none(),
            "power requires distinct through barrels",
        )?;
        graph.barrel(v, p.vias, 1);
    }
    let mut holes = 0;
    for (i, v) in b.fixed_barrels() {
        let pin = &b.pins[*i];
        if pin.net == *k
            && p.terminals.contains(&pin.id)
            && pin.land.as_ref().is_some_and(|a| a.pth_um.is_some())
        {
            graph.barrel(v, p.vias, p.vias);
            centers.insert(v.at);
            holes += 1;
        }
    }
    let planes = b.planes_for(k);
    let mut roots = vec![];
    for &l in &planes {
        let hub = graph.add();
        for &a in &centers {
            if let Some(&i) = graph.coords.get(&(a, l)) {
                graph.link(i, hub, p.vias);
            }
        }
        roots.push(hub);
    }
    let mut necks = vec![];
    let mut terminals = vec![];
    for pin in &pins {
        let mut point = (pin.at, pin.l);
        if !wide.contains(&point) && !centers.contains(&pin.at) {
            let mut candidates = thin.iter().filter_map(|&(i, a, z, l, w, d)| {
                if l != pin.l || w * 2 < target || d > f64::from(neck) {
                    return None;
                }
                let tip = if a == pin.at {
                    z
                } else if z == pin.at {
                    a
                } else {
                    return None;
                };
                wide.contains(&(tip, l)).then_some((i, tip, w, d))
            });
            let Some((i, tip, w, d)) = candidates.next() else {
                return Err(format!(
                    "E_POWER {} {} full width or bounded escape required",
                    k, pin.id
                ));
            };
            require(candidates.next().is_none(), "ambiguous power neck")?;
            point = (tip, pin.l);
            necks.push(json!({"pin":pin.id,"segment":i,"width_um":w,"length_um":d}));
        }
        terminals.push(graph.at(point));
    }
    if roots.is_empty() {
        roots.push(terminals[0]);
    }
    for &root in &roots {
        for (&id, pin) in terminals.iter().zip(&pins) {
            let f = graph.flow(id, root, p.vias);
            if f < p.vias {
                return Err(format!("E_POWER {k} {} paths {f}/{}", pin.id, p.vias));
            }
        }
    }
    Ok(
        json!({"net":k,"terminals":p.terminals,"auxiliary_terminals":b.nets[k].len()-pins.len(),"width_um":target,"full_length_um":lengths[0],"subwidth_length_um":lengths[1],"layers":used,"planes":planes,"max_neck_um":neck,"necks":necks,"required_parallel_vias":p.vias,"through_holes":holes,"routed_vias":r.vias.len()}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    fn via(x: i32) -> Via {
        Via {
            at: Pt(x, 0),
            first: 1,
            last: 6,
            tool: 340,
            finished: 300,
            plate: 20,
            land: 600,
            anti: 900,
            drill: Drill::Through,
            filled: false,
            capped: false,
            vip: false,
            nfp: Set::new(),
            backdrill: None,
        }
    }
    #[test]
    fn multiple_layer_entries_share_a_single_bore() {
        let mut g = Graph::default();
        let a = g.add();
        let z = g.add();
        let v = via(0);
        g.barrel(&v, 3, 1);
        for l in 1..=6 {
            let i = g.at((v.at, l));
            g.link(if l < 4 { a } else { z }, i, 3);
        }
        assert_eq!(g.flow(a, z, 3), 1);
        assert_eq!(g.flow(z, a, 3), 1);
    }
    #[test]
    fn bank_count_needs_distinct_barrels_attached_to_both_sides() {
        let mut g = Graph::default();
        let a = g.add();
        let z = g.add();
        for x in 0..3 {
            let v = via(x * 1000);
            g.barrel(&v, 3, 1);
            let top = g.at((v.at, 1));
            let bottom = g.at((v.at, 6));
            g.link(a, top, 3);
            assert_eq!(g.flow(a, z, 3), x as usize);
            g.link(z, bottom, 3);
        }
        assert_eq!(g.flow(a, z, 3), 3);
    }
    #[test]
    fn pass_through_clearance_layer_is_not_a_terminal() {
        let mut g = Graph::default();
        let mut v = via(0);
        v.nfp.insert(3);
        g.barrel(&v, 3, 1);
        let a = g.at((v.at, 1));
        let z = g.at((v.at, 3));
        assert_eq!(g.flow(a, z, 3), 0);
    }
}
