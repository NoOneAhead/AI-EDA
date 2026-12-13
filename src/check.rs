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

pub fn verify(b: &Board, a: &Artwork) -> Res<()> {
    let cu = &a.copper;
    if cu.len() > 4096 || a.holes.len() > 512 {
        return Err("E_LIMIT too many copper primitives or holes".into());
    }
    let mut groups = Groups((0..cu.len()).collect());
    for (i, &(x, l)) in cu.iter().enumerate() {
        if !x.inside(b.size, b.rules.edge) {
            return Err(format!("E_EDGE layer={l} near {:?}", x.lo));
        }
        for (j, &(y, m)) in cu[..i].iter().enumerate() {
            if l == m && x.touches(y) {
                groups.join(i, j)
            }
        }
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
    for (i, &(x, l)) in cu.iter().enumerate() {
        let root = groups.root(i);
        if !roots.contains_key(&root) {
            return Err(format!("E_FLOAT unconnected copper near {:?}", x.lo));
        }
        for (j, &(y, m)) in cu[..i].iter().enumerate() {
            if l == m && root != groups.root(j) && x.too_close(y, b.rules.gap) {
                return Err(format!("E_GAP layer={l} between {:?} and {:?}", x.lo, y.lo));
            }
        }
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
    for route in d.routes.values() {
        for (s, l) in route.copper(&d.board.rules) {
            a.push(s, l)
        }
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
    verify(&d.board, &a)
}
