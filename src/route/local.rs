//! Partition-independent short two-pin escapes. Check exact geometry against
//! existing copper indexed by tile. Unresolved nets go to negotiated A*.
use super::*;
type Bins = BTreeMap<(i32, i32), Vec<(Shape, Layer, i32, usize)>>;
fn cells(s: Shape, pad: i32) -> impl Iterator<Item = (i32, i32)> {
    let d = s.radius + pad;
    let x = (s.lo.0 - d).div_euclid(4000)..=(s.hi.0 + d).div_euclid(4000);
    let y = (s.lo.1 - d).div_euclid(4000)..=(s.hi.1 + d).div_euclid(4000);
    x.flat_map(move |i| y.clone().map(move |j| (i, j)))
}
pub(super) fn direct(b: &Board) -> BTreeMap<String, Route> {
    let mut routes = BTreeMap::new();
    if b.nets.len() < 128
        || b.stack.paths.values().any(|p| p.reference.is_some())
        || b.stack.count() != 2
        || b.pour.is_some()
    {
        return routes;
    }
    let mut bins = Bins::new();
    let mut memory = 0;
    for (i, p) in b.pads.iter().enumerate() {
        let s = p.shape();
        let gap = b.gap_on(&p.net, 1);
        for c in cells(s, gap) {
            bins.entry(c).or_default().push((s, p.layers(), gap, i));
            memory += 1;
            if memory > 1_000_000 {
                return routes;
            }
        }
    }
    for (net, ids) in &b.nets {
        let &[a, z] = ids.as_slice() else { continue };
        if !b.allowed(net, 1)
            || b.stack.paths.contains_key(net)
            || b.constraints.related(net).any(|_| true)
            || b.pads[a].face != 1
            || b.pads[z].face != 1
        {
            continue;
        }
        let p = b.pads[a].entry(b.rules.grid);
        let q = b.pads[z].entry(b.rules.grid);
        if p.taxicab(q) > 12000 {
            continue;
        }
        let gap = b.gap_on(net, 1);
        for corner in [Pt(q.0, p.1), Pt(p.0, q.1)] {
            let r = Route {
                lines: [(p, corner, 1), (corner, q, 1)]
                    .into_iter()
                    .filter(|(u, v, _)| u != v)
                    .collect(),
                vias: vec![],
            };
            let clear = r.copper(b, net).all(|(s, _)| {
                !b.constraints.blocked(s, false)
                    && s.inside(b.size, b.rules.edge)
                    && b.mech.clear(s, b.rules.edge, false)
                    && cells(s, gap).all(|key| {
                        bins.get(&key).is_none_or(|bucket| {
                            bucket.iter().all(|&(other, l, g, i)| {
                                i == a
                                    || i == z
                                    || !overlaps(1, l)
                                    || !s.too_close(other, g.max(gap))
                            })
                        })
                    })
            });
            if clear {
                for (s, l) in r.copper(b, net) {
                    for key in cells(s, gap) {
                        bins.entry(key).or_default().push((s, l, gap, usize::MAX));
                        memory += 1;
                        if memory > 1_000_000 {
                            return routes;
                        }
                    }
                }
                routes.insert(net.clone(), r);
                break;
            }
        }
    }
    routes
}

// Search exclusions are scoped to a net and a signal layer. They can add
// obstacles but cannot suppress a clearance rule or authorize existing tracks.
type Exclusions = BTreeMap<String, Vec<(Shape, Layer, i32)>>;
pub(super) fn exclusions(b: &Board) -> Res<Exclusions> {
    let mut out = BTreeMap::<String, Vec<_>>::new();
    if let Some(xs) = b.partitions.get("avoid") {
        for v in xs
            .as_array()
            .filter(|a| a.len() <= 512)
            .ok_or("E_PARTITION avoid array")?
        {
            let (name, l, x, y, diameter): (String, usize, i32, i32, i32) =
                serde_json::from_value(v.clone()).map_err(|_| "E_PARTITION avoidance disk")?;
            if !b.nets.contains_key(&name)
                || !b.stack.signals.contains(&l)
                || !(0..=b.size.0).contains(&x)
                || !(0..=b.size.1).contains(&y)
                || !(2..=10000).contains(&diameter)
            {
                return Err("E_PARTITION exclusion bounds".into());
            }
            let gap = b.gap_on(&name, l);
            out.entry(name)
                .or_default()
                .push((Shape::circle(Pt(x, y), diameter), l, gap));
        }
    }
    Ok(out)
}
// Solve an ordinary child once. No tracks, drill coordinates or pass flags are
// read from the declaration. Refill all planes and re-extract global connectivity.
pub(super) fn translate(b: &Board) -> Res<BTreeMap<String, Route>> {
    let spec = &b.partitions;
    let error = "E_PARTITION binding or budget";
    let source = spec["source"].as_str().ok_or(error)?;
    let children = spec["children"]
        .as_array()
        .filter(|a| (1..=32).contains(&a.len()))
        .ok_or(error)?;
    let child = crate::lang::parse(source)?;
    if !child.partitions.is_null()
        || child.rules != b.rules
        || child.nets.len() * children.len() > 65536
    {
        return Err(error.into());
    }
    let local = solve(child, None)?;
    let mut result = BTreeMap::<String, Route>::new();
    for child in children {
        let [x, y]: [i32; 2] = serde_json::from_value(child["at"].clone()).map_err(|_| error)?;
        if x < 0
            || y < 0
            || x > b.size.0 - local.board.size.0
            || y > b.size.1 - local.board.size.1
            || x % b.rules.grid != 0
            || y % b.rules.grid != 0
        {
            return Err(error.into());
        }
        let at = Pt(x, y);
        for (n, r) in &local.routes {
            let k = child["nets"][n]
                .as_str()
                .filter(|v| b.nets.contains_key(*v))
                .ok_or(error)?;
            let dst = result.entry(k.to_owned()).or_default();
            for &(a, z, l) in &r.lines {
                let layer = if l == local.board.stack.count() {
                    b.stack.count()
                } else if l == 1 {
                    1
                } else {
                    return Err(error.into());
                };
                if b.width_on(k, layer) != local.board.width_on(n, l) || !b.allowed(k, layer) {
                    return Err(error.into());
                }
                let line = Shape::stroke(a.plus(at), z.plus(at), b.width_on(k, layer));
                if b.constraints.blocked(line, false) {
                    return Err(error.into());
                }
                dst.lines.push((a.plus(at), z.plus(at), layer))
            }
            for p in &r.vias {
                let p = p.plus(at);
                crate::check::via(b, p)?;
                dst.vias.push(p)
            }
        }
    }
    for n in exclusions(b)?.keys() {
        result.remove(n);
        for other in b.constraints.related(n) {
            result.remove(other);
        }
    }
    Ok(result)
}
