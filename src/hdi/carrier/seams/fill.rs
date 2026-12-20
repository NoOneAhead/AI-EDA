//! Geometry only. Do not move a point, remove a path or change a line rule.
//! Add short full-width strokes where a routed net has a narrow slit or void.
use super::*;

/// Parallel edges have an interval of equally short normals. An elbow
/// may cover either endpoint. Search inside the overlap for an open
/// cross-section and propose a stroke along the entire common interval.
pub(super) fn parallel_slot(a: Shape, b: Shape, all: &[Shape], gap: i32) -> Option<(Pt, Pt)> {
    let (pad, line) = if a.radius == 0 { (a, b) } else { (b, a) };
    if pad.radius != 0
        || line.radius == 0
        || line.diagonal != 0
        || line.lo == line.hi
        || pad.touches(line)
        || !pad.too_close(line, gap)
    {
        return None;
    }
    let vertical = line.lo.0 == line.hi.0;
    let xy = |Pt(x, y)| if vertical { Pt(y, x) } else { Pt(x, y) };
    let Pt(x0, y0) = xy(pad.lo);
    let Pt(x1, y1) = xy(pad.hi);
    let Pt(start, y) = xy(line.lo);
    let lo = x0.max(start);
    let hi = x1.min(xy(line.hi).0);
    if lo >= hi {
        return None;
    }
    let (bottom, top) = if y < y0 {
        (y + line.radius, y0)
    } else {
        (y1, y - line.radius)
    };
    if !(1..gap).contains(&(top - bottom)) {
        return None;
    }
    // A stroke elsewhere on the same axis can be tangent to every
    // shortest join without covering its interior. Check the union.
    (!slot_guard::covered(pad, line, all)).then(|| (xy(Pt(lo, bottom)), xy(Pt(hi, top))))
}

// The normal can be shortest everywhere along two parallel track faces.
// A single point witness would only bridge an end of the slit.
fn track_slot(a: Shape, b: Shape, all: &[Shape], gap: i32) -> Option<(Pt, Pt)> {
    if [a, b]
        .iter()
        .any(|s| s.radius <= 0 || s.diagonal != 0 || s.lo == s.hi)
    {
        return None;
    }
    let vertical = a.lo.0 == a.hi.0;
    let xy = |Pt(x, y)| if vertical { Pt(y, x) } else { Pt(x, y) };
    if xy(b.lo).1 != xy(b.hi).1 {
        return None;
    }
    let lo = xy(a.lo).0.max(xy(b.lo).0);
    let hi = xy(a.hi).0.min(xy(b.hi).0);
    let (left, right) = if xy(a.lo).1 <= xy(b.lo).1 {
        (a, b)
    } else {
        (b, a)
    };
    let bottom = xy(left.lo).1 + left.radius;
    let top = xy(right.lo).1 - right.radius;
    if lo >= hi || !(1..gap).contains(&(top - bottom)) || slot_guard::covered(a, b, all) {
        return None;
    }
    Some((xy(Pt(lo, bottom)), xy(Pt(hi, top))))
}

fn primitives(b: &Board, r: &Run, l: usize) -> Res<Vec<Shape>> {
    let mut items: Vec<_> = b.nets[&r.net]
        .iter()
        .map(|&i| &b.pins[i])
        .filter(|p| p.l == l)
        .map(|p| p.shape())
        .collect();
    items.extend(r.vias.iter().map(|v| Shape::circle(v.at, v.pad(l))));
    items.extend(
        r.lines
            .iter()
            .filter(|e| e.2 == l)
            .map(|&(a, z, _)| Shape::stroke(a, z, b.width(&r.net))),
    );
    if let Some((p, k)) = r.probe
        && k == l
    {
        items.push(Shape::circle(p, 500));
    }
    require(items.len() <= 256, "surface net budget")?;
    Ok(items)
}

// An extension can clear the parallel projection while introducing an axial
// opening next to a third pad. Re-assess each added primitive against the
// complete same-layer set, including rounded caps. This guides search only.
fn new_opening(b: &Board, run: &Run, layer: usize, start: usize) -> Res<bool> {
    let items = primitives(b, run, layer)?;
    let all: Vec<_> = items.iter().map(|&s| Feature(s, Kind::Pin)).collect();
    Ok(run.lines[start..].iter().any(|&(a, z, _)| {
        let line = Shape::stroke(a, z, b.width(&run.net));
        items.iter().any(|&s| exposed(line, s, &all, b.d.gap))
    }))
}

// Try a lateral overlap, extending one cap by one width. Both new
// centrelines must meet the initial routed graph independently.
fn shoulders((a, z, l): Edge, w: i32) -> Vec<Edge> {
    let mut strokes = vec![];
    for sign in [-1, 1] {
        let offset = sign * (w / 2 - 1);
        let (step, along) = if a.0 == z.0 {
            (Pt(offset, 0), Pt(0, w))
        } else {
            (Pt(0, offset), Pt(w, 0))
        };
        strokes.push((a.plus(step).minus(along), z.plus(step), l));
        strokes.push((a.plus(step), z.plus(step).plus(along), l));
    }
    strokes
}

fn detect(b: &Board, r: &Run, l: usize, parallel_only: bool) -> Res<Vec<(Pt, Pt)>> {
    let items = primitives(b, r, l)?;
    let features: Vec<_> = items.iter().map(|&s| Feature(s, Kind::Pin)).collect();
    let mut spots = Vec::new();
    for (i, &a) in items.iter().enumerate() {
        for &z in &items[..i] {
            if let Some(bounds) = parallel_slot(a, z, &items, b.d.gap).or_else(|| {
                if parallel_only {
                    None
                } else {
                    track_slot(a, z, &items, b.d.gap)
                }
            }) {
                spots.push(bounds);
            } else if (!parallel_only || (a.radius > 0 && a.lo == a.hi && z.radius == 0))
                && let Some((p, q)) = witness(a, z, &features, b.d.gap)
            {
                spots.push((
                    Pt(p.0.min(q.0), p.1.min(q.1)),
                    Pt(p.0.max(q.0), p.1.max(q.1)),
                ));
            }
        }
    }
    if parallel_only {
        return Ok(spots);
    }
    let diameter = board::two_layer::cavity_limit(&b.d);
    for cells in pocket::diagonal::sealed_below(&items, diameter)? {
        let mut lo = cells[0];
        let mut hi = lo;
        for p in cells {
            lo = Pt(lo.0.min(p.0), lo.1.min(p.1));
            hi = Pt(hi.0.max(p.0), hi.1.max(p.1));
        }
        spots.push((lo, hi));
    }
    Ok(spots)
}

// Incidence in the centreline graph matters for DC extraction. A geometrical
// touch alone could leave an electrically unmodelled isolated new stroke.
fn anchor(run: &Run, e: Edge, width: i32) -> Option<Vec<Edge>> {
    let (p, z, l) = e;
    let seg = Shape::stroke(p, z, 0);
    let mut joints = Vec::new();
    for &(a, b, k) in &run.lines {
        if k != l {
            continue;
        }
        let s = Shape::stroke(a, b, 0);
        if s.touches(seg) {
            return Some(vec![e]);
        }
        for (x, y) in [
            (p, closest(p, s)),
            (z, closest(z, s)),
            (closest(a, seg), a),
            (closest(b, seg), b),
        ] {
            let d = x.minus(y);
            if (d.0 == 0 || d.1 == 0 || d.0.abs() == d.1.abs())
                && x.d2(y) <= i64::from(width).pow(2)
            {
                joints.push((x.d2(y), x, y));
            }
        }
    }
    let (_, x, y) = joints.into_iter().min()?;
    Some(vec![e, (x, y, l)])
}

fn strokes((p, q): (Pt, Pt), l: usize, width: i32) -> Vec<Edge> {
    let x = (p.0 + q.0) / 2;
    let y = (p.1 + q.1) / 2;
    let mut out = vec![];
    let wide = q.0 - p.0 >= q.1 - p.1;
    for horizontal in [wide, !wide] {
        for step in [width / 2, 0, width] {
            let e = if horizontal {
                (Pt(p.0 - step, y), Pt(q.0 + step, y), l)
            } else {
                (Pt(x, p.1 - step), Pt(x, q.1 + step), l)
            };
            if e.0 != e.1 {
                out.push(e);
            }
        }
    }
    out
}

// For an enclosed pocket wider than one track, cover its complete sampled
// bounds with overlapping parallel strokes. The flood retains 4 um cells,
// so reserve 3 um around every cell centre plus one for rounding.
fn bands(bounds: (Pt, Pt), layer: usize, width: i32) -> Vec<Vec<Edge>> {
    band_options(bounds, layer, width, 4)
}

// A trace between two pads can leave narrow parallel openings on both
// faces of the same line. Filling either alone can expose a different
// slit at its round cap. Offer one transaction over the opposing pair.
fn opposed(a: (Pt, Pt), b: (Pt, Pt), width: i32) -> Option<(Pt, Pt)> {
    let (p, q) = a;
    let (s, t) = b;
    let across = |lo: i32, hi: i32, x: i32, y: i32| {
        lo < hi && x < y && hi - lo < width && y - x < width && (x - hi == width || lo - y == width)
    };
    let overlap = |lo: i32, hi: i32, x: i32, y: i32| hi.min(y) - lo.max(x) >= width;
    if !(overlap(p.0, q.0, s.0, t.0) && across(p.1, q.1, s.1, t.1)
        || overlap(p.1, q.1, s.1, t.1) && across(p.0, q.0, s.0, t.0))
    {
        return None;
    }
    let lo = Pt(p.0.min(s.0), p.1.min(s.1));
    let hi = Pt(q.0.max(t.0), q.1.max(t.1));
    Some((lo, hi))
}

fn band_options((lo, hi): (Pt, Pt), layer: usize, width: i32, span: i32) -> Vec<Vec<Edge>> {
    const GUARD: i32 = 4;
    let reach = width / 2 - GUARD;
    let d = hi.minus(lo);
    if reach < 1 || d.0.min(d.1) <= 2 * reach || d.0.max(d.1) > span * width {
        return Vec::new();
    }
    let mut trials = Vec::new();
    let wide = d.0 >= d.1;
    for horizontal in [wide, !wide] {
        let (a, b) = if horizontal { (d.0, d.1) } else { (d.1, d.0) };
        let count = (b + 2 * reach - 1) / (2 * reach);
        if count > 4 {
            continue;
        }
        let at = |x, y| lo.plus(if horizontal { Pt(x, y) } else { Pt(y, x) });
        for extra in [GUARD, width / 2] {
            let edges = (0..count)
                .map(|i| {
                    let offset = (2 * i + 1) * b / (2 * count);
                    (at(-extra, offset), at(a + extra, offset), layer)
                })
                .collect();
            trials.push(edges);
        }
    }
    trials
}

pub(in crate::hdi) fn repair(b: &Board, runs: &mut [Run]) -> V {
    require(
        b.n() == 2
            && b.d.planes.is_empty()
            && b.d.pairs.is_empty()
            && b.d.coupled.is_empty()
            && board::two_layer::accepts(b.d.through_um)
            && runs.iter().all(|r| r.width_um.is_empty())
            && b.verify(runs)?.is_empty(),
        "surface scope",
    )?;
    repair_faces(b, runs, &b.d.locked, false)
}

pub(super) fn plain_route(r: &Run, layers: usize) -> bool {
    r.width_um.is_empty()
        && r.vias.iter().all(|v| {
            v.drill == Drill::Through
                && (v.first, v.last) == (1, layers)
                && v.nfp.is_empty()
                && v.backdrill.is_none()
                && !v.vip
                && !v.filled
                && !v.capped
        })
}

/// Four-layer, uniform artwork before any probe or local-widening pass.
/// The caller supplies the full sensitive net set, including feedback paths.
pub(in crate::hdi) fn repair_outer(b: &Board, runs: &mut [Run], protected: &Set<String>) -> V {
    let d = &b.d;
    require(
        b.n() == 4
            && d.process == "ML23"
            && d.probes.is_empty()
            && d.pairs.is_empty()
            && d.coupled.is_empty()
            && d.rules.pair_width_um.is_empty()
            && d.rules.width_um.is_empty()
            && d.rules.power.is_none()
            && b.fixed_barrels().is_empty()
            && b.pins
                .iter()
                .all(|p| p.land.as_ref().is_none_or(|a| a.extra_copper_um.is_empty()))
            && runs.iter().all(|r| plain_route(r, b.n())),
        "outer fill scope",
    )?;
    selected_outer(b, runs, protected.clone())
}

/// Opt in before inserting probes. Keep the complete board in every DRC.
/// Additional application constraints absent from the deck belong in protected.
pub(in crate::hdi) fn repair_unconstrained_outer(
    b: &Board,
    runs: &mut [Run],
    protected: &Set<String>,
) -> V {
    let excluded = outer_guard(b, runs, protected)?;
    selected_outer(b, runs, excluded)
}

pub(super) fn outer_guard(b: &Board, runs: &[Run], protected: &Set<String>) -> Res<Set<String>> {
    let d = &b.d;
    require(
        b.n() == 4 && d.process == "ML23" && d.probes.is_empty(),
        "outer fill scope",
    )?;
    let mut excluded = protected.clone();
    for (p, n, _) in &d.pairs {
        excluded.extend([p.clone(), n.clone()]);
    }
    for pair in &d.coupled {
        excluded.extend(pair.nets.iter().cloned());
    }
    // The power audit binds every declared trunk to a width rule.
    excluded.extend(d.rules.width_um.keys().cloned());
    excluded.extend(d.rules.pair_width_um.keys().cloned());
    excluded.extend(d.rules.clearance.keys().cloned());
    for r in runs.iter().filter(|r| !plain_route(r, b.n())) {
        excluded.insert(r.net.clone());
    }
    for &(i, _) in b.fixed_barrels() {
        if !b.pins[i].net.is_empty() {
            excluded.insert(b.pins[i].net.clone());
        }
    }
    // Use manufacturer pin functions, never net labels. Protect converter
    // terminals as a group when a feedback / adjustment pin identifies one.
    let mut controls = Set::new();
    for pin in b.pins.iter().filter(|p| !p.net.is_empty()) {
        let function = pin.name.to_ascii_uppercase();
        let key = function.trim_end_matches(|c: char| c.is_ascii_digit());
        if matches!(key, "FB" | "VFB" | "FEEDBACK" | "ADJ") {
            controls.insert(pin.id.as_str());
        }
        if matches!(key, "SW" | "BST" | "COMP" | "VSENSE" | "SENSE")
            || key.ends_with("_SENSE")
            || pin.array
            || pin.land.as_ref().is_none_or(|land| {
                !land.rect
                    || land.smd
                    || land.pth_um.is_some()
                    || !land.vip_um.is_empty()
                    || !land.extra_copper_um.is_empty()
                    || !land.paste_windows_um.is_empty()
                    || land.paste_offsets.is_some()
            })
        {
            excluded.insert(pin.net.clone());
        }
    }
    if !controls.is_empty() {
        for part in &d.parts {
            if part
                .bind
                .keys()
                .any(|id| controls.contains(format!("{}.{id}", part.id).as_str()))
            {
                excluded.extend(part.bind.values().cloned());
            }
        }
    }
    excluded.extend(d.locked.iter().cloned());
    excluded.extend(d.planes.values().cloned());
    if b.nets.contains_key(&d.ground) {
        excluded.insert(d.ground.clone());
    }
    Ok(excluded)
}

fn selected_outer(b: &Board, runs: &mut [Run], mut excluded: Set<String>) -> V {
    let d = &b.d;
    excluded.extend(d.locked.iter().cloned());
    excluded.extend(d.planes.values().cloned());
    if b.nets.contains_key(&d.ground) {
        excluded.insert(d.ground.clone());
    }
    require(
        excluded.iter().all(|n| b.nets.contains_key(n)),
        "unknown protected net",
    )?;
    require(b.verify(runs)?.is_empty(), "outer fill input")?;

    // The search is append-only. Restore all prefixes if the final audit fails.
    let lengths: Vec<_> = runs.iter().map(|r| r.lines.len()).collect();
    let result = repair_faces(b, runs, &excluded, true);
    if result.is_err() {
        for (r, n) in runs.iter_mut().zip(lengths) {
            r.lines.truncate(n);
        }
    }
    result
}

// A stroke is convex. Covering the four corners certifies the entire
// projection, even when its midpoint alone would have hidden an opening.
fn covers(bounds: (Pt, Pt), (a, z, _): Edge, width: i32) -> bool {
    let (lo, hi) = bounds;
    // A tangency alone is not an overlap on the integer lattice.
    let copper = Shape::stroke(a, z, width - 2);
    [lo, hi, Pt(lo.0, hi.1), Pt(hi.0, lo.1)]
        .into_iter()
        .all(|p| copper.touches(Shape::circle(p, 0)))
}

fn repair_faces(b: &Board, runs: &mut [Run], excluded: &Set<String>, parallel_only: bool) -> V {
    let before = hash(&json!(runs).to_string());
    let mut actions = vec![];
    let mut corner = false;
    let mut held = vec![];
    let mut checks = 0;
    for i in 0..runs.len() {
        if excluded.contains(&runs[i].net) {
            continue;
        }
        let width = b.width(&runs[i].net);
        for l in [1, b.n()] {
            let mut spots = match detect(b, &runs[i], l, parallel_only) {
                Ok(v) => v,
                Err(e) => {
                    held.push(json!({"net":runs[i].net,"layer":l,"error":e}));
                    continue;
                }
            };
            'next: while !spots.is_empty() && actions.len() < 16 && checks < 128 {
                for &bounds in &spots {
                    let mut options = strokes(bounds, l, width);
                    if parallel_only && bounds.0.0 != bounds.1.0 && bounds.0.1 != bounds.1.1 {
                        corner = true;
                        // A round barrel and pad corner can leave a diagonal
                        // opening. Slide the bridge towards the routed axis,
                        // requiring full coverage and centreline incidence.
                        for (a, z, k) in options.clone() {
                            for offset in [width / 3, -width / 3] {
                                let shift = if a.0 == z.0 {
                                    Pt(offset, 0)
                                } else {
                                    Pt(0, offset)
                                };
                                options.push((a.plus(shift), z.plus(shift), k));
                            }
                        }
                    }
                    for edge in options {
                        if checks >= 128 {
                            break 'next;
                        }
                        if parallel_only && !covers(bounds, edge, width) {
                            continue;
                        }
                        let Some(mut added) = anchor(&runs[i], edge, width) else {
                            continue;
                        };
                        checks += 1;
                        let n = runs[i].lines.len();
                        runs[i].lines.extend(&added);
                        if b.verify(runs).is_ok_and(|v| v.is_empty())
                            && let Ok(rem) = detect(b, &runs[i], l, parallel_only)
                            && rem.len() < spots.len()
                            && (!parallel_only
                                || (!rem.contains(&bounds)
                                    && rem.iter().all(|spot| spots.contains(spot))))
                        {
                            let mut shoulder = false;
                            if parallel_only && new_opening(b, &runs[i], l, n).unwrap_or(true) {
                                runs[i].lines.truncate(n);
                                if added.len() != 1 {
                                    continue;
                                }
                                for second in shoulders(edge, width) {
                                    if checks >= 128 {
                                        break 'next;
                                    }
                                    if !anchor(&runs[i], second, width)
                                        .is_some_and(|v| v.len() == 1)
                                    {
                                        continue;
                                    }
                                    checks += 1;
                                    runs[i].lines.extend([edge, second]);
                                    if b.verify(runs).is_ok_and(|v| v.is_empty())
                                        && new_opening(b, &runs[i], l, n).is_ok_and(|v| !v)
                                        && detect(b, &runs[i], l, true).is_ok_and(|v| v == rem)
                                    {
                                        added.push(second);
                                        shoulder = true;
                                        break;
                                    }
                                    runs[i].lines.truncate(n);
                                }
                                if !shoulder {
                                    continue;
                                }
                            }
                            let mut action = json!({"net":runs[i].net,"bounds":bounds,"before":spots.len(),"after":rem.len(),"added":added});
                            if shoulder {
                                action["shoulder"] = json!(true);
                            }
                            actions.push(action);
                            spots = rem;
                            continue 'next;
                        }
                        runs[i].lines.truncate(n);
                    }
                }
                if !parallel_only {
                    let singles = spots.iter().map(|&a| (a, None));
                    let pairs = spots.iter().take(16).enumerate().flat_map(|(j, &a)| {
                        spots[..j].iter().filter_map(move |&peer| {
                            opposed(a, peer, width).map(|bounds| (a, Some((peer, bounds))))
                        })
                    });
                    for (bounds, other) in singles.chain(pairs) {
                        let batches = if let Some((_, pair)) = other {
                            band_options(pair, l, width, 8)
                        } else {
                            bands(bounds, l, width)
                        };
                        for trial in batches {
                            if checks >= 128 {
                                break 'next;
                            }
                            // All new axes must independently connect to the
                            // pre-existing circuit, including on rollback.
                            let Some(paths) = trial
                                .into_iter()
                                .map(|e| anchor(&runs[i], e, width))
                                .collect::<Option<Vec<_>>>()
                            else {
                                continue;
                            };
                            let added: Vec<_> = paths.into_iter().flatten().collect();
                            checks += 1;
                            let n = runs[i].lines.len();
                            runs[i].lines.extend(&added);
                            if b.verify(runs).is_ok_and(|v| v.is_empty())
                                && new_opening(b, &runs[i], l, n).is_ok_and(|v| !v)
                                && let Ok(rem) = detect(b, &runs[i], l, false)
                                && rem.len() < spots.len()
                                && !rem.contains(&bounds)
                                && other.is_none_or(|(peer, _)| !rem.contains(&peer))
                                && rem.iter().all(|s| spots.contains(s))
                            {
                                let mut action = json!({"net":runs[i].net,"bounds":bounds,"before":spots.len(),"after":rem.len(),"added":added,"bands":true});
                                if let Some((peer, pair)) = other {
                                    action["opposite"] = json!(peer);
                                    action["combined"] = json!(pair);
                                }
                                actions.push(action);
                                spots = rem;
                                continue 'next;
                            }
                            runs[i].lines.truncate(n);
                        }
                    }
                }
                break;
            }
            if !spots.is_empty() {
                held.push(json!({"net":runs[i].net,"layer":l,"spots":spots}));
            }
        }
    }
    require(b.verify(runs)?.is_empty(), "surface recheck")?;
    let mut report = json!({"before_sha256":before,"after_sha256":hash(&json!(runs).to_string()),
        "actions":actions,"held":held,"checks":checks,
        "scope":"Local same-net geometry. Independent final DRC, CAM, mask, probe, power and thermal checks required."});
    if parallel_only {
        report["layers"] = json!([1, b.n()]);
        report["protected"] = json!(excluded);
        report["scope"] = if corner {
            json!(
                "Parallel openings and round lands at rectangular pad corners. Bounded search. Independent final DRC, CAM, mask, probe, power and thermal checks required."
            )
        } else {
            json!(
                "Parallel pad/trace openings only. Bounded search. Independent final DRC, CAM, mask, probe, power and thermal checks required."
            )
        };
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn track_slot_checks_the_whole_projection_in_either_order() {
        for turn in [0, 90, 180, 270] {
            let point = |x, y| Pt(x, y).rotate(turn);
            let a = Shape::stroke(point(-800, 0), point(600, 0), 180);
            let b = Shape::stroke(point(-400, 350), point(900, 350), 200);
            let edge = Shape::stroke(point(-400, 0), point(-400, 350), 180);
            let cap = Shape::stroke(point(600, 0), point(600, 350), 180);
            let cover = Shape::stroke(point(-400, 170), point(600, 170), 180);
            let partial = [a, b, edge, cap];
            let (p, q) = track_slot(a, b, &partial, 161).unwrap();
            assert_eq!(p.d2(q), 1000 * 1000 + 160 * 160);
            assert_eq!(track_slot(b, a, &partial, 161), Some((p, q)));
            assert!(track_slot(a, b, &partial, 160).is_none());
            assert!(track_slot(a, b, &[a, b, cover], 161).is_none());
            assert!(track_slot(a, edge, &partial, 161).is_none());
            assert!(track_slot(a, cover, &[a, cover], 161).is_none());
        }
    }

    // Two parallel elbow routes on a test coupon. No board-specific library
    // record, pin number, electrical function or nominated target position.
    fn coupon(bottom: bool) -> (Board, Vec<Run>) {
        configured(bottom, |_, _| {})
    }

    fn configured(bottom: bool, edit: impl FnOnce(&mut Value, &mut Value)) -> (Board, Vec<Run>) {
        let mut lib = library().unwrap();
        lib["entries"]["PADPAIR"] = json!({
            "kind":"TEST","body":[3900,1200],"height":500,"court":100,"tolerance":0,
            "source":{"fixture":"two lands"},
            "sites":[["1","P","passive",[-1500,0],"p"],["2","Q","passive",[1500,0],"p"]],
            "lands":{"p":{"rect":true,"size":[800,1200],"mask":[900,1300],"paste":[800,1200]}}
        });
        let part = |id: &str, x, y| {
            json!({"mpn":"PADPAIR","id":id,"bottom":bottom,"at":[x,y],
            "bind":{"1":"N","2":"REF"}})
        };
        let mut deck = json!({"size":[10000,10000],"grid":100,"line":150,"gap":150,
            "process":"ML23","copper":[35,35,35,35],"dielectric":[100,1200,100],
            "parts":[part("A",4500,3000),part("B",5000,7500)],"ground":"REF","planes":{}});
        edit(&mut deck, &mut lib);
        let b = Board::compile(parse(&deck).unwrap(), &lib).unwrap();
        let mut runs = vec![];
        for (net, pins) in &b.nets {
            let p = &b.pins[pins[0]];
            let z = b.pins[pins[1]].at;
            let bend = Pt(z.0, p.at.1);
            runs.push(Run {
                net: net.clone(),
                lines: vec![(p.at, bend, p.l), (bend, z, p.l)],
                ..Run::default()
            });
        }
        assert!(b.verify(&runs).unwrap().is_empty());
        (b, runs)
    }

    #[test]
    fn single_plane_escape_moves_only_while_uncommitted() {
        for bottom in [false, true] {
            let (mut b, mut runs) = configured(bottom, |d, _| d["gap"] = json!(200));
            b.d.planes.insert(2, "N".into());
            let n = runs.iter().position(|r| r.net == "N").unwrap();
            let r = &mut runs[n];
            r.lines.clear();
            for (&id, offset) in b.nets["N"].iter().zip([Pt(745, 745), Pt(-1100, 0)]) {
                let pin = &b.pins[id];
                let at = pin.at.plus(offset);
                r.lines.push((pin.at, at, pin.l));
                r.vias.push(b.via(at, None));
            }
            assert!(b.verify(&runs).unwrap().is_empty());
            let original = runs.clone();
            assert!(!super::super::clear(&b, &runs[n]));
            let dry = super::super::repair_with(&b, &mut runs, |_| true).unwrap();
            assert_eq!(dry["edits"], json!([]));
            assert!(runs == original);
            let result = super::super::uncommitted(&b, &mut runs).unwrap();
            assert_eq!(result["edits"][0]["kind"], "Hole(0)");
            assert!(super::super::clear(&b, &runs[n]));
            assert!(
                result["held"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .all(|e| e["net"] == "REF")
            );
            assert!(b.verify(&runs).unwrap().is_empty());
            let endpoint = runs[n].vias[0].at;
            let delta = endpoint.minus(original[n].vias[0].at);
            assert!(delta.0 == delta.1 && delta.0 > 0 && delta.0 <= b.d.gap);
            let mut expected = original.clone();
            expected[n].lines[0].1 = endpoint;
            expected[n].vias[0].at = endpoint;
            assert!(runs == expected);
            for fixed in [true, false] {
                let mut protected = original.clone();
                if fixed {
                    protected[n].vias[0].vip = true;
                } else {
                    protected[n].vias[0].filled = true;
                }
                assert!(
                    super::super::candidates(&b, &protected[n], super::super::Kind::Hole(0), true)
                        .is_empty()
                );
            }
        }
    }

    #[test]
    fn mixed_outer_only_appends_to_plain_unconstrained_copper() {
        let (b, mut runs) = configured(false, |d, lib| {
            lib["entries"]["MIXED"] = json!({
                "kind":"TEST","body":[10400,1400],"height":500,"court":100,"tolerance":0,
                "source":{"fixture":"pair and special lands"},
                "sites":[["1","P","passive",[-4500,0],"p"],["2","M","passive",[-1500,0],"p"],
                    ["3","V","passive",[1500,0],"v"],["4","F","passive",[4500,0],"f"]],
                "lands":{
                    "p":{"rect":true,"size":[800,1200],"mask":[900,1300],"paste":[800,1200]},
                    "v":{"rect":true,"size":[1200,1200],"mask":[1300,1300],"paste":[800,800],
                        "vip_um":[[0,0,340,300,600]]},
                    "f":{"rect":true,"size":[800,1200],"mask":[900,1300],"paste":[0,0],
                        "paste_offsets":[],"extra_copper_um":[[-500,0,400,200]],
                        "paste_windows_um":[[0,0,600,1000]]}
                }
            });
            d["size"] = json!([27000, 10000]);
            for (id, x, y) in [("C", 18500, 3000), ("D", 19000, 7500)] {
                d["parts"].as_array_mut().unwrap().push(json!({
                    "mpn":"MIXED","id":id,"at":[x,y],"bind":{"1":"P","2":"M","3":"V","4":"F"}
                }));
            }
            d["locked"] = json!(["REF"]);
            d["ground"] = json!("V");
            d["planes"] = json!({"2":"V"});
            d["coupled"] = json!([{"nets":["P","M"],"pins":[["C.1","C.2"],["D.1","D.2"]],
                "pitch":3000,"reference":2,"skew":0,"free":500,"stitch":1000}]);
        });
        assert_eq!(b.fixed_barrels().len(), 2);
        let before = runs.clone();
        assert!(repair_outer(&b, &mut runs, &Set::new()).is_err());
        let report = repair_unconstrained_outer(&b, &mut runs, &Set::new()).unwrap();
        let protected: Set<String> = parse(&report["protected"]).unwrap();
        assert_eq!(protected.len(), 5);
        assert_eq!(report["actions"].as_array().unwrap().len(), 1);
        assert_eq!(report["actions"][0]["net"], "N");
        for (old, new) in before.iter().zip(&runs) {
            if old.net == "N" {
                assert!(new.lines.starts_with(&old.lines) && new.lines.len() > old.lines.len());
            } else {
                assert!(protected.contains(&old.net) && old == new);
            }
        }
        assert!(b.verify(&runs).unwrap().is_empty());
    }

    #[test]
    fn mixed_outer_excludes_feedback_matched_and_filled_routes() {
        for (b, mut runs) in [
            configured(false, |_, lib| {
                lib["entries"]["PADPAIR"]["sites"][1][1] = json!("FB");
            }),
            configured(false, |d, _| d["pairs"] = json!([["N", "REF", 0]])),
            {
                let (b, mut runs) = coupon(false);
                let mut via = b.via(Pt(3500, 5000), None);
                via.filled = true;
                via.capped = true;
                runs.iter_mut()
                    .find(|r| r.net == "N")
                    .unwrap()
                    .vias
                    .push(via);
                (b, runs)
            },
        ] {
            let before = runs.clone();
            let report = repair_unconstrained_outer(&b, &mut runs, &Set::new()).unwrap();
            assert_eq!(report["actions"], json!([]));
            assert!(before == runs);
        }
    }

    #[test]
    fn mixed_outer_retains_rejected_geometry_and_invalid_input() {
        let (mut b, mut runs) = coupon(false);
        b.d.rules.exclusion.push((1, Pt(3412, 3300), Pt(10, 100)));
        let before = runs.clone();
        let report = repair_unconstrained_outer(&b, &mut runs, &Set::new()).unwrap();
        assert!(before == runs && report["held"][0]["net"] == "N");
        let unknown = Set::from(["missing".to_string()]);
        assert!(repair_unconstrained_outer(&b, &mut runs, &unknown).is_err());
        assert!(before == runs);
        runs[0].lines.clear();
        let broken = runs.clone();
        assert!(repair_unconstrained_outer(&b, &mut runs, &Set::new()).is_err());
        assert!(broken == runs);
    }

    #[test]
    fn unfrozen_seam_trial_checks_copper_and_rejects_locked_designs() {
        for bottom in [false, true] {
            let (mut b, mut runs) = coupon(bottom);
            let original = runs.clone();
            b.d.locked.insert("N".into());
            assert!(super::super::uncommitted(&b, &mut runs).is_err());
            assert!(original == runs);
            b.d.locked.clear();
            let summary = super::super::uncommitted(&b, &mut runs).unwrap();
            assert!(b.verify(&runs).unwrap().is_empty());
            assert_eq!(summary["before_sha256"], hash(&json!(original).to_string()));
            assert_eq!(summary["after_sha256"], hash(&json!(runs).to_string()));
            assert_eq!(runs.iter().map(|r| r.vias.len()).sum::<usize>(), 0);
        }
    }

    #[test]
    fn outer_fill_preserves_prefix_and_reference_on_both_faces() {
        for bottom in [false, true] {
            let (b, mut runs) = coupon(bottom);
            let before = runs.clone();
            let result = repair_outer(&b, &mut runs, &Set::new()).unwrap();
            let actions = result["actions"].as_array().unwrap();
            assert_eq!(actions.len(), 1);
            assert_eq!(actions[0]["net"], "N");
            assert_eq!(actions[0]["added"][0][2], if bottom { 4 } else { 1 });
            assert_eq!(result["protected"], json!(["REF"]));
            assert_eq!(result["before_sha256"], hash(&json!(before).to_string()));
            assert_eq!(result["after_sha256"], hash(&json!(runs).to_string()));
            let mut replay = before;
            let changes: Vec<Edge> = parse(&actions[0]["added"]).unwrap();
            replay
                .iter_mut()
                .find(|r| r.net == "N")
                .unwrap()
                .lines
                .extend(changes);
            assert!(replay == runs && b.verify(&runs).unwrap().is_empty());
            let repeat = repair_outer(&b, &mut runs, &Set::new()).unwrap();
            assert_eq!(repeat["actions"], json!([]));
            assert!(replay == runs);
        }
    }

    #[test]
    fn outer_fill_respects_protected_locked_and_controlled_nets() {
        let (mut b, mut runs) = coupon(false);
        let before = runs.clone();
        let protected = Set::from(["N".to_string()]);
        assert_eq!(
            repair_outer(&b, &mut runs, &protected).unwrap()["actions"],
            json!([])
        );
        assert!(repair_outer(&b, &mut runs, &Set::from(["absent".into()])).is_err());
        b.d.locked = protected;
        assert_eq!(
            repair_outer(&b, &mut runs, &Set::new()).unwrap()["actions"],
            json!([])
        );
        b.d.locked.clear();
        b.d.pairs.push(("N".into(), "REF".into(), 0));
        assert!(repair_outer(&b, &mut runs, &Set::new()).is_err());
        assert!(runs == before);
    }

    #[test]
    fn outer_fill_rolls_back_rejected_strokes() {
        let (mut b, mut runs) = coupon(false);
        let before = runs.clone();
        // A keepout entirely inside the original slit. Every complete fill
        // must hit it and must fail the whole-board geometry replay.
        b.d.rules.exclusion.push((1, Pt(3412, 3300), Pt(10, 100)));
        assert!(b.verify(&runs).unwrap().is_empty());
        let report = repair_outer(&b, &mut runs, &Set::new()).unwrap();
        assert!(report["checks"].as_u64().unwrap() > 0);
        assert_eq!(report["actions"], json!([]));
        assert_eq!(report["held"][0]["net"], "N");
        assert_eq!(report["before_sha256"], report["after_sha256"]);
        assert!(runs == before);
    }

    #[test]
    fn inside_of_parallel_slot_cannot_hide_behind_an_elbow() {
        for vertical in [false, true] {
            let xy = |x, y| if vertical { Pt(y, x) } else { Pt(x, y) };
            let pad = Shape::rect(xy(0, 0), xy(1000, 600));
            let trace = Shape::stroke(xy(-900, 400), xy(500, 400), 150);
            let side = Shape::stroke(xy(500, 0), xy(500, 400), 150);
            let end = Shape::stroke(xy(-500, 0), xy(-500, 400), 150);
            let mut all = vec![pad, trace, side, end];
            assert_eq!(
                parallel_slot(pad, trace, &all, 150),
                Some((xy(-500, 300), xy(500, 325)))
            );
            assert!(parallel_slot(trace, pad, &all, 25).is_none());
            // A shared tree branch touches the complete outer boundary,
            // leaving the whole central slit open except at the elbows.
            all.push(Shape::stroke(xy(-550, 400), xy(500, 400), 150));
            assert_eq!(
                parallel_slot(pad, trace, &all, 150),
                Some((xy(-500, 300), xy(500, 325)))
            );
            all.push(Shape::stroke(xy(-500, 310), xy(500, 310), 150));
            assert!(parallel_slot(trace, pad, &all, 150).is_none());
        }
    }

    #[test]
    fn cover_the_entire_sampled_box_without_gaps() {
        for (dx, dy) in [(200, 200), (143, 357), (314, 155), (428, 317)] {
            let bounds = (Pt(0, 0), Pt(dx, dy));
            let options = bands(bounds, 1, 150);
            assert!(!options.is_empty());
            for batch in options {
                assert!((2..=4).contains(&batch.len()));
                for edge in [true, false] {
                    let short = if batch[0].0.0 == batch[0].1.0 { dx } else { dy };
                    for n in -3..=short + 3 {
                        let x = if edge { -3 } else { dx + 3 };
                        let y = if edge { -3 } else { dy + 3 };
                        let sample = if short == dx && batch[0].0.0 == batch[0].1.0 {
                            Pt(n, y)
                        } else {
                            Pt(x, n)
                        };
                        assert!(batch.iter().any(|&(a, z, _)| {
                            Shape::stroke(a, z, 150).touches(Shape::circle(sample, 0))
                        }));
                    }
                }
            }
        }
        assert!(bands((Pt(0, 0), Pt(800, 160)), 1, 150).is_empty());
    }

    #[test]
    fn join_only_overlapping_slots_across_one_trace() {
        for flip in [false, true] {
            let at = |x, y| if flip { Pt(y, x) } else { Pt(x, y) };
            let a = (at(100, 0), at(780, 30));
            let b = (at(215, 190), at(855, 230));
            let pair = (at(100, 0), at(855, 230));
            assert_eq!(opposed(a, b, 160), Some(pair));
            assert_eq!(opposed(b, a, 160), Some(pair));
            assert!(!band_options(pair, 2, 160, 8).is_empty());
            assert!(opposed(a, b, 150).is_none());
            assert!(opposed(a, (at(750, 190), b.1), 160).is_none());
            assert!(opposed(a, a, 160).is_none());
        }
    }

    #[test]
    fn multi_stroke_repair_preserves_the_routed_prefix() {
        let raw = std::fs::read("output/composition-modules/catalog/direct_io/package/source.json")
            .unwrap();
        let d: Value = serde_json::from_slice(&raw).unwrap();
        let b = Board::compile(parse(&d["board"]).unwrap(), &library().unwrap()).unwrap();
        let mut runs: Vec<Run> = parse(&d["routes"]).unwrap();
        let old = runs.clone();
        let report = repair(&b, &mut runs).unwrap();
        assert_eq!(report["held"], json!([]), "{report}");
        assert_eq!(report["actions"][0]["bands"], true);
        assert!(b.verify(&runs).unwrap().is_empty());
        for (r, p) in runs.iter().zip(old) {
            assert!(r.lines.starts_with(&p.lines));
            assert_eq!(json!(r.vias), json!(p.vias));
        }
        let repeated = repair(&b, &mut runs).unwrap();
        assert_eq!(repeated["actions"], json!([]));
    }

    #[test]
    fn no_floating_centerlines() {
        let r: Run =
            parse(&json!({"net":"N","lines":[[[0,0],[600,0],1]],"vias":[],"probe":null})).unwrap();
        let p = Pt(100, 80);
        let z = Pt(300, 80);
        assert_eq!(anchor(&r, (p, z, 1), 150).unwrap().len(), 2);
        assert!(anchor(&r, (p, z, 2), 150).is_none());
        assert!(anchor(&r, (p, z, 1), 60).is_none());
        assert_eq!(anchor(&r, (p, Pt(100, -80), 1), 150).unwrap().len(), 1);
    }
}
