//! Deterministic neighbourhood search with exact incremental rerouting.
use super::*;
type Score = (usize, i64);
fn score(b: &Board, s: &Solution) -> Score {
    let c = &b.d.rules;
    let centers: Map<_, _> = b.d.parts.iter().map(|p| (&p.id, p.at)).collect();
    let wire = s
        .runs
        .iter()
        .map(|r| r.length() + r.vias.len() as i64 * 1800)
        .sum::<i64>();
    let distance = c
        .attract
        .iter()
        .map(|(x, y, w)| i64::from(centers[x].taxicab(centers[y])) * i64::from(*w))
        .sum::<i64>();
    let mut thermal = 0;
    for (k, &w) in &c.heat {
        for (j, &v) in &c.heat {
            if k < j {
                thermal += i64::from(w) * i64::from(v) * 1000
                    / i64::from(1000 + centers[k].taxicab(centers[j]))
            }
        }
    }
    (s.open.len(), wire + distance + thermal)
}
fn proposals(
    b: &Board,
    s: &Solution,
    q: &Value,
    step: i32,
) -> Res<Vec<(Deck, Set<String>, Value)>> {
    let c = &b.d.rules;
    let movable: Set<String> = q.get("movable").map(parse).transpose()?.unwrap_or_default();
    require(
        movable
            .iter()
            .all(|k| b.d.parts.iter().any(|p| p.id == *k) && !c.fixed.contains(k)),
        "movable",
    )?;
    let mut opts = vec![];
    let pitch = s.diagnostic["tile_um"].as_i64().unwrap_or(1000);
    for (i, p) in b.d.parts.iter().enumerate() {
        if c.fixed.contains(&p.id)
            || !movable.is_empty() && !movable.contains(&p.id)
            || p.bind
                .values()
                .any(|k| b.d.locked.contains(k) || b.d.coupled.iter().any(|c| c.nets.contains(k)))
        {
            continue;
        }
        let dirty: Set<_> = p.bind.values().cloned().collect();
        let failed = dirty.iter().filter(|k| s.open.contains(k)).count();
        let mut hp = Pt(0, 0);
        let mut count = 0;
        for k in &dirty {
            if b.plane(k).is_some() {
                continue;
            }
            for &j in &b.nets[k] {
                let pin = &b.pins[j];
                if !pin.id.starts_with(&format!("{}.", p.id)) {
                    hp = hp.plus(pin.at);
                    count += 1
                }
            }
        }
        let goal = if count > 0 {
            Pt(hp.0 / count, hp.1 / count)
        } else {
            p.at
        };
        let busy = |z: Pt| -> i64 {
            s.diagnostic["tiles"]
                .as_array()
                .into_iter()
                .flatten()
                .filter(|t| t[1] == i64::from(z.0) / pitch && t[2] == i64::from(z.1) / pitch)
                .map(|t| t[6].as_i64().unwrap_or(0).min(1000) + t[3].as_i64().unwrap_or(0) / pitch)
                .sum()
        };
        let here = busy(p.at);
        let mut moves = vec![];
        for d in [Pt(step, 0), Pt(-step, 0), Pt(0, step), Pt(0, -step)] {
            moves.push((p.at.plus(d), p.rot))
        }
        for &r in c
            .rotation
            .get(&p.id)
            .map_or([0, 90, 180, 270].as_slice(), Vec::as_slice)
        {
            if r != p.rot {
                moves.push((p.at, r))
            }
        }
        for (at, rot) in moves {
            let delta = at.taxicab(goal) - p.at.taxicab(goal);
            opts.push((
                (Reverse(failed), Reverse(here), busy(at) + i64::from(delta)),
                i,
                at,
                rot,
                dirty.clone(),
            ))
        }
    }
    opts.sort_by_key(|x| x.0);
    let mut result = vec![];
    for (_, i, at, rot, dirty) in opts.into_iter().take(48) {
        let mut d = b.d.clone();
        d.parts[i].at = at;
        d.parts[i].rot = rot;
        let action = json!({"part":d.parts[i].id,"at":at,"rot":rot,"affected":dirty});
        result.push((d, dirty, action))
    }
    Ok(result)
}
pub(super) fn improve(
    q: &Value,
    b: &mut Board,
    solution: &mut Solution,
    mode: &str,
    lib: &Value,
    workers: usize,
) -> V {
    let rounds = q["rounds"].as_u64().unwrap_or(2);
    let limit = q["beam"].as_u64().unwrap_or(4) as usize;
    let delta = q["step_um"].as_i64().unwrap_or(500);
    require(
        (1..=8).contains(&rounds) && (1..=12).contains(&limit) && (25..=5000).contains(&delta),
        "placement budget",
    )?;
    let mut log = vec![];
    let before = score(b, solution);
    for round in 0..rounds {
        let step = ((delta as i32) >> round.min(3)).max(b.d.grid);
        let mut options = vec![];
        for (d, dirty, edit) in proposals(b, solution, q, step)? {
            match Board::compile(d, lib) {
                Ok(next) => options.push((next, dirty, edit)),
                Err(e) => log.push(json!({"round":round,"edit":edit,"reject":e})),
            }
            if options.len() == limit {
                break;
            }
        }
        let mut best = score(b, solution);
        let mut found = None;
        for (group, chunk) in options.chunks(workers).enumerate() {
            let old = &solution.runs;
            std::thread::scope(|scope| {
                let handles = chunk
                    .iter()
                    .map(|(z, d, _)| scope.spawn(move || guided::solve(z, old, d, mode, None)))
                    .collect::<Vec<_>>();
                for (idx, h) in handles.into_iter().enumerate() {
                    let (next, _, edit) = &chunk[idx];
                    match h.join().map_err(|_| "E_THREAD")? {
                        Ok(a) => {
                            let cost = score(next, &a);
                            let locked = old
                                .iter()
                                .filter(|r| next.d.locked.contains(&r.net))
                                .all(|r| a.runs.contains(r));
                            let analysis = if !q["conditions"].is_null() && a.open.is_empty() {
                                physics::field(next, &a.runs, &q["conditions"]).map(Some)
                            } else {
                                Ok(None)
                            };
                            let valid = locked && analysis.is_ok() && next.verify(&a.runs).is_ok();
                            log.push(json!({"round":round,"edit":edit,"valid":valid,"score":cost,"reused":a.stats.reused,"expanded":a.stats.expanded,"field_error":analysis.err()}));
                            if valid && cost < best {
                                best = cost;
                                found = Some((group * workers + idx, a))
                            }
                        }
                        Err(e) => log.push(json!({"round":round,"edit":edit,"reject":e})),
                    }
                }
                Ok::<(), String>(())
            })?
        }
        if let Some((idx, next)) = found {
            let (board, _, edit) = options.swap_remove(idx);
            log.push(json!({"accepted":edit,"round":round,"score":best}));
            *b = board;
            *solution = next
        }
    }
    Ok(json!({"baseline":before,"selected":score(b,solution),"workers":workers,"history":log}))
}
