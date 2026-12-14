use super::*;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Boost {
    width_um: i32,
    max_neck_um: i32,
    #[serde(default)]
    lengths: BTreeMap<usize, i32>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Patch {
    net: String,
    layer: usize,
    points: Vec<Pt>,
    #[serde(default)]
    voids: Vec<Vec<Pt>>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Matrix {
    net: String,
    origin: Pt,
    pitch: Pt,
    cols: i32,
    rows: i32,
    land: i32,
    bore: i32,
}
#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields, default)]
struct Reinforce {
    widths: BTreeMap<String, Boost>,
    patches: Vec<Patch>,
    arrays: Vec<Matrix>,
}
type Shapes = BTreeMap<(usize, String), Vec<Shape>>;
fn clear(b: &Board, all: &Shapes, net: &str, l: usize, s: Shape) -> bool {
    s.inside(b.size, b.rules.edge)
        && !all.iter().any(|((z, k), list)| {
            *z == l
                && k != net
                && list
                    .iter()
                    .any(|&p| s.too_close(p, b.gap_on(k, l).max(b.gap_on(net, l))))
        })
        && !b
            .mech
            .holes
            .iter()
            .any(|h| s.too_close(h.shape(h.dia), b.gap(net)))
}
fn poly(b: &Board, points: &[Pt]) -> Res<Vec<IP>> {
    if !(3..=512).contains(&points.len())
        || points
            .iter()
            .any(|&p| !Shape::circle(p, 0).inside(b.size, b.rules.edge))
    {
        return Err(invalid("polygon boundary"));
    }
    let mut vs: Vec<_> = points
        .iter()
        .map(|p| IP::new(p.0 * 100, p.1 * 100))
        .collect();
    let mut a = 0i128;
    let side = |p: Pt, q: Pt, t: Pt| {
        ((q.0 - p.0) as i64 * (t.1 - p.1) as i64 - (q.1 - p.1) as i64 * (t.0 - p.0) as i64).signum()
    };
    for i in 0..vs.len() {
        let j = (i + 1) % vs.len();
        let (p, q) = (points[i], points[j]);
        if p == q {
            return Err(invalid("polygon edge"));
        }
        a += p.0 as i128 * q.1 as i128 - p.1 as i128 * q.0 as i128;
        for k in i + 2..vs.len() {
            let m = (k + 1) % vs.len();
            if m == i {
                continue;
            }
            let (u, v) = (points[k], points[m]);
            if p.0.min(q.0) <= u.0.max(v.0)
                && u.0.min(v.0) <= p.0.max(q.0)
                && p.1.min(q.1) <= u.1.max(v.1)
                && u.1.min(v.1) <= p.1.max(q.1)
                && side(p, q, u) * side(p, q, v) <= 0
                && side(u, v, p) * side(u, v, q) <= 0
            {
                return Err(invalid("crossing polygon"));
            }
        }
    }
    if a == 0 {
        return Err(invalid("polygon area"));
    }
    if a < 0 {
        vs.reverse()
    }
    Ok(vs)
}
fn expand(mut s: Shape, g: i32) -> Vec<IP> {
    if s.radius == 0 {
        s.lo = s.lo.minus(Pt(g, g));
        s.hi = s.hi.plus(Pt(g, g));
    } else {
        s.radius = ((s.radius + g) as f64 / (PI / 24.).cos()).ceil() as i32;
    }
    ring(s)
}
pub(super) fn from_design(d: &Design, q: &Value) -> Res<Copper> {
    let b = &d.board;
    let layers = b.stack.count();
    if layers > 64 || b.mech.shape || b.mech.holes.iter().any(|h| h.a != h.z || h.plated) {
        return Err(invalid("rectangular profile with round NPTH"));
    }
    let mut copper = Copper::default();
    let mut shapes = Shapes::new();
    let wall = pos(q, "plating_um")?;
    let options = match q.get("reinforce") {
        None => Reinforce::default(),
        Some(v) => Reinforce::deserialize(v).map_err(|e| format!("E_COPPER {e}"))?,
    };
    for n in options.widths.keys() {
        if !d.routes.contains_key(n) {
            return Err(invalid("width net"));
        }
    }
    for net in b.nets.keys() {
        let v = barrels(d, net, q)?;
        if v.iter().any(|v| wall * 2. >= v.bore as f64) {
            return Err(invalid("plating_um"));
        }
        copper.holes.insert(net.clone(), v);
        for l in 1..=layers {
            let a = ir::shapes(d, net, l);
            if !a.is_empty() {
                shapes.insert((l, net.clone()), a);
            }
        }
    }
    for p in &b.pads {
        if !b.nets.contains_key(&p.net) {
            for l in 1..=layers {
                if overlaps(p.layers(), l) {
                    shapes
                        .entry((l, p.net.clone()))
                        .or_default()
                        .push(p.shape());
                }
            }
        }
    }
    copper.npth = b.mech.holes.iter().map(|h| (h.a, h.dia)).collect();
    for (n, r) in &d.routes {
        let mut neck = 0.;
        let boost = options.widths.get(n);
        if let Some(z) = boost
            && (z.max_neck_um < 0 || z.lengths.keys().any(|&i| i >= r.lines.len()))
        {
            return Err(invalid("neck or segment"));
        }
        for (index, &(a, p, l)) in r.lines.iter().enumerate() {
            let base = b.width_on(n, l);
            let mut w = base;
            if let Some(z) = boost {
                let target = z.lengths.get(&index).copied().unwrap_or(z.width_um);
                if target < base || target > 15000 || target % 2 != 0 {
                    return Err(invalid("width expansion"));
                }
                let mut hi = (target - base) / 2;
                let mut lo = 0;
                while lo < hi {
                    let mid = (lo + hi + 1) / 2;
                    if clear(b, &shapes, n, l, Shape::stroke(a, p, base + 2 * mid)) {
                        lo = mid
                    } else {
                        hi = mid - 1
                    }
                }
                w += 2 * lo;
                if w < target {
                    neck += (a.d2(p) as f64).sqrt()
                }
                if neck > z.max_neck_um as f64 {
                    return Err(format!("E_NECK {n} {neck}"));
                }
                if w > base {
                    shapes
                        .entry((l, n.clone()))
                        .or_default()
                        .push(Shape::stroke(a, p, w));
                }
            }
            copper.tracks.push((n.clone(), l, a, p, w))
        }
    }
    if options.arrays.len() > 32 || options.patches.len() > 64 {
        return Err(invalid("patch or array budget"));
    }
    let mut cuts: BTreeMap<(usize, String), Rings> = BTreeMap::new();
    // Separate zone film from the non-removable pads and tracks during via checks.
    let mut zones = Shapes::new();
    if !options.arrays.is_empty() {
        for z in &d.regions {
            let k = (z.spec.layer, z.spec.net.clone());
            if let Some(s) = shapes.get_mut(&k) {
                let rects = z.rects.iter().collect::<BTreeSet<_>>();
                s.retain(|v| !rects.contains(v));
                zones.entry(k).or_default().extend(&z.rects);
            }
        }
        for p in &b.pads {
            for l in 1..=layers {
                if overlaps(l, p.layers()) {
                    shapes
                        .entry((l, p.net.clone()))
                        .or_default()
                        .push(p.shape());
                }
            }
        }
    }
    for a in options.arrays {
        if !b.nets.contains_key(&a.net)
            || !(1..=16).contains(&a.rows)
            || !(1..=16).contains(&a.cols)
            || a.bore < b.rules.drill
            || a.land <= 0
            || a.land > 5000
            || a.bore > 4000
            || a.land - a.bore < b.rules.via - b.rules.drill
            || wall * 2. >= a.bore as f64
            || a.land % 2 != 0
            || a.bore % 2 != 0
            || [a.origin, a.pitch]
                .iter()
                .any(|p| p.0.unsigned_abs() > 500000 || p.1.unsigned_abs() > 500000)
        {
            return Err(invalid("via array"));
        }
        for i in 0..a.cols {
            for j in 0..a.rows {
                let at = a.origin.plus(Pt(i * a.pitch.0, j * a.pitch.1));
                let s = Shape::circle(at, a.land);
                if copper.holes.values().flatten().any(|v| {
                    Shape::circle(v.at, v.bore).too_close(Shape::circle(at, a.bore), b.rules.gap)
                }) || b
                    .pads
                    .iter()
                    .any(|p| p.shape().touches(Shape::circle(at, a.bore)))
                    || !(1..=layers).all(|l| clear(b, &shapes, &a.net, l, s))
                {
                    return Err(invalid("array clearance"));
                }
                for (l, n) in zones.keys() {
                    if n != &a.net {
                        cuts.entry((*l, n.clone()))
                            .or_default()
                            .push(expand(s, b.gap_on(&a.net, *l).max(b.gap_on(n, *l))))
                    }
                }
                for l in 1..=layers {
                    shapes.entry((l, a.net.clone())).or_default().push(s);
                }
                copper.holes.entry(a.net.clone()).or_default().push(Barrel {
                    at,
                    first: 1,
                    last: layers,
                    bore: a.bore,
                    wall,
                    tool: a.bore,
                    kind: "PTH".into(),
                })
            }
        }
    }
    for (k, v) in zones {
        shapes.entry(k).or_default().extend(v)
    }
    for (key, v) in &shapes {
        copper.films.insert(
            key.clone(),
            combine(
                &v.iter().copied().map(ring).collect(),
                cuts.get(key).unwrap_or(&vec![]),
                OverlayRule::Difference,
            ),
        );
    }
    let mut envelopes: Vec<(usize, String, Shape)> = vec![];
    for z in options.patches {
        if !(1..=layers).contains(&z.layer) || !b.nets.contains_key(&z.net) {
            return Err(invalid("pour"));
        }
        let outline = poly(b, &z.points)?;
        let mut hull = Shape::circle(z.points[0], 0);
        for p in &z.points {
            hull.lo.0 = hull.lo.0.min(p.0);
            hull.lo.1 = hull.lo.1.min(p.1);
            hull.hi.0 = hull.hi.0.max(p.0);
            hull.hi.1 = hull.hi.1.max(p.1);
        }
        if envelopes.iter().any(|(l, n, a)| {
            *l == z.layer
                && n != &z.net
                && a.too_close(hull, b.gap_on(n, *l).max(b.gap_on(&z.net, *l)))
        }) {
            return Err(invalid("overlapping different-net pour envelopes"));
        }
        envelopes.push((z.layer, z.net.clone(), hull));
        let mut holes = z.voids.iter().map(|p| poly(b, p)).collect::<Res<Rings>>()?;
        for ((l, n), v) in &shapes {
            if *l == z.layer && *n != z.net {
                let gap = b.gap_on(n, *l).max(b.gap_on(&z.net, *l));
                holes.extend(v.iter().map(|&s| expand(s, gap)));
            }
        }
        for &(at, dia) in &copper.npth {
            holes.push(expand(Shape::circle(at, dia), b.gap(&z.net)))
        }
        let key = (z.layer, z.net);
        let film = copper.films.entry(key).or_default();
        let mut overlay = Overlay::new(outline.len());
        overlay.add_contour(&outline, ShapeType::Subject);
        for h in &holes {
            overlay.add_contour(h, ShapeType::Clip)
        }
        let patch: Rings = overlay
            .overlay(OverlayRule::Difference, FillRule::NonZero)
            .into_iter()
            .filter(|island| !combine(film, island, OverlayRule::Intersect).is_empty())
            .flatten()
            .collect();
        if patch.is_empty() {
            return Err(invalid("isolated pour"));
        }
        *film = combine(film, &patch, OverlayRule::Union);
    }
    copper.verify(b)?;
    Ok(copper)
}
