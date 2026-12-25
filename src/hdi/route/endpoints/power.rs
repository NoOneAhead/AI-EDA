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
    let capture = m.work;
    let seeds = comb::plan(b, &fixed_with_bypass, &reserved, &mut m)?;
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
        reserve_seeded(b, &mut m, &mut failed, &reserve_fixed, &reserved, seeds)?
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
                    release.extend(hit.keys().filter(|s| !reserved.contains(*s)).cloned());
                }
            }
            if !release.is_empty() {
                keep.extend(
                    runs.iter()
                        .filter(|r| !reserved.contains(&r.net) && !release.contains(&r.net))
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
            if !reserved.contains(k)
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
                !reserved.contains(*k)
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
