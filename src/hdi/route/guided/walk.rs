use super::*;
type State = (Pt, usize, u8);
const STEPS: [Pt; 8] = [
    Pt(1, 0),
    Pt(-1, 0),
    Pt(0, 1),
    Pt(0, -1),
    Pt(1, 1),
    Pt(1, -1),
    Pt(-1, 1),
    Pt(-1, -1),
];
fn legal_layers(b: &Board, p: &Pin, tap: Option<&Via>) -> Vec<usize> {
    if let Some(v) = tap {
        v.layers().filter(|l| !b.d.planes.contains_key(l)).collect()
    } else {
        vec![p.l]
    }
}
enum End<'a> {
    Land(&'a Pin, Option<&'a Via>),
    Rail(usize),
    Free,
}
fn trace(parent: &HashMap<State, State>, mut cur: State, b: &Board, k: &str, _p: &Pin) -> Run {
    let mut run = Run {
        net: k.into(),
        ..Default::default()
    };
    let mut end = cur.0;
    loop {
        let x = parent[&cur];
        if cur.2 != x.2 || x == cur {
            segment(&mut run, end, x.0, cur.1);
            end = x.0
        }
        if x == cur {
            break;
        }
        if x.1 != cur.1 {
            let o = cur.1.min(x.1);
            let u = cur.1.max(x.1);
            let laser = b.proc.buildup > 0 && u == o + 1 && (o == 1 || u == b.n());
            let mut v = b.via(cur.0, laser.then_some(if o == 1 { 1 } else { b.n() }));
            v.vip = laser && b.nets[k].iter().any(|&i| b.pins[i].at == cur.0);
            run.vias.push(v)
        }
        cur = x
    }
    run
}
struct Walk<'a> {
    k: &'a str,
    p: &'a Pin,
    tap: Option<&'a Via>,
    target: End<'a>,
}
impl Walk<'_> {
    fn attempt(&self, w: &World, a: &mut Atlas, stage: usize, stop: usize) -> Option<Run> {
        let b = w.b;
        let g = b.d.grid;
        let n = b.n();
        let k = self.k;
        let p = self.p;
        let root = self.tap.map_or(p.at, |v| v.at);
        let (dest, allowed) = match self.target {
            End::Land(t, tap) => (tap.map_or(t.at, |v| v.at), legal_layers(b, t, tap)),
            End::Rail(l) => (p.at, vec![l]),
            End::Free => (p.at, vec![]),
        };
        let choices = legal_layers(b, p, self.tap);
        let sector = sides(b, p);
        let h = |q: Pt, l: usize| -> i64 {
            i64::from(match self.target {
                End::Land(..) => distance(q, dest) + if allowed.contains(&l) { 0 } else { 4500 },
                End::Rail(_) => 0,
                End::Free => sector
                    .iter()
                    .map(|(s, d)| (*s + 500 - dot(q.minus(p.at), *d)).max(0) * 10)
                    .min()
                    .unwrap_or(0),
            })
        };
        let allowance = match stage {
            0 => a.pitch,
            1 => 4 * a.pitch,
            _ => 1000000,
        };
        let lo = Pt(
            dest.0.min(root.0) - allowance,
            dest.1.min(root.1) - allowance,
        );
        let hi = Pt(
            dest.0.max(root.0) + allowance,
            dest.1.max(root.1) + allowance,
        );
        let mut layers = floor(b);
        layers.sort_by_key(|&l| {
            a.price(l, root) + a.price(l, dest) + if allowed.contains(&l) { 0 } else { 40 }
        });
        let mut heap = BinaryHeap::new();
        let mut best: HashMap<State, i64> = HashMap::new();
        let mut parent = HashMap::new();
        let mut push = |heap: &mut BinaryHeap<_>, x: State, prev: State, c: i64| {
            if best.get(&x).is_some_and(|&v| v <= c) {
                return;
            }
            best.insert(x, c);
            heap.push(Reverse((
                c + h(x.0, x.1) * if stage == 0 { 18 } else { 13 } / 10,
                c,
                x,
                prev,
            )))
        };
        for &l in &choices {
            let start = (root, l, 9);
            push(&mut heap, start, start, i64::from(a.price(l, root)))
        }
        let mut tried = Set::new();
        let mut via_cache = HashMap::new();
        let mut via_expanded = Set::new();
        while let Some(Reverse((_, cost, state @ (q, l, incoming), prev))) = heap.pop() {
            if parent.contains_key(&state) {
                continue;
            }
            if a.allow <= stop || !a.step(k, l, q) {
                break;
            }
            parent.insert(state, prev);
            let (end, reach) = match self.target {
                End::Land(t, tap) => (tap.map_or(t.at, |v| v.at), allowed.contains(&l)),
                End::Rail(z) => (q, l == z),
                End::Free => {
                    if tried.insert((l, q))
                        && sector
                            .iter()
                            .any(|(s, d)| dot(q.minus(p.at), *d) >= s + 300)
                    {
                        let mut r = trace(&parent, state, b, k, p);
                        let dir = sector
                            .iter()
                            .min_by_key(|(s, d)| *s - dot(q.minus(p.at), *d))
                            .unwrap()
                            .1;
                        if terminal(a, w, k, q, l, dir, &mut r) {
                            return Some(r);
                        }
                    }
                    (q, false)
                }
            };
            if reach && q.0.abs_diff(end.0) <= g as u32 && q.1.abs_diff(end.1) <= g as u32 {
                let mut r = trace(&parent, state, b, k, p);
                let mid = Pt(end.0, q.1);
                if a.clear(w, k, q, mid, l) && a.clear(w, k, mid, end, l) {
                    segment(&mut r, q, mid, l);
                    segment(&mut r, mid, end, l);
                    return Some(r);
                }
            }
            for (i, &v) in STEPS.iter().enumerate() {
                let z = q.plus(scale(v, g));
                if z.0 < lo.0 || z.1 < lo.1 || z.0 > hi.0 || z.1 > hi.1 {
                    continue;
                }
                if incoming < 8 && incoming == ((i as u8) ^ 1) && i < 4 {
                    continue;
                }
                let next = (z, l, i as u8);
                if parent.contains_key(&next) || !a.clear(w, k, q, z, l) {
                    continue;
                }
                let turn = if incoming < 8 && incoming != i as u8 {
                    g * 4
                } else {
                    0
                };
                let penalty = (a.price(l, z) / 20).min(g * 3);
                push(
                    &mut heap,
                    next,
                    state,
                    cost + i64::from(g * if i < 4 { 10 } else { 14 } + turn + penalty),
                )
            }
            if incoming == 8 || !via_expanded.insert((q, l)) {
                continue;
            }
            if stage == 0
                && !matches!(self.target, End::Rail(_))
                && choices.contains(&l)
                && allowed.contains(&l)
            {
                continue;
            }
            if stage < 2
                && !matches!(self.target, End::Rail(_))
                && incoming != 9
                && ((q.0 / g + q.1 / g) & 1 != 0)
            {
                continue;
            }
            if let End::Rail(goal) = self.target {
                let laser = b.proc.buildup > 0 && l.abs_diff(goal) == 1 && (l == 1 || l == n);
                let mut v = b.via(q, laser.then_some(l));
                v.vip = laser && b.nets[k].iter().any(|&i| b.pins[i].at == q);
                if b.validate(&v).is_ok() && w.drill(k, &v) {
                    let mut r = trace(&parent, state, b, k, p);
                    r.vias.push(v);
                    return Some(r);
                }
            }
            let quota = match stage {
                0 => 2,
                1 => 4,
                _ => n,
            };
            for to in layers
                .iter()
                .copied()
                .take(quota)
                .chain(allowed.iter().copied())
            {
                if matches!(self.target,End::Rail(h) if h==to)
                    || to == l
                    || parent.contains_key(&(q, to, 8))
                {
                    continue;
                }
                let min = l.min(to);
                let max = l.max(to);
                let laser = b.proc.buildup > 0 && max == min + 1 && (min == 1 || max == n);
                let side = laser.then_some(if min == 1 { 1 } else { n });
                if !*via_cache.entry((q, side)).or_insert_with(|| {
                    let mut v = b.via(q, side);
                    v.vip = laser && b.nets[k].iter().any(|&i| b.pins[i].at == q);
                    b.validate(&v).is_ok() && w.drill(k, &v)
                }) {
                    continue;
                }
                push(
                    &mut heap,
                    (q, to, 8),
                    state,
                    cost + if laser { 3400 } else { 6700 } + i64::from(a.price(to, q)),
                );
            }
        }
        None
    }
    fn route(&self, w: &World, a: &mut Atlas) -> Res<Run> {
        let budget = a.allow;
        for (i, reserve) in [budget * 8 / 10, budget / 2, 0].into_iter().enumerate() {
            if let Some(r) = self.attempt(w, a, i, reserve) {
                return Ok(r);
            }
        }
        Err(if a.allow == 0 || a.cut {
            "budget"
        } else {
            "search_exhausted"
        }
        .to_string()
            + " "
            + &self.p.id)
    }
}
pub(super) fn one(w: &mut World, k: &str, a: &mut Atlas, fans: &Map<usize, Run>) -> Res<Run> {
    let b = w.b;
    let ids = &b.nets[k];
    let mut run = Run {
        net: k.into(),
        ..Default::default()
    };
    let mut cost = usize::MAX;
    let mut remaining = ids.clone();
    let mut tree = vec![];
    let tap = |i: &usize| fans.get(i).and_then(|f| f.vias.last());
    for &i in ids {
        if let Some(r) = fans.get(&i) {
            run.lines.extend(&r.lines);
            run.vias.extend(r.vias.clone())
        }
    }
    if b.plane(k).is_none() {
        tree.push(remaining.remove(0))
    }
    while !remaining.is_empty() || b.d.probes.contains(k) && run.probe.is_none() {
        let (i, goal) = if remaining.is_empty() {
            (ids[0], End::Free)
        } else if let Some(l) = b.plane(k) {
            let i = remaining.remove(0);
            if tap(&i).is_some_and(|v| v.layers().contains(&l)) {
                continue;
            }
            (i, End::Rail(l))
        } else {
            let (mut ix, mut src) = (0, tree[0]);
            let mut best = i32::MAX;
            for &i in &tree {
                for (j, &z) in remaining.iter().enumerate() {
                    let d = b.pins[i].at.taxicab(b.pins[z].at);
                    if d < best {
                        best = d;
                        ix = j;
                        src = i
                    }
                }
            }
            let to = remaining.remove(ix);
            tree.push(to);
            if tap(&src).is_some() && tap(&to).is_none() && b.pins[to].array {
                (to, End::Land(&b.pins[src], tap(&src)))
            } else {
                (src, End::Land(&b.pins[to], tap(&to)))
            }
        };
        let p = &b.pins[i];
        if a.allow == 0 || cost == a.allow {
            return Err(format!("budget {}", p.id));
        }
        cost = a.allow;
        let fast = match goal {
            End::Rail(l) => link::plane(w, k, p, tap(&i), l, a).or_else(|| {
                if a.link && tap(&i).is_none() {
                    let prior = &ids[..ids.len() - remaining.len() - 1];
                    pair::link::share_plane(w, p, prior, |pt| a.step(k, p.l, pt))
                } else {
                    None
                }
            }),
            End::Land(t, u) if !a.flat => link::search(w, k, (p, tap(&i)), (t, u), a),
            End::Free if !a.flat => corridor(w, k, p, tap(&i), a),
            _ => None,
        };
        let step = if let Some(r) = fast {
            r
        } else {
            Walk {
                k,
                p,
                tap: tap(&i),
                target: goal,
            }
            .route(w, a)?
        };
        w.insert(&step)?;
        run.lines.extend(step.lines);
        run.vias.extend(step.vias);
        run.probe = run.probe.or(step.probe)
    }
    Ok(run)
}
