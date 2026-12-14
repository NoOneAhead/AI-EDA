//! A conservative union of full neck-sized cells. Connected runs are
//! vertically coalesced to rectangular regions. Dirty rows may reuse the
//! clipped runs, never the island labels.
use crate::{model::*, stack::Zone};
use std::collections::{BTreeMap, BTreeSet, VecDeque};
type Block = (Shape, i32);
type Runs = Vec<(i32, i32)>;
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Region {
    pub spec: Zone,
    pub rects: Vec<Shape>,
    pub removed: usize,
    blocks: BTreeSet<Block>,
    pub(crate) rows: Vec<Runs>,
}
fn side(a: Pt, b: Pt, p: Pt) -> i64 {
    let Pt(dx, dy) = b.minus(a);
    let Pt(x, y) = p.minus(a);
    i64::from(dx) * i64::from(y) - i64::from(dy) * i64::from(x)
}
fn edges(p: &[Pt]) -> impl Iterator<Item = (Pt, Pt)> + '_ {
    p.iter().copied().zip(p.iter().copied().cycle().skip(1))
}
fn inside(p: Pt, poly: &[Pt]) -> bool {
    let mut yes = false;
    for (a, b) in edges(poly) {
        if (a.1 > p.1) != (b.1 > p.1) && (side(a, b, p) > 0) == (b.1 > a.1) {
            yes = !yes
        }
    }
    yes
}
fn crosses(a: Pt, b: Pt, x: Pt, y: Pt) -> bool {
    a.0.min(b.0) <= x.0.max(y.0)
        && a.0.max(b.0) >= x.0.min(y.0)
        && a.1.min(b.1) <= x.1.max(y.1)
        && a.1.max(b.1) >= x.1.min(y.1)
        && side(a, b, x).signum() * side(a, b, y).signum() <= 0
        && side(x, y, a).signum() * side(x, y, b).signum() <= 0
}
fn covers(s: Shape, p: &[Pt]) -> bool {
    if p.is_empty() {
        return true;
    }
    if !inside(s.lo, p) {
        return false;
    }
    let (a, b) = (s.lo, s.hi);
    let corners = [a, Pt(a.0, b.1), b, Pt(b.0, a.1)];
    !edges(p).any(|(u, v)| {
        (u.0 >= a.0 && u.0 <= b.0 && u.1 >= a.1 && u.1 <= b.1)
            || edges(&corners).any(|(x, y)| crosses(x, y, u, v))
    })
}
pub fn validate(b: &Board) -> Res<()> {
    let mut cells = 0i64;
    for z in &b.stack.zones {
        if b.pour.as_ref().is_some_and(|(_, l)| *l == z.layer) {
            return Err("E_ZONE use zones instead of legacy pour on the same layer".into());
        }
        let p = &z.points;
        let mut area = 0i64;
        for (i, (a, c)) in edges(p).enumerate() {
            area += side(Pt(0, 0), a, c);
            if a == c
                || edges(p).enumerate().any(|(j, (x, y))| {
                    j > i + 1 && !(i == 0 && j + 1 == p.len()) && crosses(a, c, x, y)
                })
            {
                return Err("E_ZONE invalid polygon".into());
            }
        }
        if !p.is_empty() && area == 0 {
            return Err("E_ZONE zero area".into());
        }
        cells += i64::from(b.size.0 / z.neck) * i64::from(b.size.1 / z.neck);
    }
    if cells > 16_000_000 {
        return Err("E_LIMIT zone raster budget".into());
    }
    Ok(())
}
fn clip(
    b: &Board,
    z: &Zone,
    routes: &BTreeMap<String, Route>,
    previous: &[Region],
    cache: Option<&Region>,
    w: &mut Work,
) -> Res<Region> {
    let l = z.layer;
    let net = &z.net;
    let d = z.neck;
    let mut anchors = vec![];
    let mut blocks = BTreeSet::new();
    let mut add = |name: &str, s: Shape, pad: bool| {
        let gap = b.gap_on(name, l).max(b.gap_on(net, l));
        if name != net {
            blocks.insert((s, gap));
        } else {
            anchors.push(s);
            if z.thermal && pad {
                let Pt(x, y) = s.lo.plus(s.hi);
                let center = Pt(x / 2, y / 2);
                // Retain a cross at least one cell wide and cut the four quadrants.
                let offset = s.radius + gap + d + (s.hi.0 - s.lo.0).max(s.hi.1 - s.lo.1) / 2;
                for dx in [-1, 1] {
                    for dy in [-1, 1] {
                        let u = center.plus(Pt(dx * d, dy * d));
                        let v = center.plus(Pt(dx * offset, dy * offset));
                        blocks.insert((
                            Shape {
                                lo: Pt(u.0.min(v.0), u.1.min(v.1)),
                                hi: Pt(u.0.max(v.0), u.1.max(v.1)),
                                ..Shape::circle(u, 0)
                            },
                            0,
                        ));
                    }
                }
            }
        }
    };
    for p in &b.pads {
        if overlaps(l, p.layers()) {
            add(&p.net, p.shape(), true)
        }
    }
    for (n, r) in routes {
        for (s, m) in r.copper(b, n) {
            if overlaps(l, m) {
                add(n, s, false)
            }
        }
    }
    for region in previous.iter().filter(|q| q.spec.layer == l) {
        for &s in &region.rects {
            add(&region.spec.net, s, false)
        }
    }
    for &(place, s) in &b.constraints.keep {
        if !place {
            blocks.insert((s, b.gap_on(net, l)));
        }
    }
    for &(k, s) in &b.stack.exclusions {
        if l == k {
            blocks.insert((s, b.gap_on(net, l)));
        }
    }
    let edge = b.rules.edge;
    let nx = (b.size.0 - 2 * edge) / d;
    let ny = (b.size.1 - 2 * edge) / d;
    if nx <= 0 || ny <= 0 {
        return Err("E_ZONE board too small".into());
    }
    let range = |a: i32, c: i32, margin: i32, n: i32| {
        ((a - margin - edge).div_euclid(d) - 1).clamp(0, n)
            ..((c + margin - edge).div_euclid(d) + 2).clamp(0, n)
    };
    let mut dirty = vec![cache.is_none(); ny as usize];
    if let Some(prev) = cache {
        for (s, g) in blocks.symmetric_difference(&prev.blocks) {
            for y in range(s.lo.1, s.hi.1, s.radius + g, ny) {
                dirty[y as usize] = true
            }
        }
    }
    let mut blocked = vec![false; (nx * ny) as usize];
    let cell =
        |x: i32, y: i32| Shape::rect(Pt(edge + x * d + d / 2, edge + y * d + d / 2), Pt(d, d));
    for &(s, g) in &blocks {
        for y in range(s.lo.1, s.hi.1, s.radius + g, ny) {
            if !dirty[y as usize] {
                continue;
            }
            for x in range(s.lo.0, s.hi.0, s.radius + g, nx) {
                let rect = cell(x, y);
                if if g == 0 {
                    rect.lo.0 < s.hi.0
                        && rect.hi.0 > s.lo.0
                        && rect.lo.1 < s.hi.1
                        && rect.hi.1 > s.lo.1
                } else {
                    rect.too_close(s, g)
                } {
                    blocked[(y * nx + x) as usize] = true
                }
            }
        }
    }
    let mut rows: Vec<Runs> = vec![];
    let mut rects: Vec<Shape> = vec![];
    let mut above: BTreeMap<(i32, i32), usize> = BTreeMap::new();
    let mut links: Vec<Vec<usize>> = vec![];
    for y in 0..ny {
        let mut runs = vec![];
        if let Some(prev) = cache
            && !dirty[y as usize]
        {
            runs = prev.rows[y as usize].clone();
            w.cached_rows += 1
        } else {
            let mut start = None;
            for x in 0..=nx {
                if x < nx
                    && !blocked[(y * nx + x) as usize]
                    && covers(cell(x, y), &z.points)
                    && b.mech.clear(cell(x, y), b.rules.edge, false)
                {
                    start.get_or_insert(x);
                } else if let Some(left) = start.take() {
                    runs.push((left, x))
                }
            }
        }
        let mut current = BTreeMap::new();
        for &(x, u) in &runs {
            let i = if let Some(&i) = above.get(&(x, u)) {
                rects[i].hi.1 += d;
                i
            } else {
                let i = rects.len();
                let mut s = cell(x, y);
                s.hi.0 = edge + u * d;
                rects.push(s);
                links.push(vec![]);
                for (&(a, c), &j) in &above {
                    if a < u && c > x {
                        links[i].push(j);
                        links[j].push(i)
                    }
                }
                i
            };
            current.insert((x, u), i);
        }
        rows.push(runs);
        above = current;
    }
    if dirty.iter().all(|q| !*q) {
        w.cached_zones += 1
    }
    let mut live = vec![false; rects.len()];
    let mut queue = VecDeque::new();
    for (i, s) in rects.iter().enumerate() {
        if anchors.iter().any(|&a| s.touches(a)) {
            live[i] = true;
            queue.push_back(i)
        }
    }
    while let Some(i) = queue.pop_front() {
        for &j in &links[i] {
            if !live[j] {
                live[j] = true;
                queue.push_back(j)
            }
        }
    }
    let removed = live.iter().filter(|x| !**x).count();
    let rects = rects
        .into_iter()
        .zip(live)
        .filter_map(|(s, k)| k.then_some(s))
        .collect::<Vec<_>>();
    if rects.is_empty() {
        return Err(format!("E_ZONE no connected copper layer={l} net={net}"));
    }
    Ok(Region {
        spec: z.clone(),
        rects,
        removed,
        blocks,
        rows,
    })
}
pub fn build(
    b: &Board,
    routes: &BTreeMap<String, Route>,
    prev: Option<&Design>,
    w: &mut Work,
) -> Res<Vec<Region>> {
    let mut result = vec![];
    for (i, z) in b.stack.zones.iter().enumerate() {
        let cache = prev
            .filter(|p| {
                p.board.mech == b.mech
                    && p.board.constraints.keep == b.constraints.keep
                    && p.board.size == b.size
                    && p.board.rules == b.rules
                    && p.board.stack == b.stack
            })
            .and_then(|p| p.regions.get(i))
            .filter(|p| p.spec == *z);
        result.push(clip(b, z, routes, &result, cache, w)?);
    }
    Ok(result)
}
