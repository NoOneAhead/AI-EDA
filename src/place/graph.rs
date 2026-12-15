//! Sparse connectivity order, harmonic anchors and an incremental, coarse
//! routing demand estimate. No estimated quantity is a feasibility gate.
use super::*;
use std::{
    cmp::Reverse,
    collections::{BTreeMap, BinaryHeap},
};

fn pitch(b: &Board, net: &str) -> i32 {
    b.width(net) + b.gap(net)
}

pub(super) fn weight(b: &Board, net: &str) -> i64 {
    let layers = if b.constraints.top.contains(net) || b.constraints.partner(net).is_some() {
        2
    } else {
        1
    };
    i64::from((layers * pitch(b, net) / (b.rules.width + b.rules.gap)).clamp(1, 8))
}

pub(super) fn plan(
    b: &Board,
    parts: &mut [(Part, Placement)],
    wiring: &[Wire<'_>],
    locks: &BTreeMap<String, (Pt, i32)>,
    hints: &mut BTreeMap<String, Pt>,
) {
    let n = parts.len();
    let index: BTreeMap<_, _> = parts
        .iter()
        .enumerate()
        .map(|(i, (p, _))| (p.id.as_str(), i))
        .collect();
    let owner = |pin: &str| index.get(pin.split_once('.')?.0).copied();
    let mut links = vec![BTreeMap::<usize, i64>::new(); n];
    let mut edge = |i: usize, j: usize, w: i64| {
        if i != j {
            *links[i].entry(j).or_default() += w;
            *links[j].entry(i).or_default() += w;
        }
    };
    for (net, pins, _) in wiring {
        let Some(net) = net else { continue };
        // No cliques for shared rails. Keep pair constraints via checks below.
        if pins.len() > 8 {
            continue;
        }
        let mut ids: Vec<_> = pins.iter().filter_map(|pin| owner(pin)).collect();
        ids.sort_unstable();
        ids.dedup();
        for (k, &i) in ids.iter().enumerate() {
            for &j in &ids[..k] {
                edge(i, j, 8 * weight(b, net) / (ids.len() - 1) as i64)
            }
        }
    }
    for (a, z, d) in &b.checks {
        if let (Some(i), Some(j)) = (owner(a), owner(z)) {
            edge(i, j, 64 + 100_000 / i64::from((*d).max(1)));
        }
    }
    let center = Pt(b.size.0 / 2, b.size.1 / 2);
    let fixed = |i: usize| {
        let (p, pose) = &parts[i];
        matches!(pose, Placement::Fixed(_)) || locks.contains_key(&p.id)
    };
    let mut referenced = vec![false; n];
    let mut xy: Vec<_> = parts
        .iter()
        .enumerate()
        .map(|(i, (p, _))| {
            let hint = locks
                .get(&p.id)
                .map(|x| x.0)
                .or_else(|| hints.get(&p.id).copied());
            referenced[i] = hint.is_some();
            hint.unwrap_or(center)
        })
        .collect();
    // Bounded Jacobi passes propagate interface locations through signal chains.
    // Declared placement windows, fixed parts and poses remain boundary values.
    let mut reachable = referenced.clone();
    for _ in 0..8 {
        let old = xy.clone();
        let known = reachable.clone();
        for (i, edges) in links.iter().enumerate() {
            if referenced[i] || edges.is_empty() {
                continue;
            }
            let (x, y, w) =
                edges
                    .iter()
                    .filter(|(j, _)| known[**j])
                    .fold((0, 0, 0), |(x, y, w), (&j, &k)| {
                        (
                            x + k * i64::from(old[j].0),
                            y + k * i64::from(old[j].1),
                            w + k,
                        )
                    });
            if w > 0 {
                reachable[i] = true;
                xy[i] = Pt((x / w) as i32, (y / w) as i32);
            }
        }
    }
    for (i, (p, _)) in parts.iter().enumerate() {
        if reachable[i] {
            hints.insert(p.id.clone(), xy[i]);
        }
    }
    if b.rules.clustered {
        return;
    }
    // A maximum-adjacency traversal grows modules out of the fixed interfaces.
    let mut connected = vec![0; n];
    let degree: Vec<i64> = links.iter().map(|v| v.values().sum()).collect();
    let mut pending = BinaryHeap::new();
    let key = |i: usize, c: i64| (fixed(i), c, degree[i], Reverse(parts[i].0.id.as_str()), i);
    let mut rank = vec![usize::MAX; n];
    for (i, (_, pose)) in parts.iter().enumerate() {
        if fixed(i) || !matches!(pose, Placement::Near(..)) {
            pending.push(key(i, 0))
        }
    }
    let mut next = 0;
    while let Some((_, _, _, _, i)) = pending.pop() {
        if rank[i] != usize::MAX {
            continue;
        }
        rank[i] = next;
        next += 1;
        for (&j, &w) in &links[i] {
            if rank[j] == usize::MAX && !matches!(parts[j].1, Placement::Near(..)) {
                connected[j] += w;
                pending.push(key(j, connected[j]));
            }
        }
    }
    let ranks: BTreeMap<_, _> = index
        .into_iter()
        .map(|(id, i)| (id.to_owned(), rank[i]))
        .collect();
    drop(pending);
    parts.sort_by_key(|(p, _)| ranks[&p.id]);
}

#[derive(Default)]
struct Channel {
    pitch: i32,
    endpoints: Vec<Pt>,
}

pub(super) struct Demand {
    rows: Vec<i64>,
    tile: i32,
    cols: usize,
    by_pin: BTreeMap<String, usize>,
    nets: Vec<Channel>,
}
impl Demand {
    pub(super) fn new(b: &Board, wiring: &[Wire<'_>]) -> Self {
        let tile = (8 * (b.rules.width + b.rules.gap)).max(b.size.0.max(b.size.1) / 64);
        let cols = (b.size.0 / tile + 1) as usize;
        let mut d = Self {
            tile,
            cols,
            rows: vec![0; cols * (b.size.1 / tile + 1) as usize],
            by_pin: BTreeMap::new(),
            nets: vec![],
        };
        for (net, pins, _) in wiring {
            let Some(net) = net else { continue };
            if pins.len() > 8 {
                continue;
            }
            let layers = if b.constraints.top.contains(net) {
                1
            } else {
                b.stack
                    .signals
                    .iter()
                    .filter(|&&l| b.allowed(net, l))
                    .count()
                    .max(1) as i32
            };
            for pin in pins {
                d.by_pin.insert((*pin).to_owned(), d.nets.len());
            }
            d.nets.push(Channel {
                pitch: (pitch(b, net) + layers - 1) / layers,
                endpoints: vec![],
            });
        }
        d
    }

    pub(super) fn rebuild(&mut self, pads: &[Pad]) {
        self.rows.fill(0);
        for c in &mut self.nets {
            c.endpoints.clear();
        }
        self.add(pads);
    }

    pub(super) fn add(&mut self, pads: &[Pad]) {
        for pad in pads {
            let Some(&i) = self.by_pin.get(&pad.id) else {
                continue;
            };
            let channel = &mut self.nets[i];
            let p = pad.at;
            let target = channel.endpoints.iter().min_by_key(|t| t.d2(p)).copied();
            channel.endpoints.push(p);
            let Some(q) = target else { continue };
            let x = p.0.min(q.0) / self.tile..=p.0.max(q.0) / self.tile;
            let y = p.1.min(q.1) / self.tile..=p.1.max(q.1) / self.tile;
            // Rectangular uniform wire density, in 1/1024 of tile capacity.
            let per_tile = 1024 * i64::from(channel.pitch) * i64::from(p.taxicab(q).max(self.tile))
                / (i64::from(self.tile).pow(2)
                    * x.clone().count() as i64
                    * y.clone().count() as i64);
            for row in y {
                for col in x.clone() {
                    self.rows[row as usize * self.cols + col as usize] += per_tile;
                }
            }
        }
    }
    pub(super) fn cost(&self, from: Pt, to: Pt, w: i64) -> i64 {
        // Choosing a short route through busy channels can be more expensive
        // than a slightly longer one. Three points keep each estimate O(1).
        // A future anchor may refer to an invalid placement window. Its own
        // exact check reports E_AREA; never index outside the demand grid.
        let at = |p: Pt| {
            let x = ((p.0.max(0) / self.tile) as usize).min(self.cols - 1);
            let y = ((p.1.max(0) / self.tile) as usize).min(self.rows.len() / self.cols - 1);
            self.rows[y * self.cols + x]
        };
        let mid = Pt((from.0 + to.0) / 2, (from.1 + to.1) / 2);
        let pressure = at(from).max(at(mid)).max(at(to)).min(8192);
        (from.d2(to) * w).saturating_mul(1024 + pressure) / 1024
    }
}
