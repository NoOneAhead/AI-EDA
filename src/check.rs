//! Connectivity is extracted without using labels on tracks or vias.
use crate::model::*;
use std::collections::BTreeMap;

#[derive(Default, Debug)]
pub struct Artwork {
    pub copper: Vec<(Shape, Layer)>,
    pub holes: Vec<(Pt, i32)>,
    pub poured: Vec<usize>,
}
impl Artwork {
    pub fn push(&mut self, shape: Shape, l: Layer, count: usize) {
        if l == ALL {
            for k in 1..=count {
                self.copper.push((shape, k))
            }
        } else {
            self.copper.push((shape, l))
        }
    }
}
struct Groups(Vec<usize>);
impl Groups {
    fn root(&mut self, mut i: usize) -> usize {
        while self.0[i] != i {
            self.0[i] = self.0[self.0[i]];
            i = self.0[i];
        }
        i
    }
    fn join(&mut self, i: usize, j: usize) {
        let a = self.root(i);
        let b = self.root(j);
        self.0[b] = a;
    }
}

pub fn verify(b: &Board, a: &Artwork) -> Res<Vec<String>> {
    let cu = &a.copper;
    let planned = cu.len() * 352 + a.holes.len() * 192;
    if planned > crate::lang::PCB_BYTES {
        return Err(format!("E_LIMIT stage=artwork bytes={planned}"));
    }
    let mut groups = Groups((0..cu.len()).collect());
    // Sweep in Y to avoid quadratic scans over horizontal fill strokes.
    let mut ids: Vec<_> = (0..cu.len()).collect();
    ids.sort_unstable_by_key(|&i| (cu[i].1, cu[i].0.lo.1 - cu[i].0.radius, i));
    let max_gap = b
        .nets
        .keys()
        .map(|n| b.gap(n))
        .max()
        .unwrap_or_default()
        .max(b.rules.gap)
        .max(b.stack.copper.iter().map(|c| c.gap).max().unwrap_or(0));
    let mut active: Vec<usize> = vec![];
    let mut pairs = vec![];
    for &i in &ids {
        let (x, l) = cu[i];
        if !x.inside(b.size, b.rules.edge) || !b.mech.clear(x, b.rules.edge, false) {
            return Err(format!("E_EDGE layer={l} near {:?}", x.lo));
        }
        active.retain(|&j| {
            let (y, m) = cu[j];
            l == m && y.hi.1 + y.radius + max_gap >= x.lo.1 - x.radius
        });
        for &j in &active {
            let y = cu[j].0;
            if x.touches(y) {
                groups.join(i, j)
            } else if x.too_close(y, max_gap) {
                pairs.push((i, j));
                if planned + pairs.len() * 32 > crate::lang::PCB_BYTES {
                    return Err("E_LIMIT clearance comparisons".into());
                }
            }
        }
        active.push(i);
    }
    let mut lands = BTreeMap::new();
    let mut exact = BTreeMap::new();
    for (i, &(shape, l)) in cu.iter().enumerate() {
        exact.entry((l, shape)).or_insert(i);
        if shape.lo == shape.hi {
            lands
                .entry((l, shape.lo))
                .or_insert_with(Vec::new)
                .push((i, shape.radius))
        }
    }
    let mut holes = a.holes.clone();
    holes.sort_unstable();
    let largest = holes.iter().map(|h| h.1).max().unwrap_or(0);
    for (i, &(at, diam)) in holes.iter().enumerate() {
        if holes[..i]
            .iter()
            .rev()
            .take_while(|(p, _)| at.0 - p.0 <= largest + b.rules.gap)
            .any(|&(p, d)| Shape::circle(p, d).too_close(Shape::circle(at, diam), b.rules.gap))
        {
            return Err(format!("E_HOLE separation at {at:?}"));
        }
        let annulus = |layer| {
            lands
                .get(&(layer, at))?
                .iter()
                .find_map(|&(i, r)| (r >= diam / 2 + 100).then_some(i))
        };
        let front = annulus(1).ok_or_else(|| format!("E_ANNULUS hole at {at:?} missing L1"))?;
        for k in 2..=b.stack.count() {
            let ring =
                annulus(k).ok_or_else(|| format!("E_ANNULUS hole at {at:?} missing L{k}"))?;
            groups.join(front, ring)
        }
    }
    let mut nets = BTreeMap::new();
    let mut roots = BTreeMap::new();
    for p in &b.pads {
        let Some(idx) = exact.get(&(p.face, p.shape())).copied() else {
            return Err(format!("E_PAD missing {}", p.id));
        };
        if p.drill != 0 && holes.binary_search(&(p.at, p.drill)).is_err() {
            return Err(format!("E_HOLE missing {}", p.id));
        }
        let id = groups.root(idx);
        if let Some(old) = roots.insert(id, &p.net)
            && old != &p.net
        {
            return Err(format!("E_SHORT {old} {} at {}", p.net, p.id));
        }
        if let Some(old) = nets.insert(&p.net, id)
            && old != id
        {
            return Err(format!("E_OPEN {} at {}", p.net, p.id));
        }
    }
    if let Some((net, layer)) = &b.pour {
        if a.poured.is_empty() {
            return Err("E_POUR missing copper pour".into());
        }
        for &idx in &a.poured {
            if cu[idx].1 != *layer || roots.get(&groups.root(idx)) != Some(&net) {
                return Err(format!("E_POUR disconnected or wrong net {net}"));
            }
        }
    }
    let mut labels = Vec::with_capacity(cu.len());
    for (i, (s, _)) in cu.iter().enumerate() {
        let net = roots
            .get(&groups.root(i))
            .ok_or_else(|| format!("E_FLOAT unconnected copper near {:?}", s.lo))?;
        labels.push((*net).clone());
    }
    for (i, j) in pairs {
        let (x, l) = cu[i];
        let y = cu[j].0;
        if labels[i] != labels[j]
            && x.too_close(y, b.gap_on(&labels[i], l).max(b.gap_on(&labels[j], l)))
        {
            return Err(format!(
                "E_GAP layer={l} {} {} between {:?} and {:?}",
                labels[i], labels[j], x.lo, y.lo
            ));
        }
    }
    Ok(labels)
}

pub fn via(b: &Board, at: Pt) -> Res<()> {
    if !b.rules.vias {
        return Err("E_VIA disabled".into());
    }
    let s = Shape::circle(at, b.rules.via);
    if let Some(p) = b
        .pads
        .iter()
        .find(|p| p.shape().too_close(s, b.gap(&p.net)))
    {
        return Err(format!("E_VIA pad exclusion {}", p.id));
    }
    Ok(())
}
pub fn physical(
    b: &Board,
    routes: &BTreeMap<String, Route>,
    regions: &[crate::zones::Region],
) -> Res<()> {
    b.constraints.evaluate(routes)?;
    crate::quality::references(b, routes, regions)?;
    for (n, r) in routes {
        if r.lines.iter().any(|v| !b.allowed(n, v.2)) {
            return Err(format!("E_PATH disallowed layer net={n}"));
        }
        if let Some(p) = b.stack.paths.get(n)
            && p.max_vias.is_some_and(|v| r.vias.len() > v)
        {
            return Err(format!("E_VIA_LIMIT net={n}"));
        }
        for &at in &r.vias {
            let land = Shape::circle(at, b.rules.via);
            let mut connected = std::collections::BTreeSet::new();
            for &(a, z, l) in &r.lines {
                if land.touches(Shape::stroke(a, z, b.width_on(n, l))) {
                    connected.insert(l);
                }
            }
            for q in regions {
                if q.spec.net == *n && q.rects.iter().any(|s| s.touches(land)) {
                    connected.insert(q.spec.layer);
                }
            }
            if connected.len() < 2 {
                return Err(format!("E_VIA_OPEN net={n} at={at:?}"));
            }
        }
    }
    Ok(())
}
pub fn design(d: &Design) -> Res<()> {
    let mut a = Artwork::default();
    let count = d.board.stack.count();
    for p in &d.board.pads {
        a.push(p.shape(), p.layers(), count);
        if p.drill > 0 {
            a.holes.push((p.at, p.drill))
        }
    }
    let mut expected = Vec::new();
    for (net, route) in &d.routes {
        if !d.board.nets.contains_key(net) {
            return Err(format!("E_ROUTE unexpected net {net}"));
        }
        for &at in &route.vias {
            via(&d.board, at)?
        }
        let begin = a.copper.len();
        for (s, l) in route.copper(&d.board, net) {
            if d.board.constraints.blocked(s, false) {
                return Err(format!("E_KEEP_ROUTE {net}"));
            }
            a.push(s, l, count)
        }
        expected.push((begin..a.copper.len(), net));
        for &p in &route.vias {
            a.holes.push((p, d.board.rules.drill))
        }
    }
    if let Some((_, layer)) = d.board.pour {
        for &(p, q) in &d.fill {
            a.poured.push(a.copper.len());
            a.push(Shape::stroke(p, q, d.board.rules.width), layer, count);
        }
    }
    for region in &d.regions {
        let begin = a.copper.len();
        for &s in &region.rects {
            a.push(s, region.spec.layer, count)
        }
        expected.push((begin..a.copper.len(), &region.spec.net));
    }
    let labels = verify(&d.board, &a)?;
    for (range, net) in expected {
        if labels[range].iter().any(|n| n != net) {
            return Err(format!("E_ROUTE copper belongs to another net {net}"));
        }
    }
    if d.routes.len() != d.board.nets.len() {
        return Err("E_ROUTE missing net".into());
    }
    physical(&d.board, &d.routes, &d.regions)?;
    Ok(())
}
