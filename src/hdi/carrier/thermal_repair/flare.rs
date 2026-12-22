//! Widen existing, via-backed thermal paths without moving their centre lines.
//! Candidate only. The caller owns the ordered-feed audit and thermal replay.
use super::*;

const MAX_EDITS: usize = 4;
const MAX_TRIALS: usize = 12;
const MAX_STEPS: i32 = 64;
const MAX_TOP: usize = 768;
const STEP_UM: i32 = 10;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
struct Piece {
    a: Pt,
    z: Pt,
    width: i32,
}

#[derive(Serialize)]
struct Plan {
    net: String,
    pin: String,
    dissipated_w: f64,
    index: usize,
    old: Piece,
    parts: Vec<Piece>,
    saved_squares: f64,
    projected_w_squares: f64,
}

// The original capsule and each new capsule share an axis. Preserve the two
// endpoints in the routing graph even if a pad covers part of the path.
fn same_axis(old: Piece, parts: &[Piece]) -> bool {
    if parts.is_empty() || old.a == old.z || old.width <= 0 {
        return false;
    }
    let mut at = old.a;
    for s in parts {
        if s.a != at
            || s.width < old.width
            || !path::on(old.a, old.z, s.z)
            || old.a.d2(s.z) <= old.a.d2(s.a)
        {
            return false;
        }
        at = s.z;
    }
    at == old.z
}

// Keep all previously separate copper features clear. This guard deliberately
// rejects some harmless extensions hidden under a third same-net feature.
fn guard(old: Shape, wider: Shape, other: Shape, gap: i32) -> bool {
    old.touches(other) || !wider.too_close(other, gap)
}

fn profile(
    old: Piece,
    pitch: i32,
    limit: i32,
    allows: impl Fn(Piece) -> bool,
) -> Option<Vec<Piece>> {
    if old.a.0 != old.z.0 && old.a.1 != old.z.1 {
        return None;
    }
    octilinear_profile(old, pitch, limit, allows)
}

fn octilinear_profile(
    old: Piece,
    pitch: i32,
    limit: i32,
    allows: impl Fn(Piece) -> bool,
) -> Option<Vec<Piece>> {
    let Pt(x, y) = old.z.minus(old.a);
    if pitch <= 0
        || old.width <= 0
        || limit <= old.width
        || (x != 0 && y != 0 && x.abs() != y.abs())
    {
        return None;
    }
    let length = x.abs().max(y.abs());
    if length == 0 || (length + pitch - 1) / pitch > MAX_STEPS {
        return None;
    }
    let at = |s: i32| old.a.plus(Pt(x.signum() * s, y.signum() * s));
    let mut parts: Vec<Piece> = Vec::new();
    for u in (0..length).step_by(pitch as usize) {
        let a = at(u);
        let z = at((u + pitch).min(length));
        let mut lo = old.width / STEP_UM;
        let mut hi = limit / STEP_UM;
        while lo < hi {
            let mid = (lo + hi + 1) / 2;
            if allows(Piece {
                a,
                z,
                width: mid * STEP_UM,
            }) {
                lo = mid
            } else {
                hi = mid - 1
            }
        }
        let width = old.width.max(lo * STEP_UM);
        if let Some(prev) = parts.last_mut()
            && prev.width == width
        {
            prev.z = z;
        } else {
            parts.push(Piece { a, z, width });
        }
    }
    if same_axis(old, &parts) && parts.iter().any(|p| p.width > old.width) {
        Some(parts)
    } else {
        None
    }
}

// Follow actual top copper, not line endpoints alone. A new width must never
// let a branch connected to the protected entry acquire a downstream shunt.
fn isolated(w: &World<'_>, p: &Pin, no_taps: &Set<String>) -> bool {
    let top: Vec<_> = w
        .marks
        .iter()
        .filter(|m| m.l == 1 && m.k == p.net)
        .collect();
    if top.is_empty() || top.len() > MAX_TOP {
        return false;
    }
    let mut seen = vec![false; top.len()];
    let mut stack = vec![p.shape()];
    let mut via = false;
    while let Some(s) = stack.pop() {
        for (i, m) in top.iter().enumerate() {
            if seen[i] || !m.s.touches(s) {
                continue;
            }
            seen[i] = true;
            if m.pin.is_some_and(|j| no_taps.contains(&w.b.pins[j].id)) {
                return false;
            }
            if let Some(j) = m.via {
                let v = &w.holes[j].1;
                via |= v.first == 1 && v.last == w.b.n() && v.nfp.is_empty();
            }
            stack.push(m.s);
        }
    }
    via
}

// Require a direct, existing thermal outlet. An unloaded surface stub or a
// pad sharing only a distant layer-wide electrical net cannot nominate a tap.
fn backed(r: &Run, old: Piece, layers: usize) -> bool {
    r.vias.iter().any(|v| {
        v.first == 1
            && v.last == layers
            && v.nfp.is_empty()
            && (path::on(old.a, old.z, v.at)
                || r.lines.iter().any(|&(u, z, l)| {
                    l == 1 && ((u == old.z && z == v.at) || (z == old.z && u == v.at))
                }))
    })
}

fn plan(w: &World<'_>, r: &Run, i: usize, p: &Pin, watts: f64, limit: i32) -> Option<Plan> {
    let (a, z, l) = r.lines[i];
    if l != 1 || (a != p.at && z != p.at) {
        return None;
    }
    let b = w.b;
    let old = Piece {
        a: p.at,
        z: if a == p.at { z } else { a },
        width: b.trace_width(r, i),
    };
    if !backed(r, old, b.n()) {
        return None;
    }
    let allows = |s: Piece| {
        // A junction at one end of a trace is not a clearance exemption
        // for a remote subsegment after splitting it into unequal widths.
        let prior = Shape::stroke(s.a, s.z, old.width);
        let copper = Shape::stroke(s.a, s.z, s.width);
        w.clear(&r.net, copper, 1)
            && w.near(copper, 1, b.d.gap)
                .all(|(_, m)| m.k != r.net || guard(prior, copper, m.s, b.d.gap))
    };
    let parts = profile(old, b.d.grid, limit, allows)?;
    let saved_squares: f64 = parts
        .iter()
        .map(|s| {
            (s.a.d2(s.z) as f64).sqrt() * (1. / f64::from(old.width) - 1. / f64::from(s.width))
        })
        .sum();
    Some(Plan {
        pin: p.id.clone(),
        net: r.net.clone(),
        dissipated_w: watts,
        index: i,
        old,
        parts,
        saved_squares,
        projected_w_squares: watts * saved_squares,
    })
}

fn revise(r: &mut Run, edit: &Plan) -> bool {
    r.net == edit.net && replace(r, edit.index, 1, edit.old, &edit.parts)
}

// Limit the number of new vertices in a single late-stage rail edit.
// Check both faces against the current incumbent, including any previous edit.
pub(super) fn rail_profile(
    world: &World<'_>,
    run: &Run,
    index: usize,
    limit: i32,
) -> Option<(Run, Value)> {
    let (a, z, layer) = *run.lines.get(index)?;
    let b = world.b;
    // A four-layer carrier may widen the component face only. Neither an
    // internal reference plane nor any off-net segment is an editable rail.
    if !matches!((b.n(), layer), (2, 1 | 2) | (4, 1))
        || !unlocked(b, &run.net)
        || run.probe.is_some()
    {
        return None;
    }
    let old = Piece {
        a,
        z,
        width: b.trace_width(run, index),
    };
    let Pt(x, y) = z.minus(a);
    let length = x.abs().max(y.abs());
    if length < b.d.line || old.width >= limit {
        return None;
    }
    // Up to 64 samples on an existing segment. An octilinear diagonal
    // uses the same integer step on each coordinate.
    let pitch = b.d.line.max((length + MAX_STEPS - 1) / MAX_STEPS);
    let parts = octilinear_profile(old, pitch, limit, |s| {
        world.clear(&run.net, Shape::stroke(s.a, s.z, s.width), layer)
    })?;
    let mut next = run.clone();
    let base = next.lines.len();
    if parts.len() > MAX_STEPS as usize || !replace(&mut next, index, layer, old, &parts) {
        return None;
    }
    let log = json!({"net":run.net,"edge":index,"layer":layer,"from":old,
        "overridden":run.width_um.contains_key(&index),"append":base,"parts":parts});
    Some((next, log))
}

fn replace(r: &mut Run, index: usize, layer: usize, old: Piece, parts: &[Piece]) -> bool {
    if r.lines.len() + parts.len() > 881 || !same_axis(old, parts) {
        return false;
    }
    let Some(&(a, z, l)) = r.lines.get(index) else {
        return false;
    };
    if l != layer || !((a == old.a && z == old.z) || (z == old.a && a == old.z)) {
        return false;
    }
    for (j, s) in parts.iter().enumerate() {
        let line = (s.a, s.z, layer);
        let id = if j == 0 {
            r.lines[index] = line;
            index
        } else {
            r.lines.push(line);
            r.lines.len() - 1
        };
        r.width_um.insert(id, s.width);
    }
    true
}

fn safe(
    b: &Board,
    runs: &[Run],
    bypass: &Value,
    no_taps: &Set<String>,
    pin: &Pin,
    edit: &Plan,
) -> Res<Vec<Run>> {
    let mut candidate = runs.to_vec();
    let i = index(&candidate, &pin.net)?;
    require(revise(&mut candidate[i], edit), "E_FLARE stale axis")?;
    let w = route::replay(b, &candidate)?;
    require(
        isolated(&w, pin, no_taps),
        "E_FLARE ordered feed or missing through path",
    )?;
    check(b, &candidate, bypass)?;
    // Probe for enclosed same-net slits on a scratch copy. Never adopt a
    // shifted centreline here, even when the normal pocket repair could.
    let report = pocket::repair(b, &mut candidate, bypass)?;
    require(
        report["resolved"] == true
            && report["changed"] == false
            && report["initial"].as_array().is_some_and(Vec::is_empty),
        "E_FLARE pocket or inspection budget",
    )?;
    Ok(candidate)
}

fn rank(
    b: &Board,
    runs: &[Run],
    cond: &Value,
    solved: &Value,
    no_taps: &Set<String>,
    limit: i32,
) -> Res<Vec<Plan>> {
    let pts = cond["watts"].as_object().ok_or("E_FLARE sources")?;
    let (hot, layer, temp): (Pt, usize, f64) = parse(&solved["hotspot"])?;
    let pitch: i32 = parse(&cond["pitch_um"])?;
    let rise = number(solved, "max_rise_k")?;
    require(
        (1..=4000).contains(&pitch)
            && solved["converged"] == true
            && solved["board"] == b.key
            && solved["pitch_um"] == pitch
            && solved["basis"] == cond["basis"]
            && number(solved, "balance_w")?.abs() < 1e-7
            && (temp - rise - number(cond, "ambient_c")?).abs() < 1e-6
            && (number(cond, "max_rise_c")? - rise - number(solved, "thermal_margin_k")?).abs()
                < 1e-6
            && solved["route_sha256"] == hash(&json!(runs).to_string()),
        "E_FLARE unbound thermal decision",
    )?;
    if layer != 1 {
        return Ok(Vec::new());
    }
    let cell = Shape::rect(hot, Pt(pitch, pitch));
    let w = route::replay(b, runs)?;
    let mut ranked = Vec::new();
    for (name, watt) in pts {
        let watts = watt.as_f64().ok_or("E_FLARE pin dissipation")?;
        require((0.0..=100.).contains(&watts), "E_FLARE pin heat")?;
        if watts == 0.0 || no_taps.contains(name) {
            continue;
        }
        let p = b
            .pins
            .iter()
            .find(|p| p.id == *name)
            .ok_or("E_FLARE terminal")?;
        if p.l != 1
            || !unlocked(b, &p.net)
            || b.plane(&p.net).is_none()
            || !p.shape().touches(cell)
            || !isolated(&w, p, no_taps)
        {
            continue;
        }
        let r = &runs[index(runs, &p.net)?];
        for i in 0..r.lines.len() {
            if let Some(edit) = plan(&w, r, i, p, watts, limit) {
                ranked.push(edit);
                require(ranked.len() <= 64, "E_FLARE bounded hot support")?;
            }
        }
    }
    ranked.sort_by(|a, z| {
        z.projected_w_squares
            .total_cmp(&a.projected_w_squares)
            .then(z.saved_squares.total_cmp(&a.saved_squares))
            .then(a.old.a.cmp(&z.old.a))
            .then(a.old.z.cmp(&z.old.z))
            .then(a.index.cmp(&z.index))
    });
    Ok(ranked)
}

// A declared power fixture supplies watts before test access, with no
// measured hotspot yet. Reuse the local flare profiles, but check the
// actual bypass contract instead of assuming an oscillator is present.
pub(in crate::hdi) fn spread_pads(
    b: &Board,
    runs: &mut [Run],
    bypass: &Value,
    dissipation: &Value,
) -> V {
    require(
        b.n() == 4 && b.d.probes.is_empty() && runs.iter().all(|r| r.probe.is_none()),
        "pre-access power spreading",
    )?;
    let watts: Map<String, f64> = parse(dissipation)?;
    let limit =
        b.d.rules
            .power
            .as_ref()
            .and_then(|v| v["spread_max_um"].as_i64())
            .filter(|w| (2..=1600).contains(w))
            .unwrap_or(0) as i32;
    let mut pads: Vec<_> = b
        .pins
        .iter()
        .filter(|p| {
            p.l == 1
                && watts.get(&p.id).is_some_and(|w| *w > 0.)
                && unlocked(b, &p.net)
                && b.plane(&p.net).is_some()
        })
        .collect();
    pads.sort_by(|a, z| watts[&z.id].total_cmp(&watts[&a.id]).then(a.id.cmp(&z.id)));
    let mut actions = vec![];
    let mut tried = 0;
    let before = hash(&json!(runs).to_string());
    'next: for pin in pads.into_iter().take(MAX_TRIALS) {
        let idx = index(runs, &pin.net)?;
        let world = route::replay(b, runs)?;
        if !isolated(&world, pin, &Set::new()) {
            continue;
        }
        let mut choices: Vec<_> = (0..runs[idx].lines.len())
            .filter_map(|i| plan(&world, &runs[idx], i, pin, watts[&pin.id], limit))
            .collect();
        choices.sort_by(|a, z| z.saved_squares.total_cmp(&a.saved_squares));
        for edit in choices {
            if tried >= MAX_TRIALS || actions.len() >= MAX_EDITS {
                break 'next;
            }
            tried += 1;
            let mut next = runs.to_vec();
            if !revise(&mut next[idx], &edit)
                || !b.verify(&next).is_ok_and(|open| open.is_empty())
                || !route::power_audit(b, &next).is_ok_and(|r| r["ok"] == true)
                || fanout::check_bypass(b, &next, bypass).is_err()
            {
                continue;
            }
            let Ok(report) = compose::process::surface(b, &next) else {
                continue;
            };
            if report["openings"] != json!({}) || report["balance"]["all_within_15"] != true {
                continue;
            }
            runs.clone_from_slice(&next);
            actions.push(edit);
            continue 'next;
        }
    }
    Ok(
        json!({"before_sha256":before,"after_sha256":hash(&json!(runs).to_string()),
        "tried":tried,"actions":actions,"scope":"Pre-probe width selection. Check all final copper, grid and cooling cases."}),
    )
}

/// Input includes a fresh thermal route hash bound to the actual solve.
/// Return a separate candidate. Recheck both voltage order grids and cold
/// stress margins before replacing any caller-owned copper.
pub(in crate::hdi::carrier) fn propose(
    b: &Board,
    runs: &[Run],
    bypass: &Value,
    cond: &Value,
    solved: &Value,
    no_taps: &Set<String>,
) -> Res<(Vec<Run>, Value)> {
    check(b, runs, bypass)?;
    let limit =
        b.d.rules
            .power
            .as_ref()
            .and_then(|v| v["spread_max_um"].as_i64())
            .filter(|n| (2..=1600).contains(n))
            .unwrap_or(0) as i32;
    let ranked = rank(b, runs, cond, solved, no_taps, limit)?;
    let mut output = runs.to_vec();
    let mut actions = vec![];
    let mut rejected = vec![];
    let mut tried = Set::new();
    for opt in ranked.iter().take(MAX_TRIALS) {
        if actions.len() >= MAX_EDITS {
            break;
        }
        if !tried.insert((opt.net.clone(), opt.index)) {
            continue;
        }
        let p = b
            .pins
            .iter()
            .find(|p| p.id == opt.pin)
            .ok_or("E_FLARE changed terminal")?;
        let w = route::replay(b, &output)?;
        let r = &output[index(&output, &p.net)?];
        let Some(edit) = plan(&w, r, opt.index, p, opt.dissipated_w, limit) else {
            rejected.push(
                json!({"index":opt.index,"net":opt.net,"why":"prior edits consumed free space"}),
            );
            continue;
        };
        match safe(b, &output, bypass, no_taps, p, &edit) {
            Ok(candidate) => {
                output = candidate;
                actions.push(edit);
            }
            Err(e) => rejected.push(json!({"index":opt.index,"net":opt.net,"why":e})),
        }
    }
    let changed = output != runs;
    let log = json!({"board":b.key,"changed":changed,"hotspot":solved["hotspot"],
        "thermal_margin_k":solved["thermal_margin_k"], "ranked":ranked,"actions":actions,"rejected":rejected,
        "before_sha256":hash(&json!(runs).to_string()),"after_sha256":hash(&json!(output).to_string()),
        "truncated":ranked.len()>tried.len(),
        "status":if changed{"candidate_requires_cold_audit"}else{"baseline_retained"},
        "scope":"Fixed path supports and vias. Pin watts times reduced sheet squares orders trials only. Require fresh ordered-feed, stress, fixture and final CAM audit."});
    Ok((output, log))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn diagonal_profile_respects_both_axes_and_reversed_legs() {
        for (a, z) in [(Pt(50, 100), Pt(550, 600)), (Pt(400, 800), Pt(100, 1100))] {
            let old = Piece { a, z, width: 250 };
            let p = octilinear_profile(old, 100, 1600, |s| {
                s.width <= if s.a == a { 250 } else { 440 }
            })
            .unwrap();
            assert_eq!(p.len(), 2);
            assert_eq!(p[0].width, 250);
            assert_eq!(p[1].width, 440);
            assert!(same_axis(old, &p));
            assert!(
                octilinear_profile(
                    Piece {
                        z: z.plus(Pt(1, 0)),
                        ..old
                    },
                    100,
                    1600,
                    |_| true
                )
                .is_none()
            );
        }
    }
    #[test]
    fn interrupted_profile_never_creates_gap_or_shortcut() {
        let old = Piece {
            a: Pt(50, 100),
            z: Pt(550, 100),
            width: 204,
        };
        let parts = profile(old, 125, 700, |p| p.a.0 >= 300 && p.width <= 455).unwrap();
        assert_eq!(parts.len(), 2);
        assert_eq!([parts[0].width, parts[1].width], [204, 450]);
        assert!(same_axis(old, &parts));
        let mut broken = parts.clone();
        broken[1].a = Pt(301, 100);
        assert!(!same_axis(old, &broken));
        let mut crooked = parts.clone();
        crooked[0].z = Pt(300, 101);
        crooked[1].a = crooked[0].z;
        assert!(!same_axis(old, &crooked));
        let mut thin = parts.clone();
        thin[0].width = 202;
        assert!(!same_axis(old, &thin));
        assert!(profile(old, 125, 800, |_| false).is_none());
        assert!(profile(old, 1, 800, |_| true).is_none());
        assert!(
            profile(
                Piece {
                    z: Pt(550, 600),
                    ..old
                },
                100,
                800,
                |_| true
            )
            .is_none()
        );
    }
    #[test]
    fn floating_top_line_cannot_become_a_sink() {
        let r = Run {
            lines: vec![(Pt(0, 0), Pt(300, 0), 1)],
            ..Run::default()
        };
        assert!(!backed(
            &r,
            Piece {
                a: Pt(0, 0),
                z: Pt(300, 0),
                width: 200
            },
            4
        ));
    }
    #[test]
    fn a_shared_end_does_not_waive_spacing_farther_down_the_branch() {
        let old = Piece {
            a: Pt(0, 0),
            z: Pt(1600, 0),
            width: 200,
        };
        let branch = Shape::stroke(Pt(0, 300), Pt(0, 1300), 600);
        assert!(Shape::stroke(old.a, old.z, old.width).touches(branch));
        let pieces = profile(old, 100, 900, |s| {
            guard(
                Shape::stroke(s.a, s.z, old.width),
                Shape::stroke(s.a, s.z, s.width),
                branch,
                150,
            )
        })
        .unwrap();
        assert!(pieces.iter().any(|p| p.a.0 > 0 && p.width < 900));
        for part in pieces {
            if part.width > old.width && !Shape::stroke(part.a, part.z, old.width).touches(branch) {
                assert!(!Shape::stroke(part.a, part.z, part.width).too_close(branch, 150));
            }
        }
    }
    #[test]
    fn reject_new_contact_or_narrow_slit_even_for_own_net() {
        let old = Shape::stroke(Pt(0, 0), Pt(500, 0), 200);
        let other = Shape::stroke(Pt(0, 400), Pt(500, 400), 200);
        let ok = |d| guard(old, Shape::stroke(Pt(0, 0), Pt(500, 0), d), other, 150);
        assert!(ok(300));
        assert!(!ok(302));
        assert!(!ok(650));
    }
}
