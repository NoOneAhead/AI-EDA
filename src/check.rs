//! Connectivity is extracted without using labels on tracks or vias.
use crate::model::*;
use std::collections::BTreeMap;

#[derive(Default, Debug)]
pub struct Artwork {
    pub copper: Vec<(Shape, u8)>,
    pub holes: Vec<(Pt, i32)>,
    pub poured: Vec<usize>,
}
impl Artwork {
    pub fn push(&mut self, shape: Shape, mask: u8) {
        for layer in [1, 2] {
            if layer & mask != 0 {
                self.copper.push((shape, layer))
            }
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
    if cu.len() > 20000 || a.holes.len() > 512 {
        return Err("E_LIMIT too many copper primitives or holes".into());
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
        .max(b.rules.gap);
    let mut active: Vec<usize> = vec![];
    let mut pairs = vec![];
    for &i in &ids {
        let (x, l) = cu[i];
        if !x.inside(b.size, b.rules.edge) {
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
                if pairs.len() > 2_000_000 {
                    return Err("E_LIMIT clearance comparisons".into());
                }
            }
        }
        active.push(i);
    }
    for (i, &(at, diam)) in a.holes.iter().enumerate() {
        if a.holes[..i]
            .iter()
            .any(|&(p, d)| Shape::circle(p, d).too_close(Shape::circle(at, diam), b.rules.gap))
        {
            return Err(format!("E_HOLE separation at {at:?}"));
        }
        let annulus = |layer| {
            cu.iter().position(|(s, l)| {
                *l == layer && s.lo == at && s.hi == at && s.radius >= diam / 2 + 100
            })
        };
        match (annulus(1), annulus(2)) {
            (Some(f), Some(back)) => groups.join(f, back),
            _ => {
                return Err(format!(
                    "E_ANNULUS hole at {at:?} missing copper on both layers"
                ));
            }
        }
    }
    let mut nets = BTreeMap::new();
    let mut roots = BTreeMap::new();
    for p in &b.pads {
        let Some(idx) = cu.iter().position(|&(s, l)| l == 1 && s == p.shape()) else {
            return Err(format!("E_PAD missing {}", p.id));
        };
        if p.drill != 0 && !a.holes.contains(&(p.at, p.drill)) {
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
        if labels[i] != labels[j] && x.too_close(y, b.gap(&labels[i]).max(b.gap(&labels[j]))) {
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
pub fn design(d: &Design) -> Res<()> {
    let mut a = Artwork::default();
    for p in &d.board.pads {
        a.push(p.shape(), p.layers());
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
        for (s, l) in route.copper(&d.board.rules, d.board.width(net)) {
            if d.board.constraints.blocked(s, false) {
                return Err(format!("E_KEEP_ROUTE {net}"));
            }
            a.push(s, l)
        }
        expected.push((begin..a.copper.len(), net));
        for &p in &route.vias {
            a.holes.push((p, d.board.rules.drill))
        }
    }
    if let Some((_, layer)) = d.board.pour {
        for &(p, q) in &d.fill {
            a.poured.push(a.copper.len());
            a.push(Shape::stroke(p, q, d.board.rules.width), layer);
        }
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
    d.board.constraints.evaluate(&d.routes)?;
    Ok(())
}
