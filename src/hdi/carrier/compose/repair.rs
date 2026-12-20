//! Reconnect a small cut of ordinary signals. Keep the clock, bypass bonds,
//! rails and all unrelated copper fixed. Each trial is a fresh subset search.
use super::*;

// For equal open counts, displace fewer working nets first. Use the
// number of terminals to distinguish equally local changes.
fn exchange_rank(
    open: &[String],
    next: &[String],
    terminals: impl Fn(&str) -> usize,
) -> (usize, usize) {
    let displaced = next.iter().filter(|k| !open.contains(k)).count();
    (displaced, next.iter().map(|k| terminals(k)).sum())
}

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
        // Keep the first trial on ties. Any strict gain still takes priority.
        let mut pending = None;
        let mut best_rank = (usize::MAX, usize::MAX);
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
                let rank = exchange_rank(&open, &next, |k| b.nets[k].len());
                let lateral = next.len() == open.len() && !seen.contains(&next) && rank < best_rank;
                history.push(json!({"board":b.key,"order":order,"narrow":narrow,
                    "counts":trial["counts"],"expanded":trial["expanded"],"open":next,"accepted":false}));
                if improved || lateral {
                    let proposed = parse::<Vec<Run>>(&trial["routes"])?;
                    require(
                        keep.iter().all(|r| proposed.contains(r)) && b.verify(&proposed)? == next,
                        "signal cut changed frozen copper",
                    )?;
                    best_rank = rank;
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exchanges_preserve_working_nets_before_minimizing_tree_size() {
        let initial = ["bus".into(), "leaf".into()];
        let degree = |k: &str| if k == "bus" { 5 } else { 2 };
        let one = exchange_rank(&initial, &["bus".into(), "left".into()], degree);
        let two = exchange_rank(&initial, &["left".into(), "right".into()], degree);
        assert!(one < two);
        assert!(exchange_rank(&initial, &["leaf".into(), "right".into()], degree) < one);
        let rank = |k: &str| exchange_rank(&initial[1..], &[k.into()], degree);
        assert!(rank("left") < rank("bus"));
        assert_eq!(rank("right"), rank("left"));
    }

    fn open_tree(budget: usize) -> (Board, Value) {
        let (b, mut runs, _) = bypass::tests::coupon();
        let mut d = b.d;
        d.budget = budget;
        let pad = d.parts.iter().find(|p| p.id == "A").unwrap().clone();
        for i in 0..3 {
            let mut tap = pad.clone();
            tap.id = format!("tap{i}");
            tap.at = pad.at.plus(Pt(i * 4000, 2400));
            tap.bind.insert("1".into(), "signal".into());
            d.parts.push(tap);
        }
        let b = Board::compile(d, &library().unwrap()).unwrap();
        runs.push(Run {
            net: "signal".into(),
            ..Run::default()
        });
        let open = b.verify(&runs).unwrap();
        assert_eq!(open, ["signal"]);
        (
            b,
            json!({"open":open, "routes":runs, "clock":[], "bypass":[], "ok":false}),
        )
    }

    #[test]
    fn signal_bends_keep_anchors_and_skip_branches() {
        let (b, _) = open_tree(1000);
        let pad = b.pins[b.nets["signal"][0]].at;
        let joint = pad.plus(Pt(1800, 0));
        let other = joint.plus(Pt(600, 600));
        let mut run = Run {
            net: "signal".into(),
            lines: vec![(pad, joint, 1), (joint, other, 1)],
            ..Run::default()
        };
        let options = |r: &Run| seams::repair::signal_bends(&b, r, 0);
        let entries = |r: &Run| seams::repair::signal_entries(&b, r, 0);
        let full = entries(&run);
        let at = pad.plus(Pt(600, 600));
        assert!(
            full.iter()
                .any(|r| r.lines.len() == 2 && r.lines.iter().all(|&(a, z, _)| a == at || z == at))
        );
        assert!(full.iter().all(|r| r.length().abs_diff(run.length()) <= 1));
        run.probe = Some((pad, 1));
        assert!(entries(&run).is_empty());
        run.probe = None;
        let bends = options(&run);
        assert!(!bends.is_empty());
        for bend in bends {
            assert!(
                bend.lines
                    .iter()
                    .all(|&(x, y, l)| x != joint && y != joint && l == 1)
            );
            assert!(bend.lines.iter().any(|&(x, y, _)| x == pad || y == pad));
            assert!(bend.lines.iter().any(|&(x, y, _)| x == other || y == other));
            assert!(bend.length().abs_diff(run.length()) <= 1);
        }
        run.width_um.insert(0, 300);
        assert!(options(&run).is_empty());
        run.width_um.clear();
        run.lines.push((joint, joint.minus(Pt(0, 600)), 1));
        assert!(entries(&run).is_empty());
        assert!(options(&run).is_empty());
        run.lines.pop();
        run.vias.push(b.via(joint, None));
        assert!(options(&run).is_empty());
    }

    #[test]
    fn partial_or_exhausted_tree_keeps_original_copper() {
        let (b, mut state) = open_tree(1);
        let start = state.clone();
        let mut history = vec![];
        let mut attempts = 1;
        try_cut(&b, &mut state, &mut history, &mut attempts).unwrap();
        assert_eq!(attempts, 0);
        assert_eq!(history.len(), 1);
        assert_eq!(history[0]["expanded"], 1);
        assert_eq!(state, start);
        try_cut(&b, &mut state, &mut history, &mut attempts).unwrap();
        assert_eq!(state, start);
        assert_eq!(history.len(), 1);
    }

    #[test]
    fn successful_tree_preserves_unrelated_copper() {
        let (b, mut state) = open_tree(1000);
        let original: Vec<Run> = parse(&state["routes"]).unwrap();
        let mut history = vec![];
        let mut attempts = 1;
        try_cut(&b, &mut state, &mut history, &mut attempts).unwrap();
        let routes: Vec<Run> = parse(&state["routes"]).unwrap();
        assert!(original[..2].iter().all(|r| routes.contains(r)));
        assert!(b.verify(&routes).unwrap().is_empty());
        assert_eq!(history[0]["accepted"], true);
        assert_eq!(state["ok"], true);
        assert_eq!(attempts, 0);
    }
}
