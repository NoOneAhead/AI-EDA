//! Capacity-priced escape channels and negotiated local repair.
use super::*;
mod link;
mod walk;
pub(super) const MODE: &[&str] = &["guided", "quality", "single", "flat", "matched", "link"];
#[derive(Default, Clone, Serialize)]
struct Tile {
    demand: u32,
    used: i32,
    history: u32,
    denied: u32,
    holes: u32,
}
#[derive(Default, Serialize)]
struct Record {
    expanded: usize,
    attempts: usize,
    blockers: Map<String, u32>,
    failure: Option<String>,
    plans: usize,
    terminal_layer: Option<usize>,
    fan_released: bool,
}
type Loc = (usize, i32, i32);
struct Atlas {
    pitch: i32,
    track: i32,
    capacity: i32,
    tiles: Map<Loc, Tile>,
    net: Map<String, Record>,
    iterations: Vec<Value>,
    remaining: usize,
    allow: usize,
    local: usize,
    quality: bool,
    link: bool,
    flat: bool,
    cut: bool,
    blocked: Map<usize, usize>,
    visits: Map<Loc, usize>,
    region_limit: usize,
}
fn depth(b: &Board, p: &Pin) -> i32 {
    b.bodies
        .iter()
        .filter(|(s, l)| *l == p.l && s.touches(p.shape()))
        .map(|(s, _)| {
            (p.at.0 - s.lo.0)
                .min(s.hi.0 - p.at.0)
                .min(p.at.1 - s.lo.1)
                .min(s.hi.1 - p.at.1)
        })
        .max()
        .unwrap_or(0)
}
fn floor(b: &Board) -> Vec<usize> {
    (1..=b.n())
        .filter(|i| !b.d.planes.contains_key(i))
        .collect()
}
fn unit(p: Pt) -> Pt {
    Pt(p.0.signum(), p.1.signum())
}
fn scale(p: Pt, x: i32) -> Pt {
    Pt(p.0 * x, p.1 * x)
}
fn dot(a: Pt, z: Pt) -> i32 {
    a.0 * z.0 + a.1 * z.1
}
fn sides(b: &Board, p: &Pin) -> Vec<(i32, Pt)> {
    let Some((s, _)) = b
        .bodies
        .iter()
        .find(|(s, l)| *l == p.l && s.touches(p.shape()))
    else {
        return vec![];
    };
    let Pt(x, y) = p.at;
    let mut out = vec![
        (x - s.lo.0, Pt(-1, 0)),
        (s.hi.0 - x, Pt(1, 0)),
        (y - s.lo.1, Pt(0, -1)),
        (s.hi.1 - y, Pt(0, 1)),
    ];
    out.sort();
    out
}
impl Atlas {
    fn new(b: &Board, mode: &str) -> Self {
        let track = b.d.line + b.d.gap;
        let pitch = (track * 8).max(b.d.grid * 8);
        let quality = mode == "quality";
        let requested = if b.d.budget == 0 { 20000 } else { b.d.budget };
        let local = if quality {
            (requested * 4).min(2000000)
        } else {
            requested
        };
        let remaining = local
            * (b.nets.len()
                + b.nets
                    .values()
                    .map(|v| v.len().saturating_sub(1))
                    .sum::<usize>());
        let mut a = Self {
            pitch,
            track,
            capacity: pitch / track,
            tiles: Map::new(),
            net: Map::new(),
            iterations: vec![],
            remaining,
            allow: 0,
            local,
            quality,
            link: mode == "link",
            flat: mode == "flat",
            cut: false,
            blocked: Map::new(),
            visits: Map::new(),
            region_limit: (remaining / 3).max(local),
        };
        for (k, ix) in &b.nets {
            a.net.insert(k.clone(), Record::default());
            let p = &b.pins[ix[0]];
            for &i in ix {
                let q = &b.pins[i];
                let end = if p.id == q.id && b.d.probes.contains(k) {
                    sides(b, p)
                        .first()
                        .map_or(p.at, |(s, d)| p.at.plus(scale(*d, s + 500)))
                } else {
                    p.at
                };
                let len = q.at.taxicab(end) / pitch + 1;
                for j in 0..=len {
                    let point = Pt(
                        q.at.0 + ((end.0 - q.at.0) as i64 * j as i64 / len as i64) as i32,
                        q.at.1 + ((end.1 - q.at.1) as i64 * j as i64 / len as i64) as i32,
                    );
                    a.tile(q.l, point).demand += 1
                }
            }
        }
        a
    }
    fn key(&self, l: usize, p: Pt) -> Loc {
        (l, p.0 / self.pitch, p.1 / self.pitch)
    }
    fn tile(&mut self, l: usize, p: Pt) -> &mut Tile {
        self.tiles.entry(self.key(l, p)).or_default()
    }
    fn price(&self, l: usize, p: Pt) -> i32 {
        if self.flat {
            return 0;
        }
        self.tiles.get(&self.key(l, p)).map_or(0, |t| {
            let load = t.used / self.pitch + t.holes as i32;
            load * 20
                + (load - self.capacity).max(0) * 120
                + t.history.min(500) as i32 * 4
                + t.demand.min(100) as i32
        })
    }
    fn book(&mut self, r: &Run) {
        for &(x, y, l) in &r.lines {
            let len = (x.d2(y) as f64).sqrt() as i32;
            let n = 1 + len / self.pitch;
            let v = y.minus(x);
            for j in 0..n {
                let dist = x.0.abs_diff(y.0).max(x.1.abs_diff(y.1)) as i64;
                self.tile(
                    l,
                    x.plus(scale(
                        unit(v),
                        (dist * (2 * j + 1) as i64 / (2 * n) as i64) as i32,
                    )),
                )
                .used += len / n;
            }
        }
        for v in &r.vias {
            for l in v.layers() {
                self.tile(l, v.at).holes += 1
            }
        }
    }
    fn start(&mut self, k: &str) {
        let n = self.net.get_mut(k).unwrap();
        n.attempts += 1;
        self.allow = self.local.saturating_sub(n.expanded).min(self.remaining);
        if n.attempts == 1 {
            self.allow = self.allow * 3 / 5
        } else if n.attempts == 2 {
            self.allow /= 2
        }
        self.cut = false
    }
    fn step(&mut self, k: &str, l: usize, p: Pt) -> bool {
        if self.allow == 0 {
            self.cut = true;
            return false;
        }
        let t = self.key(l, p);
        let v = self.visits.entry(t).or_default();
        if *v >= self.region_limit {
            return false;
        }
        *v += 1;
        self.allow -= 1;
        self.remaining -= 1;
        self.net.get_mut(k).unwrap().expanded += 1;
        true
    }
    fn clear(&mut self, w: &World, k: &str, x: Pt, y: Pt, l: usize) -> bool {
        let s = Shape::stroke(x, y, w.b.d.line);
        if w.clear(k, s, l) {
            return true;
        }
        self.tile(l, y).denied += 1;
        *self.blocked.entry(l).or_default() += 1;
        let g = w.b.d.gap;
        if let Some((_, m)) = w
            .near(s, l, g)
            .find(|(_, m)| m.k != k && !m.k.is_empty() && m.pin.is_none() && s.too_close(m.s, g))
        {
            *self
                .net
                .get_mut(k)
                .unwrap()
                .blockers
                .entry(m.k.clone())
                .or_default() += 1;
        }
        false
    }
    fn reset(&mut self, runs: &[Run]) {
        for t in self.tiles.values_mut() {
            t.history += ((t.used / self.pitch + t.holes as i32 - self.capacity).max(0) as u32)
                + (t.denied > 0) as u32;
            t.used = 0;
            t.holes = 0;
        }
        for r in runs {
            self.book(r)
        }
    }
    fn view(&self, b: &Board, runs: &[Run]) -> Value {
        let regions: Vec<_> = self
            .tiles
            .iter()
            .map(|(&(l, x, y), t)| json!([l, x, y, t.used, t.holes, t.demand, t.denied, t.history]))
            .collect();
        let mut left = 0;
        let mut balls = 0;
        let mut land_escape = 0;
        for r in runs {
            let mut escaped = false;
            for &i in &b.nets[&r.net] {
                let p = &b.pins[i];
                if !p.array {
                    continue;
                }
                if r.lines.iter().any(|&(x, y, l)| {
                    l == p.l
                        && p.shape().touches(Shape::stroke(x, y, b.d.line))
                        && [x, y]
                            .iter()
                            .any(|&z| !p.shape().touches(Shape::circle(z, 0)))
                }) || r.vias.iter().any(|v| {
                    v.layers().contains(&p.l) && p.shape().touches(Shape::circle(v.at, v.pad(p.l)))
                }) {
                    land_escape += 1
                }
                if let Some((s, _)) = b
                    .bodies
                    .iter()
                    .find(|(s, l)| *l == p.l && s.touches(p.shape()))
                {
                    let out = r.lines.iter().any(|(a, z, _)| {
                        !s.touches(Shape::circle(*a, 0)) || !s.touches(Shape::circle(*z, 0))
                    });
                    if out {
                        escaped = true
                    }
                    if out || b.plane(&r.net).is_some() {
                        balls += 1
                    }
                }
            }
            left += usize::from(escaped)
        }
        json!({"physical_balls":land_escape,"ball_connected_escape":balls,"nets_leaving_body":left,"tile_um":self.pitch,"pitch_um":self.track,"capacity":self.capacity,"tiles":regions,"net":self.net,"iterations":self.iterations,"remaining":self.remaining,"region_limit":self.region_limit})
    }
}
fn segment(r: &mut Run, a: Pt, z: Pt, l: usize) {
    if a != z {
        r.lines.push((a, z, l))
    }
}
fn terminal(a: &mut Atlas, w: &World, k: &str, q: Pt, l: usize, dir: Pt, tail: &mut Run) -> bool {
    let b = w.b;
    if l == 1 || l == b.n() {
        if w.terminal(k, q, l) {
            tail.probe = Some((q, l));
            return true;
        }
        return false;
    }
    // Interstitial exits preserve straight corridors for deeper rings.
    let g = b.d.grid;
    let off = dir.rotate(90);
    let dist = ((b.d.line + 2 * b.d.gap + 400 + 2 * g - 1) / (2 * g)) * g;
    let reach = ((550 + g - 1) / g) * g;
    for dx in [dist, -dist] {
        let via = q.plus(scale(off, dx));
        let v = b.via(via, None);
        if !a.step(k, l, q) {
            return false;
        }
        if b.validate(&v).is_err() || !w.drill(k, &v) || !a.clear(w, k, q, via, l) {
            continue;
        }
        for outer in [1, b.n()] {
            for d in [dir, off, scale(off, -1), scale(dir, -1)] {
                let z = via.plus(scale(d, reach));
                if w.terminal(k, z, outer) && a.clear(w, k, via, z, outer) {
                    segment(tail, q, via, l);
                    tail.vias.push(v);
                    segment(tail, via, z, outer);
                    tail.probe = Some((z, outer));
                    return true;
                }
            }
        }
    }
    false
}
fn corridor(w: &World, k: &str, p: &Pin, tap: Option<&Via>, a: &mut Atlas) -> Option<Run> {
    let b = w.b;
    let g = b.d.grid;
    let start = tap.map_or(p.at, |v| v.at);
    let offset = p.at.minus(start);
    let mut plans = vec![];
    let half = offset.0.abs().max(offset.1.abs());
    let layers = if let Some(v) = tap {
        v.layers().filter(|l| !b.d.planes.contains_key(l)).collect()
    } else {
        vec![p.l]
    };
    for (s, d) in sides(b, p) {
        let u = d.rotate(90);
        let min = ((s + 500 + dot(offset, d) + g - 1) / g).max(1) * g;
        let width = (b.d.line + b.d.gap) * 2;
        for &l in &layers {
            let mut cols = if half > 0 { vec![half, -half] } else { vec![0] };
            if half > 0 && half > width {
                cols.extend([width, -width])
            }
            for delta in cols {
                let x = start.plus(scale(u, delta));
                let room = if d.0 == 0 {
                    if d.1 > 0 { b.d.size.1 - x.1 } else { x.1 }
                } else if d.0 > 0 {
                    b.d.size.0 - x.0
                } else {
                    x.0
                };
                let mut price = min
                    + delta.abs()
                    + ((min as i64 * min as i64) / (room - min).max(100) as i64).min(200000) as i32;
                for step in 0..=min / a.pitch {
                    price += a.price(l, x.plus(scale(d, step * a.pitch)))
                }
                if l == p.l && tap.is_some() {
                    price += 1500
                }
                if l != b.n() && tap.is_some() {
                    price += 1000
                }
                plans.push((price, l, x, d, min));
            }
        }
    }
    plans.sort();
    let quota = a.allow / 2;
    let mut winner = None;
    for (price, l, x, d, min) in plans {
        if a.allow < quota || winner.as_ref().is_some_and(|(v, _)| price >= *v) {
            break;
        }
        a.net.get_mut(k)?.plans += 1;
        if !a.step(k, l, x) || !a.clear(w, k, start, x, l) {
            continue;
        }
        let t = x.plus(scale(d, min));
        if !a.clear(w, k, x, t, l) {
            continue;
        }
        let mut prev = t;
        let mut tail = Run {
            net: k.into(),
            ..Default::default()
        };
        for hop in 0..=90 {
            let y = t.plus(scale(d, hop * g * 2));
            let cost = price + hop * g * 2;
            if a.allow < quota
                || winner.as_ref().is_some_and(|(v, _)| cost >= *v)
                || !a.step(k, l, y)
                || !a.clear(w, k, prev, y, l)
            {
                break;
            }
            if terminal(a, w, k, y, l, d, &mut tail) {
                segment(&mut tail, start, x, l);
                segment(&mut tail, x, y, l);
                winner = Some((cost, tail));
                break;
            }
            prev = y
        }
    }
    winner.map(|(_, r)| r)
}

fn select(b: &Board, a: &Atlas, runs: &[Run], open: &[String], round: usize) -> Set<String> {
    let mut chosen = Set::new();
    for key in open {
        if b.d.locked.contains(key) || b.d.coupled.iter().any(|p| p.nets.contains(key)) {
            continue;
        }
        chosen.insert(key.clone());
        let mut by: Vec<_> = a.net[key]
            .blockers
            .iter()
            .filter(|(k, _)| {
                !b.d.locked.contains(*k)
                    && !b.d.coupled.iter().any(|p| p.nets.contains(*k))
                    && b.plane(k).is_none()
                    && runs.iter().any(|r| r.net == **k)
            })
            .collect();
        by.sort_by_key(|(k, v)| (Reverse(**v), *k));
        chosen.extend(
            by.into_iter()
                .take(1 << round.min(3))
                .map(|(k, _)| k.clone()),
        )
    }
    chosen
}
fn pass(
    b: &Board,
    mut runs: Vec<Run>,
    fans: &Map<usize, Run>,
    order: &[String],
    a: &mut Atlas,
) -> Res<Vec<Run>> {
    let mut w = build(b, &runs, fans)?;
    a.reset(&runs);
    for k in order {
        if runs.iter().any(|r| r.net == *k) {
            continue;
        }
        a.start(k);
        if let Some(c) = b.d.coupled.iter().find(|p| p.nets.contains(k)) {
            if k == &c.nets[1] && a.net[&c.nets[0]].attempts > 0 {
                continue;
            }
            let attempt = if a.link {
                let (result, cost) = pair::link::route(b, c, &runs, a.allow);
                require(cost <= a.allow && cost <= a.remaining, "link budget")?;
                a.allow -= cost;
                a.remaining -= cost;
                a.net.get_mut(k).unwrap().expanded += cost;
                result.map(|r| (r, 0))
            } else {
                pair::route(b, c, &runs, a.allow)
            };
            match attempt {
                Ok((next, cost)) => {
                    for _ in 0..cost {
                        a.step(k, 1, b.pins[b.nets[k][0]].at);
                    }
                    runs = next;
                    w = build(b, &runs, fans)?;
                    a.reset(&runs)
                }
                Err(reason) => {
                    for k in &c.nets {
                        a.net.get_mut(k).unwrap().failure = Some(reason.clone())
                    }
                }
            }
            continue;
        }
        let result = walk::one(&mut w, k, a, fans);
        let rec = a.net.get_mut(k).unwrap();
        match result {
            Ok(r) => {
                rec.failure = None;
                rec.terminal_layer = r.probe.map(|x| x.1);
                a.book(&r);
                runs.push(r);
                crate::hdi::preview::routing(b, &runs, false);
            }
            Err(reason) => {
                rec.failure = Some(reason);
                w = build(b, &runs, fans)?
            }
        }
    }
    Ok(runs)
}
pub(super) fn solve(
    b: &Board,
    seed: &[Run],
    dirty: &Set<String>,
    mode: &str,
    limit: Option<usize>,
) -> Res<Solution> {
    let start = Instant::now();
    let mut a = Atlas::new(b, mode);
    if let Some(n) = limit {
        a.remaining = a.remaining.min(n)
    }
    let init = a.remaining;
    let mut order: Vec<_> = b.nets.keys().cloned().collect();
    order.sort_by_key(|k| {
        let pins = &b.nets[k];
        // A same-face pair with on-path clamps needs no return stitch.
        // Route it before unconstrained plane escapes can occupy its neck.
        let priority = if a.link
            && b.d
                .coupled
                .iter()
                .any(|p| p.inline_shunts() && p.nets.contains(k))
        {
            -1
        } else if b.plane(k).is_some() {
            0
        } else if b.d.coupled.iter().any(|p| p.nets.contains(k))
            || b.d.pairs.iter().any(|(p, m, _)| k == p || k == m)
        {
            1
        } else if pins.len() > 1 {
            2
        } else {
            3
        };
        let radial = depth(b, &b.pins[pins[0]]);
        (
            priority,
            Reverse(b.d.rules.priority.get(k).copied().unwrap_or(0)),
            if b.d.strategy == "center" {
                -radial
            } else {
                radial
            },
            Reverse(pins.len()),
        )
    });
    let mut fans = if seed.is_empty() {
        fanout(b, mode != "flat")?
    } else {
        Map::new()
    };
    if seed.is_empty() {
        link::breakout(b, &mut fans)?
    }
    fans.retain(|i, _| !b.d.coupled.iter().any(|p| p.nets.contains(&b.pins[*i].net)));
    let mut retained = vec![];
    let mut w = World::new(b)?;
    for r in seed {
        if !dirty.contains(&r.net)
            && b.nets.contains_key(&r.net)
            && b.d.probes.contains(&r.net) == r.probe.is_some()
            && !retained.iter().any(|m: &Run| m.net == r.net)
        {
            if w.insert(r).is_ok() {
                retained.push(r.clone())
            } else {
                w = replay(b, &retained)?
            }
        }
    }
    let reused = retained.len();
    let mut runs = pass(b, retained, &fans, &order, &mut a)?;
    let mut open = b.verify(&runs)?;
    let reasons = |a: &Atlas, o: &[String]| -> Map<String, String> {
        o.iter()
            .map(|k| {
                (
                    k.clone(),
                    a.net[k]
                        .failure
                        .clone()
                        .unwrap_or_else(|| "unconnected".into()),
                )
            })
            .collect()
    };
    let mut errors = reasons(&a, &open);
    let mut best = runs.clone();
    let mut bad = open.clone();
    a.iterations
        .push(json!({"round":0,"open":open,"expanded":init-a.remaining}));
    let mut seen = Set::new();
    let mut wins = 0;
    for round in 1..=if mode == "single" {
        0
    } else if mode == "lead" {
        1
    } else if a.quality {
        7
    } else {
        3
    } {
        if open.is_empty() || a.remaining == 0 {
            break;
        }
        let mut selected = select(b, &a, &runs, &open, round - 1);
        selected.retain(|k| a.net[k].expanded < a.local);
        if selected.is_empty() {
            break;
        }
        let mut release = fans.clone();
        if round > 1 {
            release.retain(|i, _| {
                let k = &b.pins[*i].net;
                if open.contains(k) && selected.contains(k) {
                    a.net.get_mut(k).unwrap().fan_released = true;
                    false
                } else {
                    true
                }
            })
        }
        let mut keys: Vec<_> = selected.iter().cloned().collect();
        keys.sort_by_key(|k| {
            (
                !open.contains(k),
                Reverse(a.net[k].blockers.len()),
                a.net[k].expanded,
            )
        });
        if !seen.insert((keys.clone(), release.len())) {
            break;
        }
        let keep: Vec<_> = runs
            .iter()
            .filter(|r| !selected.contains(&r.net))
            .cloned()
            .collect();
        let attempt = pass(b, keep, &release, &keys, &mut a);
        let Ok(next) = attempt else { break };
        let current = b.verify(&next)?;
        let win = current.len() < bad.len();
        a.iterations.push(json!({"round":round,"nets":keys,"open":current,"improved":win,"expanded":init-a.remaining}));
        if win {
            errors = reasons(&a, &current);
            bad = current.clone();
            best = next.clone();
            wins += 1
        }
        runs = next;
        open = current;
        fans = release;
    }
    for t in a.tiles.values_mut() {
        t.used = 0;
        t.holes = 0
    }
    for run in &best {
        a.book(run)
    }
    for (k, record) in &mut a.net {
        record.failure = errors.get(k).cloned();
        record.terminal_layer = best
            .iter()
            .find(|r| r.net == *k)
            .and_then(|r| r.probe.map(|p| p.1));
    }
    let mut diag = a.view(b, &best);
    if !bad.is_empty() {
        let world = replay(b, &best)?;
        let mut peaks: Vec<_> = a.tiles.iter().filter(|(_, t)| t.denied > 0).collect();
        peaks.sort_by_key(|(_, t)| Reverse(t.denied));
        let mut cuts = vec![];
        for (&(l, x, y), t) in peaks.into_iter().take(64) {
            let o = Pt(x * a.pitch, y * a.pitch);
            let cap = [Pt(1, 0), Pt(0, 1)].map(|d| {
                let perp = Pt(d.1, d.0);
                (0..a.capacity)
                    .filter(|i| {
                        let p = o.plus(scale(perp, i * a.track + a.track / 2));
                        world.clear("", Shape::stroke(p, p.plus(scale(d, a.pitch)), b.d.line), l)
                    })
                    .count()
            });
            let v = b.via(o.plus(Pt(a.pitch / 2, a.pitch / 2)), None);
            cuts.push(json!([
                l,
                x,
                y,
                t.denied,
                cap,
                b.validate(&v).is_ok() && world.drill("", &v)
            ]))
        }
        diag["critical_cuts"] = json!(cuts);
    }

    Ok(Solution {
        runs: best,
        open: bad,
        stats: Stats {
            expanded: init - a.remaining,
            blocked: a.blocked,
            reused,
            ripped: wins,
        },
        errors,
        us: start.elapsed().as_micros(),
        diagnostic: diag,
    })
}
