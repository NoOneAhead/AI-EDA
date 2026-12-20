//! Thermal terminal proposals for routed mechanical four-layer carriers.
//! This module never accepts a candidate based on geometry alone. The caller
//! must retain the incumbent and rerun every electrical and thermal case.
use super::*;
mod elbow;
pub(super) mod flare;
pub(in crate::hdi) use flare::spread_pads;
mod foot;
mod leaf;
pub(in crate::hdi) mod mixed;
mod path;
pub(in crate::hdi) mod spread;

#[derive(Default, Serialize)]
struct Stats {
    drill_trials: usize,
    clear_drills: usize,
    paths: usize,
    leaves: usize,
    detours: usize,
    checks: usize,
    truncated: bool,
    rejected: Map<String, usize>,
    last_error: Option<String>,
}
impl Stats {
    fn reject(&mut self, why: &str) {
        *self.rejected.entry(why.to_string()).or_default() += 1;
    }
}

fn unlocked(b: &Board, k: &str) -> bool {
    b.d.rules.width_um.contains_key(k)
        && !b.d.locked.contains(k)
        && !b.d.pairs.iter().any(|(a, z, _)| k == a || k == z)
        && !b
            .d
            .coupled
            .iter()
            .any(|pair| pair.nets.iter().any(|net| net == k))
}

fn index(runs: &[Run], k: &str) -> Res<usize> {
    runs.iter()
        .position(|r| r.net == k)
        .ok_or_else(|| format!("E_HEAT missing route {k}"))
}

fn check(b: &Board, runs: &[Run], bypass: &Value) -> Res<()> {
    require(b.verify(runs)?.is_empty(), "thermal repair open nets")?;
    fanout::check_links(b, runs, bypass)?;
    require(
        route::power_audit(b, runs)?["ok"] == true,
        "thermal power paths",
    )?;
    Ok(())
}

fn candidate(b: &Board, runs: &[Run], bypass: &Value, stats: &mut Stats) -> bool {
    if stats.checks >= 64 {
        stats.truncated = true;
        return false;
    }
    stats.checks += 1;
    if let Err(reason) = check(b, runs, bypass) {
        stats.reject("geometry_power_or_bypass");
        stats.last_error = Some(reason);
        return false;
    }
    true
}

struct Order<'a> {
    pins: Vec<(&'a Pin, f64, f64)>,
    protected: Set<String>,
}

fn priority<'a>(
    b: &'a Board,
    bypass: &Value,
    conditions: &[Value],
    solved: &[Value],
    declared: &[Value],
) -> Res<Order<'a>> {
    require(
        !conditions.is_empty()
            && conditions.len() <= 64
            && declared.len() <= 64
            && (solved.is_empty() || conditions.len() == solved.len()),
        "thermal case count",
    )?;
    let links: Vec<(String, String, i32, i32)> = parse(bypass)?;
    let mut protected = Set::new();
    for (a, z, _, _) in links {
        protected.extend([a, z]);
    }
    let mut watts = Map::new();
    let mut peaks = Map::new();
    for (i, c) in conditions
        .iter()
        .chain(declared.iter().map(|row| &row["conditions"]))
        .enumerate()
    {
        for load in c["loads"].as_array().ok_or("E_HEAT loads")? {
            for k in ["source", "sink"] {
                let ids: [String; 2] = parse(&load[k])?;
                protected.extend(ids);
            }
        }
        // Only cold cases can establish actual hotspot locations. Unsolved
        // declared cases still protect all their taps and influence peak watts.
        let audit = solved.get(i);
        let hit = if let Some(v) = audit {
            require(
                v["board"] == b.key
                    && v["converged"] == true
                    && v["pitch_um"] == c["pitch_um"]
                    && v["basis"] == c["basis"]
                    && v["balance_w"].as_f64().is_some_and(|x| x.abs() < 1e-7),
                "invalid hotspot evidence",
            )?;
            let (at, l, temp): (Pt, usize, f64) = parse(&v["hotspot"])?;
            let rise: f64 = parse(&v["max_rise_k"])?;
            let ambient: f64 = parse(&c["ambient_c"])?;
            require((temp - ambient - rise).abs() < 1e-6, "hotspot rise")?;
            Some((at, l, rise))
        } else {
            None
        };
        for (id, w) in c["watts"].as_object().ok_or("E_HEAT watts")? {
            let v = w.as_f64().ok_or("E_HEAT power")?;
            require(v >= 0., "negative source")?;
            if v == 0. {
                continue;
            }
            protected.insert(id.clone());
            let p = b.pins.iter().find(|p| p.id == *id).ok_or("E_HEAT pin")?;
            if p.l != 1 || !unlocked(b, &p.net) {
                continue;
            }
            let power = watts.entry(id.clone()).or_insert(0_f64);
            *power = power.max(v);
            if let Some((point, l, rise)) = hit
                && p.l == l
                && p.shape().touches(Shape::circle(point, 0))
            {
                let peak = peaks.entry(id.clone()).or_insert(0_f64);
                *peak = peak.max(rise);
            }
        }
    }
    let mut pins: Vec<_> = b
        .pins
        .iter()
        .filter_map(|p| {
            watts
                .get(&p.id)
                .map(|&w| (p, w, peaks.get(&p.id).copied().unwrap_or(0.)))
        })
        .collect();
    pins.sort_by(|(p, x, u), (q, y, v)| v.total_cmp(u).then(y.total_cmp(x)).then(p.id.cmp(&q.id)));
    Ok(Order { pins, protected })
}

fn add(
    b: &Board,
    runs: &[Run],
    pin: &Pin,
    bypass: &Value,
    stats: &mut Stats,
) -> Res<Option<(Vec<Run>, Value)>> {
    let i = index(runs, &pin.net)?;
    for tap in path::options(b, runs, pin, stats)?.iter().take(200) {
        let Some(revised) = tap.build(b, &runs[i]) else {
            stats.reject("parallel_or_duplicate");
            continue;
        };
        let mut trial = runs.to_vec();
        trial[i] = revised;
        if candidate(b, &trial, bypass, stats) {
            return Ok(Some((
                trial,
                json!({"pin":pin.id,"net":pin.net,"via":tap.record()}),
            )));
        }
        if stats.checks >= 64 {
            break;
        }
    }
    Ok(None)
}

/// Stage one searches redundant links. Stage two explores one grounded
/// transfer using the hottest eligible terminal in the new cold audit.
/// Keep source/sink protection and peak dissipation independent of which
/// declared or sensitivity cases were sampled in the current cold solve.
#[allow(clippy::too_many_arguments)]
pub(in crate::hdi) fn propose_with_envelope(
    b: &Board,
    runs: &[Run],
    bypass: &Value,
    conditions: &[Value],
    solved: &[Value],
    allow_transfer: bool,
    declared_cases: &Value,
    no_taps: &Set<String>,
) -> Res<(Vec<Run>, Value)> {
    let declared = declared_cases.as_array().ok_or("E_HEAT declared cases")?;
    check(b, runs, bypass)?;
    let mut output = runs.to_vec();
    let mut stats = Stats::default();
    let mut log = vec![];
    let mut order = vec![];
    let mut reason = None;
    if b.n() != 4 || b.proc.buildup != 0 || b.d.through_um.is_none() || b.d.rules.power.is_none() {
        reason = Some("unsupported_mechanical_stack_or_power_rules".to_owned());
    } else if allow_transfer && solved.is_empty() {
        reason = Some("missing_cold_hotspot".to_owned());
    } else {
        let priority = priority(b, bypass, conditions, solved, declared)?;
        stats.truncated = priority.pins.len() > 10;
        for (pin, watts, rise) in priority.pins.into_iter().take(10) {
            if no_taps.contains(&pin.id) {
                stats.reject("ordered_supply_entry");
                continue;
            }
            if allow_transfer && rise <= 0. {
                continue;
            }
            let before = stats.paths;
            let action = if allow_transfer {
                leaf::search(b, &output, pin, &priority.protected, bypass, &mut stats)
            } else {
                add(b, &output, pin, bypass, &mut stats)
            };
            order.push(
                json!({"pin":pin.id,"watts":watts,"peak_rise_k":rise,"options":stats.paths-before}),
            );
            match action {
                Ok(Some((trial, record))) => {
                    output = trial;
                    log.push(record);
                    if allow_transfer {
                        break;
                    }
                }
                Ok(None) => {}
                Err(e) => {
                    output.clone_from_slice(runs);
                    log.clear();
                    reason = Some(e);
                    break;
                }
            }
            if stats.checks >= 64 || stats.drill_trials >= 48000 {
                stats.truncated = true;
                break;
            }
        }
    }
    let changed = output != runs;
    if changed {
        check(b, &output, bypass)?;
    }
    let report = json!({"board":b.key,"changed":changed,"transfer":allow_transfer,
        "declared_power_cases":declared.len(),"cold_hotspot_cases":solved.len(),
        "status":if changed{"candidate_requires_cold_audit"}else{"baseline_retained"},
        "before_sha256":hash(&json!(runs).to_string()),"after_sha256":hash(&json!(output).to_string()),
        "ranked":order,"actions":log,"cost":stats,"reason":reason,
        "scope":"Route proposal with native DRC, power paths and bypass checks. Recompute all rail cases, DFT and final CAM. No production or measurement claim."});
    Ok((output, report))
}
// Reuse the via planner's bounded lattice, physical clearances and number
// of squares. Keep additions on the return plane, before access placement.
// No via in a mask opening, changes to existing drills, or board-specific sites.
pub(in crate::hdi) fn add_returns(
    b: &Board,
    runs: &mut [Run],
    bypass: &Value,
    dissipation: &Value,
    limit: usize,
) -> V {
    require(
        b.n() == 4
            && (1..=4).contains(&limit)
            && b.d.probes.is_empty()
            && runs.iter().all(|r| r.probe.is_none()),
        "thermal return via budget",
    )?;
    let watts: Map<String, f64> = parse(dissipation)?;
    let eligible = unlocked(b, &b.d.ground)
        && b.plane(&b.d.ground).is_some()
        && b.d.through_um.is_some()
        && b.proc.buildup == 0;
    let mut pads: Vec<_> = b
        .pins
        .iter()
        .filter(|p| {
            eligible && p.l == 1 && p.net == b.d.ground && watts.get(&p.id).is_some_and(|w| *w > 0.)
        })
        .collect();
    pads.sort_by(|a, z| watts[&z.id].total_cmp(&watts[&a.id]).then(a.id.cmp(&z.id)));
    let mut stats = Stats::default();
    let mut actions = vec![];
    let before = hash(&json!(runs).to_string());
    'search: for _ in 0..limit {
        let mut accepted = false;
        for pin in pads.iter().take(8) {
            if stats.checks >= 64 || stats.drill_trials >= 48000 {
                stats.truncated = true;
                break 'search;
            }
            let i = index(runs, &pin.net)?;
            for tap in path::options(b, runs, pin, &mut stats)?.iter().take(200) {
                let Some(revised) = tap.build(b, &runs[i]) else {
                    stats.reject("parallel_or_duplicate");
                    continue;
                };
                if stats.checks >= 64 {
                    stats.truncated = true;
                    break 'search;
                }
                stats.checks += 1;
                let mut trial = runs.to_vec();
                trial[i] = revised;
                if !b.verify(&trial).is_ok_and(|open| open.is_empty())
                    || !route::power_audit(b, &trial).is_ok_and(|r| r["ok"] == true)
                    || fanout::check_bypass(b, &trial, bypass).is_err()
                {
                    stats.reject("geometry_power_or_bypass");
                    continue;
                }
                let Ok(surface) = compose::process::surface(b, &trial) else {
                    stats.reject("surface");
                    continue;
                };
                if surface["openings"] != json!({}) || surface["balance"]["all_within_15"] != true {
                    stats.reject("surface");
                    continue;
                }
                actions.push(json!({"net":pin.net,"pin":pin.id,"via":tap.record(),"dissipated_w":watts[&pin.id],
                    "added_strokes":trial[i].lines.len()-runs[i].lines.len()}));
                runs.clone_from_slice(&trial);
                accepted = true;
                break;
            }
            if accepted {
                break;
            }
        }
        if !accepted {
            break;
        }
    }
    Ok(
        json!({"before_sha256":before,"after_sha256":hash(&json!(runs).to_string()),"limit":limit,
       "eligible":eligible,"search":stats,"actions":actions,
       "scope":"Pre-probe ground plane taps. Inspect access and process conditions, replay every load case and compare the retained board."}),
    )
}
