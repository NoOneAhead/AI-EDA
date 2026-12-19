//! Shift adjacent array launches toward an isolated ground return.
//! Keep physical through barrels at all vacated sites, and move the
//! return only when another launch can be shortened within stitch range.
use super::*;
use transfer::rays;

pub(in crate::hdi::route::endpoints::bus) mod fanout;
mod passage;
pub(in crate::hdi::route::endpoints::bus) mod pivot;
pub(in crate::hdi::route::endpoints::bus) mod relay;
type Line = (Pt, Pt, usize);

fn charge(m: &mut Meter, k: &str) -> Res<()> {
    require(m.left(k) > 0, "route budget")?;
    m.spend(k, 1);
    Ok(())
}
fn straight(a: Pt, b: Pt, h: i32) -> bool {
    a.0.abs_diff(b.0) == h as u32 && a.1.abs_diff(b.1) == h as u32
}
fn ordinary(b: &Board, g: &Goals, r: &Run) -> bool {
    eligible(b, &r.net)
        && !g.protected.contains(&r.net)
        && !g.required.contains(&r.net)
        && r.probe.is_none()
        && r.width_um.is_empty()
        && !b.d.rules.width_um.contains_key(&r.net)
        && r.vias.iter().all(|v| *v == b.via(v.at, None))
}
fn edge(r: &Run, p: Pt, layer: Option<usize>) -> Option<(usize, Pt, usize)> {
    let mut ways = r
        .lines
        .iter()
        .enumerate()
        .filter(|(_, (a, z, l))| (*a == p || *z == p) && layer.is_none_or(|u| u == *l));
    let (j, &(a, z, l)) = ways.next()?;
    ways.next()
        .is_none()
        .then_some((j, if p == a { z } else { a }, l))
}

#[derive(Clone, Copy)]
struct Move {
    index: usize,
    pin: usize,
    from: Pt,
    to: Pt,
}
#[derive(Clone, Copy)]
struct Gap {
    index: usize,
    a: Pt,
    z: Pt,
    layer: usize,
}
fn relocate(b: &Board, runs: &mut [Run], change: Move, full: bool) -> Res<Gap> {
    let Move {
        index,
        pin,
        from,
        to,
    } = change;
    let r = &mut runs[index];
    let p = &b.pins[pin];
    let j = r
        .vias
        .iter()
        .position(|v| v.at == from)
        .ok_or("launch hole")?;
    let mut at = p.at;
    for _ in 0..2 {
        let (i, z, _) = edge(r, at, Some(p.l)).ok_or("surface fork")?;
        r.lines.remove(i);
        at = z;
        if at == from {
            break;
        }
    }
    require(at == from, "long launch")?;
    let (i, mut z, layer) = edge(r, from, None).ok_or("interior fork")?;
    require(layer != p.l, "surface section")?;
    r.lines.remove(i);
    if full {
        while !r.vias.iter().any(|v| v.at == z) {
            let (i, q, _) = edge(r, z, Some(layer)).ok_or("nonlinear trunk")?;
            r.lines.remove(i);
            z = q;
        }
    }
    r.vias[j].at = to;
    r.lines.push((p.at, to, p.l));
    Ok(Gap {
        index,
        a: to,
        z,
        layer,
    })
}
fn link(w: &mut World, m: &mut Meter, runs: &mut [Run], gap: Gap) -> Res<()> {
    let Gap {
        index,
        a,
        z,
        layer: l,
    } = gap;
    let r = &mut runs[index];
    require(
        m.layers.as_ref().is_none_or(|active| active.contains(&l)),
        "excluded routing layer",
    )?;
    if a == z {
        return Ok(());
    }
    let points = Set::from([z]);
    let link = cluster::search_grid(
        w,
        &r.net,
        [a, z],
        &[l],
        m,
        Some((l, l)),
        Some(cluster::Grid::Tree(0, &points)),
    )
    .ok_or_else(|| format!("blocked {} on L{l}", r.net))?;
    w.insert(&link)?;
    require(link.vias.is_empty(), "new hole")?;
    r.lines.extend(link.lines);
    Ok(())
}

// Cut a single collision with an ordinary segment. Include the next
// bend at either end to leave room to pass around a plated land.
fn clear_path(b: &Board, m: &mut Meter, runs: &mut [Run], g: &Goals, gap: Gap) -> Res<Vec<Gap>> {
    let mut patches = vec![];
    let k = runs[gap.index].net.clone();
    let pad = b.via(gap.a, None);
    let probe = crate::hdi::eco::local::paths(gap.a, gap.z, gap.layer)
        .into_iter()
        .next()
        .unwrap_or_default();
    for (index, r) in runs.iter_mut().enumerate() {
        if index == gap.index {
            continue;
        }
        let sep = b.spacing(&k).max(b.spacing(&r.net));
        let Some(i) = r.lines.iter().position(|&(a, z, l)| {
            let line = Shape::stroke(a, z, b.d.line);
            line.too_close(Shape::circle(gap.a, pad.pad(l)), sep)
                || (l == gap.layer
                    && probe
                        .iter()
                        .any(|&(a, z, _)| line.too_close(Shape::stroke(a, z, b.d.line), sep)))
        }) else {
            continue;
        };
        require(
            !g.protected.contains(&r.net)
                && !g.planes.contains(&r.net)
                && r.width_um.is_empty()
                && !b.d.rules.width_um.contains_key(&r.net)
                && r.probe.is_none(),
            "fixed obstacle",
        )?;
        charge(m, &r.net)?;
        let (mut a, mut z, layer) = r.lines.remove(i);
        for point in [&mut a, &mut z] {
            if !r.vias.iter().any(|v| v.at == *point)
                && let Some((i, next, _)) = edge(r, *point, Some(layer))
            {
                r.lines.remove(i);
                *point = next;
            }
        }
        patches.push(Gap { index, a, z, layer });
    }
    Ok(patches)
}

fn launches(b: &Board, runs: &[Run], g: &Goals, p: &Pin, h: i32) -> Map<Pt, (usize, usize)> {
    runs.iter()
        .enumerate()
        .filter(|(_, r)| ordinary(b, g, r))
        .flat_map(|(idx, r)| {
            b.nets[&r.net].iter().filter_map(move |&pin| {
                let pad = &b.pins[pin];
                let (_, at, _) = edge(r, pad.at, Some(pad.l))?;
                (pad.l == p.l && straight(at, pad.at, h) && r.vias.iter().any(|v| v.at == at))
                    .then_some((at, (idx, pin)))
            })
        })
        .collect::<Map<_, _>>()
}

fn endpoint(w: &World, m: &mut Meter, p: &Pin, h: i32) -> Option<Run> {
    let k = &p.net;
    for i in [-h, h, -3 * h, 3 * h] {
        for j in [-h, h, -3 * h, 3 * h] {
            if i.abs().min(j.abs()) != h {
                continue;
            }
            let at = p.at.plus(Pt(i, j));
            charge(m, k).ok()?;
            let via = w.b.via(at, None);
            if w.b.validate(&via).is_err() || !w.drill(k, &via) {
                continue;
            }
            for leg in rays(k, p, at, w.b) {
                charge(m, k).ok()?;
                if leg
                    .lines
                    .iter()
                    .all(|&(a, z, l)| w.clear(k, Shape::stroke(a, z, w.b.d.line), l))
                {
                    return Some(leg);
                }
            }
        }
    }
    None
}
// Index only straight, single-segment launches. A straight row of
// contested sites may end at an unbranched ground stitch. Limit the
// neighbourhood and move each owner no further than one array pitch.
fn chains(b: &Board, runs: &[Run], g: &Goals, p: &Pin, h: i32) -> Vec<Vec<Move>> {
    let mut all = vec![];
    let exits = launches(b, runs, g, p, h);
    let Some(ground) = runs.iter().find(|r| r.net == b.d.ground) else {
        return all;
    };
    for &from in exits.keys().filter(|&&at| straight(at, p.at, h)) {
        for dir in [Pt(2 * h, 0), Pt(-2 * h, 0), Pt(0, 2 * h), Pt(0, -2 * h)] {
            let mut row: Vec<Move> = vec![];
            let mut at = from;
            for _ in 0..4 {
                let Some(&(index, pin)) = exits.get(&at) else {
                    break;
                };
                let to = at.plus(dir);
                if !straight(to, b.pins[pin].at, h) || row.iter().any(|e| e.index == index) {
                    break;
                }
                row.push(Move {
                    index,
                    pin,
                    from: at,
                    to,
                });
                if ground
                    .vias
                    .iter()
                    .any(|v| v.at == to && *v == b.via(to, None))
                    && !ground
                        .lines
                        .iter()
                        .any(|&(a, z, _)| Shape::stroke(a, z, 0).touches(Shape::circle(to, 0)))
                {
                    all.push(row);
                    break;
                }
                at = to;
            }
        }
    }
    all.sort_by_key(Vec::len);
    all
}

// A return can serve several launches. Only one of them may need
// to turn, and the exact pair must still use this return afterwards.
#[derive(Clone, Copy, Default)]
enum ReturnPlan {
    #[default]
    Direct,
    Turn {
        sites: [Pt; 2],
        ground: Pt,
        limit2: i64,
    },
}
impl ReturnPlan {
    fn include(&mut self, sites: [Pt; 2], ground: Pt, limit2: i64) -> bool {
        if sites.iter().all(|&pt| pt.d2(ground) <= limit2) {
            return true;
        }
        if !matches!(self, Self::Direct) {
            return false;
        }
        *self = Self::Turn {
            sites,
            ground,
            limit2,
        };
        true
    }

    fn allows(self, from: Pt, corner: Pt, to: Pt) -> bool {
        match self {
            Self::Direct => true,
            Self::Turn {
                sites,
                ground,
                limit2,
            } => {
                (sites == [from, corner] || sites == [corner, from])
                    && corner.d2(ground).max(to.d2(ground)) <= limit2
            }
        }
    }
}

fn returns(b: &Board, runs: &[Run], old: Pt, new: Pt) -> Option<ReturnPlan> {
    let mut used = false;
    let mut plan = ReturnPlan::Direct;
    for c in &b.d.coupled {
        let [Some(a), Some(z)] = c.nets.each_ref().map(|k| runs.iter().find(|r| r.net == *k))
        else {
            continue;
        };
        let limit2 = i64::from(c.stitch).pow(2);
        for (x, y) in a.vias.iter().zip(&z.vias) {
            if old.d2(x.at).max(old.d2(y.at)) <= limit2 {
                used = true;
                if !plan.include([x.at, y.at], new, limit2) {
                    return None;
                }
            }
        }
    }
    used.then_some(plan)
}

fn short_moves(b: &Board, runs: &[Run], g: &Goals, h: i32) -> Vec<Move> {
    let mut out = vec![];
    for (index, r) in runs.iter().enumerate().filter(|(_, r)| ordinary(b, g, r)) {
        for &pin in &b.nets[&r.net] {
            let p = &b.pins[pin];
            if let Some((_, to, _)) = edge(r, p.at, Some(p.l))
                && straight(to, p.at, h)
                && !r.vias.iter().any(|v| v.at == to)
                && let Some(&(a, z, _)) = r.lines.iter().find(|&&(a, z, l)| {
                    l == p.l
                        && (a == to || z == to)
                        && (a.0 == z.0 || a.1 == z.1)
                        && a.taxicab(z) == 2 * h
                })
            {
                let from = if a == to { z } else { a };
                if r.vias.iter().any(|v| v.at == from) {
                    out.push(Move {
                        index,
                        pin,
                        from,
                        to,
                    });
                }
            }
        }
    }
    out
}

fn pulls(b: &Board, runs: &[Run], g: &Goals, old: Pt, h: i32) -> Vec<(Move, ReturnPlan)> {
    short_moves(b, runs, g, h)
        .into_iter()
        .filter_map(|mv| returns(b, runs, old, mv.from).map(|plan| (mv, plan)))
        .collect()
}

struct Trial<'a> {
    g: &'a Goals,
    b: &'a Board,
    signal: &'a Run,
    row: &'a [Move],
    pull: Move,
    h: i32,
}
impl Trial<'_> {
    fn apply(
        &self,
        runs: &mut Vec<Run>,
        m: &mut Meter,
        event: &mut Value,
        open: &[String],
        plan: ReturnPlan,
    ) -> Res<Vec<String>> {
        let Self {
            g,
            b,
            signal,
            row,
            pull,
            h,
        } = *self;
        let index = runs.len();
        runs.push(signal.clone());
        let ground = runs
            .iter_mut()
            .find(|r| r.net == b.d.ground)
            .ok_or("ground")?;
        charge(m, &ground.net)?;
        let stitch = row.last().ok_or("empty exchange")?.to;
        ground
            .vias
            .iter_mut()
            .find(|v| v.at == stitch)
            .ok_or("return via")?
            .at = pull.from;
        let mut edits = vec![];
        for &ch in row.iter().chain([&pull]) {
            charge(m, &runs[ch.index].net)?;
            edits.push(relocate(b, runs, ch, ch.to == stitch)?);
        }
        let peer = edits.remove(row.len() - 1);
        let mut patches = vec![];
        for &gap in &edits {
            patches.extend(clear_path(b, m, runs, g, gap)?);
        }

        event["patches"] = json!(
            patches
                .iter()
                .map(|gap| &runs[gap.index].net)
                .collect::<Vec<_>>()
        );
        let mut w = replay(b, runs)?;
        for &gap in edits.iter().chain(&patches) {
            link(&mut w, m, runs, gap)?;
        }
        let target = Gap {
            index,
            a: row[0].from,
            z: signal.vias[0].at,
            layer: peer.layer,
        };
        passage::route_pair(b, m, runs, g, [peer, target], h, event)?;
        b.flight_length(&runs[index])?;
        for gap in edits.iter().chain(&patches) {
            let r = &runs[gap.index];
            if !g.required.contains(&r.net) && b.nets[&r.net].len() == 2 {
                b.flight_length(r)?;
            }
        }
        if matches!(plan, ReturnPlan::Direct) {
            return b.verify(runs);
        }
        // This copy has no valid return until the matching turn completes.
        // Only the final, fully checked group may escape to the caller.
        let mut left = open.to_vec();
        left.retain(|k| *k != signal.net);
        let count = left.len();
        let mut nested = vec![];
        pivot::search(b, m, runs, &mut left, g, &mut nested, plan);
        event["joint_turn"] = json!(nested);
        require(left.len() < count, "joint turn incomplete")?;
        Ok(left)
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
        || !g.retune
        || !m.flight
        || open.is_empty()
        || open
            .iter()
            .any(|k| g.required.contains(k) || g.protected.contains(k))
    {
        return;
    }
    let h = pitch / 2;
    let start = m.work;
    let spent = m.spent.clone();
    let mut attempts = vec![];
    'target: for k in open.clone() {
        if !eligible(b, &k)
            || g.protected.contains(&k)
            || g.required.contains(&k)
            || m.left(&k) == 0
            || runs.iter().any(|r| r.net == k)
            || b.d.rules.width_um.contains_key(&k)
        {
            continue;
        }
        for (i, &id) in b.nets[&k].iter().enumerate() {
            let p = &b.pins[id];
            let far = &b.pins[b.nets[&k][1 - i]];
            if p.l != far.l || m.layers.as_ref().is_some_and(|a| !a.contains(&p.l)) {
                continue;
            }
            for row in chains(b, runs, g, p, h) {
                let end = row.last().unwrap().to;
                let mut offers = pulls(b, runs, g, end, h);
                // Preserve direct choices first. Reject a speculative move
                // before routing when no legal quarter turn can cover it.
                let direct = offers
                    .iter()
                    .any(|(_, plan)| matches!(plan, ReturnPlan::Direct));
                offers.retain(|&(_, plan)| match plan {
                    ReturnPlan::Direct => true,
                    ReturnPlan::Turn { .. } => {
                        !direct
                            && g.transfer
                            && open.iter().any(|n| {
                                n != &k
                                    && m.left(n) > 0
                                    && eligible(b, n)
                                    && b.nets[n]
                                        .iter()
                                        .any(|&id| pivot::possible(b, runs, &b.pins[id], plan))
                            })
                    }
                });
                if offers.is_empty() {
                    continue;
                }
                let Ok(w) = replay(b, runs) else { continue };
                let Some(mut signal) = endpoint(&w, m, far, h) else {
                    continue;
                };
                signal.lines.push((p.at, row[0].from, p.l));
                signal.vias.push(b.via(row[0].from, None));
                for (pull, plan) in offers {
                    if row.iter().any(|e| e.index == pull.index) {
                        continue;
                    }
                    if charge(m, &k).is_err() {
                        continue 'target;
                    }
                    let mut next = runs.clone();
                    let trial = Trial {
                        g,
                        b,
                        signal: &signal,
                        row: &row,
                        pull,
                        h,
                    };
                    let mut event = json!({"entry":row[0].from,"far":signal.vias[0].at,"return":[end,pull.from],"net":k,"accepted":false,"pin":p.id,
                        "row":row.iter().map(|e|&b.pins[e.pin].id).collect::<Vec<_>>(),"pull":b.pins[pull.pin].id});
                    match trial.apply(&mut next, m, &mut event, open, plan) {
                        Ok(left) if !left.contains(&k) && left.iter().all(|n| open.contains(n)) => {
                            *runs = next;
                            *open = left;
                            event["accepted"] = json!(true);
                            attempts.push(event);
                            continue 'target;
                        }
                        Ok(_) => event["issue"] = json!("lost connection"),
                        Err(e) => event["issue"] = json!(e),
                    }
                    attempts.push(event);
                }
            }
        }
    }
    if start < m.work {
        let charges = m
            .spent
            .iter()
            .filter_map(|(k, &n)| {
                let delta = n - spent.get(k).copied().unwrap_or_default();
                (delta > 0).then_some((k, delta))
            })
            .collect::<Map<_, _>>();
        history.push(json!({"stitch_exchange":attempts,"charges":charges,"cost":m.work-start,"expanded":m.work}));
    }
}

#[test]
fn moved_return_checks_the_actual_pair_and_both_new_holes() {
    let mut plan = ReturnPlan::Direct;
    let [a, corner, tip] = [Pt(-8, 0), Pt(0, 0), Pt(0, 8)];
    let ground = Pt(6, 0);
    assert!(plan.include([a, corner], ground, 100));
    assert!(plan.allows(a, corner, tip));
    assert!(!plan.allows(a, corner, Pt(0, 9)));
    assert!(!plan.allows(corner, a, tip));
    assert!(!plan.allows(Pt(8, 0), corner, tip));
    assert!(plan.include([Pt(6, 4), Pt(6, -4)], ground, 16));
    assert!(!plan.include([Pt(6, 4), Pt(6, -4)], ground, 15));
}

#[test]
fn moved_return_accepts_the_existing_radius_boundary() {
    let mut plan = ReturnPlan::Direct;
    assert!(plan.include([Pt(7, -11), Pt(7, 1)], Pt(15, -5), 100));
    assert!(matches!(plan, ReturnPlan::Direct));
}

#[test]
fn launch_stops_at_a_branch_and_respects_the_contact_layer() {
    let p = Pt(0, 0);
    let mut r = Run {
        lines: vec![(p, Pt(5, 5), 1), (Pt(-5, 5), p, 3)],
        ..Default::default()
    };
    assert_eq!(edge(&r, p, Some(1)), Some((0, Pt(5, 5), 1)));
    assert_eq!(edge(&r, p, Some(3)), Some((1, Pt(-5, 5), 3)));
    assert_eq!(edge(&r, p, None), None);
    assert_eq!(edge(&r, p, Some(2)), None);
    r.lines.push((p, Pt(5, -5), 1));
    assert_eq!(edge(&r, p, Some(1)), None);
}

#[test]
fn diagonal_pitch_excludes_long_or_axial_launches() {
    for (x, y) in [(1, 1), (-1, 1), (-1, -1), (1, -1)] {
        let base = Pt(267, 315);
        assert!(straight(base, base.plus(Pt(x * 30, y * 30)), 30));
        assert!(!straight(base, base.plus(Pt(0, y * 60)), 30));
        assert!(!straight(base, base.plus(Pt(x * 90, y * 30)), 30));
    }
}
