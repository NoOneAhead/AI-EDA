//! Free a through site by eliminating a redundant change of layers. A
//! signal can move into the vacated site if both the supply branch and
//! every displaced length-matched link can be restored on the same board.
use super::pivot::{axial, dot, hole, scaled, touches};
use super::*;

mod cascade;
mod delay;
mod exchange;
mod shove;

fn simple(b: &Board, r: &Run) -> bool {
    r.width_um.is_empty()
        && !b.d.rules.width_um.contains_key(&r.net)
        && r.probe.is_none()
        && r.vias.iter().all(|v| *v == b.via(v.at, None))
}

fn allowed(b: &Board, m: &Meter, l: usize) -> bool {
    !b.d.planes.contains_key(&l) && m.layers.as_ref().is_none_or(|active| active.contains(&l))
}

// Remove a degree-two barrel between a short face link and an interior
// path. Stop at the next barrel. Relaying a branch via another terminal
// or skipping a fork would change the service to the other loads.
fn contract(r: &mut Run, at: Pt, face: usize, pitch: i32) -> Option<(Pt, Pt, usize)> {
    let (i, a, _) = edge(r, at, Some(face))?;
    if !hole(r, a) || !((at.taxicab(a) == pitch && axial(a.minus(at))) || straight(at, a, pitch)) {
        return None;
    }
    r.lines.remove(i);
    let (i, mut z, layer) = edge(r, at, None)?;
    if layer == face {
        return None;
    }
    r.lines.remove(i);
    r.vias.retain(|v| v.at != at);
    while !hole(r, z) {
        let (i, tip, _) = edge(r, z, Some(layer))?;
        r.lines.remove(i);
        z = tip;
    }
    (a != z).then_some((a, z, layer))
}

#[derive(Clone, Copy)]
struct Swap {
    mv: Move,
    rail: usize,
}

fn swaps(b: &Board, runs: &[Run], g: &Goals, p: &Pin, h: i32) -> Vec<Swap> {
    let exits = launches(b, runs, g, p, h);
    let mut out = vec![];
    for (rail, r) in runs.iter().enumerate() {
        if !g.required.contains(&r.net) || g.planes.contains(&r.net) || !simple(b, r) {
            continue;
        }
        for v in &r.vias {
            let to = v.at;
            for (&from, &(index, pin)) in &exits {
                if !straight(from, p.at, h)
                    || !straight(to, b.pins[pin].at, h)
                    || from.taxicab(to) != 2 * h
                {
                    continue;
                }
                if edge(r, to, Some(p.l)).is_some_and(|(_, a, _)| axial(a.minus(to)))
                    && contract(&mut r.clone(), to, p.l, 2 * h).is_some()
                {
                    out.push(Swap {
                        rail,
                        mv: Move {
                            index,
                            pin,
                            from,
                            to,
                        },
                    });
                }
            }
        }
    }
    out
}

fn path(w: &World, m: &mut Meter, k: &str, ends: [Pt; 2], layer: usize) -> Res<Run> {
    require(allowed(w.b, m, layer), "excluded routing layer")?;
    cluster::search_grid(w, k, ends, &[layer], m, None, None)
        .ok_or_else(|| format!("no planar path for {k} on L{layer}"))
}

enum Choice {
    Relay(Swap),
    Exchange(exchange::Pair),
    Cascade(cascade::Plan),
}

struct Repair<'a> {
    b: &'a Board,
    g: &'a Goals,
    pins: [&'a Pin; 2],
    h: i32,
}
impl Repair<'_> {
    fn take(&self, runs: &mut [Run], m: &mut Meter, step: Swap, trace: &mut Value) -> Res<Run> {
        let b = self.b;
        let Swap { mv, rail } = step;
        let p = self.pins[0];
        let k = &p.net;
        charge(m, k)?;
        charge(m, &runs[rail].net)?;
        charge(m, &runs[mv.index].net)?;
        let (a, z, l) = contract(&mut runs[rail], mv.to, p.l, 2 * self.h).ok_or("not a relay")?;
        let gap = relocate(b, runs, mv, true)?;
        let signal = Run {
            net: k.clone(),
            lines: vec![(p.at, mv.from, p.l)],
            vias: vec![b.via(mv.from, None)],
            ..Default::default()
        };
        let mut world = replay(b, runs)?;
        world.insert(&signal)?;
        link(&mut world, m, runs, gap)?;
        trace["rail"] = json!([runs[rail].net, a, z, l]);
        let other = &runs[rail].net;
        if let Ok(direct) = path(&world, m, other, [a, z], l) {
            runs[rail].lines.extend(direct.lines);
        } else {
            delay::divert(
                self,
                runs,
                m,
                Gap {
                    index: rail,
                    a,
                    z,
                    layer: l,
                },
                mv.to,
                &signal,
                trace,
            )?;
        }
        Ok(signal)
    }

    fn direct(&self, w: &World, m: &mut Meter, k: &str, ends: [Pt; 2], l: usize) -> Option<Run> {
        if !allowed(self.b, m, l) {
            return None;
        }
        cluster::search_grid(
            w,
            k,
            ends,
            &[l],
            m,
            Some((l, l)),
            Some(cluster::Grid::Exterior(m.per_net / 24)),
        )
    }

    fn channel(
        &self,
        runs: &mut [Run],
        m: &mut Meter,
        signal: &Run,
        ends: [Pt; 2],
        trace: &mut Value,
    ) -> Res<Run> {
        let b = self.b;
        let k = &signal.net;
        let mut w = replay(b, runs)?;
        w.insert(signal)?;
        for l in 1..=b.n() {
            if let Some(path) = self.direct(&w, m, k, ends, l) {
                return Ok(path);
            }
        }
        let [a, z] = ends;
        for (i, l, bypass) in delay::turns(self, runs, a) {
            if !allowed(b, m, l) {
                continue;
            }
            for (j, new) in shove::space(self, runs, l, z) {
                let h = self.h;
                for slide in [0, h / 4, -h / 4, h / 2, -h / 2, h, -h] {
                    for rerouted in delay::compensate(b, &bypass, &runs[i], slide) {
                        charge(m, &runs[i].net)?;
                        charge(m, &runs[j].net)?;
                        let mut temp = runs.to_vec();
                        temp[i] = rerouted;
                        temp[j] = new.clone();
                        let Ok(mut view) = replay(b, &temp) else {
                            continue;
                        };
                        if view.insert(signal).is_err() {
                            continue;
                        }
                        if let Some(path) = self.direct(&view, m, k, ends, l) {
                            trace["passage"] = json!([runs[i].net, runs[j].net, l, slide]);
                            runs.clone_from_slice(&temp);
                            return Ok(path);
                        }
                    }
                }
            }
        }
        Err("no passage between through holes".into())
    }

    fn repair(
        &self,
        runs: &mut Vec<Run>,
        m: &mut Meter,
        step: Swap,
        trace: &mut Value,
    ) -> Res<Vec<String>> {
        let mut signal = self.take(runs, m, step, trace)?;
        let z = shove::landing(self, m, runs, &mut signal, trace)?;
        // Take a free channel first. Short relays do not need an extra
        // change of layers if both contacts reach the same signal plane.
        let mut direct = replay(self.b, runs)?;
        direct.insert(&signal)?;
        for l in 1..=self.b.n() {
            if let Some(route) = self.direct(&direct, m, &signal.net, [step.mv.from, z], l) {
                signal.lines.extend(route.lines);
                self.b.flight_length(&signal)?;
                trace["direct_layer"] = json!(l);
                runs.push(signal);
                return self.b.verify(runs);
            }
        }
        let at = shove::bridge(self, m, runs, &mut signal, trace)?;
        let mut w = replay(self.b, runs)?;
        w.insert(&signal)?;
        let mut short = None;
        for l in 1..=self.b.n() {
            if let Some(path) = self.direct(&w, m, &signal.net, [at, z], l) {
                short = Some(path);
                break;
            }
        }
        let short = short.ok_or("no local contact")?;
        trace["exit_layer"] = json!(short.lines.first().map(|line| line.2));
        signal.lines.extend(short.lines);
        let next = self.channel(runs, m, &signal, [step.mv.from, at], trace)?;
        signal.lines.extend(next.lines);
        self.b.flight_length(&signal)?;
        runs.push(signal);
        self.b.verify(runs)
    }
}
pub(in crate::hdi::route::endpoints::bus) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    g: &Goals,
    history: &mut Vec<Value>,
) {
    let Some(pitch) = b.d.coupled.iter().find_map(|c| c.via_pitch_um) else {
        return;
    };
    if pitch < 2
        || pitch % 2 != 0
        || !m.flight
        || !g.retune
        || !g.augment
        || open
            .iter()
            .any(|k| g.required.contains(k) || g.protected.contains(k))
    {
        return;
    }
    let h = pitch / 2;
    for key in ["relay", "plane_exchange", "launch_chain"] {
        if key != "relay" && !g.transfer {
            continue;
        }
        let start = m.work;
        let spent = m.spent.clone();
        let mut attempts = vec![];
        'target: for k in open.clone() {
            if m.left(&k) == 0
                || !open.contains(&k)
                || !eligible(b, &k)
                || runs.iter().any(|r| r.net == k)
            {
                continue;
            }
            let pins = &b.nets[&k];
            for (u, v) in [(pins[0], pins[1]), (pins[1], pins[0])] {
                let [p, q] = [&b.pins[u], &b.pins[v]];
                if p.l != q.l || !allowed(b, m, p.l) {
                    continue;
                }
                let fix = Repair {
                    b,
                    g,
                    pins: [p, q],
                    h,
                };
                let offers = match key {
                    "launch_chain" => cascade::options(&fix, runs),
                    "plane_exchange" => exchange::options(&fix, runs),
                    _ => swaps(b, runs, g, p, h)
                        .into_iter()
                        .map(Choice::Relay)
                        .collect(),
                };
                for step in offers {
                    if m.left(&k) == 0 {
                        continue 'target;
                    }
                    let mut trial = runs.clone();
                    let prior = m.work;
                    let mut trace = json!({"net":k,"pin":p.id,"accepted":false});
                    let result = match step {
                        Choice::Relay(step) => {
                            trace["shift"] = json!(runs[step.mv.index].net);
                            trace["via"] = json!([step.mv.from, step.mv.to]);
                            fix.repair(&mut trial, m, step, &mut trace)
                        }
                        Choice::Exchange(step) => step.apply(&fix, m, &mut trial, &mut trace),
                        Choice::Cascade(step) => step.apply(&fix, m, &mut trial, &mut trace),
                    };
                    match result {
                        Ok(left) if !left.contains(&k) && left.iter().all(|x| open.contains(x)) => {
                            trace["accepted"] = json!(true);
                            *runs = trial;
                            *open = left;
                        }
                        Ok(_) => trace["issue"] = json!("no strict gain"),
                        Err(reason) => trace["issue"] = json!(reason),
                    }
                    trace["work"] = json!(m.work - prior);
                    attempts.push(trace);
                    if !open.contains(&k) {
                        continue 'target;
                    }
                }
            }
        }
        if m.work > start {
            let charges = m
                .spent
                .iter()
                .filter_map(|(k, &n)| {
                    let used = n - spent.get(k).copied().unwrap_or(0);
                    (used > 0).then_some((k, used))
                })
                .collect::<Map<_, _>>();
            history.push(
                json!({(key):attempts,"charges":charges,"cost":m.work-start,"expanded":m.work}),
            );
        }
    }
}
