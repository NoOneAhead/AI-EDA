//! Rotate a pair of adjacent escapes about their common corner. Reuse a
//! redundant single-face barrel at the opposite array, then reopen the
//! interior channel. No change is visible until the entire board passes.
use super::*;
use crate::hdi::eco::local::paths;

mod corridor;
mod turn;

pub(super) fn scaled(p: Pt, n: i32) -> Pt {
    Pt(p.0 * n, p.1 * n)
}
pub(super) fn dot(a: Pt, b: Pt) -> i32 {
    a.0 * b.0 + a.1 * b.1
}
pub(super) fn axial(d: Pt) -> bool {
    (d.0 == 0) != (d.1 == 0)
}
fn other(s: Line, p: Pt) -> Option<Pt> {
    if s.0 == p {
        Some(s.1)
    } else if s.1 == p {
        Some(s.0)
    } else {
        None
    }
}
pub(super) fn touches(r: &Run, at: Pt) -> Vec<(usize, Pt, usize)> {
    r.lines
        .iter()
        .enumerate()
        .filter_map(|(i, &s)| other(s, at).map(|p| (i, p, s.2)))
        .collect()
}
pub(super) fn hole(r: &Run, at: Pt) -> bool {
    r.vias.iter().any(|v| v.at == at)
}

#[derive(Clone, Copy)]
struct Pivot {
    pair: [usize; 2],
    tip: usize,
    from: Pt,
    corner: Pt,
    to: Pt,
    layer: usize,
    h: i32,
}

// Only translate an interior transition onto a barrel that never
// changes layers. The vacated face route must also remain continuous.
#[derive(Clone, Copy)]
struct Exchange {
    transition: usize,
    face: usize,
    from: Pt,
    to: Pt,
}
fn offers(b: &Board, runs: &[Run], g: &Goals, far: &Pin, h: i32) -> Vec<Exchange> {
    let mut out = vec![];
    for (transition, r) in runs.iter().enumerate().filter(|(_, r)| ordinary(b, g, r)) {
        for from in r
            .vias
            .iter()
            .map(|v| v.at)
            .filter(|&at| straight(at, far.at, h))
        {
            let legs = touches(r, from);
            if legs.len() != 2 || legs[0].2 == legs[1].2 || legs.iter().any(|s| s.2 == far.l) {
                continue;
            }
            for (face, s) in runs
                .iter()
                .enumerate()
                .filter(|(i, r)| *i != transition && ordinary(b, g, r))
            {
                for to in
                    s.vias.iter().map(|v| v.at).filter(|&at| {
                        at.d2(from) == i64::from(2 * h).pow(2) && axial(at.minus(from))
                    })
                {
                    let all = touches(s, to);
                    if all.len() == 2
                        && all.iter().all(|s| s.2 == far.l)
                        && legs.iter().all(|&(_, p, _)| p.d2(from) == p.d2(to))
                    {
                        out.push(Exchange {
                            transition,
                            face,
                            from,
                            to,
                        });
                    }
                }
            }
        }
    }
    out
}
impl Exchange {
    fn install(self, b: &Board, m: &mut Meter, runs: &mut [Run], layer: usize) -> Res<()> {
        let Self {
            transition,
            face,
            from,
            to,
        } = self;
        let r = &mut runs[transition];
        require(
            m.layers
                .as_ref()
                .is_none_or(|layers| touches(r, from).iter().all(|s| layers.contains(&s.2))),
            "excluded crossing layer",
        )?;
        charge(m, &r.net)?;
        let i = r
            .vias
            .iter()
            .position(|v| v.at == from)
            .ok_or("missing transition")?;
        r.vias[i].at = to;
        for (a, z, _) in &mut r.lines {
            if *a == from {
                *a = to;
            }
            if *z == from {
                *z = to;
            }
        }
        let s = &mut runs[face];
        charge(m, &s.net)?;
        let [(i, a, _), (j, z, _)]: [_; 2] =
            touches(s, to).try_into().map_err(|_| "face junction")?;
        s.vias.retain(|v| v.at != to);
        s.lines.remove(j);
        s.lines.remove(i);
        let world = replay(b, runs)?;
        for path in paths(a, z, layer) {
            let wire = &mut runs[face];
            charge(m, &wire.net)?;
            if path
                .iter()
                .all(|&(x, y, l)| world.clear(&wire.net, Shape::stroke(x, y, b.d.line), l))
            {
                wire.lines.extend(path);
                return Ok(());
            }
        }
        Err("face return".into())
    }
}

pub(super) fn possible(b: &Board, runs: &[Run], pin: &Pin, plan: ReturnPlan) -> bool {
    turn::find(b, runs, pin)
        .iter()
        .any(|t| plan.allows(t.from, t.corner, t.to))
}

pub(in crate::hdi::route::endpoints::bus) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    g: &Goals,
    history: &mut Vec<Value>,
) {
    search(b, m, runs, open, g, history, ReturnPlan::Direct)
}

pub(super) fn search(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    g: &Goals,
    history: &mut Vec<Value>,
    plan: ReturnPlan,
) {
    if !g.transfer
        || !g.retune
        || !m.flight
        || open.is_empty()
        || open
            .iter()
            .any(|k| g.required.contains(k) || g.protected.contains(k))
    {
        return;
    }
    let start = m.work;
    let spent = m.spent.clone();
    let mut trials = vec![];
    'target: for k in open.clone() {
        if !eligible(b, &k)
            || m.left(&k) == 0
            || runs.iter().any(|r| r.net == k)
            || b.d.rules.width_um.contains_key(&k)
        {
            continue;
        }
        for (side, &id) in b.nets[&k].iter().enumerate() {
            let p = &b.pins[id];
            let far = &b.pins[b.nets[&k][1 - side]];
            if p.l != far.l || m.layers.as_ref().is_some_and(|s| !s.contains(&p.l)) {
                continue;
            }
            for pivot in turn::find(b, runs, p) {
                if !plan.allows(pivot.from, pivot.corner, pivot.to)
                    || m.layers.as_ref().is_some_and(|s| !s.contains(&pivot.layer))
                {
                    continue;
                }
                for offer in offers(b, runs, g, far, pivot.h) {
                    if charge(m, &k).is_err() {
                        continue 'target;
                    }
                    let mut next = runs.clone();
                    let mut row = json!({"net":k,"pin":p.id,"pair":pivot.pair.map(|i|&runs[i].net),
                    "near":[pivot.from,pivot.corner,pivot.to],"exit":[offer.from,offer.to],
                    "via_owner":runs[offer.transition].net,"face_owner":runs[offer.face].net,"accepted":false});
                    let apply = (|| -> Res<Vec<String>> {
                        offer.install(b, m, &mut next, p.l)?;
                        pivot.turn(b, g, m, &mut next, &mut row)?;
                        let mut signal = Run {
                            net: k.clone(),
                            ..Default::default()
                        };
                        for (pin, at) in [(p, pivot.from), (far, offer.from)] {
                            signal.vias.push(b.via(at, None));
                            signal.lines.push((pin.at, at, pin.l));
                        }
                        next.push(signal);
                        replay(b, &next)?;
                        corridor::connect(b, m, g, &mut next, pivot.h, &mut row)?;
                        for r in next
                            .iter()
                            .filter(|r| eligible(b, &r.net) && !g.required.contains(&r.net))
                        {
                            if r.net == k
                                || runs.iter().any(|s| s.net == r.net && s.lines != r.lines)
                            {
                                b.flight_length(r)?;
                            }
                        }
                        let left = b.verify(&next)?;
                        require(
                            !left.contains(&k) && left.iter().all(|n| open.contains(n)),
                            "connectivity",
                        )?;
                        Ok(left)
                    })();
                    match apply {
                        Ok(left) => {
                            *open = left;
                            *runs = next;
                            row["accepted"] = json!(true);
                            trials.push(row);
                            if matches!(plan, ReturnPlan::Turn { .. }) {
                                break 'target;
                            }
                            continue 'target;
                        }
                        Err(e) => row["issue"] = json!(e),
                    }
                    trials.push(row);
                }
            }
        }
    }
    if m.work > start {
        let charges = m
            .spent
            .iter()
            .filter_map(|(k, &n)| {
                let d = n - spent.get(k).copied().unwrap_or_default();
                (d > 0).then_some((k, d))
            })
            .collect::<Map<_, _>>();
        history.push(
            json!({"pair_pivot":trials,"charges":charges,"cost":m.work-start,"expanded":m.work}),
        );
    }
}
