use super::*;
use std::{
    cmp::Reverse,
    collections::{BinaryHeap, HashMap},
};
mod endpoints;
pub(crate) use endpoints::power::audit as power_audit;
mod flow;
mod frame;
mod guided;
mod place;
mod plane_fanout;
pub(super) mod stitch;
type Node = (Pt, usize);
enum Goal<'a> {
    Plane(usize),
    Pin(&'a Pin),
    Probe,
}
fn distance(a: Pt, z: Pt) -> i32 {
    let Pt(x, y) = a.minus(z);
    let (x, y) = (x.abs(), y.abs());
    10 * x.max(y) + 4 * x.min(y)
}
#[derive(Default)]
struct Stats {
    expanded: usize,
    blocked: Map<usize, usize>,
    reused: usize,
    ripped: usize,
}
fn search(
    w: &World,
    k: &str,
    p: &Pin,
    tap: Option<&Via>,
    goal: Goal,
    stats: &mut Stats,
) -> Res<Run> {
    let b = w.b;
    let n = b.n();
    let g = b.d.grid;
    let start = (p.at.snap(g), p.l);
    let micro = b.proc.buildup > 0;
    let budget = if b.d.budget == 0 { 20000 } else { b.d.budget };
    let mut heap = BinaryHeap::new();
    let mut came: HashMap<Node, (i32, Node)> = HashMap::new();
    let mut best = HashMap::new();
    let mut count = 0;
    let mut push = |next: Node, parent: Node, cost: i32, heap: &mut BinaryHeap<_>| {
        if best.get(&next).is_some_and(|&v| v <= cost) {
            return;
        }
        best.insert(next, cost);
        let (at, l) = next;
        let h = match goal {
            Goal::Pin(t) => distance(at, t.at) + if t.l != l { 5000 } else { 0 },
            Goal::Plane(_) => 0,
            Goal::Probe => {
                let mut margin = 0;
                for (s, _) in &b.bodies {
                    let m = (at.0 - s.lo.0)
                        .min(s.hi.0 - at.0)
                        .min(at.1 - s.lo.1)
                        .min(s.hi.1 - at.1);
                    margin = margin.max(m + 500)
                }
                margin * 10 + if l == 1 || l == n { 0 } else { 4000 }
            }
        };
        heap.push(Reverse((cost + 13 * h / 10, cost, next, parent)))
    };
    if let Some(v) = tap {
        for l in v.layers() {
            if !b.d.planes.contains_key(&l) || matches!(goal,Goal::Plane(z) if z==l) {
                let state = (v.at, l);
                push(state, state, if l == p.l { 1800 } else { 0 }, &mut heap)
            }
        }
    } else {
        push(start, start, 0, &mut heap)
    }
    let mut result = Run {
        net: k.into(),
        ..Default::default()
    };
    let pth = b.via(p.at, None);
    let mech = b.validate(&pth).is_ok();
    let via_at = |at: Pt, l: usize, to: usize| {
        let laser = if micro && l.abs_diff(to) == 1 && (l.min(to) == 1 || l.max(to) == n) {
            Some(if l.min(to) == 1 { 1 } else { n })
        } else {
            None
        };
        let mut v = b.via(at, laser);
        v.vip = laser.is_some() && p.at == at;
        v
    };
    let mut finish = loop {
        let Some(Reverse((_, cost, node @ (at, l), parent))) = heap.pop() else {
            return Err(format!("search_exhausted {}", p.id));
        };
        if came.contains_key(&node) {
            continue;
        }
        came.insert(node, (cost, parent));
        count += 1;
        stats.expanded += 1;
        if count > budget {
            return Err(format!("budget {} L{l} {},{}", p.id, at.0, at.1));
        }
        match goal {
            Goal::Plane(z) if l == z => break node,
            Goal::Pin(t) if l == t.l && t.shape().touches(Shape::circle(at, b.d.line)) => {
                break node;
            }
            Goal::Probe
                if (l == 1 || l == n) && w.terminal(k, at, l) && {
                    let mut q = node;
                    let mut valid = true;
                    loop {
                        let a = came[&q].1;
                        if q == a {
                            break;
                        }
                        if a.1 != q.1 && q.0.d2(at) < 550 * 550 {
                            valid = false;
                            break;
                        }
                        q = a
                    }
                    valid
                } =>
            {
                result.probe = Some(node);
                break node;
            }
            _ => (),
        }
        for (dx, dy) in [
            (1, 0),
            (0, 1),
            (-1, 0),
            (0, -1),
            (1, 1),
            (1, -1),
            (-1, 1),
            (-1, -1),
        ] {
            let z = at.plus(Pt(g * dx, g * dy));
            let dst = (z, l);
            if came.contains_key(&dst) {
                continue;
            }
            let angle = if node != parent && parent.1 == l && parent.0.minus(at) != at.minus(z) {
                3 * g
            } else {
                0
            };
            let pref = if b.d.strategy == "channel" && ((dx == 0) == (l % 2 == 0)) {
                g * 2
            } else {
                0
            };
            let next = cost + g * if dx * dy == 0 { 10 } else { 14 } + angle + pref;
            if !w.clear(k, Shape::stroke(at, z, b.d.line), l) {
                *stats.blocked.entry(l).or_default() += 1;
                continue;
            }
            push(dst, node, next, &mut heap)
        }
        if node != parent && parent.1 != l {
            continue;
        }
        let mut ok = None;
        for to in 1..=n {
            if to == l
                || came.contains_key(&(at, to))
                || match goal {
                    Goal::Plane(z) => {
                        z != to && (b.d.planes.contains_key(&to) || !micro || l.abs_diff(to) != 1)
                    }
                    _ => b.d.planes.contains_key(&to),
                }
            {
                continue;
            }
            let v = via_at(at, l, to);
            let laser = v.drill == Drill::Laser;
            let valid = if laser {
                b.validate(&v).is_ok() && w.drill(k, &v)
            } else {
                *ok.get_or_insert_with(|| mech && w.drill(k, &v))
            };
            if valid {
                push(
                    (at, to),
                    node,
                    cost + if laser { 3100 } else { 6300 } + l.abs_diff(to) as i32 * 80,
                    &mut heap,
                )
            }
        }
    };
    while came[&finish].1 != finish {
        let (_, parent) = came[&finish];
        if parent.1 != finish.1 {
            result.vias.push(via_at(finish.0, parent.1, finish.1))
        } else if let Some((a, z, l)) = result.lines.last_mut()
            && *l == finish.1
            && *z == finish.0
            && Pt((z.0 - a.0).signum(), (z.1 - a.1).signum())
                == Pt((parent.0.0 - z.0).signum(), (parent.0.1 - z.1).signum())
        {
            *z = parent.0
        } else {
            result.lines.push((finish.0, parent.0, finish.1))
        }
        finish = parent
    }
    if tap.is_none() && p.at != start.0 && !p.shape().touches(Shape::circle(start.0, b.d.line)) {
        return Err("off_grid".into());
    }
    Ok(result)
}
// Solve an assignment on the interstices before any net can consume another
// ball's escape. For build-up boards the capture node can sit inside the land.
fn assign(
    i: usize,
    choices: &Map<usize, Vec<Pt>>,
    owner: &mut Map<Pt, usize>,
    seen: &mut Set<Pt>,
) -> bool {
    for &at in &choices[&i] {
        if !seen.insert(at) {
            continue;
        }
        if owner
            .get(&at)
            .copied()
            .is_none_or(|j| assign(j, choices, owner, seen))
        {
            owner.insert(at, i);
            return true;
        }
    }
    false
}
fn fanout(b: &Board, align: bool) -> Res<Map<usize, Run>> {
    fanout_around(b, align, &[], &Set::new(), None)
}
fn fanout_around(
    b: &Board,
    align: bool,
    fixed: &[Run],
    reserved: &Set<String>,
    mut charge: Option<&mut plane_fanout::Charge<'_>>,
) -> Res<Map<usize, Run>> {
    let mut w = replay(b, fixed)?;
    let mut result = Map::new();
    for (body, face) in &b.bodies {
        let ids: Vec<_> = b
            .pins
            .iter()
            .enumerate()
            .filter(|(_, p)| p.array && p.l == *face && body.touches(p.shape()))
            .map(|(i, _)| i)
            .collect();
        if ids.len() < 4 {
            continue;
        }
        let minx = ids.iter().map(|&i| b.pins[i].at.0).min().unwrap();
        let maxx = ids.iter().map(|&i| b.pins[i].at.0).max().unwrap();
        let miny = ids.iter().map(|&i| b.pins[i].at.1).min().unwrap();
        let maxy = ids.iter().map(|&i| b.pins[i].at.1).max().unwrap();
        let laser = b.proc.buildup > 0;
        let mut choices = Map::new();
        let pitch = |x: bool| {
            let levels = ids
                .iter()
                .map(|&i| if x { b.pins[i].at.0 } else { b.pins[i].at.1 })
                .collect::<Set<_>>()
                .into_iter()
                .collect::<Vec<_>>();
            let mut gaps = levels
                .windows(2)
                .map(|v| v[1] - v[0])
                .filter(|&v| v > 2 * b.d.grid)
                .collect::<Vec<_>>();
            gaps.sort();
            gaps.get(gaps.len() / 2).copied().unwrap_or(0)
        };
        let py = pitch(false);
        let px = pitch(true);
        let lattice = align
            && !laser
            && py > 0
            && py % 2 == 0
            && (py - px).abs() <= py / 8
            && ids.iter().all(|&i| {
                let p = b.pins[i].at;
                (p.1 - miny) % py == 0 && ((p.0 - minx + py / 2) % py - py / 2).abs() <= py / 8
            });
        for &i in &ids {
            let p = &b.pins[i];
            let Pt(x, y) = p.at;
            let ox = if lattice {
                minx + ((x - minx + py / 2) / py) * py
            } else {
                x
            };
            if p.net.is_empty()
                || reserved.contains(&p.net)
                || (reserved.is_empty()
                    && (ox == minx
                        || y == miny
                        || (ox - maxx).abs() <= if lattice { py / 8 } else { 0 }
                        || y == maxy))
            {
                continue;
            }
            let mut c = Vec::new();
            let h = ids
                .iter()
                .map(|&j| b.pins[j].at)
                .filter(|u| *u != p.at && (u.0 == x || u.1 == y))
                .map(|u| u.taxicab(p.at) / 2)
                .min()
                .unwrap_or(0);
            let h = if lattice { py / 2 } else { h };
            if laser {
                c.push(p.at)
            } else if h > 0 {
                for dx in [-h, h] {
                    for dy in [-h, h] {
                        let z = Pt(ox, y).plus(Pt(dx, dy));
                        if w.clear(&p.net, Shape::stroke(Pt(ox, y), z, b.d.line), p.l) {
                            c.push(z)
                        }
                    }
                }
                let center = Pt((minx + maxx) / 2, (miny + maxy) / 2);
                c.sort_by_key(|z| z.d2(center))
            }
            c.retain(|&z| {
                let v = b.via(z, laser.then_some(*face));
                b.validate(&v).is_ok() && w.drill(&p.net, &v)
            });
            choices.insert(i, c);
        }
        let mut owner = Map::new();
        for &i in choices.keys() {
            assign(i, &choices, &mut owner, &mut Set::new());
        }
        for (at, i) in owner {
            let p = &b.pins[i];
            let r = Run {
                width_um: Map::new(),
                net: p.net.clone(),
                lines: if at == p.at {
                    vec![]
                } else {
                    let center = Pt(
                        if lattice {
                            minx + ((p.at.0 - minx + py / 2) / py) * py
                        } else {
                            p.at.0
                        },
                        p.at.1,
                    );
                    if center == p.at {
                        vec![(p.at, at, *face)]
                    } else {
                        vec![(p.at, center, *face), (center, at, *face)]
                    }
                },
                vias: vec![b.via(at, laser.then_some(*face))],
                probe: None,
            };
            if w.insert(&r).is_ok() {
                result.insert(i, r);
            } else {
                w = replay(b, fixed)?;
                for f in result.values() {
                    w.insert(f)?
                }
            }
        }
        // Existing unique assignment gets first refusal. Revalidate the whole
        // replacement in a fresh World before committing any of it.
        if lattice
            && px == py
            && let Some(pay) = charge.as_deref_mut()
            && choices.keys().any(|i| !result.contains_key(i))
            && let Some(plan) = plane_fanout::recover(b, &choices, py / 2, pay)
        {
            let mut trial = replay(b, fixed)?;
            if result
                .iter()
                .filter(|(i, _)| !choices.contains_key(*i))
                .all(|(_, r)| trial.insert(r).is_ok())
                && plan.values().all(|r| trial.insert(r).is_ok())
            {
                result.extend(plan);
                w = trial;
            }
        }
    }
    Ok(result)
}
fn build<'a>(b: &'a Board, runs: &[Run], fans: &Map<usize, Run>) -> Res<World<'a>> {
    let mut w = replay(b, runs)?;
    for r in fans.values() {
        if !runs.iter().any(|a| a.net == r.net) {
            w.insert(r)?
        }
    }
    Ok(w)
}

fn one(w: &mut World, k: &str, stats: &mut Stats, fans: &Map<usize, Run>) -> Res<Run> {
    let b = w.b;
    let points = &b.nets[k];
    let p = points[0];
    let mut run = Run {
        net: k.into(),
        ..Default::default()
    };
    for &i in points {
        if let Some(f) = fans.get(&i) {
            run.lines.extend(&f.lines);
            run.vias.extend(f.vias.clone())
        }
    }
    let mut path = |i: usize, goal: Goal| -> Res<()> {
        let a = search(
            w,
            k,
            &b.pins[i],
            fans.get(&i).map(|f| &f.vias[0]),
            goal,
            stats,
        )?;
        w.insert(&a)?;
        run.lines.extend(a.lines);
        run.vias.extend(a.vias);
        run.probe = run.probe.or(a.probe);
        Ok(())
    };
    if let Some(l) = b.plane(k) {
        for &i in points {
            path(i, Goal::Plane(l))?
        }
    } else {
        for &i in &points[1..] {
            path(p, Goal::Pin(&b.pins[i]))?
        }
    }
    if b.d.probes.contains(k) {
        path(p, Goal::Probe)?
    }
    Ok(run)
}
pub(super) fn replay<'a>(b: &'a Board, runs: &[Run]) -> Res<World<'a>> {
    let mut w = World::new(b)?;
    for r in runs {
        w.insert(r)?
    }
    Ok(w)
}
struct Solution {
    diagnostic: Value,
    runs: Vec<Run>,
    stats: Stats,
    errors: Map<String, String>,
    open: Vec<String>,
    us: u128,
}
// Explicit v22 replay and controlled comparisons of its local repair gate.
fn legacy(
    b: &Board,
    seed: &[Run],
    dirty: &Set<String>,
    max_open: usize,
    repair_ceiling: usize,
) -> Res<Solution> {
    let clock = Instant::now();
    let mut stats = Stats::default();
    let mut order: Vec<_> = b.nets.keys().cloned().collect();
    order.sort_by_key(|k| {
        let v = &b.nets[k];
        let pin = &b.pins[v[0]];
        let r = b
            .bodies
            .iter()
            .filter(|(s, l)| *l == pin.l && s.touches(pin.shape()))
            .map(|(s, _)| {
                (pin.at.0 - s.lo.0)
                    .min(s.hi.0 - pin.at.0)
                    .min(pin.at.1 - s.lo.1)
                    .min(s.hi.1 - pin.at.1)
            })
            .max()
            .unwrap_or(0);
        let pair = b.d.pairs.iter().position(|(a, z, _)| a == k || z == k);
        (
            if b.plane(k).is_some() {
                0
            } else if pair.is_some() {
                1
            } else if v.len() > 1 {
                2
            } else {
                3
            },
            pair,
            if b.d.strategy == "peripheral" { r } else { -r },
        )
    });
    let fans = if seed.is_empty() {
        fanout(b, false)?
    } else {
        Map::new()
    };
    let mut w = build(b, &[], &fans)?;
    let mut runs = vec![];
    for r in seed {
        if dirty.contains(&r.net)
            || !b.nets.contains_key(&r.net)
            || runs.iter().any(|z: &Run| z.net == r.net)
        {
            continue;
        }
        if b.d.probes.contains(&r.net) == r.probe.is_some() && w.insert(r).is_ok() {
            runs.push(r.clone());
            stats.reused += 1
        } else {
            w = build(b, &runs, &fans)?
        }
    }
    let mut errors = Map::new();
    for k in &order {
        if runs.iter().any(|r| r.net == *k) {
            continue;
        }
        match one(&mut w, k, &mut stats, &fans) {
            Ok(r) => {
                runs.push(r);
                crate::hdi::preview::routing(b, &runs, false);
            }
            Err(e) => {
                errors.insert(k.clone(), e);
                w = build(b, &runs, &fans)?
            }
        }
    }
    // Transactional local rip-up. Recheck the entire candidate, including retained copper.
    let mut open = b.verify(&runs)?;
    if !open.is_empty() && open.len() <= max_open {
        'repair: for k in open.clone() {
            if !open.contains(&k) || b.d.locked.contains(&k) {
                continue;
            }
            let p = b.pins[b.nets[&k][0]].at;
            let mut nearby: Vec<_> = runs
                .iter()
                .filter(|r| r.net != k && b.plane(&r.net).is_none() && !b.d.locked.contains(&r.net))
                .map(|r| (p.d2(b.pins[b.nets[&r.net][0]].at), r.net.clone()))
                .collect();
            nearby.sort();
            for limit in [2, 6, 12] {
                let mut removed = vec![k.clone()];
                removed.extend(nearby.iter().take(limit).map(|x| x.1.clone()));
                let mut other: Vec<_> = runs
                    .iter()
                    .filter(|r| !removed.contains(&r.net))
                    .cloned()
                    .collect();
                let mut alt = build(b, &other, &fans)?;
                for net in removed {
                    // A bounded comparison reserves one full probe search.
                    // Interrupting here discards only this unverified trial.
                    if repair_ceiling.saturating_sub(stats.expanded) <= b.d.budget {
                        break 'repair;
                    }
                    if let Ok(r) = one(&mut alt, &net, &mut stats, &fans) {
                        other.push(r)
                    } else {
                        alt = build(b, &other, &fans)?
                    }
                }
                let bad = b.verify(&other)?;
                if bad.len() < open.len() {
                    stats.ripped += 1;
                    runs = other;
                    open = bad;
                    break;
                }
            }
        }
    }
    Ok(Solution {
        diagnostic: Value::Null,
        runs,
        stats,
        errors,
        open,
        us: clock.elapsed().as_micros(),
    })
}

impl Solution {
    fn metric(&self, b: &Board) -> Value {
        let v = self.runs.iter().flat_map(|r| &r.vias).count();
        let micro = self
            .runs
            .iter()
            .flat_map(|r| &r.vias)
            .filter(|v| v.drill == Drill::Laser)
            .count();
        let mut len = vec![0_i64; b.n()];
        for r in &self.runs {
            for &(a, z, l) in &r.lines {
                len[l - 1] += (a.d2(z) as f64).sqrt().round() as i64
            }
        }
        let risk = physics::risk(b, &self.runs);
        let all = b
            .pins
            .iter()
            .filter(|p| p.array && !p.net.is_empty())
            .collect::<Vec<_>>();
        let escaped = all.iter().filter(|p| !self.open.contains(&p.net)).count();
        json!({"ok":self.open.is_empty(),"return_risk":risk,"stack":b.n(),"process":b.d.process,"strategy":b.d.strategy,"key":b.key,"nets":b.nets.len(),"connected":b.nets.len()-self.open.len(),"open":self.open.iter().take(8).collect::<Vec<_>>(),"balls":all.len(),"escaped_confirmed":escaped,"via":v,"laser":micro,"length_um":len.iter().sum::<i64>(),"layer_um":len,"blocked_moves":self.stats.blocked,"expanded":self.stats.expanded,"retained":self.stats.reused,"rip_wins":self.stats.ripped,"search_us":self.us,"failure":self.open.first().and_then(|k|self.errors.get(k)),"erc":true,"geometry_drc":true,"qualified":false,"measured":false})
    }
}
type StackOption = (String, Vec<i32>, Vec<i32>, Map<usize, String>);
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Variant {
    strategy: String,
    #[serde(default)]
    place: Map<String, (Pt, i32)>,
    #[serde(default)]
    stack: Option<StackOption>,
}
pub(super) fn execute(q: &Value, b: Board, lib: &Value, out: Option<&Path>) -> V {
    let mode = q["solver"].as_str().unwrap_or("adaptive");
    require(
        matches!(
            mode,
            "power"
                | "bridge"
                | "mixed"
                | "bus"
                | "frame"
                | "adaptive"
                | "v22"
                | "endpoints"
                | "endpoints_v34"
        ) || guided::MODE.contains(&mode),
        "solver",
    )?;
    require(
        (mode == "power") == b.d.rules.power.is_some(),
        "use solver=power for declared power widths",
    )?;
    let engine = |b: &Board, r: &[Run], d: &Set<String>| {
        if mode == "bridge" {
            require(r.is_empty() && d.is_empty(), "bridge needs clean copper")?;
            return stitch::bridge::solve(b, q);
        }
        if mode == "power" {
            require(q["op"] == "solve", "power requires solve")?;
            return endpoints::power::solve(b, q);
        }
        // Start with the pads and component-owned holes. An all-plane
        // connection can be complete before any routing is necessary.
        if mode == "adaptive"
            && q["op"] == "solve"
            && r.is_empty()
            && b.d.locked.is_empty()
            && b.d.probes.is_empty()
            && b.d.coupled.is_empty()
            && !b.fixed_barrels().is_empty()
            && b.nets.keys().all(|net| b.plane(net).is_some())
        {
            let clock = Instant::now();
            let runs = b
                .nets
                .keys()
                .map(|k| Run {
                    net: k.clone(),
                    ..Run::default()
                })
                .collect::<Vec<_>>();
            let open = b.verify(&runs)?;
            if open.is_empty() {
                return Ok(Solution {
                    runs,
                    open,
                    stats: Stats::default(),
                    errors: Map::new(),
                    diagnostic: json!({"method":"component_contacts","holes":b.fixed_barrels().len()}),
                    us: clock.elapsed().as_micros(),
                });
            }
        }
        if matches!(mode, "bus" | "mixed") {
            require(q["op"] == "solve", "bus requires solve")?;
            return endpoints::bus::solve(b, q);
        }
        if mode == "frame" {
            return frame::solve(b, lib, q);
        }
        if matches!(mode, "endpoints" | "endpoints_v34") {
            return endpoints::solve(
                b,
                r,
                d,
                q["board_limit"].as_u64().map(|v| v as usize),
                mode == "endpoints",
            );
        }
        if mode == "adaptive"
            && r.is_empty()
            && let Some(v) = flow::solve(b, q["board_limit"].as_u64().map(|v| v as usize))
        {
            return v;
        }
        // Preserve the original single-net engine only for explicit replay.
        if mode == "v22" {
            legacy(b, r, d, 12, usize::MAX)
        } else {
            guided::solve(
                b,
                r,
                d,
                if mode == "adaptive" { "guided" } else { mode },
                q["board_limit"].as_u64().map(|v| v as usize),
            )
        }
    };
    let mut boards = vec![];
    if q["op"] == "compare" {
        let options: Vec<Variant> = parse(&q["variants"])?;
        require(!options.is_empty() && options.len() < 24, "variant limit")?;
        for v in options {
            let mut d = b.d.clone();
            for (id, (at, rot)) in v.place {
                require(
                    !d.rules.fixed.contains(&id) && !d.locked.contains(&id),
                    "locked",
                )?;
                let a = d.parts.iter_mut().find(|a| a.id == id).ok_or("E_ID")?;
                a.at = at;
                a.rot = rot
            }
            d.strategy = v.strategy;
            if let Some((s, c, t, p)) = v.stack {
                require(
                    d.planes.values().collect::<Set<_>>() == p.values().collect::<Set<_>>(),
                    "rail change",
                )?;
                d.process = s;
                d.copper = c;
                d.dielectric = t;
                d.planes = p;
            }
            boards.push(Board::compile(d, lib)?)
        }
    }
    let (seed, dirty) = if q["op"] == "repair" {
        let runs: Vec<Run> = parse(&q["previous"]["routes"])?;
        let dirty: Set<String> = parse(&q["dirty"])?;
        require(
            dirty
                .iter()
                .all(|k| b.nets.contains_key(k) && !b.d.locked.contains(k)),
            "dirty or locked",
        )?;
        (runs, dirty)
    } else {
        (vec![], Set::new())
    };
    boards.insert(0, b);
    let mut solutions = vec![];
    let threads = if q["serial"] == true {
        1
    } else {
        std::thread::available_parallelism().map_or(1, |n| n.get().min(4))
    };
    for group in boards.chunks(threads) {
        std::thread::scope(|scope| -> Res<()> {
            let jobs: Vec<_> = group
                .iter()
                .map(|a| scope.spawn(|| engine(a, &seed, &dirty)))
                .collect();
            for j in jobs {
                solutions.push(j.join().map_err(|_| "E_THREAD")??)
            }
            Ok(())
        })?
    }
    if !seed.is_empty() && !solutions[0].open.is_empty() && boards[0].d.locked.is_empty() {
        solutions.push(engine(&boards[0], &[], &Set::new())?);
        boards.push(Board::compile(boards[0].d.clone(), lib)?)
    }
    let optimization = if q["op"] == "optimize" {
        require(mode != "v22", "placement engine")?;
        Some(place::improve(
            q,
            &mut boards[0],
            &mut solutions[0],
            mode,
            lib,
            threads,
        )?)
    } else {
        None
    };
    let reports: Vec<_> = solutions
        .iter()
        .zip(&boards)
        .map(|(s, b)| s.metric(b))
        .collect();
    let win = (0..reports.len())
        .min_by_key(|&i| {
            let r = &reports[i];
            (
                solutions[i].open.len(),
                boards[i].proc.buildup,
                boards[i].n(),
                r["laser"].as_u64(),
                r["return_risk"][1].as_u64(),
                r["return_risk"][0].as_u64(),
                r["via"].as_u64(),
                r["length_um"].as_u64(),
            )
        })
        .unwrap();
    let a = &solutions[win];
    let board = &boards[win];
    let mut r = reports[win].clone();
    if let Some(data) = optimization {
        r["optimization"] = if q["detail"] == true {
            data
        } else {
            json!({"baseline":data["baseline"],"selected":data["selected"]})
        }
    }
    if !seed.is_empty() {
        let mut count = 0;
        for s in &seed {
            let unchanged = a.runs.iter().any(|z| {
                z.net == s.net && z.lines == s.lines && z.vias == s.vias && z.probe == s.probe
            });
            require(
                unchanged || !board.d.locked.contains(&s.net),
                "locked route invalidated",
            )?;
            count += usize::from(unchanged && !dirty.contains(&s.net))
        }
        r["retained"] = json!(count.min(a.stats.reused))
    }
    r["minimum_feasible_in_set"] = json!(
        reports
            .iter()
            .filter(|a| a["ok"] == true)
            .filter_map(|a| a["stack"].as_u64())
            .min()
    );
    r["selected"] = json!(win);
    if boards.len() > 1 {
        r["candidates"] = json!(
            reports
                .iter()
                .enumerate()
                .map(|(i, v)| json!([
                    i,
                    v["connected"],
                    v["via"],
                    v["laser"],
                    v["length_um"],
                    v["search_us"]
                ]))
                .collect::<Vec<_>>()
        )
    }
    if q.get("link").is_some() {
        r["link"] = pair::link::audit(board, &a.runs, q, &a.open)?;
        r["ok"] = r["link"]["ok"].clone();
        if r["ok"] != true && a.open.is_empty() {
            r["failure"] = json!("link constraint");
            r["minimum_feasible_in_set"] = Value::Null;
        }
    }
    if !q["conditions"].is_null() {
        require(a.open.is_empty(), "field requires connected nets")?;
        r["field"] = physics::field(board, &a.runs, &q["conditions"])?
    }
    if let Some(path) = out {
        require(
            a.open.is_empty() && r["ok"] == true,
            "open or pair violation",
        )?;
        cam::emit(path, board, &a.runs)?;
        r["cam"] = json!("independent_check_required")
    }
    if q["detail"] == true {
        r["coupled"] = json!(pair::review(board, &a.runs)?);
        r["reports"] = json!(reports);
        r["diagnostic"] = a.diagnostic.clone();
        r["routes"] = json!(a.runs);
        r["board"] = json!(board.d);
        r["pins"] = json!(board.pins);
        r["errors"] = json!(a.errors);
        r["open"] = json!(a.open);
        r["physics"] = physics::report(board, &a.runs)
    }
    Ok(r)
}
