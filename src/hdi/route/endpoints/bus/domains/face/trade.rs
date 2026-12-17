//! Last, transactional fallback for a failed but legal array escape.
//! Preserve the original lane search, original pins and all timing and power routes.
use super::*;

#[derive(Clone, Copy, Debug)]
struct Shift {
    barrel: usize,
    slots: [usize; 2],
    entry: usize,
    exit: usize,
    lead: [Pt; 4],
    tail: [Pt; 3],
}

fn incident(run: &Run, at: Pt) -> impl Iterator<Item = (usize, usize, Pt)> + '_ {
    run.lines
        .iter()
        .enumerate()
        .filter_map(move |(i, &(p, z, l))| {
            if p == at {
                Some((i, l, z))
            } else if z == at {
                Some((i, l, p))
            } else {
                None
            }
        })
}

fn projection(run: &Run, barrel: usize, exit: usize, target: Pt) -> Option<Shift> {
    let old = run.vias[barrel].at;
    let mut around = incident(run, old);
    let a = around.next()?;
    let b = around.next()?;
    let ((i, out, turn), (_, entry, _)) = if a.1 == exit { (a, b) } else { (b, a) };
    if out != exit || entry == exit || around.next().is_some() {
        return None;
    }
    let mut tail = incident(run, turn).filter(|&(j, l, _)| j != i && l == exit);
    let (j, _, end) = tail.next()?;
    if tail.next().is_some() || run.vias.iter().any(|v| v.at == turn) {
        return None;
    }
    let inner = |a: i32, b: i32, v: i32| a.min(b) < v && v < a.max(b);
    let (new, bend) = if old.0 == turn.0 && turn.1 == end.1 && inner(turn.0, end.0, target.0) {
        (Pt(target.0, old.1), Pt(target.0, turn.1))
    } else if old.1 == turn.1 && turn.0 == end.0 && inner(turn.1, end.1, target.1) {
        (Pt(old.0, target.1), Pt(turn.0, target.1))
    } else {
        return None;
    };
    Some(Shift {
        barrel,
        slots: [i, j],
        entry,
        exit,
        lead: [old, turn, bend, new],
        tail: [new, bend, end],
    })
}

impl Shift {
    fn apply(self, run: &mut Run) {
        let [old, turn, bend, new] = self.lead;
        let end = self.tail[2];
        run.vias[self.barrel].at = new;
        let [a, b] = self.slots;
        run.lines.remove(a.max(b));
        run.lines.remove(a.min(b));
        run.lines.extend([
            (old, turn, self.entry),
            (turn, bend, self.entry),
            (bend, new, self.entry),
            (new, bend, self.exit),
            (bend, end, self.exit),
        ]);
    }
}

#[derive(Clone, Copy)]
struct Exchange<'a> {
    pin: &'a Pin,
    port: &'a Pin,
    site: Pt,
    reach: i32,
    first: usize,
    second: usize,
    shift: Shift,
}

impl Exchange<'_> {
    fn attempt(
        self,
        b: &Board,
        m: &mut Meter,
        proposed: &mut Vec<Run>,
        tests: &mut usize,
    ) -> Res<()> {
        // Insert the retained runs and reserve the new wall before routing either face.
        self.shift.apply(&mut proposed[self.first]);
        let mut w = World::new(b)?;
        for (i, r) in proposed.iter().enumerate() {
            if i != self.second {
                w.insert(r)?;
            }
        }
        let k = &self.pin.net;
        let mut lead = Run {
            net: k.clone(),
            vias: vec![b.via(self.site, None)],
            ..Run::default()
        };
        append(&mut lead, self.site, self.pin.at, self.pin.l);
        w.insert(&lead)?;
        let mut link = |start: Pt, p: &Pin, w: &World| {
            Lanes::build(w, start, p, self.reach)?.reach(w, start, p, m, tests)
        };
        let ends = &b.nets[&proposed[self.second].net];
        let short = link(b.pins[ends[0]].at, &b.pins[ends[1]], &w).ok_or("no direct return")?;
        w.insert(&short)?;
        let mut target = link(self.site, self.port, &w).ok_or("no free face after shift")?;
        target.vias = lead.vias;
        append(&mut target, self.site, self.pin.at, self.pin.l);
        proposed[self.second] = short;
        proposed.push(target);
        for r in [
            &proposed[self.first],
            &proposed[self.second],
            proposed.last().unwrap(),
        ] {
            if b.nets[&r.net].len() == 2 {
                b.flight_length(r)?;
            }
        }
        Ok(())
    }
}

fn exact_gain(
    old: &[String],
    new: &[String],
    prior: &RouteChecks,
    next: &RouteChecks,
    k: &str,
) -> bool {
    let mut physical = prior.disconnected.clone();
    physical.remove(k)
        && physical == next.disconnected
        && prior.tested == next.tested
        && prior.failed == next.failed
        && old.iter().any(|x| x == k)
        && old.iter().filter(|x| x.as_str() != k).eq(new.iter())
}

fn commit(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    ex: Exchange<'_>,
    tests: &mut usize,
) -> Res<()> {
    let mut trial = runs.clone();
    ex.attempt(b, m, &mut trial, tests)?;
    let mut before = RouteChecks::default();
    let mut after = RouteChecks::default();
    require(
        b.verify_observed(runs, Some(&mut before))? == *open,
        "stale open set",
    )?;
    let left = b.verify_observed(&trial, Some(&mut after))?;
    require(
        exact_gain(open, &left, &before, &after, &ex.pin.net),
        "no isolated physical and strict gain",
    )?;
    *runs = trial;
    *open = left;
    Ok(())
}
pub(super) fn run(
    b: &Board,
    m: &mut Meter,
    runs: &mut Vec<Run>,
    open: &mut Vec<String>,
    goals: &Goals,
    history: &mut Vec<Value>,
    pending: Vec<(&Pin, &Pin, Pt)>,
) {
    if pending.is_empty() {
        return;
    }
    let mut frozen: Set<String> = history
        .iter()
        .filter(|r| r["accepted"] == true)
        .filter_map(|r| r["opposite_face"].as_str().map(str::to_owned))
        .collect();
    frozen.extend(open.iter().cloned());
    let reach = 12 * step(b);
    for (pin, port, site) in pending {
        let target = &pin.net;
        if m.cap - m.work < 3 || m.left(target) == 0 {
            continue;
        }
        let inside = |p: Pt| {
            [(site.0, port.at.0, p.0), (site.1, port.at.1, p.1)]
                .into_iter()
                .all(|(a, z, x)| (a.min(z) - reach..=a.max(z) + reach).contains(&x))
        };
        let allowed = |l: usize| m.layers.as_ref().is_none_or(|s| s.contains(&l));
        let mut lifts = Vec::new();
        let mut shorts = Vec::new();
        for (i, r) in runs.iter().enumerate() {
            let k = &r.net;
            if frozen.contains(k)
                || goals.protected.contains(k)
                || goals.required.contains(k)
                || b.plane(k).is_some()
                || b.width(k) != b.d.line
                || m.left(k) == 0
                || r.probe.is_some()
                || !r.width_um.is_empty()
                || b.nets[k].iter().any(|&id| fixed(&b.pins[id]))
                || r.vias.iter().any(|v| *v != b.via(v.at, None))
            {
                continue;
            }
            if b.nets[k].len() == 2
                && b.nets[k].iter().all(|&id| b.pins[id].l == pin.l)
                && r.vias.len() == 2
                && r.vias.iter().all(|v| inside(v.at))
                && r.lines.iter().any(|&(_, _, l)| l == port.l)
            {
                shorts.push(i);
            }
            for (j, v) in r.vias.iter().enumerate() {
                if inside(v.at)
                    && let Some(shift) = projection(r, j, port.l, site)
                    && shift.tail.iter().all(|&p| inside(p))
                    && allowed(shift.entry)
                {
                    lifts.push((i, shift));
                }
            }
        }
        // Rank by existing local incidence only. No geometry search on rejected combinations.
        let mut best = None;
        let mut combinations = 0usize;
        for (i, shift) in lifts {
            for &j in &shorts {
                if i == j {
                    continue;
                }
                combinations += 1;
                let vias = &runs[j].vias;
                let d = |v: &Via| shift.lead[0].d2(v.at);
                let score = (d(&vias[0]).min(d(&vias[1])), i, j, shift.barrel);
                if best.as_ref().is_none_or(|(rank, _)| score < *rank) {
                    best = Some((
                        score,
                        Exchange {
                            pin,
                            port,
                            site,
                            reach,
                            first: i,
                            second: j,
                            shift,
                        },
                    ));
                }
            }
        }
        let Some((_, ex)) = best else {
            continue;
        };
        let Exchange {
            first,
            second,
            shift,
            ..
        } = ex;
        let prior = json!([runs[first], runs[second]]);
        let names = [
            target.clone(),
            runs[first].net.clone(),
            runs[second].net.clone(),
        ];
        let old = names
            .each_ref()
            .map(|k| m.spent.get(k).copied().unwrap_or(0));
        let start = m.work;
        // One charged target reservation, one forced shift and one direct reroute request.
        // Each subsequent visibility expansion is billed by Lanes to its own net.
        for k in &names {
            m.spend(k, 1);
        }
        let mut tests = 0;
        let rejection = commit(b, m, runs, open, ex, &mut tests).err();
        let charges: Map<_, _> = names
            .iter()
            .zip(old)
            .map(|(k, x)| (k.clone(), m.spent[k] - x))
            .collect();
        history.push(json!({"face_trade":target,"site":site,"shift":names[1],"reduce":names[2],
             "old_via":shift.lead[0],"new_via":shift.lead[3],"via_index":shift.barrel,"old_slots":shift.slots,
             "entry_layer":shift.entry,"exit_layer":shift.exit,"prior":prior,"combinations":combinations,
             "cost":m.work-start,"charges":charges,"expanded":m.work,"visibility_tests":tests,
             "accepted":rejection.is_none(),"rejection":rejection}));
        if rejection.is_none() {
            frozen.extend(names);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn run() -> Run {
        let old = Pt(6, 4);
        Run {
            lines: vec![
                (Pt(2, 4), old, 2),
                (old, Pt(6, 8), 3),
                (Pt(6, 8), Pt(14, 8), 3),
            ],
            vias: vec![Via {
                at: old,
                first: 1,
                last: 3,
                tool: 260,
                finished: 220,
                plate: 20,
                land: 460,
                anti: 720,
                drill: Drill::Through,
                filled: false,
                capped: false,
                vip: false,
                nfp: Set::new(),
                backdrill: None,
            }],
            ..Run::default()
        }
    }
    #[test]
    fn shift_either_axis_without_extra_barrels() {
        for flip in [false, true] {
            let t = |Pt(x, y): Pt| if flip { Pt(y, -x) } else { Pt(x, y) };
            let mut r = run();
            for (a, z, _) in &mut r.lines {
                (*a, *z) = (t(*a), t(*z));
            }
            r.vias[0].at = t(r.vias[0].at);
            let start = r.lines[0];
            let candidate = projection(&r, 0, 3, t(Pt(9, 0))).unwrap();
            candidate.apply(&mut r);
            assert_eq!(r.vias.len(), 1);
            assert_eq!(r.vias[0].at, t(Pt(9, 4)));
            assert_eq!(r.lines[0], start);
            assert_eq!(r.lines.len(), 6);
            assert_eq!(r.lines[3], (t(Pt(9, 8)), t(Pt(9, 4)), 2));
            assert_eq!(r.lines[5], (t(Pt(9, 8)), t(Pt(14, 8)), 3));
        }
    }
    #[test]
    fn no_branch_or_outside_projection() {
        let mut r = run();
        for x in [5, 6, 14, 15] {
            assert!(projection(&r, 0, 3, Pt(x, 0)).is_none());
        }
        r.lines.push((Pt(6, 8), Pt(6, 10), 3));
        assert!(projection(&r, 0, 3, Pt(9, 0)).is_none());
        r.lines.pop();
        r.lines.push((Pt(6, 4), Pt(7, 4), 1));
        assert!(projection(&r, 0, 3, Pt(9, 0)).is_none());
    }
    #[test]
    fn reject_a_lost_net_or_changed_match() {
        let old = vec!["x".into(), "y".into()];
        let next = vec!["y".into()];
        let a = RouteChecks {
            disconnected: old.iter().cloned().collect(),
            tested: 3,
            failed: vec![(0, 1.25)],
        };
        let mut b = RouteChecks {
            disconnected: next.iter().cloned().collect(),
            tested: 3,
            failed: a.failed.clone(),
        };
        assert!(exact_gain(&old, &next, &a, &b, "x"));
        assert!(!exact_gain(&old, &["q".into()], &a, &b, "x"));
        b.disconnected.insert("q".into());
        assert!(!exact_gain(&old, &next, &a, &b, "x"));
        b.disconnected.remove("q");
        b.failed[0].1 += 0.5;
        assert!(!exact_gain(&old, &next, &a, &b, "x"));
    }
}
