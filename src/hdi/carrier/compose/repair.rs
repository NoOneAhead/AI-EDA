//! Reconnect a small cut of ordinary signals. Keep the clock, bypass bonds,
//! rails and all unrelated copper fixed. Each trial is a fresh subset search.
use super::*;

pub(super) fn try_cut(
    b: &Board,
    origin: &mut Value,
    history: &mut Vec<Value>,
    left: &mut usize,
) -> Res<()> {
    let mut open: Vec<String> = parse(&origin["open"])?;
    let signal = |k: &str| {
        b.plane(k).is_none()
            && !b.d.rules.width_um.contains_key(k)
            && !b.d.rules.priority.contains_key(k)
            && !b.d.locked.contains(k)
            && !b.d.probes.contains(k)
    };
    if !(1..=2).contains(&open.len())
        || !open.iter().all(|k| signal(k))
        || !["bypass", "clock"].iter().all(|k| {
            origin[k]
                .as_array()
                .is_some_and(|rows| rows.iter().all(|r| r["ok"] == true))
        })
    {
        return Ok(());
    }
    let mut runs: Vec<Run> = parse(&origin["routes"])?;
    // Allow up to three lateral exchanges. A new open set can expose a
    // different blocker even before the count drops. Never revisit a set.
    let mut seen = Set::from([open.clone()]);
    let mut pending = None;
    for _ in 0..open.len() + 3 {
        // Rank movable traces by their distance to the stalled pin exits.
        let pins = open
            .iter()
            .flat_map(|k| &b.nets[k])
            .map(|&i| b.pins[i].shape())
            .collect::<Vec<_>>();
        let mut near = vec![];
        for r in &runs {
            if !signal(&r.net) || open.contains(&r.net) {
                continue;
            }
            let gap = r
                .lines
                .iter()
                .filter(|s| s.2 == 1)
                .map(|&(x, y, _)| Shape::stroke(x, y, b.width(&r.net)))
                .chain(r.vias.iter().map(|v| Shape::circle(v.at, v.pad(1))))
                .flat_map(|s| pins.iter().map(move |&p| p.clearance(s)))
                .fold(f64::INFINITY, f64::min);
            near.push((gap as i64, r.net.clone()));
        }
        near.sort();
        near.truncate(6);
        let mut cuts = vec![vec![]];
        for (j, (_, net)) in near.iter().enumerate() {
            cuts.push(vec![net.clone()]);
            if j > 0 {
                cuts.push(near[..=j].iter().map(|(_, n)| n.clone()).collect())
            }
        }
        let mut moved = false;
        'orders: for cut in cuts {
            let mut order = open.clone();
            order.extend(cut);
            let keep = runs
                .iter()
                .filter(|r| !order.contains(&r.net))
                .cloned()
                .collect::<Vec<_>>();
            for narrow in [false, true] {
                if *left == 0 {
                    break 'orders;
                }
                *left -= 1;
                let trial = fanout::cut(b, &keep, &order, narrow)?;
                let next: Vec<String> = parse(&trial["open"])?;
                let improved = next.len() < open.len() && (trial["ok"] == true || !next.is_empty());
                let lateral =
                    next.len() == open.len() && !seen.contains(&next) && pending.is_none();
                history.push(json!({"board":b.key,"order":order,"narrow":narrow,
                    "counts":trial["counts"],"expanded":trial["expanded"],"open":next,"accepted":false}));
                if improved || lateral {
                    let proposed = parse::<Vec<Run>>(&trial["routes"])?;
                    require(
                        keep.iter().all(|r| proposed.contains(r)) && b.verify(&proposed)? == next,
                        "signal cut changed frozen copper",
                    )?;
                    pending = Some((history.len() - 1, trial, proposed, next));
                    if improved {
                        break 'orders;
                    }
                }
            }
        }
        if let Some((index, trial, proposed, next)) = pending.take() {
            // Keep a lateral exchange private until it yields an improvement.
            if next.len() < open.len() {
                for key in ["routes", "open", "missed", "ok"] {
                    origin[key] = trial[key].clone();
                }
                origin["connected"] = json!(b.nets.len() - next.len());
                history[index]["accepted"] = json!(true);
            } else {
                history[index]["exchange"] = json!(true);
            }
            seen.insert(next.clone());
            runs = proposed;
            open = next;
            moved = true;
        }
        if !moved || open.is_empty() || *left == 0 {
            break;
        }
    }
    Ok(())
}
