//! Explicit supply and reference requirements for an already matched bus.
//! The power role is a sink. A source alone can also be an enable signal.
use super::*;
pub(super) mod augment;
pub(super) mod face;
pub(super) mod junction;
mod remap;
mod swap;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    #[serde(default)]
    references: Vec<String>,
    #[serde(default)]
    remap: bool,
    #[serde(default)]
    augment: bool,
    #[serde(default)]
    transfer: bool,
    #[serde(default)]
    retune: bool,
}
pub(super) struct Goals {
    pub(super) retune: bool,
    pub(super) augment: bool,
    transfer: bool,
    remap: bool,
    planes: Set<String>,
    power: Set<String>,
    reference: Set<String>,
    passive_sources: Set<String>,
    pub(super) required: Set<String>,
    pub(super) protected: Set<String>,
    source_only: Set<String>,
}
impl Goals {
    // A transfer-only run must replay augmentation exactly before using donors.
    // Skipping enclosed goals reclaims work, which changes later donor eligibility.
    fn prune_enclosed(&self, flight: bool, open: &[String]) -> bool {
        self.retune && self.transfer && flight && open.iter().all(|k| !self.protected.contains(k))
    }

    pub(super) fn declare(b: &Board, q: &Value, enabled: bool) -> Res<Option<Self>> {
        let Some(object) = q.get("bus_domains") else {
            return Ok(None);
        };
        require(enabled, "domain access needs matched mesh")?;
        require(object.is_object(), "bus_domains must be an object")?;
        let input: Input = parse(object)?;
        require(
            !input.transfer || input.augment,
            "plane transfer needs bus_domains.augment",
        )?;
        let planes = b.d.planes.values().cloned().collect::<Set<_>>();
        let mut power = planes.clone();
        for p in &b.pins {
            if !p.net.is_empty() && matches!(p.role.as_str(), "power" | "ground") {
                power.insert(p.net.clone());
            }
        }
        // Include isolated source branches, e.g. internal regulator bypass.
        // A source driving a logic input is not classified by this rule.
        let mut passive_sources = Set::new();
        for (k, ids) in &b.nets {
            if !power.contains(k)
                && ids.iter().any(|&i| b.pins[i].role == "source")
                && ids
                    .iter()
                    .all(|&i| matches!(b.pins[i].role.as_str(), "source" | "passive"))
            {
                passive_sources.insert(k.clone());
            }
        }
        power.extend(passive_sources.clone());
        let protected =
            b.d.pairs
                .iter()
                .flat_map(|(a, z, _)| [a.clone(), z.clone()])
                .chain(b.d.coupled.iter().flat_map(|p| p.nets.clone()))
                .collect::<Set<_>>();
        require(power.is_disjoint(&protected), "power overlaps timing")?;
        let mut reference = Set::new();
        for k in input.references {
            let ids = b
                .nets
                .get(&k)
                .ok_or_else(|| format!("E_BUS unknown voltage reference {k}"))?;
            require(
                !power.contains(&k) && !protected.contains(&k) && reference.insert(k.clone()),
                &format!("conflicting or duplicate reference {k}"),
            )?;
            let roles = ids
                .iter()
                .map(|&j| b.pins[j].role.as_str())
                .collect::<Set<_>>();
            require(
                roles.contains("input")
                    && (roles.contains("passive") || roles.contains("source"))
                    && roles
                        .iter()
                        .all(|s| matches!(*s, "input" | "passive" | "source")),
                &format!("reference {k} needs declared input and passive or source terminals"),
            )?;
        }
        let required = power.union(&reference).cloned().collect::<Set<_>>();
        let source_only = b
            .pins
            .iter()
            .filter(|p| !p.net.is_empty() && p.role == "source" && !required.contains(&p.net))
            .map(|p| p.net.clone())
            .collect();
        Ok(Some(Self {
            retune: input.retune,
            augment: input.augment,
            transfer: input.transfer,
            remap: input.remap,
            planes,
            power,
            passive_sources,
            protected,
            required,
            reference,
            source_only,
        }))
    }
    pub(super) fn rank(&self, open: &[String]) -> [usize; 4] {
        let count = |keys: &Set<String>| open.iter().filter(|k| keys.contains(*k)).count();
        [
            count(&self.protected),
            count(&self.planes),
            count(&self.required),
            open.len(),
        ]
    }
    pub(super) fn report(&self, b: &Board, runs: &[Run], open: &[String]) -> Res<Value> {
        let world = replay(b, runs)?;
        let mut uncontacted = Map::new();
        for k in open.iter().filter(|k| self.required.contains(*k)) {
            let mut ids = Vec::new();
            for &i in &b.nets[k] {
                let p = &b.pins[i];
                let contact = fixed(p)
                    || world.marks.iter().filter(|m| m.pin == Some(i)).any(|m| {
                        world.near(m.s, m.l, 0).any(|(_, other)| {
                            other.pin != Some(i) && other.k == *k && m.s.touches(other.s)
                        })
                    });
                if !contact {
                    ids.push(&p.id)
                }
            }
            uncontacted.insert(k, ids);
        }
        let missing = |catalog: &Set<String>| {
            open.iter()
                .filter(|k| catalog.contains(*k))
                .cloned()
                .collect::<Vec<_>>()
        };
        let power = missing(&self.power);
        let refs = missing(&self.reference);
        let present = !self.reference.is_empty();
        let rank = self.rank(open);
        Ok(
            json!({"planes":self.planes,"power":self.power,"passive_sources":self.passive_sources,"references":self.reference,"source_only":self.source_only,
           "plane_open":missing(&self.planes),"power_open":power,"reference_open":refs,
           "power_ok":power.is_empty(),"reference_ok":present.then_some(refs.is_empty()),
           "joint_with_reference":present.then_some(rank[..3]==[0,0,0]),
           "open_counts_timing_planes_required_total":rank,"no_direct_copper_contact":uncontacted,
           "scope":"pin roles and declared voltage reference nets. Contact alone does not prove continuity, current capacity or voltage."}),
        )
    }
}

// A terminal and the end of its dogbone are different physical vertices
// in one component. Shared taps inherit the owning component immediately.
struct Root {
    at: Pt,
    levels: Vec<usize>,
    row: usize,
}

struct Links {
    list: Vec<Root>,
    run: Run,
    remain: usize,
}
impl Links {
    fn merge(&mut self, i: usize, j: usize, r: Run) {
        let (a, z) = (self.list[i].row, self.list[j].row);
        self.run.lines.extend(r.lines);
        self.run.vias.extend(r.vias);
        for v in &mut self.list {
            if v.row == z {
                v.row = a
            }
        }
        self.remain -= 1;
    }
    fn neighbors(&self) -> Vec<(i32, usize, usize)> {
        let mut pairs = Vec::new();
        for (i, a) in self.list.iter().enumerate() {
            for (j, z) in self.list[..i].iter().enumerate() {
                if a.row == z.row {
                    continue;
                }
                pairs.push((a.at.taxicab(z.at), i, j));
            }
        }
        pairs.sort();
        pairs
    }
}
fn initial(w: &mut World, k: &str, m: &mut Meter, fans: &Map<usize, Run>) -> Res<Links> {
    let b = w.b;
    let layers = (1..=b.n())
        .filter(|l| {
            !b.d.planes.contains_key(l) && m.layers.as_ref().is_none_or(|set| set.contains(l))
        })
        .collect::<Vec<_>>();
    let mut roots = Links {
        list: vec![],
        run: Run {
            net: k.to_string(),
            ..Run::default()
        },
        remain: b.nets[k].len(),
    };
    for (row, &i) in b.nets[k].iter().enumerate() {
        let p = &b.pins[i];
        roots.list.push(Root {
            at: p.at,
            levels: vec![p.l],
            row,
        });
        if m.left(k) == 0 {
            continue;
        }
        let mut fan = None;
        if let Some(r) = fans.get(&i)
            && !r.vias.is_empty()
        {
            m.spend(k, 1);
            if r.lines
                .iter()
                .all(|&(a, z, l)| w.clear(k, Shape::stroke(a, z, b.d.line), l))
                && r.vias.iter().all(|v| w.drill(k, v))
            {
                fan = Some(r.clone());
            }
        }
        if fan.is_none() {
            let max = m.left(k).min(100);
            let mut free = max;
            if let Some(link) = share(w, p, &mut free)
                && link.length() <= 3800
                && let Some(&(_, at, _)) = link.lines.last()
                && let Some(neighbor) = roots.list.iter().find(|x| x.at == at && x.levels.len() > 1)
            {
                let other = neighbor.row;
                w.insert(&link)?;
                m.spend(k, max - free);
                roots.run.lines.extend(link.lines);
                roots.list.last_mut().unwrap().row = other;
                roots.remain -= 1;
                continue;
            }
            fan = breakout(w, p, None, &mut free, false, true);
            m.spend(k, max - free);
        }
        if let Some(r) = fan
            && let Some(v) = r.vias.last()
        {
            w.insert(&r)?;
            roots.list.push(Root {
                at: v.at,
                levels: layers.clone(),
                row,
            });
            roots.run.lines.extend(r.lines);
            roots.run.vias.extend(r.vias);
        }
    }
    Ok(roots)
}
fn envelope(w: &World, k: &str, x: &Root, y: &Root, m: &mut Meter, turn: usize) -> Option<Run> {
    let b = w.b;
    let a = x.at;
    let z = y.at;
    let layers = x
        .levels
        .iter()
        .copied()
        .filter(|l| y.levels.contains(l))
        .collect::<Vec<_>>();
    if turn == 0 {
        for &l in &layers {
            for elbow in [Pt(a.0, z.1), Pt(z.0, a.1)] {
                if m.left(k) == 0 {
                    return None;
                }
                m.spend(k, 1);
                if [a, z]
                    .into_iter()
                    .all(|v| v == elbow || w.clear(k, Shape::stroke(v, elbow, b.d.line), l))
                {
                    let mut r = Run {
                        net: k.into(),
                        ..Default::default()
                    };
                    append(&mut r, a, elbow, l);
                    append(&mut r, elbow, z, l);
                    return Some(r);
                }
            }
        }
        return None;
    }
    if turn == 1 {
        return cluster::shortcut(w, k, a, z, &layers, m);
    }
    if turn == 2 || turn == 4 {
        let old = m.cap;
        let cap = if turn == 4 { 1100 } else { 350 };
        m.cap = m.cap.min(m.work.saturating_add(3 * cap));
        let through = x.levels.len() > 1 && y.levels.len() > 1;
        let way = if through {
            cluster::weave(w, k, a, z, &layers, m)
        } else {
            let active = (1..=b.n())
                .filter(|l| {
                    !b.d.planes.contains_key(l)
                        && m.layers.as_ref().is_none_or(|set| set.contains(l))
                })
                .collect::<Vec<_>>();
            let (f, t) = if let Some(&l) = layers.first() {
                (l, l)
            } else {
                (x.levels[0], y.levels[0])
            };
            cluster::search_layer(w, k, a, z, &active, m, Some((f, t)))
        };
        m.cap = old;
        return way;
    }
    for &l in &layers {
        let budget = m.left(k).min(180);
        if budget == 0 {
            return None;
        }
        let mut free = budget;
        let way = linked(w, k, a, z, (l, true, b.d.line), &mut free, &mut Map::new());
        m.spend(k, budget - free);
        if way.is_some() {
            return way;
        }
    }
    None
}
fn span(w: &mut World, k: &str, m: &mut Meter, fans: &Map<usize, Run>) -> Res<Links> {
    let roots = initial(w, k, m, fans)?;
    extend(w, k, m, roots)
}
fn extend(w: &mut World, k: &str, m: &mut Meter, mut roots: Links) -> Res<Links> {
    for turn in 0..5 {
        if roots.remain == 1 || m.left(k) == 0 {
            break;
        }
        let mut attempts = Map::new();
        for (_, i, j) in roots.neighbors() {
            if m.left(k) == 0 {
                break;
            }
            let x = &roots.list[i];
            let y = &roots.list[j];
            if x.row == y.row {
                continue;
            }
            let key = (x.row.min(y.row), x.row.max(y.row));
            let trials = attempts.entry(key).or_insert(0);
            if turn > 0 && *trials >= if turn <= 1 { 4 } else { 3 } {
                continue;
            }
            *trials += 1;
            let Some(r) = envelope(w, k, x, y, m, turn) else {
                continue;
            };
            w.insert(&r)?;
            roots.merge(i, j, r);
        }
    }
    Ok(roots)
}

fn clashes(b: &Board, leg: &Run, r: &Run) -> bool {
    let width = b.d.line;
    let gap = b.spacing(&leg.net).max(b.spacing(&r.net));
    let collision = |a: &Run, z: &Run| {
        a.lines.iter().any(|&(x, y, l)| {
            let line = Shape::stroke(x, y, width);
            z.vias
                .iter()
                .any(|v| line.too_close(Shape::circle(v.at, v.pad(l)), gap))
        })
    };
    collision(r, leg)
        || collision(leg, r)
        || leg.lines.iter().any(|&(x, y, l)| {
            let s = Shape::stroke(x, y, width);
            r.lines
                .iter()
                .any(|&(a, z, k)| l == k && s.too_close(Shape::stroke(a, z, width), gap))
        })
        || leg.vias.iter().any(|v| {
            r.vias.iter().any(|u| {
                !b.compatible(v, u)
                    || v.at.d2(u.at) < i64::from((v.anti + u.anti) / 2 + b.proc.min_line).pow(2)
            })
        })
}

fn shelter(w: &World, m: &mut Meter, k: &str, p: Pt, q: Pt, l: usize) -> Option<Run> {
    let old = m.cap;
    m.cap = old.min(m.work.saturating_add(900));
    let candidate = cluster::search_layer(w, k, p, q, &[l], m, Some((l, l))).or_else(|| {
        let max = m.left(k).min(360);
        let mut free = max;
        let path = linked(
            w,
            k,
            p,
            q,
            (l, true, w.b.d.line),
            &mut free,
            &mut Map::new(),
        );
        m.spend(k, max - free);
        path
    });
    m.cap = old;
    candidate
}

fn orphans(b: &Board, r: &Run) -> Vec<usize> {
    b.nets[&r.net]
        .iter()
        .copied()
        .filter(|&i| {
            let p = &b.pins[i];
            !fixed(p)
                && !r
                    .lines
                    .iter()
                    .any(|&(a, z, l)| p.l == l && (p.at == a || p.at == z))
        })
        .collect()
}

fn face_tips(b: &Board, r: &Run, l: usize) -> Vec<Pt> {
    r.vias
        .iter()
        .map(|v| v.at)
        .chain(r.lines.iter().filter(|e| e.2 == l).flat_map(|e| [e.0, e.1]))
        .chain(b.nets[&r.net].iter().filter_map(|&h| {
            let pin = &b.pins[h];
            (pin.l == l && fixed(pin)).then_some(pin.at)
        }))
        .collect::<Vec<_>>()
}

fn cover(w: &mut World, m: &mut Meter, r: &mut Run) -> Res<()> {
    let b = w.b;
    let k = &r.net;
    let mut pending = orphans(b, r);
    for round in 0..2 {
        let mut retry = Vec::new();
        for i in pending {
            let p = &b.pins[i];
            if m.left(k) == 0 {
                break;
            }
            let mut tips = face_tips(b, r, p.l);
            tips.sort_unstable_by_key(|&at| (at.d2(p.at), at));
            tips.dedup();
            let proposal = tips
                .iter()
                .take(if round == 0 { 6 } else { 12 })
                .find_map(|&z| shelter(w, m, k, p.at, z, p.l));
            if let Some(run) = proposal {
                w.insert(&run)?;
                r.lines.extend(run.lines);
            } else {
                retry.push(i)
            }
        }
        pending = retry;
        if pending.is_empty() {
            break;
        }
    }
    Ok(())
}

// Trim only edges too close to the proposed escape, plus islands that
// would otherwise have no physical root on the remaining plane barrels.
fn clip_plane(b: &Board, donor: &Run, taken: &Run) -> Run {
    let mut rest = donor.clone();
    rest.vias.retain(|v| {
        !clashes(
            b,
            taken,
            &Run {
                net: donor.net.clone(),
                vias: vec![v.clone()],
                ..Run::default()
            },
        )
    });
    let mut seen = Set::new();
    for v in &rest.vias {
        for l in 1..=b.n() {
            seen.insert((v.at, l));
        }
    }
    for &i in &b.nets[&donor.net] {
        let p = &b.pins[i];
        if fixed(p) {
            seen.insert((p.at, p.l));
        }
    }
    rest.lines.retain(|e| {
        !clashes(
            b,
            taken,
            &Run {
                net: donor.net.clone(),
                lines: vec![*e],
                ..Run::default()
            },
        )
    });
    let mut pending = std::mem::take(&mut rest.lines);
    while !pending.is_empty() {
        let len = pending.len();
        pending.retain(|&(a, z, l)| {
            if seen.contains(&(a, l)) || seen.contains(&(z, l)) {
                seen.insert((a, l));
                seen.insert((z, l));
                rest.lines.push((a, z, l));
                false
            } else {
                true
            }
        });
        if len == pending.len() {
            break;
        }
    }
    rest
}
// Offer a constrained pin one aperture. At most one plane can move,
// and all mandatory targets that were closed must still be closed.
fn preview(
    b: &Board,
    m: &mut Meter,
    runs: &[Run],
    k: &str,
    kept: &Map<usize, Run>,
    log: &mut Vec<Value>,
) -> Res<(Vec<Run>, Map<usize, Run>)> {
    let mut next = runs.to_vec();
    let pitch =
        b.d.coupled
            .iter()
            .find_map(|p| p.via_pitch_um)
            .unwrap_or(4 * b.d.grid);
    let mut taps = kept.clone();
    let open = b.verify(&next)?;
    let mut jobs = Vec::new();
    for &i in &b.nets[k] {
        let p = &b.pins[i];
        if !p.array {
            continue;
        }
        let mut slots = Vec::new();
        for x in [-pitch / 2, pitch / 2] {
            for y in [-pitch / 2, pitch / 2] {
                let at = p.at.plus(Pt(x, y));
                let shared = b.nets[k]
                    .iter()
                    .filter(|&&j| b.pins[j].at.d2(at) == i64::from(pitch).pow(2) / 2)
                    .count();
                slots.push((Reverse(shared), at));
            }
        }
        slots.sort();
        jobs.push((slots[0].0, i, slots))
    }
    jobs.sort();

    for (_, i, slots) in jobs {
        if m.left(k) < 2 {
            break;
        }
        let p = &b.pins[i];
        let w = build(b, &next, &taps)?;
        let mut free = m.left(k).min(120);
        let before = free;
        let direct = share(&w, p, &mut free).is_some()
            || breakout(&w, p, None, &mut free, false, true).is_some();
        m.spend(k, before - free);
        if direct {
            continue;
        }
        for (_, at) in slots {
            if m.left(k) == 0 {
                break;
            }
            let via = b.via(at, None);
            if b.validate(&via).is_err() {
                continue;
            }
            m.spend(k, 1);
            let leg = Run {
                net: k.to_string(),
                lines: vec![(p.at, at, p.l)],
                vias: vec![via],
                ..Run::default()
            };
            let ids = next
                .iter()
                .enumerate()
                .filter(|(_, r)| clashes(b, &leg, r))
                .map(|(i, _)| i)
                .collect::<Vec<_>>();
            if ids.len() != 1 {
                continue;
            }
            let id = ids[0];
            let old = &next[id];
            if m.left(&old.net) < 100 {
                continue;
            }
            let plane = b.plane(&old.net).is_some();
            if !plane {
                continue;
            }
            let mut proposed = next.clone();
            proposed.remove(id);
            let mut look = taps.clone();
            look.insert(i, leg.clone());
            let Ok(mut live) = build(b, &proposed, &look) else {
                continue;
            };
            let cost = m.work;
            let prior = m.cap;
            m.cap = m.cap.min(m.work.saturating_add(4200));
            let result = {
                let mut r = clip_plane(b, old, &leg);
                if live.insert(&r).is_ok()
                    && recover::supply(&mut live, &old.net, &mut r, m).is_ok()
                    && cover(&mut live, m, &mut r).is_ok()
                {
                    Some(r)
                } else {
                    None
                }
            };
            m.cap = prior;
            let mut event = json!({"pin":p.id,"slot":at,"occupant":old.net,"work":m.work-cost,"reassigned":false});
            if let Some(r) = result {
                proposed.insert(id, r);
                if let Ok(residual) = b.verify(&proposed)
                    && residual.iter().all(|n| open.contains(n))
                {
                    event["reassigned"] = json!(true);
                    log.push(event);
                    next = proposed;
                    taps = look;
                    break;
                }
            }
            log.push(event);
        }
    }
    taps.retain(|_, r| r.net == k);
    Ok((next, taps))
}

// The shortest distance between two components can point into a blocked
// corner. Try alternate physical endpoints from both components, then
// reverse the exploration direction. The meter still belongs to this net.
fn complete_gaps(w: &mut World, m: &mut Meter, k: &str, tree: &mut Links) {
    let candidates = tree.neighbors();
    for attempt in 0..3 {
        for &(_, i, j) in candidates.iter().take(256) {
            if m.left(k) < 2 || tree.remain <= 1 {
                return;
            }
            let x = &tree.list[i];
            let y = &tree.list[j];
            if x.row == y.row {
                continue;
            }
            let (x, y) = if attempt == 2 { (y, x) } else { (x, y) };
            let cap = m.cap;
            m.cap = cap.min(m.work.saturating_add(780));
            let path = envelope(w, k, x, y, m, if attempt == 0 { 0 } else { 4 });
            m.cap = cap;
            if let Some(path) = path
                && w.insert(&path).is_ok()
            {
                tree.merge(i, j, path);
            }
        }
    }
}
pub(super) fn reserve(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    fans: &mut Map<usize, Run>,
    trace: &mut Vec<Value>,
    goals: &Goals,
) -> Res<()> {
    let mut pending = b.verify(runs)?;
    let start = m.work;
    let mut jobs = Vec::new();
    for k in &goals.required {
        if !pending.contains(k) || b.plane(k).is_some() || !(5..=64).contains(&b.nets[k].len()) {
            continue;
        }
        let ids = &b.nets[k];
        let arrays = ids.iter().filter(|&&j| b.pins[j].array).count();
        if arrays == 0 {
            continue;
        }
        let orphan = ids.iter().any(|i| !fans.contains_key(i));
        jobs.push((!orphan, Reverse(ids.len()), k.clone()));
    }
    jobs.sort();
    let mut complete_trees = true;
    let mut report = Vec::new();
    for (complete, _, k) in jobs {
        let orphan = !complete;
        if m.left(&k) == 0 {
            complete_trees = false;
            report.push(json!({"net":k,"accepted":false,"reason":"budget"}));
            continue;
        }
        // Only uncommitted point-to-point reservations between arrays
        // can yield a place. Retain every timing and return conductor.
        let mut kept = fans.clone();
        kept.retain(|_, r| {
            if r.net == k || runs.iter().any(|j| j.net == r.net) {
                return false;
            }
            let ids = &b.nets[&r.net];
            ids.len() > 2 || !ids.iter().all(|&i| b.pins[i].array)
        });
        let before = m.work;
        let mut choices = Vec::new();
        let (changed, taps) = if orphan {
            preview(b, m, runs, &k, &kept, &mut choices)?
        } else {
            (runs.clone(), Map::new())
        };
        let mut w = build(b, &changed, &kept)?;
        let mut forced = fans.clone();
        forced.extend(taps);
        let prior = m.cap;
        m.cap = m.cap.min(m.work.saturating_add(19500));
        let mut result = span(&mut w, &k, m, &forced);
        let mut initial = None;
        if let Ok(ref mut tree) = result
            && tree.remain > 1
        {
            initial = Some(tree.remain);
            complete_gaps(&mut w, m, &k, tree);
        }
        m.cap = prior;
        let mut evt = json!({"net":k,"initial_access_gap":orphan,"retry_components":initial,"accepted":false,"tentative_plane_moves":choices});
        if let Ok(roots) = result {
            evt["groups"] = json!(roots.remain);
            let mut small = vec![];
            for v in &roots.list {
                if roots.list.iter().filter(|p| v.row == p.row).count() <= 2 {
                    small.push(v.at)
                }
            }
            evt["isolated"] = json!(small);
            if roots.remain == 1 {
                let mut proposed = changed;
                proposed.push(roots.run);
                if let Ok(left) = b.verify(&proposed)
                    && !left.contains(&k)
                    && left.iter().all(|n| pending.contains(n))
                {
                    let mut restored = build(b, &proposed, &kept)?;
                    let mut lost = Set::new();
                    for (&i, r) in fans.iter() {
                        if kept.contains_key(&i)
                            || proposed.iter().any(|q| q.net == r.net)
                            || lost.contains(&r.net)
                        {
                            continue;
                        }
                        if m.left(&r.net) == 0 {
                            lost.insert(r.net.clone());
                            continue;
                        }
                        m.spend(&r.net, 1);
                        if restored.insert(r).is_ok() {
                            kept.insert(i, r.clone());
                        } else {
                            lost.insert(r.net.clone());
                            kept.retain(|_, s| s.net != r.net);
                            restored = build(b, &proposed, &kept)?;
                        }
                    }
                    kept.retain(|_, s| !lost.contains(&s.net));
                    evt["accepted"] = json!(true);
                    evt["displaced"] = json!(lost);
                    *runs = proposed;
                    *fans = kept;
                    pending = left;
                }
            }
        }
        evt["expanded"] = json!(m.work - before);
        complete_trees &= !pending.contains(&k);
        report.push(evt)
    }
    trace.push(json!({"domain_trees":report,"cost":m.work-start}));
    if goals.remap && m.work < m.cap {
        // Only automatic ordinary-array recovery can use this reserve.
        // Keep all work available for incomplete matched nets or supply trees.
        let automatic = complete_trees
            && goals.retune
            && b.d.rules.priority.is_empty()
            && pending.iter().all(|k| !goals.protected.contains(k));
        let keep = if automatic {
            junction::reserve(b, m, runs, goals)
        } else {
            Map::new()
        };
        // Keep a small allowance for local detours around a displaced
        // return barrel. Only trees that would exhaust this share during
        // remap need protection through the recursive exchange.
        let mut local = Map::new();
        if automatic && goals.transfer && m.flight {
            for r in runs.iter() {
                let k = &r.net;
                if r.vias.len() >= 2
                    && goals.power.contains(k)
                    && !goals.planes.contains(k)
                    && !m.held.contains_key(k)
                {
                    let fuel = (m.per_net / 32).min(m.left(k));
                    if fuel > 0 {
                        local.insert(k.clone(), fuel);
                    }
                }
            }
            m.held.extend(local.clone());
        }
        remap::retry(b, m, runs, fans, trace, goals)?;
        local.retain(|k, _| {
            if m.left(k) > 0 {
                m.held.remove(k);
                false
            } else {
                true
            }
        });
        // relaunch releases all holds before local recovery. Connected
        // trees cannot enter its list of unresolved signal candidates.
        if !local.is_empty()
            && let Some(stage) = trace.last_mut()
        {
            stage["repair_reserved"] = json!(local);
        }
        for k in keep.keys() {
            m.held.remove(k);
        }
        if !keep.is_empty()
            && let Some(remap) = trace.last_mut()
        {
            remap["tree_reserved"] = json!(keep);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn timing_repair_is_optional_and_typed() {
        assert!(!parse::<Input>(&json!({})).unwrap().retune);
        assert!(parse::<Input>(&json!({"retune":true})).unwrap().retune);
        for invalid in [json!(null), json!("true"), json!(1)] {
            assert!(parse::<Input>(&json!({"retune":invalid})).is_err());
        }
    }
    fn sample_goals() -> Goals {
        Goals {
            retune: false,
            augment: false,
            transfer: false,
            remap: false,
            planes: Set::from(["g".into()]),
            power: Set::from(["g".into(), "v".into()]),
            reference: Set::from(["r".into()]),
            required: Set::from(["g".into(), "v".into(), "r".into()]),
            protected: Set::from(["d".into()]),
            source_only: Set::new(),
            passive_sources: Set::new(),
        }
    }
    #[test]
    fn only_retuned_transfers_can_prune_after_timing_closes() {
        let mut goals = sample_goals();
        goals.augment = true;
        let ordinary = ["x".to_owned()];
        goals.transfer = true;
        assert!(!goals.prune_enclosed(true, &ordinary));
        goals.retune = true;
        assert!(goals.prune_enclosed(true, &ordinary));
        assert!(!goals.prune_enclosed(false, &ordinary));
        assert!(!goals.prune_enclosed(true, &["d".into()]));
        goals.transfer = false;
        assert!(!goals.prune_enclosed(true, &ordinary));
    }
    #[test]
    fn lower_open_count_cannot_replace_a_closed_domain() {
        let goals = sample_goals();
        let ordinary = goals.rank(&["x".into(), "y".into()]);
        assert!(ordinary < goals.rank(&["r".into()]));
        assert!(ordinary < goals.rank(&["v".into()]));
        assert!(goals.rank(&["v".into()]) < goals.rank(&["g".into()]));
        assert!(goals.rank(&["g".into()]) < goals.rank(&["d".into()]));
    }
    #[test]
    fn a_launch_and_its_terminal_are_one_component() {
        let via = Root {
            at: Pt(400, 400),
            levels: vec![1, 3, 4],
            row: 0,
        };
        let pin = Root {
            at: Pt(0, 0),
            levels: vec![1],
            row: 0,
        };
        let far = Root {
            at: Pt(800, 400),
            levels: vec![1],
            row: 1,
        };
        let last = Root {
            at: Pt(2400, 400),
            levels: vec![1],
            row: 2,
        };
        let mut groups = Links {
            list: vec![pin, via, far, last],
            run: Run::default(),
            remain: 3,
        };
        let mut leg = Run::default();
        append(&mut leg, Pt(400, 400), Pt(800, 400), 1);
        groups.merge(1, 2, leg);
        assert_eq!(groups.remain, 2);
        assert_eq!(groups.list[0].row, groups.list[2].row);
        assert_eq!(
            groups.neighbors(),
            vec![(1600, 3, 2), (2000, 3, 1), (2800, 3, 0)]
        );
        assert_eq!(groups.run.lines, vec![(Pt(400, 400), Pt(800, 400), 1)]);
    }
}
