//! Through-hole synchronous capture for fixed two-terminal array pairs.
//! The clock and strobe corridor is committed before the remaining fanout.
use super::*;
use pair::Pair;
mod bypass;
mod capture;
pub(super) mod cluster;
mod domains;
mod layers;
mod mesh;
pub(super) mod mixed;
mod recover;
mod relaunch;
pub(super) mod taps;
mod timing;
mod transfer;
mod tune;

pub(super) fn fixed(p: &Pin) -> bool {
    p.land
        .as_ref()
        .is_some_and(|a| a.pth_um.is_some() || !a.vip_um.is_empty())
}
pub(super) fn share(w: &World, p: &Pin, fuel: &mut usize) -> Option<Run> {
    let mut tips = w
        .holes
        .iter()
        .filter(|(k, _)| k == &p.net)
        .map(|(_, v)| v.at)
        .collect::<Vec<_>>();
    tips.sort_by_key(|q| q.d2(p.at));
    for q in tips.into_iter().take(12) {
        let d = q.minus(p.at);
        let h = d.0.abs().min(d.1.abs());
        let v = Pt(h * d.0.signum(), h * d.1.signum());
        for elbow in [p.at.plus(v), q.minus(v), Pt(q.0, p.at.1), Pt(p.at.0, q.1)] {
            *fuel = fuel.checked_sub(1)?;
            let mut r = Run {
                net: p.net.clone(),
                ..Run::default()
            };
            append(&mut r, p.at, elbow, p.l);
            append(&mut r, elbow, q, p.l);
            if r.lines
                .iter()
                .all(|&(a, z, l)| w.clear(&p.net, Shape::stroke(a, z, w.b.d.line), l))
            {
                return Some(r);
            }
        }
    }
    None
}

fn length(b: &Board, r: &Run) -> Res<i64> {
    Ok(b.flight_length(r)?.round() as i64)
}
pub(in crate::hdi::route) fn solve(b: &Board, q: &Value) -> Res<Solution> {
    let started = Instant::now();
    require(
        !b.d.coupled.is_empty()
            && b.d.probes.is_empty()
            && b.d.locked.is_empty()
            && b.plane(&b.d.ground).is_some()
            && b.proc.buildup == 0,
        "bus needs coupled pairs, through holes, ground plane and fixed terminals",
    )?;
    let per_net = if b.d.budget == 0 { 20000 } else { b.d.budget };
    let limit = q
        .get("board_limit")
        .map(parse::<usize>)
        .transpose()?
        .unwrap_or(usize::MAX);
    let prune = q
        .get("bus_prune")
        .map(parse::<bool>)
        .transpose()?
        .unwrap_or(false);
    let surface_repair = q
        .get("surface_repair")
        .map(parse::<bool>)
        .transpose()?
        .unwrap_or(false);
    let surface_taps = q
        .get("surface_taps")
        .map(parse::<bool>)
        .transpose()?
        .unwrap_or(false);
    let access_policy = match q.get("bus_access") {
        None => "reserve",
        Some(v) if v == "first" => "first",
        Some(v) if v == "reserve" => "reserve",
        Some(v) if v == "matching" => "matching",
        Some(v) if v == "channel" => "channel",
        Some(v) if v == "cluster_match" && q["solver"] == "bus" => "cluster_match",
        Some(v) if v == "cluster" && q["solver"] == "bus" => "cluster",
        _ => return Err("E_BUS access policy".into()),
    };
    let layers = q.get("bus_layers").map(parse::<Set<usize>>).transpose()?;
    if let Some(l) = &layers {
        require(
            l.contains(&1)
                && l.contains(&b.n())
                && l.iter()
                    .all(|&z| z >= 1 && z <= b.n() && !b.d.planes.contains_key(&z)),
            "bus layers must include both faces and exclude planes",
        )?;
    }
    let mixed = q["solver"] == "mixed";
    let cluster = matches!(access_policy, "cluster" | "cluster_match");
    let recover = q
        .get("bus_recover")
        .map(parse::<bool>)
        .transpose()?
        .unwrap_or(false);
    require(!recover || cluster, "recovery needs cluster routing")?;
    let bin_um = q.get("mixed_bin_um").map(parse::<i32>).transpose()?;
    require(
        bin_um.is_none_or(|n| mixed && (100..=500000).contains(&n)),
        "mixed span bins",
    )?;
    let control = q.get("bus_control_layer").map(parse::<usize>).transpose()?;
    if let Some(l) = control {
        require(
            cluster && recover && !b.d.pairs.is_empty(),
            "E_BUS control layer needs matched groups and cluster recovery",
        )?;
        require(
            l > 0
                && l <= b.n()
                && !b.d.planes.contains_key(&l)
                && layers.as_ref().is_none_or(|active| active.contains(&l)),
            "E_BUS control layer unavailable",
        )?;
    }
    let mesh = q
        .get("bus_mesh")
        .map(parse::<bool>)
        .transpose()?
        .unwrap_or(false);
    require(
        !mesh || control.is_some(),
        "E_BUS mesh needs a reserved control layer",
    )?;

    // A seed schedule guides the topology search only. The real deck,
    // including its actual copper heights, is the sole output contract.
    // Neither the search meter nor the physical board is reset on retune.
    let target = b;
    let seed = q
        .get("bus_seed_stack")
        .map(|raw| -> Res<Board> {
            require(
                control.is_some()
                    && !mixed
                    && raw
                        .as_object()
                        .is_some_and(|m| m.len() == 2 + usize::from(m.contains_key("fanout"))),
                "seed stack needs a timed bus",
            )?;
            let mut deck = target.d.clone();
            deck.dielectric = parse(&raw["dielectric"])?;
            deck.copper = parse(&raw["copper"])?;
            if let Some(fanout) = raw.get("fanout") {
                transfer::guide(&mut deck, fanout)?;
            }
            require(
                deck.copper.len() == target.n() && deck.dielectric.len() + 1 == target.n(),
                "seed stack layer count",
            )?;
            let proposal = Board::compile(deck, &library()?)?;
            Ok(if raw.get("fanout").is_some() {
                proposal.terminal_template()
            } else {
                proposal
            })
        })
        .transpose()?;
    let b = seed.as_ref().unwrap_or(target);
    let domains = domains::Goals::declare(b, q, mesh && access_policy == "cluster_match")?;
    let improved = |after: &[String], before: &[String]| {
        if let Some(goals) = &domains {
            goals.rank(after) < goals.rank(before)
        } else {
            after.len() < before.len()
        }
    };
    let mut m = Meter {
        bin_um,
        mixed: mixed || cluster,
        cluster,
        flight: control.is_some(),
        array_radius: Map::new(),
        held: Map::new(),
        shared: Map::new(),
        perimeter_fans: false,
        protect_supplies: surface_taps && mixed && !cluster && access_policy == "channel",
        layers,
        perimeter: perimeter::Counters::default(),
        allow_exterior: true,
        profile: Profile::Balanced,
        channel: cluster || access_policy == "channel",
        cap: limit.min(per_net * b.nets.len()),
        work: 0,
        per_net,
        spent: Map::new(),
    };
    let reserved =
        b.d.coupled
            .iter()
            .flat_map(|c| c.nets.iter().cloned())
            .collect::<Set<_>>();
    let mut failed = Map::new();
    let mut history = vec![];
    let mut fixed = vec![Run {
        net: b.d.ground.clone(),
        ..Run::default()
    }];
    for c in &b.d.coupled {
        let before = m.work;
        let mode = if access_policy == "cluster_match" {
            "matching"
        } else if m.channel {
            "reserve"
        } else {
            access_policy
        };
        let (result, reason) = if mixed {
            mixed::search(b, &fixed, c, &mut m)?
        } else {
            capture::search(b, &fixed, c, &mut m, mode)?
        };
        if let Some(r) = result {
            fixed = r;
        } else {
            for k in &c.nets {
                failed.insert(k.clone(), reason.clone());
            }
        }
        history.push(json!({"nets":c.nets,"expanded":m.work-before,"status":reason}));
    }
    let captured = m.work;
    let mut fans = if m.work == m.cap {
        Map::new()
    } else if cluster {
        cluster::reserve(b, &mut m, &mut failed, &mut fixed, &reserved)?
    } else {
        reserve(b, &mut m, &mut failed, &fixed, &reserved)?
    };
    let shared_shunts = if surface_taps && mixed && !cluster && m.channel {
        bypass::reserve(b, &mut m, &mut fans, &fixed)?
    } else {
        vec![]
    };
    let access = m.work - captured;
    // Return barrels are part of one ground net. Merge them into a real
    // terminal's fan only after the pair and every terminal are reserved.
    let ground = fixed.remove(0);
    if cluster {
        if !ground.vias.is_empty() || !ground.lines.is_empty() {
            fixed.push(ground);
        }
    } else if let Some(r) = fans.values_mut().find(|r| r.net == b.d.ground) {
        r.vias.extend(ground.vias);
    } else if !fixed.is_empty() {
        for r in fixed.drain(..) {
            failed.insert(r.net, "missing ground access".into());
        }
    }
    let mut rounds = vec![];
    let critical =
        b.d.pairs
            .iter()
            .flat_map(|(a, z, _)| [a.clone(), z.clone()])
            .collect::<Vec<_>>();
    if !critical.is_empty() {
        let original = m.layers.clone();
        // Keep one routing sheet clear of ordinary data trunks on the first pass.
        // Coupled captures, taps and previously reserved returns remain real copper.
        if let Some(free) = control {
            rounds.push(json!({"control_layer":free,"expanded":m.work}));
            let mut allowed = original.clone().unwrap_or_else(|| (1..=b.n()).collect());
            allowed.remove(&free);
            m.layers = Some(allowed);
        }

        let (mut timed, _) = trunks(b, &mut m, &fans, fixed, &critical, 0, true)?;
        if m.flight {
            recover::shorten(b, &mut m, &fans, &mut timed, &mut rounds, &original)?;
        }
        tune::adjust(b, &mut timed, &fans, &mut m, &mut rounds)?;
        if cluster {
            cluster::retime(
                b,
                &mut timed,
                &fans,
                &mut m,
                &mut rounds,
                &reserved,
                &critical,
            )?;
        }
        fixed = timed;
        m.layers = original;
    }
    // A congested corridor may be blocked by several nets, even if no
    // single blocker dominates the rejected edges. Keep all paired and
    // timed geometry. Restart only the signal trunks with remaining fuel.
    let mut saved = (mixed || cluster).then(|| fixed.clone());
    if mesh {
        mesh::route(
            b,
            &mut m,
            &mut fans,
            &mut fixed,
            &reserved,
            &mut rounds,
            domains.as_ref(),
        )?;
        if domains.is_some() {
            // Subsequent searches must respect every real plane relocation.
            saved = Some(fixed.clone());
        }
    }
    let mut corridor = vec![];
    if m.flight {
        for (k, ids) in &b.nets {
            let modules = ids
                .iter()
                .filter_map(|&i| {
                    let p = &b.pins[i];
                    if p.array {
                        p.id.rsplit_once('.').map(|entry| entry.0)
                    } else {
                        None
                    }
                })
                .collect::<Set<_>>();
            if modules.len() >= 2 {
                corridor.push(k.clone())
            }
        }
    }
    let (mut runs, mut denied) = trunks(b, &mut m, &fans, fixed, &corridor, 0, false)?;
    let mut open = b.verify(&runs)?;
    // A direct tree cannot move its blockers. If every gap has a
    // two-array search with donor recovery, let that search spend first.
    // Keep direct access as a fallback on the resulting copper.
    let defer_direct = recover
        && !open.is_empty()
        && m.work < m.cap
        && domains.as_ref().is_some_and(|g| g.augment)
        && open.iter().all(|k| m.array_radius.contains_key(k));
    let rescue = if defer_direct {
        relaunch::reserve(&mut m, &open);
        rounds.push(json!({"deferred_direct":open,"expanded":m.work}));
        None
    } else if recover && !open.is_empty() && m.work < m.cap {
        Some(recover::after(
            b,
            &mut m,
            &runs,
            &open,
            &reserved,
            &critical,
            &mut rounds,
        )?)
    } else {
        None
    };
    let mut wins = 0;
    if let Some(mut preserved) = saved
        && m.cap > m.work
    {
        let priority = open
            .iter()
            .filter(|k| {
                !reserved.contains(*k)
                    && !critical.contains(*k)
                    && b.plane(k).is_none()
                    && m.left(k) > 0
                    && b.nets[*k].iter().all(|i| fans.contains_key(i))
            })
            .cloned()
            .collect::<Vec<_>>();
        if !priority.is_empty() {
            for r in runs.iter().filter(|r| b.plane(&r.net).is_some()) {
                if !preserved.iter().any(|t| t.net == r.net) {
                    preserved.push(r.clone());
                }
            }
            let initial = m.work;
            let (proposal, why) = trunks(b, &mut m, &fans, preserved, &priority, 0, false)?;
            let missing = b.verify(&proposal)?;
            let win = improved(&missing, &open);
            rounds.push(json!({"restart":"signal_trunks","promoted":priority,"before":open,"previous_work":initial,"expanded":m.work,"remaining":missing,"adopted":win}));
            if win {
                runs = proposal;
                denied = why;
                open = missing;
                wins += 1;
            }
        }
    }
    let mut sheltered = Map::new();
    for round in 1..=4 {
        if open.is_empty() || m.work >= m.cap {
            break;
        }
        let mut victims = Set::new();
        for k in &open {
            if m.left(k) == 0 {
                continue;
            }
            let mut costs = denied
                .get(k)
                .into_iter()
                .flat_map(|a| a.iter())
                .filter(|(s, _)| {
                    !reserved.contains(*s)
                        && !critical.contains(*s)
                        && b.plane(s).is_none()
                        && m.left(s) > 0
                        && runs.iter().any(|r| r.net == **s)
                })
                .collect::<Vec<_>>();
            costs.sort_by_key(|&(k, v)| (Reverse(v), k));
            victims.extend(costs.into_iter().take(round).map(|(k, _)| k.clone()));
        }
        if victims.is_empty() {
            break;
        }
        // With only ordinary gaps, losing a required tree is a strict
        // regression. Trunks cannot recreate it without every terminal.
        // On rejection the copper and denial order are unchanged. With
        // no search debit, wider prefixes necessarily include this tree.
        if defer_direct
            && let Some(goals) = &domains
            && goals.rank(&open)[..3] == [0, 0, 0]
        {
            let unavailable = victims
                .intersection(&goals.required)
                .filter_map(|k| {
                    b.nets[k]
                        .iter()
                        .find(|&&i| !trunk_tap(b, &m, &fans, k, i))
                        .map(|&i| (k, &b.pins[i].id))
                })
                .collect::<Map<_, _>>();
            if !unavailable.is_empty() {
                sheltered = shelter(&m, &runs);
                rounds.push(json!({"unavailable_trunks":unavailable,"victims":victims,
                    "round":round,"sheltered":sheltered,"remaining":open,"expanded":m.work}));
                break;
            }
        }
        let keep = runs
            .iter()
            .filter(|r| !victims.contains(&r.net))
            .cloned()
            .collect();
        let (proposed, why) = trunks(b, &mut m, &fans, keep, &open, round, false)?;
        let missing = b.verify(&proposed)?;
        let win = improved(&missing, &open);
        rounds.push(json!({"expanded":m.work,"victims":victims,"remaining":missing,"adopted":win}));
        if win {
            runs = proposed;
            denied = why;
            open = missing;
            wins += 1;
        }
    }

    if let Some(candidate) = rescue {
        let residual = b.verify(&candidate)?;
        let rails = |left: &[String]| left.iter().filter(|k| b.plane(k).is_some()).count();
        let win = improved(&residual, &open)
            || domains.is_none()
                && m.flight
                && residual.len() == open.len()
                && rails(&residual) < rails(&open);
        rounds.push(json!({"direct_branch":true,"adopted":win,"before":open,"remaining":residual,"expanded":m.work}));
        if win {
            runs = candidate;
            open = residual;
            wins += 1;
        }
    }
    // Single-layer signal paths may inherit two unnecessary holes from the
    // fanout phase. Leave power stitching, pair launches, and layer changes
    // untouched. A new path must have exactly the same endpoints and length.
    let mut pruned = Map::new();
    if prune {
        let mut candidate = runs.clone();
        for r in &mut candidate {
            if reserved.contains(&r.net)
                || b.plane(&r.net).is_some()
                || r.vias.is_empty()
                || b.nets[&r.net].len() != 2
                || !r.lines.iter().all(|x| x.2 == b.pins[b.nets[&r.net][0]].l)
                || m.left(&r.net) < r.vias.len()
            {
                continue;
            }
            m.spend(&r.net, r.vias.len());
            let Ok(before) = b.flight_length(r) else {
                continue;
            };
            let old = std::mem::take(&mut r.vias);
            if b.flight_length(r)
                .is_ok_and(|new| (new - before).abs() < 1e-8)
            {
                pruned.insert(r.net.clone(), old.len());
            } else {
                r.vias = old;
            }
        }
        if !pruned.is_empty() && b.verify(&candidate).is_ok_and(|missing| missing == open) {
            runs = candidate;
        } else {
            pruned.clear();
        }
    }
    if let Some(goals) = &domains
        && goals.augment
        && !open.is_empty()
        && m.work < m.cap
    {
        // Re-evaluate the physical forks after trunk replacement. A
        // reservation during trunk ordering would hide a possible blocker.
        let keep = if defer_direct {
            domains::junction::reserve(b, &mut m, &runs, goals)
        } else {
            Map::new()
        };
        for (k, &spent) in &sheltered {
            m.held.entry(k.clone()).or_insert(m.per_net - spent);
        }
        domains::augment::run(b, &mut m, &mut runs, &mut open, goals, &mut rounds)?;
        for k in keep.keys().chain(sheltered.keys()) {
            m.held.remove(k);
        }
    }
    if let Some(layer) = control
        && !m.held.is_empty()
    {
        relaunch::run(b, &mut m, &mut runs, &mut open, layer, &mut rounds)?;
    }
    if defer_direct && !open.is_empty() && m.work < m.cap {
        let proposal = recover::after(b, &mut m, &runs, &open, &reserved, &critical, &mut rounds)?;
        let missing = b.verify(&proposal)?;
        if improved(&missing, &open) && missing.iter().all(|k| open.contains(k)) {
            runs = proposal;
            open = missing;
            wins += 1;
        }
    }
    if let Some(goals) = &domains
        && goals.retune
        && !open.is_empty()
        && m.work < m.cap
    {
        timing::retune(b, &mut m, &mut runs, &mut open, &reserved, &mut rounds)?;
        domains::face::run(b, &mut m, &mut runs, &mut open, goals, &mut rounds)?;
        timing::relieve(b, &mut m, &mut runs, &mut open, goals, &mut rounds)?;
    }
    if defer_direct
        && !open.is_empty()
        && m.work < m.cap
        && let Some(goals) = &domains
    {
        domains::augment::branches::run(b, &mut m, &mut runs, &mut open, goals, &mut rounds)?;
        domains::augment::stitch::relay::run(b, &mut m, &mut runs, &mut open, goals, &mut rounds);
    }
    if let Some(seed) = &seed {
        // Optimise lengths at the actual layer heights, holding the launch
        // geometry unchanged. Take the final mask and via step only once,
        // so local launch shifts cannot disturb or bias the tuning search.
        // Identical drill sizes can still have different NSMD apertures.
        let launch = if let Some(guide) = q["bus_seed_stack"].get("fanout") {
            let mut deck = target.d.clone();
            transfer::guide(&mut deck, guide)?;
            Some(Board::compile(deck, &library()?)?.terminal_template())
        } else {
            None
        };
        let b = launch.as_ref().unwrap_or(target);
        open = b.verify(&runs)?;
        rounds.push(json!({"seed_stack": seed.key,"target": b.key, "before_retune":open, "expanded":m.work}));
        if !open.is_empty() {
            let mut proposal = runs.clone();
            tune::adjust(b, &mut proposal, &Map::new(), &mut m, &mut rounds)?;
            let left = b.verify(&proposal)?;
            if improved(&left, &open) {
                runs = proposal;
                open = left;
            }
            timing::retune(b, &mut m, &mut runs, &mut open, &reserved, &mut rounds)?;
        }
        if launch.is_some() {
            let detail = transfer::transfer(target, &mut runs, &mut m)?;
            let final_open = target.verify(&runs)?;
            require(open == final_open, "E_BUS transfer changed timing")?;
            rounds.push(json!({"fanout_transfer":detail,"expanded":m.work,
                "launch":b.key,"target":target.key,"unresolved":open}));
        }
    }
    let b = target;
    let original = surface_taps.then(|| hash(&json!(runs).to_string()));
    let forks = if surface_taps && mixed && !cluster && open.is_empty() {
        bypass::tighten(b, &mut m, &fans, &mut runs)
    } else {
        vec![]
    };
    let tapped = if surface_taps && open.is_empty() {
        taps::run(b, &mut m, &mut runs)
    } else {
        vec![]
    };
    let relief = if surface_repair && open.is_empty() {
        // Same physical network and same search budget as the initial solve.
        // The final board, bypass paths and pressure fixtures still need verification.
        Some(crate::hdi::carrier::seams::repair::outer(
            b,
            &mut runs,
            |net| {
                if m.left(net) == 0 {
                    return false;
                }
                m.spend(net, 1);
                true
            },
        )?)
    } else {
        None
    };
    let inner = if b.d.rules.ground_pour_pitch_um.is_some() && open.is_empty() {
        let balance = crate::hdi::carrier::copper_bridge::sparse::on_carrier(b, &mut runs)?;
        let pour = crate::hdi::carrier::inner_mesh::extend_ground(b, &mut runs)?;
        Some((balance, pour))
    } else {
        None
    };
    let mut constraints = vec![];
    let mut worst = Map::new();
    for (a, z, maximum) in &b.d.pairs {
        let lengths = [a, z].map(|k| {
            runs.iter()
                .find(|r| &r.net == k)
                .and_then(|r| b.flight_length(r).ok())
        });
        if let [Some(x), Some(y)] = lengths {
            let delta = (x - y).abs();
            for k in [a, z] {
                worst_excess(&mut worst, k, delta, *maximum);
            }
            constraints
                .push(json!({"nets":[a,z],"length_um":[x,y],"delta_um":delta,"max_um":maximum}));
        }
    }
    for (net, (delta, maximum)) in worst {
        failed.insert(net, format!("length difference {delta} > {maximum} um"));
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
                        "trunk".into()
                    }
                }),
            )
        })
        .collect();
    if let Some(l) = &m.layers {
        require(
            runs.iter()
                .all(|r| r.lines.iter().all(|x| l.contains(&x.2))),
            "bus layer override violation",
        )?;
    }
    let topology=runs.iter().map(|r|{
        let pins=b.nets[&r.net].iter().map(|&i|&b.pins[i].id).collect::<Vec<_>>();
        json!({"net":r.net,"terminals":pins,"width_um":b.d.line,"clearance_um":b.spacing(&r.net),"length_um":b.flight_length(r).ok(),
            "vias":r.vias.len(),"segments":r.lines.len()})
    }).collect::<Vec<_>>();
    let mut solution = Solution {
        runs,
        open,
        errors,
        us: started.elapsed().as_micros(),
        stats: Stats {
            expanded: m.work,
            ripped: wins,
            ..Stats::default()
        },
        diagnostic: json!({"mixed_bin_um":bin_um,"method":if mixed{"mixed"}else{"bus"},"pruned":pruned,"access_policy":access_policy,"layers":m.layers,"captured":captured,"capture":history,"access":access,"remaining":m.cap-m.work,"work":m.spent,
        "rounds":rounds,"topology":topology,"length_pairs":constraints,"scope":"geometric routed lengths, no substrate delay or protocol proof"}),
    };
    if let Some((balance, report)) = inner {
        solution.diagnostic["balance"] = balance;
        solution.diagnostic["inner_pour"] = report;
    }
    if let Some(proof) = relief {
        solution.diagnostic["surface_repair"] = proof;
    }
    if !shared_shunts.is_empty() {
        solution.diagnostic["shared_shunts"] = json!(shared_shunts);
    }
    if let Some(digest) = original {
        solution.diagnostic["surface_forks"] = json!(forks);
        solution.diagnostic["pre_tap_sha256"] = json!(digest);
        solution.diagnostic["surface_taps"] = json!(tapped);
    }
    if let Some(goals) = domains {
        solution.diagnostic["domains"] = goals.report(b, &solution.runs, &solution.open)?;
    }
    Ok(solution)
}
pub(super) fn channel_taps(
    b: &Board,
    m: &mut Meter,
    fixed: &[Run],
    reserved: &Set<String>,
) -> Res<Map<usize, Run>> {
    let pitch =
        b.d.coupled
            .first()
            .and_then(|c| c.via_pitch_um)
            .ok_or("E_BUS no pitch")?;
    let mut w = replay(b, fixed)?;
    let mut choices = Map::new();
    let mut order = Vec::new();
    for (i, p) in b.pins.iter().enumerate() {
        if !p.array || p.net.is_empty() || reserved.contains(&p.net) {
            continue;
        }
        let mut cs = vec![];
        for dx in [-pitch / 2, pitch / 2] {
            for dy in [-pitch / 2, pitch / 2] {
                if m.left(&p.net) == 0 {
                    break;
                }
                m.spend(&p.net, 1);
                let a = p.at.plus(Pt(dx, dy));
                let v = b.via(a, None);
                if b.validate(&v).is_ok()
                    && w.drill(&p.net, &v)
                    && w.clear(&p.net, Shape::stroke(p.at, a, b.d.line), p.l)
                {
                    cs.push(a);
                }
            }
        }
        cs.sort_by_key(|&a| Reverse(depth(b, p, a)));
        order.push((
            cs.len(),
            Reverse(depth(b, p, p.at)),
            b.plane(&p.net).is_some(),
            i,
        ));
        choices.insert(i, cs);
    }
    order.sort();
    let mut owner = Map::new();
    for (_, _, _, i) in order {
        assign(i, &choices, &mut owner, &mut Set::new());
    }
    let mut fans = Map::new();
    for (at, i) in owner {
        let p = &b.pins[i];
        let r = Run {
            width_um: Map::new(),
            net: p.net.clone(),
            lines: vec![(p.at, at, p.l)],
            vias: vec![b.via(at, None)],
            probe: None,
        };
        if w.insert(&r).is_ok() {
            fans.insert(i, r);
        } else {
            w = replay(b, fixed)?;
            for r in fans.values() {
                w.insert(r)?;
            }
        }
    }
    Ok(fans)
}

// Sparse terminal fallback for boards without coupled, reserved or matched
// nets. The calling solver supplies its unspent budget. Reuse only concrete
// copper, with no inferred taps or uncommitted reservations.
pub(in crate::hdi::route) fn reconnect(
    b: &Board,
    runs: &mut Vec<Run>,
    budget: &mut usize,
) -> Res<()> {
    reconnect_scope(b, runs, budget, false)
}
pub(in crate::hdi::route) fn reconnect_signals(
    b: &Board,
    runs: &mut Vec<Run>,
    budget: &mut usize,
) -> Res<()> {
    reconnect_scope(b, runs, budget, true)
}
fn reconnect_scope(
    b: &Board,
    runs: &mut Vec<Run>,
    budget: &mut usize,
    signals_only: bool,
) -> Res<()> {
    require(
        b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && b.d.locked.is_empty()
            && b.d.probes.is_empty()
            && b.d.rules.power.is_none()
            && b.proc.buildup == 0,
        "ordinary plane recovery",
    )?;
    let open = b.verify(runs)?;
    if open.is_empty() || *budget == 0 {
        return Ok(());
    }
    let mut meter = Meter {
        perimeter: perimeter::Counters::default(),
        allow_exterior: true,
        layers: None,
        profile: Profile::Balanced,
        channel: true,
        mixed: true,
        cluster: true,
        flight: false,
        bin_um: None,
        array_radius: Map::new(),
        held: Map::new(),
        shared: Map::new(),
        perimeter_fans: false,
        protect_supplies: false,
        cap: *budget,
        work: 0,
        per_net: b.d.budget.max(1),
        spent: Map::new(),
    };
    let omit = open
        .iter()
        .filter(|k| signals_only && b.plane(k).is_some())
        .cloned()
        .collect();
    let trial = recover::after(b, &mut meter, runs, &open, &omit, &[], &mut Vec::new())?;
    *budget = budget
        .checked_sub(meter.work)
        .ok_or("E_BUDGET terminal stitching")?;
    let remaining = b.verify(&trial)?;
    if remaining.len() < open.len() && remaining.iter().all(|n| open.contains(n)) {
        *runs = trial;
    }
    Ok(())
}

// After pruning an impossible retry, avoid immediately spending the
// reclaimed work by tearing down expensive array routes in the recursive
// exchange. Restore their full remaining allowance for local repairs.
fn shelter(m: &Meter, runs: &[Run]) -> Map<String, usize> {
    runs.iter()
        .filter_map(|r| {
            let k = &r.net;
            let spent = *m.spent.get(k)?;
            (m.array_radius.contains_key(k)
                && !m.held.contains_key(k)
                && spent >= m.per_net.div_ceil(2)
                && spent < m.per_net)
                .then(|| (k.clone(), spent))
        })
        .collect()
}

#[test]
fn shelter_preserves_other_reservations_and_debits() {
    let mut m = meter(200, 31);
    let mut runs = Vec::new();
    for (k, cost) in [
        ("early", 15),
        ("used", 16),
        ("busy", 17),
        ("full", 31),
        ("other", 25),
    ] {
        m.spend(k, cost);
        if k != "other" {
            m.array_radius.insert(k.into(), 1);
        }
        runs.push(Run {
            net: k.into(),
            ..Run::default()
        });
    }
    m.held.insert("busy".into(), 4);
    assert_eq!(shelter(&m, &runs), Map::from([("used".into(), 16)]));
    assert_eq!((m.work, m.left("used"), m.left("busy")), (104, 15, 10));
}

// Keep the original error format and all length_pairs. Compare violations
// by excess over their own limits, keeping the first pair on an exact tie.
fn worst_excess(worst: &mut Map<String, (f64, i32)>, net: &str, delta: f64, limit: i32) {
    if delta > f64::from(limit) + 1e-8
        && worst
            .get(net)
            .is_none_or(|&(d, t)| delta - f64::from(limit) > d - f64::from(t))
    {
        worst.insert(net.to_owned(), (delta, limit));
    }
}

#[test]
fn length_summary_preserves_worst_excess() {
    let mut worst = Map::new();
    for (delta, limit) in [(980., 500), (610., 500), (1200., 900), (500., 20)] {
        worst_excess(&mut worst, "lane", delta, limit);
    }
    assert_eq!(worst["lane"], (980., 500));
    worst_excess(&mut worst, "lane", 600., 100);
    worst_excess(&mut worst, "peer", 200., 100);
    worst_excess(&mut worst, "edge", 100. + 1e-9, 100);
    assert_eq!(worst["lane"], (600., 100));
    assert_eq!(worst["peer"], (200., 100));
    assert!(!worst.contains_key("edge"));
}

#[cfg(test)]
fn meter(cap: usize, per_net: usize) -> Meter {
    Meter {
        perimeter: Default::default(),
        allow_exterior: true,
        layers: None,
        profile: Profile::Balanced,
        channel: true,
        mixed: true,
        bin_um: None,
        cluster: true,
        flight: true,
        array_radius: Map::new(),
        held: Map::new(),
        shared: Map::new(),
        perimeter_fans: false,
        protect_supplies: false,
        cap,
        work: 0,
        per_net,
        spent: Map::new(),
    }
}
