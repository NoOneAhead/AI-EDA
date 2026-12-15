//! Sparse visibility graph. Fan access, trunk lane, landing and face change
//! are priced together before falling back to fine search.
use super::*;
struct Access {
    pt: Pt,
    stub: Run,
    layers: Vec<usize>,
}
fn access(w: &World, k: &str, p: &Pin, tap: Option<&Via>, long: bool) -> Vec<Access> {
    let b = w.b;
    let empty = || Run {
        net: k.into(),
        ..Default::default()
    };
    let mut out = vec![Access {
        pt: tap.map_or(p.at, |v| v.at),
        stub: empty(),
        layers: tap.map_or_else(|| vec![p.l], |v| v.layers().collect()),
    }];
    if p.array && b.proc.buildup > 0 && tap.is_none_or(|v| v.at == p.at) {
        let l = if p.l == 1 { 2 } else { b.n() - 1 };
        let mut base = empty();
        if tap.is_none() {
            let v = b.via(p.at, Some(p.l));
            if w.drill(k, &v) && b.validate(&v).is_ok() {
                base.vias.push(v)
            }
        }
        if tap.is_some() || !base.vias.is_empty() {
            for (depth, d) in sides(b, p) {
                let u = d.rotate(90);
                let mut found = false;
                for off in [0, 250, -250] {
                    let mid = p.at.plus(scale(u, off));
                    if !w.clear(k, Shape::stroke(p.at, mid, b.d.line), l) {
                        continue;
                    }
                    for extra in [250, 750, 1250, 1750] {
                        let x = mid.plus(scale(d, depth + extra));
                        if !w.clear(k, Shape::stroke(mid, x, b.d.line), l) {
                            break;
                        }
                        let v = b.via(x, None);
                        if b.validate(&v).is_err() || !w.drill(k, &v) {
                            continue;
                        }
                        let mut stub = base.clone();
                        stub.vias.push(v);
                        segment(&mut stub, p.at, mid, l);
                        segment(&mut stub, mid, x, l);
                        out.push(Access {
                            pt: x,
                            stub,
                            layers: floor(b),
                        });
                        found = true;
                        break;
                    }
                    if found {
                        break;
                    }
                }
            }
        }
    }
    if tap.is_some() {
        return out;
    }
    let sz = p.land.as_ref().unwrap().mask;
    for d in [Pt(1, 0), Pt(-1, 0), Pt(0, -1), Pt(0, 1)] {
        let r = if d.0 == 0 { sz.1 } else { sz.0 };
        let anti = b.via(p.at, None).anti;
        let steps = [350, 650, 650 + anti / 2, 650 + anti, 650 + 2 * anti];
        for &pad in &steps[..if long { steps.len() } else { 2 }] {
            let x = p.at.plus(scale(d, r / 2 + pad));
            let v = b.via(x, None);
            if b.validate(&v).is_ok()
                && w.drill(k, &v)
                && w.clear(k, Shape::stroke(p.at, x, b.d.line), p.l)
            {
                let mut stub = empty();
                stub.vias.push(v);
                segment(&mut stub, p.at, x, p.l);
                out.push(Access {
                    pt: x,
                    stub,
                    layers: floor(b),
                });
                break;
            }
        }
    }
    out
}
pub(super) fn search(
    w: &World,
    k: &str,
    s: (&Pin, Option<&Via>),
    t: (&Pin, Option<&Via>),
    a: &mut Atlas,
) -> Option<Run> {
    let b = w.b;
    let start = access(w, k, s.0, s.1, a.link);
    let end = access(w, k, t.0, t.1, a.link);
    let mut options = vec![];
    for (i, x) in start.iter().enumerate() {
        for (j, y) in end.iter().enumerate() {
            for &l in &x.layers {
                if b.d.planes.contains_key(&l) || !y.layers.contains(&l) {
                    continue;
                }
                let score = (x.stub.vias.len() + y.stub.vias.len()) as i32 * 3000
                    + x.pt.taxicab(y.pt)
                    + a.price(l, x.pt)
                    + a.price(l, y.pt);
                options.push((score, l, i, j))
            }
        }
    }
    options.sort();
    let stop = a.allow - a.allow / 4;
    let shift = |p: &Pin, x: Pt| p.at.0.abs_diff(x.0).max(p.at.1.abs_diff(x.1)) as i32;
    for (_, l, i, j) in options {
        let x = start[i].pt;
        let y = end[j].pt;
        let mut step = [shift(s.0, x), shift(t.0, y)];
        step.sort();
        let lane = if step[1] > 0 && step[1] <= 600 {
            step[1]
        } else {
            400
        };
        for mirror in [false, true] {
            let perm = |v: Pt| if mirror { Pt(v.1, v.0) } else { v };
            let u = perm(x);
            let v = perm(y);
            let detour = (b.via(x, None).anti + b.proc.min_line).max(2 * lane);
            let choices = [0, lane, -lane, detour, -detour, detour * 2, -detour * 2];
            let offsets = &choices[..if a.link { choices.len() } else { 3 }];
            for &bias in offsets {
                for &exit in offsets {
                    let p = perm(Pt(u.0 + bias, u.1));
                    let q = perm(Pt(u.0 + bias, v.1 + exit));
                    let z = perm(Pt(v.0, v.1 + exit));
                    if a.allow <= stop || !a.step(k, l, q) {
                        return None;
                    }
                    let mut r = start[i].stub.clone();
                    let tail = &end[j].stub;
                    if r.vias
                        .iter()
                        .any(|v| tail.vias.iter().any(|u| !b.compatible(v, u)))
                    {
                        continue;
                    }
                    let path = [x, p, q, z, y];
                    if !path
                        .windows(2)
                        .all(|u| u[0] == u[1] || a.clear(w, k, u[0], u[1], l))
                    {
                        continue;
                    }
                    for pair in path.windows(2) {
                        segment(&mut r, pair[0], pair[1], l)
                    }
                    r.lines.extend(&tail.lines);
                    r.vias.extend(tail.vias.clone());
                    return Some(r);
                }
            }
        }
    }
    None
}

pub(super) fn plane(
    w: &World,
    k: &str,
    p: &Pin,
    tap: Option<&Via>,
    l: usize,
    a: &mut Atlas,
) -> Option<Run> {
    let mut choices = access(w, k, p, tap, false);
    if a.link && k == w.b.d.ground && tap.is_none() {
        // Prefer an escape parallel to the row of taps on the same package.
        // An axial ground stub would occupy the centre of the arriving pair.
        fn owner(q: &Pin) -> Option<&str> {
            q.id.rsplit_once('.').map(|v| v.0)
        }
        let id = owner(p);
        for c in &w.b.d.coupled {
            if c.transitions != Some(2) || c.via_pitch_um.is_none() || c.max_stub_um.is_none() {
                continue;
            }
            let [Some(a), Some(z)] = c.nets.each_ref().map(|n| {
                w.b.nets[n].iter().map(|&i| &w.b.pins[i]).find(|pin| {
                    pin.l == p.l
                        && !c.pins.iter().flatten().any(|s| s == &pin.id)
                        && owner(pin) == id
                })
            }) else {
                continue;
            };
            let row = unit(a.at.minus(z.at));
            if row.taxicab(Pt(0, 0)) == 1
                && dot(a.at.minus(p.at), row) == dot(p.at.minus(z.at), row)
            {
                choices.sort_by_key(|x| dot(x.pt.minus(p.at), row) == 0 && x.pt != p.at);
                break;
            }
        }
    }
    for x in choices {
        if !a.step(k, l, x.pt) {
            return None;
        }
        if x.stub.vias.iter().any(|v| v.layers().contains(&l)) {
            return Some(x.stub);
        }
    }
    None
}

// Allocate paired chip exits before long trunks can steal access to the second
// array. Try rays on the package face and half-pitch channels on capture copper.
pub(super) fn breakout(b: &Board, fans: &mut Map<usize, Run>) -> Res<()> {
    if b.proc.buildup == 0
        || b.bodies
            .iter()
            .filter(|(s, l)| {
                b.pins
                    .iter()
                    .any(|p| p.array && p.l == *l && s.touches(p.shape()))
            })
            .count()
            < 2
    {
        return Ok(());
    }
    let mut ids: Vec<_> = b
        .pins
        .iter()
        .enumerate()
        .filter_map(|(i, p)| {
            (p.array
                && !p.net.is_empty()
                && !b.d.probes.contains(&p.net)
                && !b.d.coupled.iter().any(|c| c.nets.contains(&p.net)))
            .then_some(i)
        })
        .collect();
    ids.sort_by_key(|&i| Reverse(depth(b, &b.pins[i])));
    let mut w = build(b, &[], fans)?;
    for i in ids {
        let p = &b.pins[i];
        let k = &p.net;
        let inner = fans.contains_key(&i);
        let l = if inner {
            if p.l == 1 { 2 } else { b.n() - 1 }
        } else {
            p.l
        };
        if b.d.planes.contains_key(&l) {
            continue;
        }
        let half = b
            .pins
            .iter()
            .filter(|q| q.l == p.l && q.at != p.at && q.array)
            .map(|q| p.at.taxicab(q.at) / 2)
            .min()
            .unwrap_or(0);
        let mut candidates = vec![];
        for (length, d) in sides(b, p) {
            let t = if inner {
                p.at
            } else {
                p.at.plus(scale(d, 350))
            };
            if !w.clear(k, Shape::stroke(p.at, t, b.d.line), l) {
                continue;
            }
            for off in [0, half, -half, 350, -350, 500, -500] {
                let x = t.plus(scale(d.rotate(90), off));
                if t != x && !w.clear(k, Shape::stroke(t, x, b.d.line), l) {
                    continue;
                }
                for j in 0..9 {
                    let z = x.plus(scale(d, length + if inner { 1050 } else { 100 } + j * 350));
                    if !w.clear(k, Shape::stroke(x, z, b.d.line), l) {
                        break;
                    }
                    let v = b.via(z, None);
                    if b.validate(&v).is_err() || !w.drill(k, &v) {
                        continue;
                    }
                    let mut tail = Run {
                        net: k.clone(),
                        ..Default::default()
                    };
                    segment(&mut tail, p.at, t, l);
                    segment(&mut tail, t, x, l);
                    segment(&mut tail, x, z, l);
                    tail.vias.push(v);
                    candidates.push((length + off.abs() + j * 350, tail));
                    break;
                }
            }
        }
        if let Some((_, r)) = candidates.into_iter().min_by_key(|v| v.0) {
            w.insert(&r)?;
            let f = fans.entry(i).or_insert_with(|| Run {
                net: k.clone(),
                ..Default::default()
            });
            f.lines.extend(r.lines);
            f.vias.extend(r.vias);
        } else if !inner {
            let v = b.via(p.at, Some(p.l));
            if w.drill(k, &v) && b.validate(&v).is_ok() {
                let tip = Run {
                    net: k.clone(),
                    vias: vec![v],
                    ..Default::default()
                };
                w.insert(&tip)?;
                fans.insert(i, tip);
            }
        }
    }
    Ok(())
}
