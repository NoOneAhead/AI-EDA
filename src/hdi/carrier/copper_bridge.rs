//! Candidate copper bridges between existing ground barrels. All paths are
//! isolated from other surface copper, including non-anchor same-net features.
//! No previously accepted heat or manufacturing result transfers to a candidate.
use super::*;
mod area;

pub(super) fn surface(b: &Board, runs: &[Run]) -> V {
    Ok(area::metric(area::fills(&route::replay(b, runs)?, 5, 0)?))
}
mod seed;
pub(in crate::hdi) mod sparse;
mod supplement;
const MAX_GENERATED: usize = 120_000;
const MAX_POOL: usize = 8192;
const MAX_USED: usize = 32;

#[derive(Clone)]
struct Link {
    pair: [usize; 2],
    names: [String; 2],
    points: Vec<Pt>,
    length: i32,
    direct: i32,
}
#[derive(Default, Serialize)]
struct Stats {
    generated: usize,
    clear: usize,
    truncated: bool,
}

fn bends(
    a: Pt,
    z: Pt,
    step: i32,
    limit: i32,
    guard: i32,
    interior: bool,
    mut visit: impl FnMut(&[Pt]),
) {
    if a.0 == z.0 || a.1 == z.1 {
        visit(&[a, z]);
    } else {
        visit(&[a, Pt(a.0, z.1), z]);
        visit(&[a, Pt(z.0, a.1), z]);
    }
    for swap in [false, true] {
        let turn = |Pt(x, y)| if swap { Pt(y, x) } else { Pt(x, y) };
        let (p, q) = (turn(a), turn(z));
        if (p.1 - q.1).abs() < guard {
            continue;
        }
        // A dense via forest often blocks both perimeter detours. Try
        // monotone doglegs inside the endpoint rectangle on the same grid,
        // under the same generation and candidate caps.
        if interior {
            let lo = p.0.min(q.0);
            let hi = p.0.max(q.0);
            for x in (lo + step..hi).step_by(step as usize) {
                visit(&[a, turn(Pt(x, p.1)), turn(Pt(x, q.1)), z]);
            }
        }
        for shift in (step..=limit).step_by(step as usize) {
            for x in [p.0.min(q.0) - shift, p.0.max(q.0) + shift] {
                visit(&[a, turn(Pt(x, p.1)), turn(Pt(x, q.1)), z]);
            }
        }
    }
}

fn separated(path: &[Pt], other: &[Pt], width: i32, margin: i32) -> bool {
    path.windows(2).all(|a| {
        other.windows(2).all(|z| {
            !Shape::stroke(a[0], a[1], width).too_close(Shape::stroke(z[0], z[1], width), margin)
        })
    })
}

struct Search<'a> {
    w: &'a World<'a>,
    layer: usize,
    ground: &'a Run,
    width: i32,
    margin: i32,
    inset: i32,
    pair_keepout: i32,
}

impl Search<'_> {
    // Round end caps, right-angle overlaps and two circular anchor lands.
    // This estimate ranks search alternatives only.
    fn estimate(&self, c: &Link) -> f64 {
        let quarter = std::f64::consts::FRAC_PI_4;
        let square = 0.25 * f64::from(self.width).powi(2);
        let caps = 4. * quarter * square;
        let bends = (c.points.len() - 2) as f64 * (1. - quarter) * square;
        let prior = c
            .pair
            .iter()
            .map(|&i| quarter * f64::from(self.ground.vias[i].land).powi(2))
            .sum::<f64>();
        f64::from(c.length) * f64::from(self.width) + caps - bends - prior
    }
    fn legal(&self, points: &[Pt], join: bool) -> bool {
        let last = points[points.len() - 1];
        let isolated = !join && self.w.b.d.rules.ground_fill_width_um.is_some();
        let halo = if isolated {
            (self.margin + inner_mesh::DRILL_ALLOWANCE)
                .max(self.w.b.proc.hole_gap)
                .max((self.w.max_antipad_excess + 1) / 2)
        } else {
            self.margin
        };
        points.windows(2).all(|e| {
            let s = Shape::stroke(e[0], e[1], self.width);
            s.inside(self.w.b.d.size, self.inset)
                && self.w.clear(&self.ground.net, s, self.layer)
                && (self.pair_keepout == 0
                    || self.w.near(s, self.layer, self.pair_keepout).all(|(_, m)| {
                        !self.w.b.d.coupled.iter().any(|c| c.nets.contains(&m.k))
                            || !s.too_close(m.s, self.pair_keepout)
                    }))
                && self.w.near(s, self.layer, halo).all(|(_, m)| {
                    if join && m.k == self.ground.net {
                        return true;
                    }
                    if let Some(i) = m.via {
                        let (net, hole) = &self.w.holes[i];
                        if net == &self.ground.net && (hole.at == points[0] || hole.at == last) {
                            return true;
                        }
                        if isolated {
                            let radius =
                                inner_mesh::hole_reserve(hole, self.margin, self.w.b.proc.hole_gap);
                            if s.too_close(Shape::circle(hole.at, 2 * radius), 0) {
                                return false;
                            }
                        }
                    }
                    !s.too_close(m.s, self.margin)
                })
        })
    }

    fn generate(&self, step: i32, max_path: i32) -> (Vec<Link>, Stats) {
        self.pool(step, max_path, None)
    }
    fn pool(&self, step: i32, max_path: i32, extra: Option<usize>) -> (Vec<Link>, Stats) {
        let join = extra.is_some();
        let limit = extra.unwrap_or(MAX_GENERATED);
        let mut anchors: Vec<_> = self
            .ground
            .vias
            .iter()
            .enumerate()
            .filter(|(_, v)| {
                v.first == 1
                    && v.last == self.w.b.n()
                    && v.nfp.is_empty()
                    && v.land <= self.width
                    && !v.vip
            })
            .map(|(i, v)| (format!("{}:via{i}", self.ground.net), i, v.at))
            .collect();
        anchors.sort();
        let mut stats = Stats::default();
        let mut pool = vec![];
        'pairs: for (j, (k, first, a)) in anchors.iter().enumerate() {
            for (m, second, z) in &anchors[j + 1..] {
                let direct = a.taxicab(*z);
                bends(
                    *a,
                    *z,
                    step,
                    max_path / 2,
                    self.width + self.margin,
                    self.w.b.d.rules.ground_pour_pitch_um.is_some(),
                    |points| {
                        if stats.generated >= limit || pool.len() >= MAX_POOL {
                            stats.truncated = true;
                            return;
                        }
                        stats.generated += 1;
                        let length = points.windows(2).map(|p| p[0].taxicab(p[1])).sum::<i32>();
                        if length < self.width
                            || length > max_path.min(4 * direct)
                            || !self.legal(points, join)
                        {
                            return;
                        }
                        pool.push(Link {
                            pair: [*first, *second],
                            names: [k.clone(), m.clone()],
                            points: points.to_vec(),
                            length,
                            direct,
                        });
                    },
                );
                if stats.truncated {
                    break 'pairs;
                }
            }
        }
        stats.clear = pool.len();
        (pool, stats)
    }

    fn select(&self, mut pool: Vec<Link>, target: f64) -> Vec<Link> {
        let mut chosen: Vec<Link> = vec![];
        let mut left = target;
        let mut used = Set::new();
        while left > 0. && !pool.is_empty() && chosen.len() < MAX_USED {
            let error = |s: &Link| (f64::from(s.length) * f64::from(self.width) - left).abs();
            pool.sort_by(|a, b| {
                error(a)
                    .total_cmp(&error(b))
                    .then((a.length - a.direct).cmp(&(b.length - b.direct)))
                    .then(a.names.cmp(&b.names))
                    .then(a.points.cmp(&b.points))
            });
            let mut choice = None;
            for (i, c) in pool.iter().enumerate() {
                if c.pair.iter().any(|k| used.contains(k))
                    || chosen
                        .iter()
                        .any(|d| !separated(&c.points, &d.points, self.width, self.margin))
                {
                    continue;
                }
                let area = self.estimate(c);
                if area > 0. && area < 2. * left {
                    choice = Some((i, area));
                    break;
                }
            }
            let Some((i, area)) = choice else {
                break;
            };
            let link = pool.remove(i);
            used.extend(link.pair);
            chosen.push(link);
            left -= area;
        }
        chosen
    }
}

fn check(b: &Board, runs: &[Run], domain: &impl Fn(&[Run]) -> Res<()>) -> Res<()> {
    require(b.verify(runs)?.is_empty(), "copper bridge open net")?;
    domain(runs)?;
    require(
        route::power_audit(b, runs)?["ok"] == true,
        "copper bridge power paths",
    )?;
    Ok(())
}

fn decline(runs: &[Run], why: &str) -> Res<(Vec<Run>, Value)> {
    Ok((
        runs.to_vec(),
        json!({"changed":false,"status":"baseline_retained","reason":why}),
    ))
}

/// Preserve the exact incumbent. The caller must cold-solve all cases before
/// promoting even a geometrically valid candidate.
pub(in crate::hdi) fn explore(
    b: &Board,
    runs: &[Run],
    bypass: &Value,
    lookahead: bool,
) -> Res<(Vec<Run>, Value)> {
    search(b, runs, lookahead, 0, false, |paths| {
        fanout::check_links(b, paths, bypass).map(|_| ())
    })
}

/// Same geometric and current-path validation for other classes of PCB.
/// The caller owns the additional electrical checks of its own topology.
fn search(
    b: &Board,
    runs: &[Run],
    lookahead: bool,
    pair_keepout: i32,
    adapt: bool,
    domain: impl Fn(&[Run]) -> Res<()>,
) -> Res<(Vec<Run>, Value)> {
    let k = &b.d.ground;
    let Some(limit) =
        b.d.rules
            .power
            .as_ref()
            .and_then(|v| v["spread_max_um"].as_i64())
    else {
        return decline(runs, "missing width policy");
    };
    if b.n() != 4
        || b.proc.buildup != 0
        || !b.d.rules.width_um.contains_key(k)
        || b.d.locked.contains(k)
        || (pair_keepout == 0 && !b.d.coupled.is_empty())
        || !b.d.pairs.is_empty()
        || !b.d.rules.clearance.is_empty()
        || !(i64::from(b.width(k))..=1600).contains(&limit)
        || limit % 2 != 0
        || b.d.planes.contains_key(&1)
        || b.d.planes.contains_key(&b.n())
    {
        return decline(runs, "unsupported or locked routing policy");
    }
    check(b, runs, &domain)?;
    let idx = runs
        .iter()
        .position(|r| r.net == *k)
        .ok_or("E_BRIDGE ground")?;
    let w = route::replay(b, runs)?;
    let fill = match area::fills(&w, 5, 0) {
        Ok(v) => v,
        Err(reason) => return decline(runs, &reason),
    };
    if area::within(fill) {
        return Ok((
            runs.to_vec(),
            json!({"changed":false,"status":"baseline_retained","reason":"within nominal screen","before":area::metric(fill)}),
        ));
    }
    let i = usize::from(fill[1] < fill[0]);
    let layer = [1, b.n()][i];
    if pair_keepout != 0 && layer != 4 {
        return decline(runs, "only back-side ground additions permitted");
    }
    let board_area = f64::from(b.d.size.0) * f64::from(b.d.size.1);
    let mut search = Search {
        w: &w,
        layer,
        ground: &runs[idx],
        width: limit as i32,
        margin: (b.d.gap + 50).max(200),
        inset: b.d.rules.copper_edge() + 100,
        pair_keepout,
    };
    let mut chosen = runs.to_vec();
    let mut best = fill;
    let mut actions = vec![];
    let mut history = vec![];
    let mut best_width = search.width;
    let mut widths = vec![search.width];
    if adapt {
        // At least two barrels must fit inside each candidate width.
        let mut lands = search
            .ground
            .vias
            .iter()
            .map(|v| v.land)
            .collect::<Vec<_>>();
        lands.sort_unstable();
        if let Some(&second) = lands.get(1) {
            let lo = (second.max(b.width(k)) + 1) & !1;
            if lo < search.width {
                for i in [4, 6, 8, 2, 5, 7, 1, 3] {
                    let step = ((search.width - lo) * i / 8) & !1;
                    let width = search.width - step;
                    if !widths.contains(&width) {
                        widths.push(width);
                    }
                }
            }
        }
    }
    for width in widths {
        if area::within(best) {
            break;
        }
        search.width = width;
        for (step, max_path, seeded) in [
            (2000, 20000, false),
            (1000, 30000, false),
            (500, 30000, false),
            (750, 24000, false),
            (1750, 28000, false),
            (1500, 30000, false),
            (500, 30000, true),
        ] {
            if seeded && !lookahead {
                break;
            }
            if !seeded && area::within(best) {
                continue;
            }
            let (pool, stats) = search.generate(step, max_path);
            let target = (fill[1 - i] - fill[i]) * board_area;
            let (paths, seeds) = if seeded {
                search.seeded(pool, target)
            } else {
                (search.select(pool, target), Value::Null)
            };
            let mut trial = runs.to_vec();
            let r = &mut trial[idx];
            let mut details = vec![];
            for link in paths {
                details.push(
                    json!({"anchors":link.names,"length_um":link.length,"points":link.points}),
                );
                for pts in link.points.windows(2) {
                    r.width_um.insert(r.lines.len(), search.width);
                    r.lines.push((pts[0], pts[1], layer));
                }
            }
            let mut note = json!({"step_um":step,"max_path_um":max_path,"bridges":details.len(),"search":stats});
            if adapt {
                note["width_um"] = json!(width);
            }
            if seeded {
                note["lookahead"] = seeds;
            }
            if details.is_empty() || r.lines.len() > 880 {
                note["reason"] = json!("empty or oversized patch");
            } else if let Err(e) = check(b, &trial, &domain) {
                note["reason"] = json!(e);
            } else {
                let now = area::fills(&route::replay(b, &trial)?, 5, 0)?;
                note["after"] = area::metric(now);
                if (now[0] - now[1]).abs() < (best[0] - best[1]).abs() {
                    best_width = width;
                    chosen = trial;
                    actions = details;
                    best = now;
                }
            }
            history.push(note);
        }
    }
    let changed = chosen != runs;
    let sensitivity = match area::uncertainty(&route::replay(b, &chosen)?, best) {
        Ok(v) => v,
        Err(e) => json!({"status":"unknown","reason":e}),
    };
    let report = json!({"board":b.key,"status":if changed{"candidate_requires_cold_audit"}else{"baseline_retained"},
        "changed":changed,"before_sha256":hash(&json!(runs).to_string()),"after_sha256":hash(&json!(chosen).to_string()),
        "before":area::metric(fill),"after":area::metric(best),"added_area_mm2":(best[i]-fill[i])*board_area/1e6,
        "layer":layer,"net":k,"width_um":best_width,"search":history,"bridges":actions,"sensitivity":sensitivity,
        "scope":"Nominal outer copper coverage only. Perturbations are sensitivity cases. Repeat all cold solver, electrical, DFT and CAM checks. No production or thermal signoff."});
    Ok((chosen, report))
}

fn protected(ground: &str, old: &[Run], runs: &[Run]) -> Res<()> {
    require(old.len() == runs.len(), "surface route count")?;
    for (a, z) in old.iter().zip(runs) {
        if a.net != ground {
            require(a == z, "changed non-ground path")?;
            continue;
        }
        require(
            a.net == z.net
                && a.vias == z.vias
                && a.probe == z.probe
                && z.lines.starts_with(&a.lines)
                && (0..a.lines.len()).all(|i| z.width_um.get(&i) == a.width_um.get(&i))
                && z.lines[a.lines.len()..].iter().all(|t| t.2 == 4),
            "altered existing copper",
        )?;
    }
    Ok(())
}

/// Append bridges between through barrels before probe insertion. Never
/// retain the auxiliary width rule if no ground copper was changed.
pub(in crate::hdi) fn balance(
    old: &Board,
    initial: &[Run],
    lib: &Value,
) -> Res<(Board, Vec<Run>, Value)> {
    balance_impl(old, initial, lib, 0, false)
}

pub(in crate::hdi) fn adaptive(
    old: &Board,
    initial: &[Run],
    lib: &Value,
) -> Res<(Board, Vec<Run>, Value)> {
    let (b, mut routes, mut trace) = balance_impl(old, initial, lib, 0, true)?;
    if trace["changed"] == true
        && trace["layer"] == b.n()
        && trace["after"]["denser_pct"]
            .as_f64()
            .is_some_and(|x| x > 15.)
    {
        let count = trace["bridges"].as_array().map_or(0, Vec::len);
        trace["supplement"] = supplement::apply(&b, &mut routes, MAX_USED.saturating_sub(count))?;
    }
    Ok((b, routes, trace))
}

/// GND on both internal layers. The additional 8h exclusion is a search guard only.
pub(in crate::hdi) fn balance_reference(
    old: &Board,
    initial: &[Run],
    lib: &Value,
    scale: f64,
) -> Res<(Board, Vec<Run>, Value)> {
    let d = &old.d;
    require(
        old.n() == 4
            && d.coupled.len() == 1
            && d.coupled[0].reference == 2
            && (d.coupled[0].transitions == Some(2)
                || (d.coupled[0].inline_shunts()
                    && d.coupled[0].nets.iter().all(|net| {
                        initial.iter().find(|r| &r.net == net).is_some_and(|r| {
                            r.vias.is_empty()
                                && !r.lines.is_empty()
                                && r.lines.iter().all(|line| line.2 == 1)
                        })
                    })))
            && !d.coupled[0].nets.contains(&d.ground)
            && d.rules.pair_width_um.is_empty()
            && d.rules.clearance.is_empty()
            && d.planes.len() == 2
            && [2, 3].iter().all(|l| d.planes.get(l) == Some(&d.ground))
            && initial.iter().all(|r| {
                r.width_um.is_empty()
                    && r.vias.iter().all(|v| {
                        v.first == 1
                            && v.last == 4
                            && !v.vip
                            && v.nfp.is_empty()
                            && v.backdrill.is_none()
                    })
            })
            && scale.is_finite()
            && (1.0..=2.).contains(&scale),
        "unsupported shared reference",
    )?;
    let gap = (8. * f64::from(d.dielectric[2]) * scale).ceil() as i32 + 2 * old.proc.etch;
    balance_impl(old, initial, lib, gap.max(d.gap + 50), false)
}

/// Rebuild the exact ground-only spread allowance during cold verification.
pub(in crate::hdi) fn bridge_deck(old: &Board) -> Res<Deck> {
    let mut deck = old.d.clone();
    let gnd = &old.d.ground;
    let names: Vec<_> = old
        .nets
        .get(gnd)
        .ok_or("E_BRIDGE ground net")?
        .iter()
        .map(|&i| old.pins[i].id.clone())
        .collect();
    deck.rules.width_um.insert(gnd.clone(), deck.line);
    deck.rules.power = Some(
        json!({"paths":[{"net":gnd,"terminals":names,"vias":1}],"neck_max_um":0,"spread_max_um":1600}),
    );
    Ok(deck)
}

fn balance_impl(
    old: &Board,
    initial: &[Run],
    lib: &Value,
    pair_keepout: i32,
    adapt: bool,
) -> Res<(Board, Vec<Run>, Value)> {
    require(
        old.n() == 4
            && old.d.locked.is_empty()
            && old.d.pairs.is_empty()
            && (old.d.coupled.is_empty() || pair_keepout > 0)
            && old.d.rules.power.is_none()
            && old.d.rules.width_um.is_empty()
            && old.d.probes.is_empty()
            && initial.iter().all(|r| r.probe.is_none())
            && old.verify(initial)?.is_empty(),
        "ground bridges require unlocked, single-ended pre-probe copper",
    )?;
    let gnd = &old.d.ground;
    let deck = bridge_deck(old)?;
    let b = Board::compile(deck, lib)?;
    let (runs, trace) = search(&b, initial, true, pair_keepout, adapt, |proposed| {
        protected(gnd, initial, proposed)?;
        if pair_keepout > 0 {
            pair::review(&b, proposed)?;
            if proposed != initial {
                require(
                    slot_guard::screen(&b, initial, proposed)?["admissible"] == true,
                    "new opening after coupled bridge",
                )?;
            }
        }
        Ok(())
    })?;
    if trace["changed"] != true {
        require(runs == initial, "unreported copper change")?;
        return Ok((Board::compile(old.d.clone(), lib)?, runs, trace));
    }
    protected(gnd, initial, &runs)?;
    require(
        b.verify(&runs)?.is_empty() && route::power_audit(&b, &runs)?["ok"] == true,
        "surface validation",
    )?;
    Ok((b, runs, trace))
}

pub(in crate::hdi) fn balance_power(b: &Board, runs: &mut Vec<Run>, bypass: &Value) -> V {
    require(
        b.n() == 4
            && b.d.locked.is_empty()
            && b.d.probes.is_empty()
            && b.d.rules.power.is_some()
            && runs.iter().all(|r| r.probe.is_none()),
        "power bridges require unlocked pre-probe copper",
    )?;
    let prior = runs.as_slice();
    let guard = |paths: &[Run]| {
        protected(&b.d.ground, prior, paths)?;
        fanout::check_bypass(b, paths, bypass)?;
        if paths != prior {
            let back = paths
                .iter()
                .find(|r| r.net == b.d.ground)
                .ok_or("E_BRIDGE missing return")?;
            require(seams::clear(b, back), "ground seam after bridge")?;
            require(
                slot_guard::screen(b, prior, paths)?["admissible"] == true,
                "ground opening after bridge",
            )?;
        }
        Ok(())
    };
    let (next, mut evidence) = search(b, prior, true, 0, false, guard)?;
    require(
        evidence["changed"] == (next.as_slice() != prior),
        "bridge edit not reported",
    )?;
    // search() may decline before the first geometry check. Check the
    // returned graph in all cases, including this unchanged route set.
    check(b, &next, &guard)?;
    evidence["board"] = json!(b.key);
    evidence["before_sha256"] = json!(hash(&json!(prior).to_string()));
    evidence["after_sha256"] = json!(hash(&json!(next).to_string()));
    *runs = next;
    Ok(evidence)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_append_return_copper_on_back() {
        let mut gnd = Run {
            net: "return".into(),
            ..Run::default()
        };
        gnd.lines.push((Pt(100, 200), Pt(100, 300), 1));
        let old = vec![
            gnd.clone(),
            Run {
                net: "logic".into(),
                ..Run::default()
            },
        ];
        let mut updated = old.clone();
        updated[0].lines.push((Pt(100, 300), Pt(200, 300), 4));
        updated[0].width_um.insert(1, 1600);
        protected("return", &old, &updated).unwrap();
        updated[0].lines[1].2 = 1;
        assert!(protected("return", &old, &updated).is_err());
        updated[0].lines[1].2 = 4;
        updated[1].lines.push((Pt(500, 500), Pt(600, 600), 1));
        assert!(protected("return", &old, &updated).is_err());
        assert!(protected("return", &old, &[]).is_err());
    }

    #[test]
    fn back_to_back_bridges_obey_margin() {
        let a = [Pt(100, 50), Pt(300, 50)];
        assert!(separated(&a, &[Pt(100, 90), Pt(300, 90)], 30, 10));
        assert!(!separated(&a, &[Pt(100, 89), Pt(300, 89)], 30, 10));
        assert!(!separated(&a, &[Pt(180, 20), Pt(180, 90)], 30, 10));
    }
    #[test]
    fn two_and_three_leg_bridges_have_no_zero_segments() {
        for end in [Pt(2000, 0), Pt(3000, 2000)] {
            let mut n = 0;
            bends(Pt(0, 0), end, 200, 1000, 300, false, |pts| {
                assert!(
                    pts.windows(2)
                        .all(|p| p[0] != p[1] && (p[0].0 == p[1].0 || p[0].1 == p[1].1))
                );
                n += 1;
            });
            assert!(n > 1);
        }
    }
}
