//! Exchange a diagonal escape shared by two facing array pins. Preserve
//! the donor's far surface path. Make room around its exit with a short
//! shift along the trunk and a separate through via on the transverse row.
use super::*;

struct Swap {
    launch: Pt,
    replacement: Pt,
    exit: Pt,
    shifted: Pt,
    guide: Pt,
    transverse: Pt,
}

fn offset(p: Pt, axis: Pt, d: i32) -> Pt {
    p.plus(Pt(axis.0 * d, axis.1 * d))
}

impl Swap {
    fn plan(a: Pt, donor: Pt, launch: Pt, exit: Pt, far: Pt, pitch: i32) -> Option<Self> {
        let delta = launch.minus(donor);
        if pitch < 4
            || delta.0.abs() * 2 != pitch
            || delta.1.abs() * 2 != pitch
            || a != launch.plus(delta)
        {
            return None;
        }
        let d = exit.minus(launch);
        let (axis, cross) = if d.0.abs() > d.1.abs() {
            (Pt(d.0.signum(), 0), Pt(0, (far.1 - exit.1).signum()))
        } else {
            (Pt(0, d.1.signum()), Pt((far.0 - exit.0).signum(), 0))
        };
        if cross == Pt(0, 0) || d.0.abs().max(d.1.abs()) < pitch {
            return None;
        }
        let replacement =
            launch.minus(Pt(2 * delta.0 * cross.0.abs(), 2 * delta.1 * cross.1.abs()));
        Some(Self {
            launch,
            replacement,
            exit,
            shifted: offset(exit, axis, -pitch / 4),
            guide: offset(exit, axis, pitch / 4),
            transverse: cross,
        })
    }
}

struct Job<'a> {
    swap: Swap,
    pins: [&'a Pin; 3],
    index: usize,
    layer: usize,
    pitch: i32,
    layers: &'a [usize],
}

impl Job<'_> {
    fn attempt(
        &self,
        b: &Board,
        next: &mut Vec<Run>,
        m: &mut Meter,
        row: &mut Value,
    ) -> Res<Vec<String>> {
        let [pin, far, owner] = self.pins;
        let k = &pin.net;
        let d = &owner.net;
        let s = &self.swap;
        let r = &mut next[self.index];
        m.spend(d, 1);
        // Keep all surface segments except the donor's diagonal dogbone.
        r.lines
            .retain(|&(a, z, l)| l == owner.l && a != owner.at && z != owner.at);
        r.lines.push((owner.at, s.replacement, owner.l));
        r.lines.push((s.shifted, s.exit, owner.l));
        r.vias = vec![b.via(s.replacement, None), b.via(s.shifted, None)];
        let mut w = replay(b, next)?;
        let mut signal = Run {
            net: k.clone(),
            lines: vec![(pin.at, s.launch, pin.l)],
            vias: vec![b.via(s.launch, None)],
            ..Default::default()
        };
        w.insert(&signal)?;
        let probe_start = m.work;
        let mut found = None;
        let step = (self.pitch / 16).max(1);
        for i in 1..=64 {
            if m.left(k) == 0 {
                break;
            }
            m.spend(k, 1);
            let via = b.via(offset(s.exit, s.transverse, i * step), None);
            if b.validate(&via).is_ok() && w.drill(k, &via) {
                found = Some(via);
                break;
            }
        }
        row["probes"] = json!(m.work - probe_start);
        let via = found.ok_or("no transverse via")?;
        let site = via.at;
        row["site"] = json!(site);
        w.insert(&Run {
            net: k.clone(),
            vias: vec![via.clone()],
            ..Default::default()
        })?;
        signal.vias.push(via);
        // Both signals stay on the original trunk layer up to their exits.
        // Route around the shifted barrel before restoring the donor.
        let reach = m.array_radius[k].saturating_mul(2);
        let path = |m: &mut Meter, w: &World, name: &str, a: Pt, z: Pt| {
            cluster::search_grid(
                w,
                name,
                [a, z],
                &[self.layer],
                m,
                Some((self.layer, self.layer)),
                Some(cluster::Grid::Detour(reach)),
            )
        };
        for (name, [a, z]) in [("entry", [s.launch, s.guide]), ("turn", [s.guide, site])] {
            let mark = m.work;
            let leg = path(m, &w, k, a, z);
            row[name] = json!(m.work - mark);
            let leg = leg.ok_or("signal detour")?;
            w.insert(&leg)?;
            signal.lines.extend(leg.lines);
        }
        let mark = m.work;
        let leg = path(m, &w, d, s.replacement, s.shifted);
        row["restore"] = json!(m.work - mark);
        let leg = leg.ok_or("donor trunk")?;
        w.insert(&leg)?;
        next[self.index].lines.extend(leg.lines);
        row["donor_um"] = json!(b.flight_length(&next[self.index])?);
        // Start at the constrained landing. An unsuccessful layer is still charged.
        let mut tries = vec![];
        let mut tail = None;
        for &l in self.layers {
            if l == self.layer || m.left(k) < 3 {
                continue;
            }
            let mark = m.work;
            let path = cluster::search_grid(
                &w,
                k,
                [site, far.at],
                self.layers,
                m,
                Some((l, far.l)),
                Some(cluster::Grid::Detour(reach)),
            );
            tries.push(json!({"layer":l,"grid":m.work-mark}));
            if path.is_some() {
                tail = path;
                break;
            }
        }
        row["tails"] = json!(tries);
        let tail = tail.ok_or("remote access")?;
        signal.lines.extend(tail.lines);
        signal.vias.extend(tail.vias);
        row["length_um"] = json!(b.flight_length(&signal)?);
        next.push(signal);
        b.verify(next)
    }
}

fn plain(b: &Board, goals: &Goals, k: &str) -> bool {
    augment::eligible(b, k)
        && !goals.required.contains(k)
        && !goals.protected.contains(k)
        && !b.d.rules.width_um.contains_key(k)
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
    if !m.flight || open.is_empty() || m.work == m.cap {
        return;
    }
    let Some(pitch) = b.d.coupled.iter().find_map(|c| c.via_pitch_um) else {
        return;
    };
    let start = m.work;
    let mut events = vec![];
    'signal: for k in open.clone() {
        if !plain(b, goals, &k) || runs.iter().any(|r| r.net == k) {
            continue;
        }
        for index in 0..runs.len() {
            let donor = &runs[index];
            let d = &donor.net;
            if !plain(b, goals, d)
                || open.contains(d)
                || donor.probe.is_some()
                || !donor.width_um.is_empty()
                || donor.vias.len() != 2
                || donor.vias.iter().any(|v| *v != b.via(v.at, None))
                || m.left(d) == 0
                || m.left(&k) == 0
            {
                continue;
            }
            let [first, last] = [&b.pins[b.nets[&k][0]], &b.pins[b.nets[&k][1]]];
            for [pin, far] in [[first, last], [last, first]] {
                let face = pin.l;
                if !(face == 1 || face == b.n())
                    || !layers.contains(&face)
                    || !layers.contains(&far.l)
                {
                    continue;
                }
                let internal = donor
                    .lines
                    .iter()
                    .map(|e| e.2)
                    .filter(|&l| l != face)
                    .collect::<Set<_>>();
                if internal.len() != 1 {
                    continue;
                }
                let l = *internal.iter().next().unwrap();
                if l == 1 || l == b.n() || !layers.contains(&l) {
                    continue;
                }
                for &id in &b.nets[d] {
                    let owner = &b.pins[id];
                    if owner.l != face {
                        continue;
                    }
                    for j in 0..2 {
                        let launch = donor.vias[j].at;
                        let exit = donor.vias[1 - j].at;
                        let Some(swap) = Swap::plan(pin.at, owner.at, launch, exit, far.at, pitch)
                        else {
                            continue;
                        };
                        if !donor.lines.iter().any(|&(a, z, level)| {
                            level == face
                                && ((a, z) == (owner.at, launch) || (z, a) == (owner.at, launch))
                        }) || m.left(d) == 0
                            || m.left(&k) == 0
                        {
                            continue;
                        }
                        let mut row = json!({"net":k,"donor":d,"pin":pin.id,"owner":owner.id,"layer":l,
                            "launch":launch,"replacement":swap.replacement,"exit":exit,"shifted":swap.shifted,
                            "guide":swap.guide,"accepted":false});
                        let job = Job {
                            swap,
                            pins: [pin, far, owner],
                            index,
                            layer: l,
                            pitch,
                            layers,
                        };
                        let mut next = runs.clone();
                        let mark = m.work;
                        let paid = m.spent.get(d).copied().unwrap_or(0);
                        let result = job.attempt(b, &mut next, m, &mut row);
                        let debit = m.spent[d] - paid;
                        row["donor_work"] = json!(debit);
                        row["signal_work"] = json!(m.work - mark - debit);
                        match result {
                            Ok(left)
                                if !left.contains(&k) && left.iter().all(|n| open.contains(n)) =>
                            {
                                row["accepted"] = json!(true);
                                events.push(row);
                                *open = left;
                                *runs = next;
                                continue 'signal;
                            }
                            Ok(_) => row["issue"] = json!("lost connectivity"),
                            Err(why) => row["issue"] = json!(why),
                        }
                        events.push(row);
                    }
                }
            }
        }
    }
    if !events.is_empty() {
        history.push(json!({"escape_swaps":events,"cost":m.work-start,"expanded":m.work}));
    }
}

#[test]
fn reflected_swap_turns_with_trunk() {
    let test = |a, b, c, d, e| Swap::plan(a, b, c, d, e, 40);
    let swap = test(
        Pt(20, 60),
        Pt(60, 20),
        Pt(40, 40),
        Pt(160, 60),
        Pt(220, 180),
    )
    .unwrap();
    assert_eq!(swap.replacement, Pt(40, 0));
    assert_eq!(swap.shifted, Pt(150, 60));
    assert_eq!(swap.guide, Pt(170, 60));
    assert_eq!(swap.transverse, Pt(0, 1));
    assert!(
        test(
            Pt(60, 60),
            Pt(60, 20),
            Pt(40, 40),
            Pt(160, 60),
            Pt(220, 180)
        )
        .is_none()
    );
}
