//! Explicit high-current trunks. The full-width network is proved independently
//! of narrow auxiliary tracks. This is a geometric lower bound on barrel-disjoint
//! paths, never an ampacity or current-sharing estimate.
use super::*;
mod audit;
mod comb;
mod path;
mod sweep;
pub(super) use path::direct as straight;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Spec {
    paths: Vec<PathSpec>,
    neck_max_um: i32,
    #[serde(default)]
    spread_max_um: Option<i32>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PathSpec {
    net: String,
    terminals: Vec<String>,
    vias: usize,
}
impl Spec {
    fn read(b: &Board) -> Res<Self> {
        let cfg: Self = parse(
            b.d.rules
                .power
                .as_ref()
                .ok_or("E_POWER missing rules.power")?,
        )?;
        require(
            (0..=5000).contains(&cfg.neck_max_um)
                && cfg
                    .spread_max_um
                    .is_none_or(|u| (b.d.line..=1600).contains(&u) && between(u))
                && !cfg.paths.is_empty()
                && cfg.paths.len() == b.d.rules.width_um.len(),
            "power nets / neck length",
        )?;
        let mut seen = Set::new();
        for p in &cfg.paths {
            require(
                seen.insert(&p.net)
                    && b.d.rules.width_um.contains_key(&p.net)
                    && b.nets.contains_key(&p.net)
                    && b.width(&p.net) >= b.d.line
                    && (1..=16).contains(&p.vias),
                "power net / width / via multiplicity",
            )?;
            let mut pins = Set::new();
            require(
                p.terminals.len() >= 2
                    && p.terminals.iter().all(|s| {
                        pins.insert(s) && b.nets[&p.net].iter().any(|&i| b.pins[i].id == *s)
                    }),
                &format!("power terminal assignment {}", p.net),
            )?;
        }
        Ok(cfg)
    }
}
impl PathSpec {
    fn pins<'a>(&self, b: &'a Board) -> Vec<&'a Pin> {
        self.terminals
            .iter()
            .map(|k| {
                b.nets[&self.net]
                    .iter()
                    .map(|&i| &b.pins[i])
                    .find(|p| &p.id == k)
                    .unwrap()
            })
            .collect()
    }
}
pub(crate) fn audit(b: &Board, r: &[Run]) -> V {
    let cfg = Spec::read(b)?;
    let mut paths = vec![];
    for p in &cfg.paths {
        let mut runs = r.iter().filter(|x| x.net == p.net);
        let route = runs
            .next()
            .ok_or_else(|| format!("E_POWER missing {}", p.net))?;
        require(runs.next().is_none(), "duplicate power net")?;
        paths.push(audit::one(b, p, route, cfg.neck_max_um)?);
    }
    Ok(
        json!({"ok":true,"paths":paths,"neck_max_um":cfg.neck_max_um,"scope":"declared terminal center graph only, no current sharing, cross-section, plane continuity, PI or thermal guarantee"}),
    )
}

fn tick(m: &mut Meter, k: &str) -> bool {
    if m.left(k) == 0 {
        return false;
    }
    m.spend(k, 1);
    true
}
fn merge(r: &mut Run, a: Run) {
    let n = r.lines.len();
    r.width_um
        .extend(a.width_um.into_iter().map(|(i, w)| (n + i, w)));
    r.lines.extend(a.lines);
    r.vias.extend(a.vias);
}

/// Synchronous multi-layer coupled dual-lane differential-pair trunk router for `power::solve`.
/// Routes 2-terminal differential pairs side-by-side on a shared signal layer (preferring
/// inner stripline layers, rotating by `pair_idx` for balanced utilization) checking BOTH
/// mitered offset lanes simultaneously against `w`, then attaches breakout pigtails + paired
/// vias atomically so coupling stays high and intra-pair skew stays minimal.
fn route_coupled_pair_multilayer(
    b: &Board,
    w: &mut World,
    dp: &DiffPair,
    pair_idx: usize,
    m: &mut Meter,
) -> Res<Option<(Run, Run)>> {
    let (n0, n1) = (&dp.nets[0], &dp.nets[1]);
    if b.plane(n0).is_some() || b.plane(n1).is_some() {
        return Ok(None);
    }
    let (Some(p0s), Some(p1s)) = (b.nets.get(n0), b.nets.get(n1)) else {
        return Ok(None);
    };
    if p0s.len() != 2 || p1s.len() != 2 {
        return Ok(None);
    }
    let (a0, b0) = (&b.pins[p0s[0]], &b.pins[p0s[1]]);
    let (mut a1, mut b1) = (&b.pins[p1s[0]], &b.pins[p1s[1]]);
    if a0.at.d2(a1.at) + b0.at.d2(b1.at) > a0.at.d2(b1.at) + b0.at.d2(a1.at) {
        std::mem::swap(&mut a1, &mut b1);
    }

    let step = b.d.grid;
    let w0 = b.width(n0);
    let w1 = b.width(n1);
    let net_gap = |n: &str| b.d.rules.clearance.get(n).copied().unwrap_or(b.d.gap);
    let min_gap = net_gap(n0).max(net_gap(n1)).max(dp.gap_um);
    let pitch = (dp.width_um + dp.gap_um).max(w0.max(w1) + min_gap);
    let half_p = pitch / 2;
    let half_n = pitch - half_p;
    let snap = |v: i32| ((v + step / 2).div_euclid(step)) * step;
    let mid_pt = |u: Pt, v: Pt| Pt(snap((u.0 + v.0) / 2), snap((u.1 + v.1) / 2));
    let cs = mid_pt(a0.at, a1.at);
    let ct = mid_pt(b0.at, b1.at);
    if cs.taxicab(ct) < pitch * 4 {
        return Ok(None);
    }

    // Collect signal layers: prefer inner striplines (balanced by pair_idx), then outer faces.
    let mut inner: Vec<usize> = (2..b.n())
        .filter(|&l| !b.d.planes.contains_key(&l) && !b.d.zones.iter().any(|z| z.layer == l))
        .collect();
    if !inner.is_empty() {
        let rot = pair_idx % inner.len();
        inner.rotate_left(rot);
    }
    let mut candidate_layers = inner;
    if a0.l == b0.l
        && !b.d.planes.contains_key(&a0.l)
        && !b.d.zones.iter().any(|z| z.layer == a0.l)
        && !candidate_layers.contains(&a0.l)
    {
        candidate_layers.push(a0.l);
    }

    let dx_all = ct.0 - cs.0;
    let dy_all = ct.1 - cs.1;
    let dir_hint = if dx_all.abs() >= dy_all.abs() {
        Pt(dx_all.signum(), 0)
    } else {
        Pt(0, dy_all.signum())
    };
    let perp_of = |d: Pt| Pt(-d.1.signum(), d.0.signum());
    let dirs = [Pt(step, 0), Pt(-step, 0), Pt(0, step), Pt(0, -step)];
    let pad_reach = |p: &Pin| p.land.as_ref().map_or(400, |l| l.size.0.max(l.size.1) / 2);
    let min_pull_s = ((pad_reach(a0).max(pad_reach(a1)) + pitch * 3 + step - 1) / step).max(6) * step;
    let min_pull_t = ((pad_reach(b0).max(pad_reach(b1)) + pitch * 3 + step - 1) / step).max(6) * step;

    for layer in candidate_layers {
        let extra_opts = if layer != a0.l || layer != b0.l {
            [500, 1200]
        } else {
            [0, 600]
        };
        for extra in extra_opts {
            let pull_s = min_pull_s + extra;
            let pull_t = min_pull_t + extra;
            let s_anchor = Pt(snap(cs.0 + dir_hint.0 * pull_s), snap(cs.1 + dir_hint.1 * pull_s));
            let t_anchor = Pt(snap(ct.0 - dir_hint.0 * pull_t), snap(ct.1 - dir_hint.1 * pull_t));
            if s_anchor.taxicab(t_anchor) < step * 6 {
                continue;
            }
            let init_dir = if (t_anchor.0 - s_anchor.0).abs() >= (t_anchor.1 - s_anchor.1).abs() {
                Pt(if t_anchor.0 < s_anchor.0 { -1 } else { 1 }, 0)
            } else {
                Pt(0, if t_anchor.1 < s_anchor.1 { -1 } else { 1 })
            };
            let p_init = perp_of(init_dir);
            let dot0 = i64::from(a0.at.0 - a1.at.0) * i64::from(p_init.0)
                + i64::from(a0.at.1 - a1.at.1) * i64::from(p_init.1);
            let sign_pref = if dot0 >= 0 { [1, -1] } else { [-1, 1] };

            for sign in sign_pref {
                let mut q = BinaryHeap::new();
                let mut seen: Map<Pt, (Pt, i32)> = Map::new();
                q.push(Reverse((s_anchor.taxicab(t_anchor), 0i32, s_anchor)));
                seen.insert(s_anchor, (s_anchor, 0));
                let cap_n0 = m.left(n0).min(18_000);
                if cap_n0 < 200 {
                    return Ok(None);
                }
                let mut budget = cap_n0;
                let mut reached = false;
                while let Some(Reverse((_, cost, p))) = q.pop() {
                    if seen[&p].1 != cost {
                        continue;
                    }
                    if budget == 0 {
                        break;
                    }
                    budget -= 1;
                    if p.taxicab(t_anchor) <= step {
                        if p != t_anchor {
                            seen.insert(t_anchor, (p, cost + p.taxicab(t_anchor)));
                        }
                        reached = true;
                        break;
                    }
                    let prev = seen[&p].0;
                    for d in dirs {
                        let z = p.plus(d);
                        if z.0 <= pitch
                            || z.1 <= pitch
                            || z.0 >= b.d.size.0 - pitch
                            || z.1 >= b.d.size.1 - pitch
                        {
                            continue;
                        }
                        let bend = if prev != p && prev.plus(d) != p { step * 2 } else { 0 };
                        let new = cost + step + bend;
                        if seen.get(&z).is_some_and(|&(_, v)| v <= new) {
                            continue;
                        }
                        let nrm = perp_of(d);
                        let off_p = Pt(nrm.0 * sign * half_p, nrm.1 * sign * half_p);
                        let off_n = Pt(-nrm.0 * sign * half_n, -nrm.1 * sign * half_n);
                        let stroke_p = Shape::stroke(p.plus(off_p), z.plus(off_p), w0);
                        let stroke_n = Shape::stroke(p.plus(off_n), z.plus(off_n), w1);
                        if !w.clear(n0, stroke_p, layer) || !w.clear(n1, stroke_n, layer) {
                            continue;
                        }
                        seen.insert(z, (p, new));
                        q.push(Reverse((new + z.taxicab(t_anchor), new, z)));
                    }
                }
                m.spend(n0, (cap_n0 - budget).min(m.left(n0)));
                if !reached {
                    continue;
                }
                let mut raw_pts = vec![t_anchor];
                let mut cur = t_anchor;
                while cur != s_anchor {
                    let prev = seen[&cur].0;
                    if prev == cur {
                        break;
                    }
                    raw_pts.push(prev);
                    cur = prev;
                }
                raw_pts.reverse();
                let mut poly = vec![raw_pts[0]];
                for &pt in &raw_pts[1..] {
                    if poly.len() >= 2 {
                        let a = poly[poly.len() - 2];
                        let mid = poly[poly.len() - 1];
                        if (mid.0 - a.0).signum() == (pt.0 - mid.0).signum()
                            && (mid.1 - a.1).signum() == (pt.1 - mid.1).signum()
                        {
                            *poly.last_mut().unwrap() = pt;
                            continue;
                        }
                    }
                    poly.push(pt);
                }
                if poly.len() < 2 {
                    continue;
                }
                let build_offset = |dist: i32| -> Vec<Pt> {
                    let seg_nrm = |u: Pt, v: Pt| {
                        let d = Pt((v.0 - u.0).signum(), (v.1 - u.1).signum());
                        let n = perp_of(d);
                        Pt(n.0 * dist, n.1 * dist)
                    };
                    let mut pts = Vec::with_capacity(poly.len());
                    pts.push(poly[0].plus(seg_nrm(poly[0], poly[1])));
                    for idx in 1..poly.len() - 1 {
                        let n_prev = seg_nrm(poly[idx - 1], poly[idx]);
                        let n_next = seg_nrm(poly[idx], poly[idx + 1]);
                        pts.push(poly[idx].plus(n_prev).plus(n_next));
                    }
                    pts.push(
                        poly[poly.len() - 1]
                            .plus(seg_nrm(poly[poly.len() - 2], poly[poly.len() - 1])),
                    );
                    pts
                };
                let pts_p = build_offset(sign * half_p);
                let pts_n = build_offset(-sign * half_n);
                let to_lines = |pts: &[Pt]| -> Vec<(Pt, Pt, usize)> {
                    pts.windows(2)
                        .filter(|win| win[0] != win[1])
                        .map(|win| (win[0], win[1], layer))
                        .collect()
                };
                let trunk_p = Run {
                    net: n0.clone(),
                    lines: to_lines(&pts_p),
                    ..Run::default()
                };
                let trunk_n = Run {
                    net: n1.clone(),
                    lines: to_lines(&pts_n),
                    ..Run::default()
                };
                if trunk_p.lines.is_empty() || trunk_n.lines.is_empty() {
                    continue;
                }
                let mut scratch = w.clone();
                if scratch.insert(&trunk_p).is_err() || scratch.insert(&trunk_n).is_err() {
                    continue;
                }
                let short_leg = |w_cur: &World, pin: &Pin, target: Pt, limit: &mut usize| -> Option<Run> {
                    let leg = crate::hdi::carrier::fanout::link_to(w_cur, pin, (target, layer), limit)?;
                    let max_len = i64::from(pin.at.taxicab(target)) * 2 + 3000;
                    if leg.length() > max_len {
                        return None;
                    }
                    Some(leg)
                };
                let mut p_limit = m.left(n1).min(40_000);
                let start_p_limit = p_limit;
                let mut legs_ok = None;
                for flip_order in [false, true] {
                    let mut tr = scratch.clone();
                    let (la0, la1) = if !flip_order {
                        let Some(l0) = short_leg(&tr, a0, pts_p[0], &mut p_limit) else { continue };
                        if tr.insert(&l0).is_err() { continue; }
                        let Some(l1) = short_leg(&tr, a1, pts_n[0], &mut p_limit) else { continue };
                        if tr.insert(&l1).is_err() { continue; }
                        (l0, l1)
                    } else {
                        let Some(l1) = short_leg(&tr, a1, pts_n[0], &mut p_limit) else { continue };
                        if tr.insert(&l1).is_err() { continue; }
                        let Some(l0) = short_leg(&tr, a0, pts_p[0], &mut p_limit) else { continue };
                        if tr.insert(&l0).is_err() { continue; }
                        (l0, l1)
                    };
                    let Some(lb0) = short_leg(&tr, b0, *pts_p.last().unwrap(), &mut p_limit) else { continue };
                    if tr.insert(&lb0).is_err() { continue; }
                    let Some(lb1) = short_leg(&tr, b1, *pts_n.last().unwrap(), &mut p_limit) else { continue };
                    if tr.insert(&lb1).is_err() { continue; }
                    legs_ok = Some((tr, la0, lb0, la1, lb1));
                    break;
                }
                m.spend(n1, (start_p_limit - p_limit).min(m.left(n1)));
                let Some((committed, leg_a0, leg_b0, leg_a1, leg_b1)) = legs_ok else {
                    continue;
                };
                *w = committed;
                let mut r0 = trunk_p;
                merge(&mut r0, leg_a0);
                merge(&mut r0, leg_b0);
                let mut r1 = trunk_n;
                merge(&mut r1, leg_a1);
                merge(&mut r1, leg_b1);
                return Ok(Some((r0, r1)));
            }
        }
    }
    Ok(None)
}

pub(in crate::hdi::route) fn solve(b: &Board, q: &Value) -> Res<Solution> {
    let started = Instant::now();
    require(
        b.d.probes.is_empty()
            && b.d.locked.is_empty()
            && b.d.coupled.is_empty()
            && b.d.pairs.is_empty()
            && b.proc.buildup == 0,
        "power requires fixed terminals and mechanical stack without pair policy",
    )?;
    let power_tree = q
        .get("power_tree")
        .map(parse::<bool>)
        .transpose()?
        .unwrap_or(false);
    let cfg = Spec::read(b)?;
    let per_net = if b.d.budget == 0 { 20000 } else { b.d.budget };
    let limit = q
        .get("board_limit")
        .map(parse::<usize>)
        .transpose()?
        .unwrap_or(usize::MAX);
    let bin_um = q.get("mixed_bin_um").map(parse::<i32>).transpose()?;
    require(
        bin_um.is_none_or(|v| (100..=500000).contains(&v)),
        "mixed span bins",
    )?;
    let mut m = Meter {
        layers: None,
        bin_um,
        mixed: true,
        perimeter: perimeter::Counters::default(),
        allow_exterior: true,
        profile: Profile::Balanced,
        cluster: false,
        flight: false,
        array_radius: Map::new(),
        held: Map::new(),
        shared: Map::new(),
        perimeter_fans: false,
        protect_supplies: false,
        channel: false,
        cap: limit.min(per_net * b.nets.len()),
        work: 0,
        per_net,
        spent: Map::new(),
    };
    let reserved = cfg.paths.iter().map(|p| p.net.clone()).collect::<Set<_>>();
    let mut failed = Map::<String, String>::new();
    let mut fixed = vec![];
    let mut report = vec![];
    let mut order = cfg.paths.iter().collect::<Vec<_>>();
    order.sort_by_key(|p| {
        (
            b.plane(&p.net).is_some(),
            Reverse(b.d.rules.priority.get(&p.net).copied().unwrap_or(0)),
            Reverse(p.terminals.len()),
        )
    });
    let mut adopted = 0;
    for round in 0..2 {
        if round == 1 {
            if failed.is_empty() || m.work == m.cap || failed.keys().all(|k| m.left(k) == 0) {
                break;
            }
            // Promote the terminals that lost their escape. The retry shares
            // every original work counter and never replaces a better tree.
            order.sort_by_key(|p| !failed.contains_key(&p.net));
        }
        let mut proposal = vec![];
        let mut failures = Map::new();
        for p in &order {
            let before = m.work;
            match path::trunk(b, &proposal, p, cfg.neck_max_um, &mut m) {
                Ok(route) => {
                    let check = audit::one(b, p, &route, cfg.neck_max_um)?;
                    proposal.push(route);
                    report.push(
                        json!({"round":round,"net":p.net,"work":m.work-before,"trunk":check}),
                    );
                }
                Err(e) => {
                    report.push(json!({"round":round,"net":p.net,"work":m.work-before,"error":e}));
                    failures.insert(p.net.clone(), e);
                }
            }
        }

        if round == 0 || proposal.len() > fixed.len() {
            adopted = round;
            fixed = proposal;
            failed = failures;
        }
    }
    let bypass_links: Vec<(String, String, i32, i32)> = q
        .get("bypass")
        .map(parse)
        .transpose()?
        .unwrap_or_default();
    let mut bypass_seeds: Vec<(usize, Run)> = vec![];
    if !bypass_links.is_empty() {
        let mut w = replay(b, &fixed)?;
        for row @ (cap_id, lead_id, _radius, limit) in &bypass_links {
            let Some(cap_i) = b.pins.iter().position(|p| p.id == *cap_id) else {
                continue;
            };
            let Some(lead_i) = b.pins.iter().position(|p| p.id == *lead_id) else {
                continue;
            };
            let (cap, lead) = (&b.pins[cap_i], &b.pins[lead_i]);
            if cap.net.is_empty() || cap.net != lead.net || cap.l != 1 || lead.l != 1 {
                continue;
            }
            if reserved.contains(&cap.net) {
                if crate::hdi::carrier::fanout::check_bypass(b, &fixed, &json!([row])).is_ok() {
                    continue;
                }
            }
            let avail = m.left(&cap.net);
            if avail == 0 {
                continue;
            }
            let mut fuel = avail;
            let found = crate::hdi::carrier::fanout::path(&w, lead, Some(cap), true, &mut fuel);
            m.spend(&cap.net, avail - fuel);
            if let Some(seg) = found
                && seg.length() <= i64::from(*limit)
                && w.insert(&seg).is_ok()
            {
                if reserved.contains(&cap.net) {
                    if let Some(run) = fixed.iter_mut().find(|r| r.net == cap.net) {
                        merge(run, seg);
                    }
                } else {
                    bypass_seeds.push((lead_i, seg));
                }
            }
        }
    }
    let mut fixed_with_bypass = fixed.clone();
    for (_, seg) in &bypass_seeds {
        fixed_with_bypass.push(seg.clone());
    }
    let mut skip_nets = reserved.clone();
    if !b.d.diff_pairs.is_empty() {
        let mut cw = replay(b, &fixed_with_bypass)?;
        for (pair_idx, dp) in b.d.diff_pairs.iter().enumerate() {
            if skip_nets.contains(&dp.nets[0]) || skip_nets.contains(&dp.nets[1]) {
                continue;
            }
            if let Some((r0, r1)) = route_coupled_pair_multilayer(b, &mut cw, dp, pair_idx, &mut m)? {
                skip_nets.insert(r0.net.clone());
                skip_nets.insert(r1.net.clone());
                fixed.push(r0.clone());
                fixed.push(r1.clone());
                fixed_with_bypass.push(r0);
                fixed_with_bypass.push(r1);
            }
        }
    }
    let capture = m.work;
    let seeds = comb::plan(b, &fixed_with_bypass, &skip_nets, &mut m)?;
    let row_count = seeds.len();
    let row_work = m.work - capture;
    path::branches(b, &mut fixed, &cfg, &mut m, &mut failed, &seeds)?;
    let branch = m.work - capture;
    let mut reserve_fixed = fixed.clone();
    for (_, seg) in &bypass_seeds {
        reserve_fixed.push(seg.clone());
    }
    let mut fans = if m.cap == m.work {
        Map::new()
    } else {
        reserve_seeded(b, &mut m, &mut failed, &reserve_fixed, &skip_nets, seeds)?
    };
    for (lead_i, seg) in bypass_seeds {
        if let Some(fan) = fans.get_mut(&lead_i) {
            fan.lines.extend(seg.lines);
        } else {
            fans.insert(lead_i, seg);
        }
    }
    let access = m.work - capture - branch;
    let mut promoted: Vec<String> = vec![];
    let mut rounds = vec![];
    let mut wins = 0;
    let mut runs = fixed.clone();
    let mut open = b.verify(&runs)?;
    let mut denied = Obstacles::new();
    let mut tail_work = 0;
    for round in 0..3 {
        let start = m.work;
        let mut keep = fixed.clone();
        let mut release = Set::<String>::new();
        if round == 1
            && power_tree
            && promoted
                .iter()
                .any(|k| open.contains(k) && b.nets[k].len() > 2)
        {
            // Rip only accepted signals that a failed tree actually met.
            // Never reroute heavy trunks here. The second retry may still
            // expand to every signal, drawing from the same work counters.
            for k in &promoted {
                if let Some(hit) = denied.get(k) {
                    release.extend(hit.keys().filter(|s| !skip_nets.contains(*s)).cloned());
                }
            }
            if !release.is_empty() {
                keep.extend(
                    runs.iter()
                        .filter(|r| !skip_nets.contains(&r.net) && !release.contains(&r.net))
                        .cloned(),
                );
            }
        }
        let retained = keep.len() - fixed.len();
        let (mut next, blocked) = trunks(b, &mut m, &fans, keep, &promoted, round, false)?;
        let existing = b.verify(&next)?;
        let mut repaired = vec![];
        let before = m.work;
        for k in &existing {
            if !skip_nets.contains(k)
                && m.left(k) > 0
                && let Some(r) = sweep::repair(b, k, &next, &fans, &mut m, round == 2)?
            {
                next.push(r);
                repaired.push(k.clone());
            }
        }
        let missing = if repaired.is_empty() {
            existing
        } else {
            b.verify(&next)?
        };
        tail_work += m.work - before;
        let adopt = round == 0 || missing.len() < open.len();
        let mut summary = json!({"round":round,"promoted":promoted,"open":missing,"work":m.work-start,"tail_repair":repaired,"tail_work":m.work-before,"adopted":adopt});
        if power_tree {
            summary["released_conflicts"] = json!(release);
            summary["retained_signals"] = json!(retained);
        }
        rounds.push(summary);
        if adopt {
            runs = next;
            open = missing;
            denied = blocked;
            if round > 0 {
                wins += 1;
            }
        }
        if open.is_empty() || m.work == m.cap {
            break;
        }
        let pending = open
            .iter()
            .filter(|k| {
                !skip_nets.contains(*k)
                    && m.left(k) > 0
                    && b.nets[*k].iter().all(|i| fans.contains_key(i))
            })
            .cloned()
            .collect::<Vec<_>>();
        if pending.is_empty() {
            break;
        }
        let first_tree = power_tree && round == 0 && pending.iter().any(|k| b.nets[k].len() > 2);
        promoted.extend(pending);
        // A still-open tree needs every contact to be reachable at once.
        // Do not let long already rescued nets preempt it on the first retry.
        // For the last retry retain the original bottleneck escalation.
        if !first_tree {
            promoted.extend(repaired);
        }
        promoted.sort();
        promoted.dedup();
    }
    let errors = open
        .iter()
        .map(|k| {
            (
                k.clone(),
                failed.remove(k).unwrap_or_else(|| {
                    if m.left(k) == 0 {
                        "budget".into()
                    } else {
                        "signal trunk unavailable".into()
                    }
                }),
            )
        })
        .collect();
    let audit = if reserved.iter().all(|k| !open.contains(k)) {
        Some(audit(b, &runs)?)
    } else {
        None
    };
    Ok(Solution {
        runs,
        open,
        errors,
        us: started.elapsed().as_micros(),
        stats: Stats {
            expanded: m.work,
            ripped: wins,
            ..Stats::default()
        },
        diagnostic: json!({"method":"power","mixed_bin_um":bin_um,"trunks":report,"adopted_round":adopted,"capture":capture,"row_access":row_count,"row_work":row_work,"branch":branch-row_work,"signal_access":access,"remaining":m.cap-m.work,"work":m.spent,"tail_work":tail_work,"rounds":rounds,"denied":denied,"audit":audit}),
    })
}
