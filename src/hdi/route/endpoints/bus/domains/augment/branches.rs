//! Last resort for an isolated array terminal. Keep every drilled hole
//! while temporarily withdrawing the surface branches of a single plane.
//! Reconnect that plane in the same transaction as the new signal.
use super::*;

// Both ends need an escape before spending work on an interior corridor.
// These probes establish individual access only, never joint feasibility.
fn access(w: &World, p: &Pin, m: &mut Meter) -> (usize, Option<Pt>) {
    let max = m.left(&p.net).min(1400);
    let mut free = max;
    let leg = breakout(w, p, None, &mut free, false, true);
    m.spend(&p.net, max - free);
    (max - free, leg.and_then(|r| r.vias.first().map(|v| v.at)))
}

#[allow(clippy::too_many_arguments)]
fn propose(
    b: &Board,
    m: &mut Meter,
    copper: &mut [Run],
    plane: usize,
    k: &str,
    layers: &[usize],
    hold: Option<Pt>,
    job: &mut Value,
) -> Res<Run> {
    let wire = &mut copper[plane];
    let branches = std::mem::take(&mut wire.lines);
    if let Some(at) = hold {
        m.spend(k, 1);
        wire.vias.push(b.via(at, None));
    }
    let scratch = replay(b, copper);
    if hold.is_some() {
        copper[plane].vias.pop();
    }
    copper[plane].lines = branches;
    let w = scratch?;
    let ids = &b.nets[k];
    let (a, z) = (&b.pins[ids[0]], &b.pins[ids[1]]);
    let mut taps = Vec::new();
    for pin in [a, z] {
        let (cost, at) = access(&w, pin, m);
        taps.push(json!({"pin":pin.id,"cost":cost,"at":at}));
        if at.is_none() {
            job["access"] = json!(taps);
            return Err("surface escape".into());
        }
    }
    job["access"] = json!(taps);
    let reach = m.array_radius[k].saturating_mul(2);
    let start = m.work;
    let signal = cluster::search_grid(
        &w,
        k,
        [a.at, z.at],
        layers,
        m,
        Some((a.l, z.l)),
        Some(cluster::Grid::Detour(reach)),
    );
    job["grid"] = json!(m.work - start);
    let signal = signal.ok_or("interior corridor")?;
    job["length_um"] = json!(b.flight_length(&signal)?);
    Ok(signal)
}

fn restore(b: &Board, m: &mut Meter, next: &mut [Run], index: usize, job: &mut Value) -> Res<()> {
    let old = &next[index];
    let mut rest = clip_plane(b, old, next.last().unwrap());
    require(rest.vias == old.vias, "plane hole displaced")?;
    let removed = old.lines.len() - rest.lines.len();
    let kept = rest.lines.len();
    next[index] = Run {
        net: old.net.clone(),
        ..Default::default()
    };
    let mut w = replay(b, next)?;
    w.insert(&rest)?;
    let missing = |wire: &Run| {
        orphans(b, wire)
            .into_iter()
            .map(|i| &b.pins[i].id)
            .collect::<Vec<_>>()
    };
    job["detached"] = json!(missing(&rest));
    job["removed"] = json!(removed);
    bridge(&mut w, m, &mut rest)?;
    cover(&mut w, m, &mut rest)?;
    job["added"] = json!(rest.lines.len() - kept);
    job["missing"] = json!(missing(&rest));
    require(orphans(b, &rest).is_empty(), "incomplete plane repair")?;
    next[index] = rest;
    Ok(())
}

// If a repair drilled another plane hole, try reserving the closest
// signal barrel for the plane instead. Bound this second search to one
// candidate and the original per-net and board allowances.
fn nearest(added: &[Via], signal: &Run) -> Option<Pt> {
    added
        .iter()
        .flat_map(|v| signal.vias.iter().map(move |tap| (tap.at.d2(v.at), tap.at)))
        .min()
        .map(|pair| pair.1)
}

// Compare the sum of explicit plane segments plus signal segments.
// This is only a routing preference. It does not estimate rail impedance.
fn cheaper(plane: &Run, signal: &Run, old_plane: &Run, old_signal: &Run) -> bool {
    plane.vias.len() <= old_plane.vias.len()
        && signal.vias.len() <= old_signal.vias.len()
        && plane.length() < old_plane.length()
        && plane.length() + signal.length() < old_plane.length() + old_signal.length()
}

pub(in crate::hdi::route::endpoints::bus) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &Goals,
    history: &mut Vec<Value>,
) -> Res<()> {
    if !goals.transfer || !open.iter().all(|k| m.array_radius.contains_key(k)) {
        return Ok(());
    }
    let layers = (1..=b.n())
        .filter(|l| !b.d.planes.contains_key(l) && m.layers.as_ref().is_none_or(|s| s.contains(l)))
        .collect::<Vec<_>>();
    let start = m.work;
    let mut events = vec![];
    for k in open.clone() {
        if runs.iter().any(|r| r.net == k)
            || b.nets[&k].iter().any(|&i| !layers.contains(&b.pins[i].l))
        {
            continue;
        }
        for name in &goals.planes {
            if m.left(&k) == 0 {
                break;
            }
            if m.left(name) == 0 {
                continue;
            }
            let Some(index) = runs
                .iter()
                .position(|r| r.net == *name && !r.lines.is_empty() && r.width_um.is_empty())
            else {
                continue;
            };
            let mut hold = None;
            let mut best: Option<(Vec<Run>, Vec<String>, usize)> = None;
            for _ in 0..2 {
                let mut next = runs.clone();
                let mut row = json!({"net":k,"plane":name,"accepted":false,"protected":hold});
                let before = m.work;
                let proposal = propose(b, m, &mut next, index, &k, &layers, hold, &mut row);
                let mark = m.work;
                let result = proposal.and_then(|signal| {
                    next.push(signal);
                    restore(b, m, &mut next, index, &mut row)?;
                    let left = b.verify(&next)?;
                    require(
                        !left.contains(&k) && left.iter().all(|n| open.contains(n)),
                        "lost connectivity",
                    )?;
                    Ok(left)
                });
                row["signal_work"] = json!(mark - before);
                row["plane_work"] = json!(m.work - mark);
                let left = match result {
                    Ok(left) => left,
                    Err(why) => {
                        row["issue"] = json!(why);
                        events.push(row);
                        break;
                    }
                };
                let signal = next.last().unwrap();
                row["plane_segments_um"] = json!(next[index].length());
                row["signal_segments_um"] = json!(signal.length());
                row["new_holes"] = json!(
                    next[index].vias[runs[index].vias.len()..]
                        .iter()
                        .map(|v| v.at)
                        .collect::<Vec<_>>()
                );
                let chosen = events.len();
                if let Some((ref prior, _, _)) = best
                    && !cheaper(&next[index], signal, &prior[index], prior.last().unwrap())
                {
                    row["issue"] = json!("no reduction");
                    events.push(row);
                    break;
                }
                let retry = hold.is_none() && m.left(&k) > 0 && m.left(name) > 0;
                hold = nearest(&next[index].vias[runs[index].vias.len()..], signal);
                events.push(row);
                best = Some((next, left, chosen));
                if !retry || hold.is_none() {
                    break;
                }
            }
            if let Some((next, left, chosen)) = best {
                *open = left;
                *runs = next;
                events[chosen]["accepted"] = json!(true);
                break;
            }
        }
    }
    if !events.is_empty() {
        history.push(json!({"plane_branches":events,"cost":m.work-start,"expanded":m.work}));
    }
    junction::run(b, m, runs, open, goals, history, &layers);
    swap::run(b, m, runs, open, goals, history, &layers);
    portal::run(b, m, runs, open, goals, history, &layers);
    stitch::run(b, m, runs, open, goals, history);
    stitch::pivot::run(b, m, runs, open, goals, history);
    stitch::fanout::run(b, m, runs, open, goals, history, &layers);
    Ok(())
}
