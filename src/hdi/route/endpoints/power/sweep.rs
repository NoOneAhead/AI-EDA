//! Tail recovery without ripping up a previously accepted route. The sparse
//! grid is anchored at a real tap and includes the target projections. The
//! Hanan stage and this search share the same remaining per-net balance.
use super::*;

fn connect(w: &World, k: &str, a: Pt, z: Pt, m: &mut Meter, reserve: usize) -> Option<Run> {
    let b = w.b;
    let mut layers = (1..=b.n())
        .filter(|l| !b.d.planes.contains_key(l))
        .collect::<Vec<_>>();
    layers.sort_by_key(|&l| l == 1 || l == b.n());
    for &l in &layers {
        if m.left(k) <= reserve + 4 {
            return None;
        }
        if let Some(r) = straight(w, k, a, z, l, b.d.line, m) {
            return Some(r);
        }
    }
    let pitch = b.d.line + b.spacing(k);
    let mut heap = BinaryHeap::new();
    let mut best = HashMap::new();
    let mut from = HashMap::new();
    for &l in &layers {
        heap.push(Reverse((0_i64, 0_i64, (a, l), (a, l), false)));
    }
    while let Some(Reverse((_, cost, node, prev, switched))) = heap.pop() {
        if from.contains_key(&node) {
            continue;
        }
        if m.left(k) <= reserve || !tick(m, k) {
            break;
        }
        from.insert(node, prev);
        let (at, l) = node;
        if at == z {
            let mut r = Run {
                net: k.into(),
                ..Run::default()
            };
            let mut t = node;
            while from[&t] != t {
                let p = from[&t];
                if p.1 == t.1 {
                    append(&mut r, t.0, p.0, p.1);
                } else {
                    r.vias.push(b.via(p.0, None));
                }
                t = p;
            }
            return Some(r);
        }
        let heuristic = |p: Pt| i64::from(p.taxicab(z)) * 3 / 2;
        let mut push = |q: Pt, layer: usize, extra: i32| {
            let key = (q, layer);
            let c = cost + i64::from(extra);
            if from.contains_key(&key) || best.get(&key).is_some_and(|&x| x <= c) {
                return;
            }
            if q != at && !w.clear(k, Shape::stroke(at, q, b.d.line), l) {
                return;
            }
            best.insert(key, c);
            heap.push(Reverse((
                c + heuristic(q),
                c,
                key,
                node,
                switched || layer != l,
            )));
        };
        let step = |p: i32, t: i32, d: i32| {
            if (t - p).signum() == d.signum() && (t - p).abs() < d.abs() {
                t
            } else {
                p + d
            }
        };
        for s in [-1, 1] {
            for mul in [1, 4, 12] {
                let d = mul * pitch * s;
                for q in [Pt(step(at.0, z.0, d), at.1), Pt(at.0, step(at.1, z.1, d))] {
                    let turn =
                        if at != prev.0 && direction(at.minus(prev.0)) != direction(q.minus(at)) {
                            b.d.line
                        } else {
                            0
                        };
                    push(q, l, at.taxicab(q) + turn);
                }
            }
            for t in [-1, 1] {
                push(at.plus(Pt(s * pitch, t * pitch)), l, 14 * pitch / 10);
            }
        }
        if !switched && at != a {
            let v = b.via(at, None);
            if b.validate(&v).is_ok() && w.drill(k, &v) {
                for &j in &layers {
                    if l != j {
                        push(at, j, 6 * pitch);
                    }
                }
            }
        }
    }
    None
}

pub(super) fn repair(
    b: &Board,
    k: &str,
    runs: &[Run],
    fans: &Map<usize, Run>,
    m: &mut Meter,
    last: bool,
) -> Res<Option<Run>> {
    let ids = &b.nets[k];
    if b.plane(k).is_some()
        || ids.iter().any(|i| !fans.contains_key(i))
        || runs.iter().any(|r| r.net == k)
    {
        return Ok(None);
    }
    let mut w = build(b, runs, fans)?;
    let mut route = Run {
        net: k.into(),
        ..Run::default()
    };
    let mut unvisited = vec![];
    for i in ids {
        let fan = &fans[i];
        let tip = if let Some(v) = fan.vias.last() {
            v.at
        } else if b.pins[*i].land.as_ref().is_some_and(|a| a.pth_um.is_some()) {
            b.pins[*i].at
        } else {
            return Ok(None);
        };
        merge(&mut route, fan.clone());
        unvisited.push(tip);
    }
    let mut tree = vec![unvisited.remove(0)];
    while !unvisited.is_empty() {
        let mut edge = (i64::MAX, 0, 0);
        for (i, &a) in tree.iter().enumerate() {
            for (j, &z) in unvisited.iter().enumerate() {
                edge = edge.min((a.d2(z), i, j));
            }
        }
        let pt = unvisited.remove(edge.2);
        let reserve = if last { 0 } else { m.left(k) / 3 };
        let half = (m.left(k) + reserve) / 2;
        let Some(extra) = connect(&w, k, pt, tree[edge.1], m, half)
            .or_else(|| connect(&w, k, tree[edge.1], pt, m, reserve))
        else {
            return Ok(None);
        };
        w.insert(&extra)?;
        merge(&mut route, extra);
        tree.push(pt);
    }
    Ok(Some(route))
}
