//! Exchange a two-barrel section with an ordinary signal. Keep the donor's
//! far copper and every plane barrel. Search a remote access hole between
//! adjacent drill keepouts, where the ordinary routing lattice may miss it.
use super::*;
use transfer::rays;

struct Section {
    taken: Run,
    rest: Run,
    back: Pt,
    layer: usize,
}

// Walk an unbranched chain. A coincident line on another layer cannot
// change the walk until there is a physical barrel at the current point.
fn split(old: &Run, from: Pt, face: usize) -> Option<Section> {
    let mut rest = old.clone();
    let mut taken = Run::default();
    let mut at = from;
    let mut level = Some(face);
    while !rest.lines.is_empty() {
        let mut edges = rest
            .lines
            .iter()
            .enumerate()
            .filter(|(_, (a, z, l))| (*a == at || *z == at) && level.is_none_or(|u| u == *l));
        let (i, &(a, z, l)) = edges.next()?;
        if edges.next().is_some() {
            return None;
        }
        rest.lines.remove(i);
        at = if a == at { z } else { a };
        if taken.vias.len() == 1 {
            taken.lines.push((a, z, l));
        }
        level = Some(l);
        if let Some(j) = rest.vias.iter().position(|v| v.at == at) {
            if taken.vias.len() == 2 {
                return Some(Section {
                    taken,
                    rest,
                    back: at,
                    layer: l,
                });
            }
            taken.vias.push(rest.vias.remove(j));
            level = None;
        } else if taken.vias.is_empty() {
            // Only replace a single straight surface escape.
            return None;
        }
    }
    None
}

fn rise(separation: i32, half: i32) -> Option<i32> {
    let sq = i64::from(separation).pow(2) - i64::from(half).pow(2);
    if sq <= 0 {
        return None;
    }
    let root = sq.isqrt();
    i32::try_from(root + i64::from(root * root != sq)).ok()
}

fn windows(w: &World, far: &Pin, h: i32, reach: i32) -> Set<(i64, Pt, Pt)> {
    let b = w.b;
    let via = b.via(far.at, None);
    let spacing = (via.anti + b.plane_web())
        .max(via.tool + b.proc.hole_gap + b.d.rules.drill_reserve_um.unwrap_or(0))
        .max(via.land + b.spacing(&far.net));
    let mut sites = Set::new();
    let Some(offset) = rise(spacing, h) else {
        return sites;
    };
    let centers = w
        .holes
        .iter()
        .filter_map(|(_, v)| (*v == b.via(v.at, None)).then_some(v.at))
        .collect::<Set<_>>();
    for &at in &centers {
        for step in [Pt(2 * h, 0), Pt(0, 2 * h)] {
            if !centers.contains(&at.plus(step)) {
                continue;
            }
            for side in [-offset, offset] {
                let site = at.plus(if step.0 == 0 {
                    Pt(side, h)
                } else {
                    Pt(h, side)
                });
                let d = site.d2(far.at);
                if d <= i64::from(reach).pow(2) {
                    let axis = if step.0 == 0 {
                        Pt(side.signum(), 0)
                    } else {
                        Pt(0, side.signum())
                    };
                    sites.insert((d, site, axis));
                }
            }
        }
    }
    sites
}

struct Exchange<'a> {
    section: Section,
    owner: &'a Pin,
    pin: &'a Pin,
    far: &'a Pin,
    layers: &'a [usize],
    half: i32,
    index: usize,
    reach: i32,
}

impl Exchange<'_> {
    fn finish(&self, w: &World, m: &mut Meter, signal: &mut Run, row: &mut Value) -> Res<()> {
        let b = w.b;
        let k = &signal.net;
        let exit = signal.vias[1].at;
        let mut log = vec![];
        let mut probes = 0;
        for (_, site, axis) in windows(w, self.far, self.half, self.reach) {
            if m.left(k) == 0 {
                break;
            }
            m.spend(k, 1);
            probes += 1;
            let hole = b.via(site, None);
            if b.validate(&hole).is_err() || !w.drill(k, &hole) {
                continue;
            }
            // Move away from tangency. Check each integer centre on this
            // normal until the next obstruction or the local probe limit.
            // The midpoint was checked too. No interpolation across gaps.
            let first = probes;
            let mut span = 0;
            for step in 1..=32 {
                if m.left(k) == 0 {
                    break;
                }
                m.spend(k, 1);
                probes += 1;
                let p = site.plus(Pt(axis.0 * step, axis.1 * step));
                let next = b.via(p, None);
                if p.d2(self.far.at) > i64::from(self.reach).pow(2)
                    || b.validate(&next).is_err()
                    || !w.drill(k, &next)
                {
                    break;
                }
                span = step;
            }
            let offset = (span + 1) / 2;
            let center = site.plus(Pt(axis.0 * offset, axis.1 * offset));
            let mut trial = json!({"site":center,"first":site,"axis":axis,"span_um":span,"probe":first,"links":[]});
            let site = center;
            let hole = b.via(site, None);
            let path = |m: &mut Meter, a, z, l| {
                cluster::search_grid(
                    w,
                    k,
                    [a, z],
                    &[l],
                    m,
                    Some((l, l)),
                    Some(cluster::Grid::Detour(self.reach)),
                )
            };
            let start = m.work;
            let face = path(m, self.far.at, site, self.far.l);
            trial["face"] = json!(m.work - start);
            if let Some(face) = face {
                for &l in self.layers {
                    if l == self.far.l || l == self.section.taken.lines[0].2 || m.left(k) < 3 {
                        continue;
                    }
                    let start = m.work;
                    let link = path(m, exit, site, l);
                    trial["links"]
                        .as_array_mut()
                        .unwrap()
                        .push(json!({"layer":l,"cost":m.work-start}));
                    if let Some(leg) = link {
                        signal.lines.extend(face.lines);
                        signal.lines.extend(leg.lines);
                        signal.vias.push(hole);
                        log.push(trial);
                        row["windows"] = json!(log);
                        row["probes"] = json!(probes);
                        row["length_um"] = json!(b.flight_length(signal)?);
                        return Ok(());
                    }
                }
            }
            log.push(trial);
        }
        row["windows"] = json!(log);
        row["probes"] = json!(probes);
        Err("remote access".into())
    }

    fn attempt(
        &self,
        b: &Board,
        m: &mut Meter,
        next: &mut [Run],
        alt: Run,
        g: &Goals,
        row: &mut Value,
    ) -> Res<Vec<String>> {
        let (peers, signal) = next.split_at_mut(next.len() - 1);
        let signal = &mut signal[0];
        let mut planes = vec![];
        for (i, r) in peers
            .iter_mut()
            .enumerate()
            .filter(|(_, r)| g.planes.contains(&r.net))
        {
            if !clashes(b, r, &alt) && !clashes(b, r, signal) {
                continue;
            }
            require(m.left(&r.net) > 0, "plane budget")?;
            m.spend(&r.net, 1);
            let trimmed = clip_plane(b, &clip_plane(b, r, &alt), signal);
            require(trimmed.vias == r.vias, "plane hole displaced")?;
            *r = trimmed;
            planes.push(i);
        }
        let donor = &mut peers[self.index];
        donor.lines.extend(alt.lines);
        donor.vias.extend(alt.vias);
        let mut w = replay(b, next)?;
        let mut repairs = vec![];
        for i in planes {
            let plane = &mut next[i];
            let missing = orphans(b, plane)
                .into_iter()
                .map(|j| &b.pins[j].id)
                .collect::<Vec<_>>();
            let start = m.work;
            bridge(&mut w, m, plane)?;
            repairs.push(json!({"net":plane.net,"pins":missing,"cost":m.work-start}));
            row["repairs"] = json!(repairs);
            require(orphans(b, plane).is_empty(), "plane repair")?;
        }
        let donor = &mut next[self.index];
        let section = &self.section;
        let layer = section.layer;
        let site = donor.vias.last().unwrap().at;
        let start = m.work;
        let leg = cluster::search_grid(
            &w,
            &donor.net,
            [site, section.back],
            &[layer],
            m,
            Some((layer, layer)),
            Some(cluster::Grid::Detour(self.reach)),
        );
        row["restore"] = json!(m.work - start);
        let leg = leg.ok_or("donor link")?;
        w.insert(&leg)?;
        donor.lines.extend(leg.lines);
        row["donor_um"] = json!(b.flight_length(donor)?);
        self.finish(&w, m, next.last_mut().unwrap(), row)?;
        b.verify(next)
    }

    fn offer(
        &self,
        b: &Board,
        m: &mut Meter,
        runs: &[Run],
        g: &Goals,
        open: &[String],
        event: &mut Value,
    ) -> Option<(Vec<Run>, Vec<String>)> {
        let k = &self.far.net;
        let d = &self.owner.net;
        let h = self.half;
        let pin = self.pin;
        let section = &self.section;
        let entry = section.taken.vias[0].at;
        let mut w = World::new(b).ok()?;
        for r in runs
            .iter()
            .filter(|r| r.net != *d && !g.planes.contains(&r.net))
        {
            w.insert(r).ok()?;
        }
        w.insert(&section.rest).ok()?;
        let mut seed = None;
        for mut path in rays(k, pin, entry, b) {
            if m.left(k) == 0 {
                return None;
            }
            m.spend(k, 1);
            if path
                .lines
                .iter()
                .any(|&(x, z, l)| !w.clear(k, Shape::stroke(x, z, b.d.line), l))
            {
                continue;
            }
            event["launch"] = json!(path.lines);
            path.vias = section.taken.vias.clone();
            path.lines.extend(&section.taken.lines);
            w.insert(&path).ok()?;
            seed = Some(path);
            break;
        }
        let signal = seed?;
        for dx in [-h, h, -3 * h, 3 * h] {
            for dy in [-h, h, -3 * h, 3 * h] {
                if dx.abs().min(dy.abs()) != h {
                    continue;
                }
                let site = self.owner.at.plus(Pt(dx, dy));
                if m.left(d) == 0 || m.left(k) == 0 {
                    return None;
                }
                m.spend(d, 1);
                let via = b.via(site, None);
                if b.validate(&via).is_err() || !w.drill(d, &via) {
                    continue;
                }
                for alt in rays(d, self.owner, site, b) {
                    if m.left(d) == 0 || m.left(k) == 0 {
                        return None;
                    }
                    m.spend(d, 1);
                    if alt
                        .lines
                        .iter()
                        .any(|&(x, z, l)| !w.clear(d, Shape::stroke(x, z, b.d.line), l))
                    {
                        continue;
                    }
                    let mut next = runs.to_vec();
                    next[self.index] = section.rest.clone();
                    next.push(signal.clone());
                    let mut row = json!({"site":site,"escape":alt.lines});
                    let result = self.attempt(b, m, &mut next, alt, g, &mut row);
                    let rows = event["attempts"].as_array_mut().unwrap();
                    match result {
                        Ok(left) if !left.contains(k) && left.iter().all(|n| open.contains(n)) => {
                            row["accepted"] = json!(true);
                            rows.push(row);
                            return Some((next, left));
                        }
                        Ok(_) => row["issue"] = json!("lost connectivity"),
                        Err(why) => row["issue"] = json!(why),
                    }
                    rows.push(row);
                }
            }
        }
        None
    }
}

pub(super) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &Goals,
    history: &mut Vec<Value>,
    layers: &[usize],
) {
    let Some(pitch) = b.d.coupled.iter().find_map(|c| c.via_pitch_um) else {
        return;
    };
    if !m.flight || pitch < 2 || pitch % 2 != 0 || open.is_empty() {
        return;
    }
    let h = pitch / 2;
    let start = m.work;
    let mut events = vec![];
    'signal: for k in open.clone() {
        if !eligible(b, &k)
            || goals.protected.contains(&k)
            || goals.required.contains(&k)
            || b.d.rules.width_um.contains_key(&k)
            || runs.iter().any(|r| r.net == k)
        {
            continue;
        }
        for (i, &u) in b.nets[&k].iter().enumerate() {
            let pin = &b.pins[u];
            let far = &b.pins[b.nets[&k][1 - i]];
            if !layers.contains(&pin.l) || !layers.contains(&far.l) {
                continue;
            }
            for (index, old) in runs.iter().enumerate() {
                let d = &old.net;
                if old.vias.len() < 3
                    || b.nets[d].len() != 2
                    || open.contains(d)
                    || goals.protected.contains(d)
                    || goals.required.contains(d)
                    || m.left(d) == 0
                    || old.probe.is_some()
                    || !old.width_um.is_empty()
                    || b.d.rules.width_um.contains_key(d)
                    || old.vias.iter().any(|v| *v != b.via(v.at, None))
                {
                    continue;
                }
                for &j in &b.nets[d] {
                    let owner = &b.pins[j];
                    if !owner.array || fixed(owner) || owner.l != pin.l || m.left(&k) == 0 {
                        continue;
                    }
                    let Some(section) = split(old, owner.at, owner.l) else {
                        continue;
                    };
                    let entry = section.taken.vias[0].at;
                    let dx = (entry.0 - pin.at.0).abs();
                    let dy = (entry.1 - pin.at.1).abs();
                    if dx.min(dy) != h || dx.max(dy) != 3 * h || !layers.contains(&section.layer) {
                        continue;
                    }
                    let mut event = json!({"net":k,"donor":d,"owner":owner.id,"pin":pin.id,"entry":entry,
                        "exit":section.taken.vias[1].at,"back":section.back,"layer":section.layer,"attempts":[]});
                    let job = Exchange {
                        section,
                        owner,
                        pin,
                        far,
                        layers,
                        half: h,
                        index,
                        reach: m.array_radius[&k].saturating_mul(2),
                    };
                    let before = m.spent.clone();
                    let result = job.offer(b, m, runs, goals, open, &mut event);
                    let charges = m
                        .spent
                        .iter()
                        .filter_map(|(n, &bill)| {
                            let cost = bill - before.get(n).copied().unwrap_or(0);
                            (cost > 0).then_some((n, cost))
                        })
                        .collect::<Map<_, _>>();
                    event["charges"] = json!(charges);
                    event["accepted"] = json!(result.is_some());
                    events.push(event);
                    if let Some((next, left)) = result {
                        *runs = next;
                        *open = left;
                        continue 'signal;
                    }
                }
            }
        }
    }
    if !events.is_empty() {
        history.push(json!({"access_windows":events,"cost":m.work-start,"expanded":m.work}));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn projected_drill_distance_rounds_outward() {
        assert_eq!(rise(5, 3), Some(4));
        assert_eq!(rise(6, 3), Some(6));
        assert_eq!(rise(5, 5), None);
        for gap in 100..900 {
            let y = rise(gap, 81).unwrap();
            assert!(81 * 81 + y * y >= gap * gap && 81 * 81 + (y - 1) * (y - 1) < gap * gap);
        }
    }
    #[test]
    fn reject_split_with_no_physical_layer_transition() {
        let mut run = Run {
            lines: vec![(Pt(10, 10), Pt(20, 20), 1), (Pt(20, 20), Pt(30, 20), 3)],
            ..Run::default()
        };
        assert!(split(&run, Pt(10, 10), 1).is_none());
        run.lines.push((Pt(10, 10), Pt(10, 20), 1));
        assert!(split(&run, Pt(10, 10), 1).is_none());
    }
}
