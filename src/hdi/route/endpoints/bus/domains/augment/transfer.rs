//! A plane aperture and the access barrel at the other array are a coupled
//! allocation. Reuse an incumbent's existing buried route up to its first
//! relay, and only commit if both displaced owners can be restored.
use super::*;
use std::collections::{HashSet, VecDeque};

struct Seed {
    reverse: bool,
    leg: Run,
}
fn rays(net: &str, p: &Pin, at: Pt, b: &Board) -> Vec<Run> {
    let delta = at.minus(p.at);
    let span = delta.0.abs().min(delta.1.abs());
    let diag = Pt(delta.0.signum() * span, delta.1.signum() * span);
    let mut opts = Vec::new();
    for bend in [
        p.at.plus(diag),
        at.minus(diag),
        Pt(p.at.0, at.1),
        Pt(at.0, p.at.1),
    ] {
        let mut leg = Run {
            net: net.into(),
            vias: vec![b.via(at, None)],
            ..Run::default()
        };
        append(&mut leg, p.at, bend, p.l);
        append(&mut leg, bend, at, p.l);
        if !opts.iter().any(|r: &Run| r.lines == leg.lines) {
            opts.push(leg)
        }
    }
    opts
}

fn spare(m: &mut Meter, k: &str) -> bool {
    if m.left(k) == 0 {
        return false;
    }
    m.spend(k, 1);
    true
}

// A line through a pad centre already touches it. Expose the centre as a
// vertex before auditing continuity. Do not add a trace or move the pin.
fn expose(b: &Board, plane: &mut Run) -> bool {
    for i in orphans(b, plane) {
        let p = &b.pins[i];
        let Some(e) = plane
            .lines
            .iter_mut()
            .find(|e| e.2 == p.l && Shape::stroke(e.0, e.1, 0).touches(Shape::circle(p.at, 0)))
        else {
            return false;
        };
        let tail = e.1;
        e.1 = p.at;
        plane.lines.push((p.at, tail, p.l));
    }
    true
}

// The two searches meet on one unbroken physical layer. Each interval
// expansion and each collision probe consumes one work unit.
#[derive(Default)]
struct Stats {
    spans: usize,
    probes: usize,
}
// Both through holes carry the same accession. Grow maximal clear
// horizontal / vertical segments on each legal layer from either end.
#[allow(clippy::too_many_arguments)]
fn strips(
    w: &World,
    k: &str,
    a: Pt,
    z: Pt,
    layers: &[usize],
    m: &mut Meter,
    pitch: i32,
    stats: &mut Stats,
) -> Option<Run> {
    type Key = (Pt, usize);
    let b = w.b;
    let step = (pitch / 2).max(b.d.gap + b.d.line);
    let ids = b.nets[k]
        .iter()
        .filter_map(|&i| b.pins[i].id.split('.').next())
        .collect::<Set<_>>();
    let (mut xs, mut ys) = cluster::lattice(b, a, z);
    for p in &b.pins {
        if !p.array || p.id.split('.').next().is_none_or(|id| !ids.contains(id)) {
            continue;
        }
        xs.extend([p.at.0 - 2 * pitch, p.at.0, p.at.0 + 2 * pitch]);
        ys.extend([p.at.1 - 2 * pitch, p.at.1, p.at.1 + 2 * pitch]);
    }
    for (axis, f, t) in [(&mut xs, a.0, z.0), (&mut ys, a.1, z.1)] {
        let lo = *axis.iter().min()?;
        let hi = *axis.iter().max()?;
        for base in [f, t] {
            axis.extend(((lo - base) / step..=(hi - base) / step).map(|i| base + i * step));
        }
        axis.sort_unstable();
        axis.dedup();
    }
    let mut parent = [HashMap::<Key, Key>::new(), HashMap::<Key, Key>::new()];
    let mut swept = [HashSet::new(), HashSet::new()];
    let mut queue = [VecDeque::new(), VecDeque::new()];
    for (i, at) in [a, z].into_iter().enumerate() {
        for &layer in layers {
            parent[i].insert((at, layer), (at, layer));
            for d in [false, true] {
                queue[i].push_back(((at, layer), d));
            }
        }
    }
    let mut side = 0;
    while !queue[0].is_empty() && !queue[1].is_empty() {
        side = if queue[0].len() == queue[1].len() {
            1 - side
        } else {
            usize::from(queue[1].len() < queue[0].len())
        };
        let ((at, l), v) = queue[side].pop_front()?;
        if !swept[side].insert((at, l, v)) {
            continue;
        }
        if !spare(m, k) {
            return None;
        }
        stats.spans += 1;
        let (axis, start) = if v { (&ys, at.1) } else { (&xs, at.0) };
        let id = axis.binary_search(&start).ok()?;
        for positive in [false, true] {
            let extent = if positive { axis.len() - id - 1 } else { id };
            let cell = |t: usize| {
                let i = if positive { id + t } else { id - t };
                if v {
                    Pt(at.0, axis[i])
                } else {
                    Pt(axis[i], at.1)
                }
            };
            let mut lo = 0;
            let mut hi = extent + 1;
            // Every prefix of a clear stroke is clear. Binary search the
            // maximal interval and bill every whole-stroke collision probe.
            while hi - lo > 1 {
                let mid = lo + (hi - lo) / 2;
                if !spare(m, k) {
                    return None;
                }
                stats.probes += 1;
                if w.clear(k, Shape::stroke(at, cell(mid), b.d.line), l) {
                    lo = mid
                } else {
                    hi = mid
                }
            }
            for j in 1..=lo {
                let p = cell(j);
                if !swept[side].insert((p, l, v)) {
                    break;
                }
                if let std::collections::hash_map::Entry::Vacant(slot) = parent[side].entry((p, l))
                {
                    slot.insert((at, l));
                    if parent[1 - side].contains_key(&(p, l)) {
                        let mut wire = Run {
                            net: k.to_owned(),
                            ..Run::default()
                        };
                        for rev in &parent {
                            let mut node = (p, l);
                            while rev[&node] != node {
                                let previous = rev[&node];
                                append(&mut wire, node.0, previous.0, l);
                                node = previous;
                            }
                        }
                        return Some(wire);
                    }
                    queue[side].push_back(((p, l), !v));
                }
            }
        }
    }
    None
}
// Interlock two terminal apertures at once. Keep the incumbent's inner trunk
// to its first relay and hand it to the entrant only after rechecking launch.
fn stem(b: &Board, old: &Run, p: &Pin, at: Pt) -> Option<(Run, Pt)> {
    let mut out = Run {
        net: p.net.clone(),
        vias: vec![b.via(at, None)],
        ..Default::default()
    };
    append(&mut out, p.at, at, p.l);
    let mut node = at;
    let mut last = None;
    loop {
        let mut next =
            old.lines.iter().enumerate().filter(|(i, (x, y, l))| {
                *l != p.l && (node == *x || node == *y) && Some(*i) != last
            });
        let (j, &(x, y, l)) = next.next()?;
        if next.next().is_some() {
            return None;
        }
        out.lines.push((x, y, l));
        node = if x == node { y } else { x };
        last = Some(j);
        if out.lines.len() > old.lines.len() + 1 {
            return None;
        }
        if let Some(v) = old.vias.iter().find(|v| v.at == node) {
            out.vias.push(v.clone());
            return Some((out, node));
        }
    }
}

// Only this scratch world sees these barrels. Protect contested drill
// sites while shortening a run. No fanout or actual access is assumed.
fn guard_shared(w: &mut World, open: &[String], k: &str, m: &mut Meter) -> (usize, Vec<Pt>) {
    let b = w.b;
    let half =
        b.d.coupled
            .iter()
            .find_map(|v| v.via_pitch_um)
            .unwrap_or(4 * b.d.grid)
            / 2;
    let mut sites = Map::<Pt, Set<&str>>::new();
    for n in open.iter().filter(|n| m.array_radius.contains_key(*n)) {
        for i in &b.nets[n] {
            let at = b.pins[*i].at;
            for dx in [-3, -1, 1, 3] {
                for dy in [-3, -1, 1, 3] {
                    sites
                        .entry(at.plus(Pt(dx * half, dy * half)))
                        .or_default()
                        .insert(n);
                }
            }
        }
    }
    let mut targets = sites
        .into_iter()
        .filter(|(_, ns)| ns.len() > 1)
        .collect::<Vec<_>>();
    targets.sort_by_key(|(_, owners)| Reverse(owners.len()));
    let mut kept = vec![];
    let before = m.work;
    for (at, owners) in targets {
        if !spare(m, k) {
            break;
        }
        let v = b.via(at, None);
        if b.validate(&v).is_err() {
            continue;
        }
        let net = owners
            .into_iter()
            .max_by_key(|n| b.spacing(n))
            .unwrap()
            .to_owned();
        let marker = Run {
            net,
            vias: vec![v],
            ..Run::default()
        };
        if w.insert(&marker).is_ok() {
            kept.push(at);
        }
    }
    (m.work - before, kept)
}

// Shorten a single exposed run between two existing barrels after a
// successful exchange. Preserve all layer transitions and every launch.
fn tighten(
    b: &Board,
    runs: &mut [Run],
    index: usize,
    open: &[String],
    m: &mut Meter,
    history: &mut Vec<Value>,
) -> Option<f64> {
    let r = &runs[index];
    let k = &r.net;
    let original = b.flight(r).ok()?;
    let mut options = vec![];
    for &layer in original.layer_um.keys() {
        if b.nets[k].iter().any(|&i| b.pins[i].l == layer) {
            continue;
        }
        let mut counts = Map::new();
        for &(a, z, l) in &r.lines {
            if l == layer {
                for pt in [a, z] {
                    *counts.entry(pt).or_insert(0usize) += 1;
                }
            }
        }
        let taps = r
            .vias
            .iter()
            .filter(|v| counts.contains_key(&v.at))
            .map(|v| v.at)
            .collect::<Vec<_>>();
        let &[a, z] = taps.as_slice() else { continue };
        if counts
            .iter()
            .any(|(&p, &n)| n != if p == a || p == z { 1 } else { 2 })
        {
            continue;
        }
        let over = |x: i32, u: i32, v: i32| (x - u.max(v)).max(u.min(v) - x).max(0);
        let offset = counts
            .keys()
            .map(|p| over(p.0, a.0, z.0).max(over(p.1, a.1, z.1)))
            .max()
            .unwrap_or_default();
        if offset > 0 {
            options.push((offset, layer, a, z));
        }
    }
    let (offset, layer, a, z) = options.into_iter().max()?;
    let mut w = replay(b, runs).ok()?;
    let start = m.work;
    let (probes, kept) = guard_shared(&mut w, open, k, m);
    let path = cluster::search_grid(
        &w,
        k,
        [a, z],
        &[layer],
        m,
        Some((layer, layer)),
        Some(cluster::Grid::Detour(offset)),
    );
    let mut row = json!({"net":k,"cost":m.work-start,"layer":layer,"ends":[a,z],"offset_um":offset,"shared_probes":probes,"shared_sites":kept,"prior_um":original.total(),"accepted":false});
    let improved = path.and_then(|leg| {
        if !leg.vias.is_empty() {
            return None;
        }
        let mut next = r.clone();
        next.lines.retain(|e| e.2 != layer);
        next.lines.extend(leg.lines);
        let flight = b.flight(&next).ok()?;
        if flight.hops != original.hops || flight.total() >= original.total() - 1e-8 {
            return None;
        }
        Some((next, flight.total()))
    });
    if let Some((next, length)) = improved {
        let old = std::mem::replace(&mut runs[index], next);
        if b.verify(runs).is_ok_and(|left| left == open) {
            row["accepted"] = json!(true);
            row["length_um"] = json!(length);
            history.push(row);
            return Some(length);
        }
        runs[index] = old;
    }
    history.push(row);
    None
}

// A donor has one adjacent barrel left at the far array. Connect it to
// the new launch without retracing a stale fragment of its previous route.
struct Trial<'a> {
    b: &'a Board,
    g: &'a Goals,
    pitch: i32,
    layers: Vec<usize>,
    metrics: Stats,
    events: Vec<Value>,
}
impl Trial<'_> {
    fn restore(
        &mut self,
        w: &World,
        m: &mut Meter,
        old: &Run,
        alt: &Run,
        other: &Pin,
    ) -> Option<Run> {
        let b = self.b;
        let k = &old.net;
        for last in &old.vias {
            if last.at.d2(other.at) > i64::from(self.pitch).pow(2) {
                continue;
            }
            for end in rays(k, other, last.at, b) {
                if !spare(m, k) {
                    return None;
                }
                if !w.drill(k, last)
                    || end
                        .lines
                        .iter()
                        .any(|&(a, z, l)| !w.clear(k, Shape::stroke(a, z, b.d.line), l))
                {
                    continue;
                }
                if let Some(mut route) = strips(
                    w,
                    k,
                    alt.vias[0].at,
                    last.at,
                    &self.layers,
                    m,
                    self.pitch,
                    &mut self.metrics,
                ) {
                    route.lines.extend(end.lines);
                    route.lines.extend(&alt.lines);
                    route.vias.extend(end.vias);
                    route.vias.extend(alt.vias.clone());
                    return Some(route);
                }
            }
        }
        None
    }
    fn relay(
        &mut self,
        m: &mut Meter,
        runs: &[Run],
        open: &[String],
        seed: &Seed,
        plane: &Run,
    ) -> Option<(Vec<Run>, Vec<String>)> {
        let b = self.b;
        let k = &seed.leg.net;
        let p = &b.pins[b.nets[k][usize::from(!seed.reverse)]];
        let step = self.pitch / 2;
        for old in runs {
            let n = &old.net;
            if !eligible(b, n)
                || open.contains(n)
                || self.g.protected.contains(n)
                || self.g.required.contains(n)
                || m.left(n) == 0
            {
                continue;
            }
            for v in &old.vias {
                let delta = v.at.minus(p.at);
                if delta.0.abs() != step || delta.1.abs() != step {
                    continue;
                }
                if !spare(m, k) {
                    return None;
                }
                let Some((mut path, at)) = stem(b, old, p, v.at) else {
                    continue;
                };
                path.vias.extend(seed.leg.vias.clone());
                path.lines.extend(&seed.leg.lines);
                let others = runs
                    .iter()
                    .filter(|r| r.net != *n)
                    .cloned()
                    .collect::<Vec<_>>();
                let mut w = replay(b, &others).ok()?;
                if w.insert(&path).is_err() {
                    continue;
                }
                for (id, &j) in b.nets[n].iter().enumerate() {
                    let pin = &b.pins[j];
                    if pin.at.d2(v.at) > i64::from(self.pitch).pow(2) {
                        continue;
                    }
                    for dx in [-step, step] {
                        for dy in [-step, step] {
                            let z = pin.at.plus(Pt(dx, dy));
                            let via = b.via(z, None);
                            if m.left(k) == 0 || m.left(&plane.net) == 0 {
                                return None;
                            }
                            if !spare(m, n) {
                                break;
                            }
                            if !w.drill(n, &via)
                                || !w.clear(n, Shape::stroke(pin.at, z, b.d.line), pin.l)
                            {
                                continue;
                            }
                            let mut alt = Run {
                                net: n.to_owned(),
                                vias: vec![via],
                                ..Default::default()
                            };
                            append(&mut alt, pin.at, z, pin.l);
                            // Release only conflicting surface edges of this same plane.
                            // No second barrel may be taken or other network displaced.
                            m.spend(&plane.net, 1);
                            let mut trimmed = clip_plane(b, plane, &alt);
                            if trimmed.vias.len() != plane.vias.len() || !expose(b, &mut trimmed) {
                                continue;
                            }
                            let mut tmp = others.clone();
                            tmp.push(path.clone());
                            tmp.push(alt.clone());
                            tmp.push(trimmed.clone());
                            let Ok(mut w) = replay(b, &tmp) else { continue };
                            let far = seed.leg.vias[0].at;
                            let mut event =
                                json!({"donor":n,"old":v.at,"new":z,"relay":at,"plane_tap":far});
                            let Some(mut route) = strips(
                                &w,
                                k,
                                at,
                                far,
                                &self.layers,
                                m,
                                self.pitch,
                                &mut self.metrics,
                            ) else {
                                event["blocked"] = json!("entry corridor");
                                self.events.push(event);
                                continue;
                            };
                            if w.insert(&route).is_err() {
                                continue;
                            }
                            route.vias.extend(path.vias.clone());
                            route.lines.extend(&path.lines);
                            let farpin = &b.pins[b.nets[n][1 - id]];
                            let Some(rebuilt) = self.restore(&w, m, old, &alt, farpin) else {
                                event["blocked"] = json!("donor corridor");
                                self.events.push(event);
                                continue;
                            };
                            let Ok(new_length) = b.flight_length(&rebuilt) else {
                                continue;
                            };
                            let Ok(target) = b.flight_length(&route) else {
                                continue;
                            };
                            let mut candidate = others.clone();
                            candidate.push(trimmed);
                            candidate.push(route);
                            candidate.push(rebuilt);
                            let ok = b.verify(&candidate);
                            if let Ok(missing) = ok
                                && !missing.contains(k)
                                && missing.iter().all(|x| open.contains(x))
                            {
                                let mut refinements = vec![];
                                let end = candidate.len();
                                let target = tighten(
                                    b,
                                    &mut candidate,
                                    end - 2,
                                    &missing,
                                    m,
                                    &mut refinements,
                                )
                                .unwrap_or(target);
                                let new_length = tighten(
                                    b,
                                    &mut candidate,
                                    end - 1,
                                    &missing,
                                    m,
                                    &mut refinements,
                                )
                                .unwrap_or(new_length);
                                if !refinements.is_empty() {
                                    event["refinements"] = json!(refinements);
                                }
                                event["accepted"] = json!(true);
                                event["signal_um"] = json!(target);
                                event["donor_um"] =
                                    json!([b.flight_length(old).ok(), Some(new_length)]);
                                self.events.push(event);
                                return Some((candidate, missing));
                            }
                            event["blocked"] = json!("board verification");
                            self.events.push(event);
                        }
                    }
                }
            }
        }
        None
    }
    fn offer(
        &mut self,
        m: &mut Meter,
        k: &str,
        n: &str,
        runs: &[Run],
        open: &[String],
    ) -> Res<Option<(Vec<Run>, Vec<String>)>> {
        let b = self.b;
        let Some(plane) = runs.iter().find(|r| r.net == n) else {
            return Ok(None);
        };
        let mut order = Vec::new();
        for (s, &i) in b.nets[k].iter().enumerate() {
            let p = &b.pins[i];
            for v in &plane.vias {
                if v.at.d2(p.at) > i64::from(3 * self.pitch).pow(2) {
                    continue;
                }
                for leg in rays(k, p, v.at, b) {
                    let bent = v.at.0 != p.at.0 && v.at.1 != p.at.1;
                    order.push((
                        (bent, leg.length(), leg.lines.len(), s, v.at),
                        Seed {
                            reverse: s == 1,
                            leg,
                        },
                    ));
                }
            }
        }
        order.sort_by_key(|x| x.0);
        let peers = runs
            .iter()
            .filter(|r| r.net != n)
            .cloned()
            .collect::<Vec<_>>();
        for (_, launch) in order {
            if m.left(n) == 0 || !spare(m, k) {
                break;
            }
            let mut w = replay(b, &peers)?;
            if w.insert(&launch.leg).is_err() {
                continue;
            }
            m.spend(n, 1);
            let mut adjusted = clip_plane(b, plane, &launch.leg);
            if w.insert(&adjusted).is_err() {
                continue;
            }
            let prior = m.cap;
            m.cap = prior.min(m.work.saturating_add(950));
            let status = guard_pairs(&mut w, m, &mut adjusted, &peers)
                .and_then(|_| bridge(&mut w, m, &mut adjusted));
            m.cap = prior;
            if status.is_err() || !orphans(b, &adjusted).is_empty() {
                continue;
            }
            let mut test = peers.clone();
            test.push(adjusted.clone());
            if !b.verify(&test).is_ok_and(|r| r == open) {
                continue;
            }
            if let Some(result) = self.relay(m, &peers, open, &launch, &adjusted) {
                return Ok(Some(result));
            }
        }
        Ok(None)
    }
}
pub(super) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &Goals,
    history: &mut Vec<Value>,
    stalled: Set<(String, String)>,
) -> Res<()> {
    let start = m.work;
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|p| p.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    let layers = (1..=b.n())
        .filter(|l| !b.d.planes.contains_key(l) && m.layers.as_ref().is_none_or(|u| u.contains(l)))
        .collect::<Vec<_>>();
    let mut trial = Trial {
        b,
        g: goals,
        pitch,
        layers,
        metrics: Stats::default(),
        events: Vec::new(),
    };
    let mut tasks = stalled.into_iter().collect::<Vec<_>>();
    tasks.sort_by_key(|(k, n)| Reverse(m.left(n).min(m.left(k))));
    let mut report = Vec::new();
    for (k, n) in tasks {
        if !open.contains(&k)
            || open.contains(&n)
            || m.left(&k) == 0
            || m.left(&n) == 0
            || runs.iter().any(|r| r.net == k)
        {
            continue;
        }
        let spent = m.spent.clone();
        let before = m.work;
        let result = trial.offer(m, &k, &n, runs, open)?;
        let charges = m
            .spent
            .iter()
            .filter_map(|(x, &bill)| {
                let diff = bill - spent.get(x).copied().unwrap_or(0);
                (diff > 0).then_some((x, diff))
            })
            .collect::<Map<_, _>>();
        report.push(json!({"net":k,"plane":n,"work":m.work-before,"charges":charges,"spans":trial.metrics.spans,"probes":trial.metrics.probes,"events":std::mem::take(&mut trial.events),"accepted":result.is_some()}));
        trial.metrics = Stats::default();
        if let Some((proposal, left)) = result {
            *runs = proposal;
            *open = left;
        }
    }
    history.push(json!({"transfer":report,"cost":m.work-start}));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn input_gate() {
        assert!(!parse::<Input>(&json!({"augment":true})).unwrap().transfer);
        assert!(
            parse::<Input>(&json!({"augment":true,"transfer":true}))
                .unwrap()
                .transfer
        );
        for invalid in [json!("true"), json!(1), Value::Null, json!([])] {
            assert!(parse::<Input>(&json!({"transfer":invalid})).is_err());
        }
    }
}
