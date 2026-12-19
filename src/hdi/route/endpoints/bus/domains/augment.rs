//! Find augmenting paths in the multilayer lane graph. Occupied runs may
//! be evicted while all pads, pair traces and matched channels remain hard.
use super::*;
pub(in crate::hdi::route::endpoints::bus) mod branches;
mod enclosure;
mod portal;
pub(in crate::hdi::route::endpoints::bus) mod stitch;
mod transfer;
pub(in crate::hdi::route::endpoints::bus) fn eligible(b: &Board, k: &str) -> bool {
    let v = &b.nets[k];
    if v.len() != 2 {
        return false;
    }
    let (x, z) = (&b.pins[v[0]], &b.pins[v[1]]);
    x.array && z.array && !fixed(x) && !fixed(z) && x.id.split('.').next() != z.id.split('.').next()
}
struct Search<'a> {
    hard: World<'a>,
    all: World<'a>,
    movable: Map<String, u128>,
    held: u128,
}
impl<'a> Search<'a> {
    fn build(b: &'a Board, runs: &[Run], mov: &Set<String>, g: &Goals) -> Res<Self> {
        let mut hard = World::new(b)?;
        let all = replay(b, runs)?;
        let mut movable = Map::new();
        let mut held = 0;
        for r in runs {
            if mov.contains(&r.net) && movable.len() < 128 {
                let bit = 1u128 << movable.len();
                if g.required.contains(&r.net) {
                    held |= bit;
                }
                movable.insert(r.net.clone(), bit);
            } else {
                hard.insert(r)?
            }
        }
        Ok(Self {
            hard,
            all,
            movable,
            held,
        })
    }
    fn hit(&self, k: &str, s: Shape, l: usize) -> u128 {
        let b = self.hard.b;
        let mut hits = 0;
        for (_, m) in self.all.near(
            s,
            l,
            if b.d.rules.clearance.is_empty() {
                b.d.gap
            } else {
                2000
            },
        ) {
            if m.pin.is_none()
                && let Some(&bit) = self.movable.get(&m.k)
                && s.too_close(m.s, b.spacing(k).max(b.spacing(&m.k)))
            {
                hits |= bit
            }
        }
        hits
    }
    fn hole(&self, k: &str, p: Pt) -> Option<u128> {
        let w = &self.hard;
        let b = w.b;
        let v = b.via(p, None);
        if b.validate(&v).is_err() || !w.drill(k, &v) {
            return None;
        }
        let mut hits = 0;
        for l in v.layers() {
            let s = Shape::circle(p, v.pad(l));
            hits |= self.hit(k, s, l);
        }
        for (n, near) in &self.all.holes {
            if let Some(&bit) = self.movable.get(n)
                && (!b.compatible(&v, near)
                    || near.at.d2(p) < i64::from((near.anti + v.anti) / 2 + b.proc.min_line).pow(2))
            {
                hits |= bit;
            }
        }
        Some(hits)
    }
    fn path(
        &self,
        k: &str,
        m: &mut Meter,
        reverse: bool,
        limit: usize,
        discount: i64,
    ) -> Option<Run> {
        let b = self.hard.b;
        let pair = &b.nets[k];
        let a = &b.pins[pair[usize::from(reverse)]];
        let z = &b.pins[pair[usize::from(!reverse)]];
        let (xs, ys) = cluster::lattice(b, a.at, z.at);
        let n = |p: Pt| i64::from(p.taxicab(z.at)) * 3 / 2;
        let mut heap = BinaryHeap::new();
        let mut best = HashMap::new();
        let mut pred = HashMap::new();
        let mut holes = HashMap::new();
        let pitch =
            b.d.coupled
                .iter()
                .find_map(|p| p.via_pitch_um)
                .unwrap_or(4 * b.d.grid);
        let step = (pitch / 2).max(b.d.gap + b.d.line);
        let active = |l: usize| {
            !b.d.planes.contains_key(&l) && m.layers.as_ref().is_none_or(|s| s.contains(&l))
        };
        let layers = (1..=b.n()).filter(|l| active(*l)).collect::<Vec<_>>();
        if !active(a.l) || !active(z.l) {
            return None;
        }
        let start = (a.at, a.l);
        heap.push(Reverse((0_i64, 0_i64, start, start, 0u128, 0)));
        let mut quota = m.left(k).min(limit);
        while let Some(Reverse((_, cost, node, prev, paid, count))) = heap.pop() {
            if pred.contains_key(&node) {
                continue;
            }
            if quota == 0 {
                break;
            }
            quota -= 1;
            m.spend(k, 1);
            pred.insert(node, prev);
            let (p, l) = node;
            if node == (z.at, z.l) {
                let mut r = Run {
                    net: k.into(),
                    ..Run::default()
                };
                let mut x = node;
                while pred[&x] != x {
                    let y = pred[&x];
                    if x.1 == y.1 {
                        append(&mut r, x.0, y.0, x.1)
                    } else {
                        r.vias.push(b.via(x.0, None));
                    }
                    x = y;
                }
                return Some(r);
            }
            let mut offer = |q: Pt, d: usize, base: i64, mask: u128| {
                if (mask | paid).count_ones() > 3 {
                    return;
                }
                let new = mask & !paid;
                let price = i64::from(new.count_ones()) * discount
                    + i64::from((new & self.held).count_ones()) * (discount / 3)
                    + i64::from(mask.count_ones())
                        * i64::from(if l == d { step } else { step * 6 });
                let g = cost + price + base;
                if !pred.contains_key(&(q, d)) && best.get(&(q, d)).is_none_or(|&old| g < old) {
                    best.insert((q, d), g);
                    heap.push(Reverse((
                        g + n(q),
                        g,
                        (q, d),
                        node,
                        mask | paid,
                        count + i32::from(l != d),
                    )));
                }
            };
            let i = xs.binary_search(&p.0).ok()?;
            let j = ys.binary_search(&p.1).ok()?;
            let diag = |dx, dy| {
                let q = p.plus(Pt(dx * step, dy * step));
                (xs.binary_search(&q.0).is_ok() && ys.binary_search(&q.1).is_ok()).then_some(q)
            };
            for q in [
                xs.get(i.wrapping_sub(1)).map(|&x| Pt(x, p.1)),
                xs.get(i + 1).map(|&x| Pt(x, p.1)),
                ys.get(j.wrapping_sub(1)).map(|&y| Pt(p.0, y)),
                ys.get(j + 1).map(|&y| Pt(p.0, y)),
                diag(-1, -1),
                diag(-1, 1),
                diag(1, -1),
                diag(1, 1),
            ]
            .into_iter()
            .flatten()
            {
                if pred.contains_key(&(q, l)) {
                    continue;
                }
                let bend =
                    i32::from(prev.0 != p && direction(q.minus(p)) != direction(p.minus(prev.0)))
                        * b.d.line;
                let base = i64::from(distance(p, q) / 10 + bend);

                let s = Shape::stroke(p, q, b.d.line);
                if !self.hard.clear(k, s, l) {
                    continue;
                }
                offer(q, l, base, self.hit(k, s, l));
            }
            if count >= 4 || p == prev.0 || layers.iter().all(|&d| pred.contains_key(&(p, d))) {
                continue;
            }
            let Some(mask) = *holes.entry(p).or_insert_with(|| self.hole(k, p)) else {
                continue;
            };
            let v = b.via(p, None);
            let mut live = true;
            if count > 0 {
                let mut u = node;
                while pred[&u] != u {
                    let t = pred[&u];
                    if u.1 != t.1 && !b.compatible(&v, &b.via(u.0, None)) {
                        live = false;
                        break;
                    }
                    u = t;
                }
            }
            if live {
                for &d in &layers {
                    if d != l {
                        offer(p, d, i64::from(v.anti) * 2, mask)
                    }
                }
            }
        }
        None
    }
}
fn guard_pairs(w: &mut World, m: &mut Meter, r: &mut Run, all: &[Run]) -> Res<()> {
    let b = w.b;
    let k = &r.net;
    if k != &b.d.ground {
        return Ok(());
    }
    for spec in &b.d.coupled {
        let find = |i: usize| all.iter().find(|n| n.net == spec.nets[i]);
        let (Some(a), Some(z)) = (find(0), find(1)) else {
            continue;
        };
        let pitch = spec.via_pitch_um.unwrap_or(spec.pitch).max(2) / 2;
        for (p, q) in a.vias.iter().zip(&z.vias) {
            let cost = |at: Pt| at.d2(p.at).max(at.d2(q.at));
            let d = i64::from(spec.stitch).pow(2);
            if r.vias.iter().any(|v| cost(v.at) <= d) {
                continue;
            }
            let mut sites = Set::new();
            let extent = (spec.stitch / pitch).min(10);
            for x in -extent..=extent {
                for y in -extent..=extent {
                    let at = p.at.plus(Pt(x * pitch, y * pitch));
                    if cost(at) <= d {
                        sites.insert((cost(at), at));
                    }
                }
            }
            let mut found = false;
            for (_, at) in sites {
                if m.left(k) == 0 {
                    break;
                }
                m.spend(k, 1);
                let v = b.via(at, None);
                if b.validate(&v).is_ok() && w.drill(k, &v) {
                    w.insert(&Run {
                        net: k.clone(),
                        vias: vec![v.clone()],
                        ..Run::default()
                    })?;
                    r.vias.push(v);
                    found = true;
                    break;
                }
            }
            require(found, "return stitch")?;
        }
    }
    Ok(())
}

fn bridge(w: &mut World, m: &mut Meter, r: &mut Run) -> Res<()> {
    let b = w.b;
    let k = &r.net;
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|c| c.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    let h = (pitch / 2).max(b.d.line + b.d.gap);
    for i in orphans(b, r) {
        let p = &b.pins[i];
        let mut ends = r.vias.iter().map(|v| v.at).collect::<Set<_>>();
        ends.extend(
            r.lines
                .iter()
                .filter(|e| e.2 == p.l)
                .flat_map(|e| [e.0, e.1]),
        );
        let mut pred = Map::from([(p.at, p.at)]);
        let mut queue = vec![p.at];
        let mut first = 0;
        while first < queue.len() && first < 580 && m.left(k) > 0 {
            let at = queue[first];
            first += 1;
            m.spend(k, 1);
            let old = ends.contains(&at);
            let via = b.via(at, None);
            if old || b.validate(&via).is_ok() && w.drill(k, &via) {
                let mut leg = Run {
                    net: k.clone(),
                    ..Run::default()
                };
                let mut v = at;
                while pred[&v] != v {
                    append(&mut leg, v, pred[&v], p.l);
                    v = pred[&v];
                }
                if !old {
                    leg.vias.push(via)
                }
                w.insert(&leg)?;
                r.lines.extend(leg.lines);
                r.vias.extend(leg.vias);
                break;
            }
            for dx in [-h, 0, h] {
                for dy in [-h, 0, h] {
                    let z = at.plus(Pt(dx, dy));
                    if !pred.contains_key(&z) && w.clear(k, Shape::stroke(at, z, b.d.line), p.l) {
                        queue.push(z);
                        pred.insert(z, at);
                    }
                }
            }
        }
    }
    Ok(())
}
struct Transaction<'a> {
    b: &'a Board,
    g: &'a Goals,
    history: Vec<Value>,
    check_cover: bool,
    allow: Set<String>,
    stalled: Set<String>,
}
impl Transaction<'_> {
    fn augment(
        &mut self,
        m: &mut Meter,
        k: &str,
        runs: &[Run],
        depth: usize,
        deny: &Set<String>,
    ) -> Option<Vec<Run>> {
        let b = self.b;
        let mut blocked = deny.clone();
        blocked.insert(k.into());
        for turn in 0..if depth == 0 { 4 } else { 2 } {
            if m.left(k) < 20 || self.history.len() >= 14 {
                return None;
            }
            let mov = self
                .allow
                .iter()
                .filter(|n| depth < 2 && !blocked.contains(*n) && m.left(n) > 100)
                .cloned()
                .collect::<Set<_>>();
            let before = m.work;
            let search = Search::build(b, runs, &mov, self.g).ok()?;
            // Enter through the far terminal first. Reverse after a failed displacement.
            let reverse = turn % 2 == 0;
            // Ranking penalty in micrometres of equivalent detour, not an electrical limit.
            let price = 12500;
            let proposal = search.path(k, m, reverse, if depth == 0 { 6900 } else { 4200 }, price);
            let Some(r) = proposal else {
                self.history.push(json!({"net":k,"turn":turn,"depth":depth,"cost":m.work-before,"result":"no_path"}));
                if turn >= 1 {
                    return None;
                }
                continue;
            };
            let mut clashes = runs
                .iter()
                .filter(|old| clashes(b, &r, old))
                .collect::<Vec<_>>();
            clashes
                .sort_by_key(|other| (!self.g.required.contains(&other.net), m.left(&other.net)));
            let released = clashes.iter().map(|n| n.net.clone()).collect::<Set<_>>();
            self.history.push(json!({"net":k,"turn":turn,"depth":depth,"cost":m.work-before,"released":released,"vias":r.vias.len()}));
            if !released.is_subset(&mov) || b.flight_length(&r).is_err() {
                continue;
            }
            let mut next = runs
                .iter()
                .filter(|r| !released.contains(&r.net))
                .cloned()
                .collect::<Vec<_>>();
            next.push(r.clone());
            let mut success = true;
            let mut hold = blocked.clone();
            for old in clashes {
                let n = &old.net;
                let start = m.work;
                if self.g.required.contains(n) {
                    let mut w = replay(b, &next).ok()?;
                    let cap = m.cap;
                    m.cap = cap.min(m.work.saturating_add(8000));
                    let mut check = None;
                    let result = if self.g.planes.contains(n) {
                        let mut bare = clip_plane(b, old, &r);
                        w.insert(&bare)
                            .and_then(|_| guard_pairs(&mut w, m, &mut bare, &next))
                            .and_then(|_| bridge(&mut w, m, &mut bare))
                            .and_then(|_| recover::supply(&mut w, n, &mut bare, m))
                            .and_then(|_| {
                                if self.check_cover {
                                    check = enclosure::check(&w, m, &bare, &next);
                                    if check.as_ref().is_some_and(|x| x.closed) {
                                        // Keep the orphan visible to the transfer pass.
                                        return Ok(());
                                    }
                                }
                                cover(&mut w, m, &mut bare)
                            })
                            .map(|_| bare)
                    } else {
                        remap::reconnect(&mut w, old, m)
                    };
                    m.cap = cap;
                    let mut event = json!({"net":n,"provisional":result.is_ok(),"issue":result.as_ref().err(),"missing":result.as_ref().ok().map(|r|orphans(b,r).into_iter().map(|i|&b.pins[i].id).collect::<Vec<_>>()),"cost":m.work-start});
                    if let Some(probe) = check {
                        event["enclosure"] = json!(probe);
                    }
                    self.history.push(event);
                    if let Ok(t) = result {
                        if self.g.transfer
                            && self.g.planes.contains(n)
                            && !orphans(b, &t).is_empty()
                        {
                            self.stalled.insert(n.clone());
                        }
                        next.push(t)
                    } else {
                        success = false
                    }
                } else if let Some(new) = self.augment(m, n, &next, depth + 1, &hold) {
                    next = new
                } else {
                    success = false
                }
                if !success {
                    blocked.insert(n.clone());
                    break;
                }
                hold.insert(n.clone());
            }
            if success {
                return Some(next);
            }
        }
        None
    }
}
pub(in crate::hdi::route::endpoints::bus) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &Goals,
    history: &mut Vec<Value>,
) -> Res<()> {
    let start = m.work;
    let mut todo = open
        .iter()
        .filter(|n| {
            !goals.protected.contains(*n)
                && !goals.required.contains(*n)
                && eligible(b, n)
                && runs.iter().all(|r| &r.net != *n)
        })
        .cloned()
        .collect::<Vec<_>>();
    todo.sort_by_key(|k| {
        let pins = &b.nets[k];
        let x = b.pins[pins[0]].at;
        let y = b.pins[pins[1]].at;
        x.taxicab(y)
    });
    // Reclaimed work changes later donor eligibility. Preserve the original
    // ordering while a coupled or length-constrained net still needs repair.
    let check_cover =
        goals.transfer && m.flight && open.iter().all(|k| !goals.protected.contains(k));
    let mut stalled = Set::new();
    let mut events = vec![];
    for k in todo {
        if m.work == m.cap {
            break;
        }
        let allow = runs
            .iter()
            .filter(|r| {
                !goals.protected.contains(&r.net)
                    && !open.contains(&r.net)
                    && (goals.required.contains(&r.net) || eligible(b, &r.net))
            })
            .map(|r| r.net.clone())
            .collect();
        let mut t = Transaction {
            b,
            g: goals,
            check_cover,
            history: vec![],
            allow,
            stalled: Set::new(),
        };
        let before = m.work;
        let mut accepted = false;
        let mut error = String::new();
        if let Some(next) = t.augment(m, &k, runs, 0, &Set::new()) {
            match b.verify(&next) {
                Ok(left) if !left.contains(&k) && left.iter().all(|n| open.contains(n)) => {
                    *open = left;
                    *runs = next;
                    accepted = true
                }
                Ok(left) => {
                    error = format!(
                        "lost {:?}",
                        left.into_iter()
                            .filter(|n| !open.contains(n))
                            .collect::<Vec<_>>()
                    )
                }
                Err(e) => error = e,
            }
        }
        if !accepted {
            stalled.extend(t.stalled.into_iter().map(|n| (k.clone(), n)));
        }
        events.push(json!({"net":k,"trials":t.history,"accepted":accepted,"error":error,"work":m.work-before}));
    }
    history.push(json!({"augment":events,"cost":m.work-start}));
    if goals.transfer && !stalled.is_empty() && m.work < m.cap {
        transfer::run(b, m, runs, open, goals, history, stalled)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn opt_in_explicit() {
        assert!(!parse::<Input>(&json!({"remap":true})).unwrap().augment);
        assert!(parse::<Input>(&json!({"augment":true})).unwrap().augment);
        for q in [
            json!({"augment":null}),
            json!({"augment":"true"}),
            json!({"augment":1}),
            json!({"augmet":true}),
        ] {
            assert!(parse::<Input>(&q).is_err());
        }
    }
}
