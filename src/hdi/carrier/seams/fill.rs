//! Geometry only. Do not move a point, remove a path or change a line rule.
//! Add short full-width strokes where a routed net has a narrow slit or void.
use super::*;

/// Parallel edges have an interval of equally short normals. An elbow
/// may cover either endpoint. Search inside the overlap for an open
/// cross-section and propose a stroke along the entire common interval.
fn parallel_slot(a: Shape, b: Shape, all: &[Shape], gap: i32) -> Option<(Pt, Pt)> {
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
    // Bounded geometry search only. Independent CAM examines continuous intervals.
    let steps = (hi - lo).min(512);
    for i in 0..=steps {
        let x = lo + ((hi - lo) as i64 * i64::from(i) / i64::from(steps)) as i32;
        let ray = Shape::stroke(xy(Pt(x, bottom)), xy(Pt(x, top)), 0);
        if !all.iter().any(|&s| s != a && s != b && s.touches(ray)) {
            return Some((xy(Pt(lo, bottom)), xy(Pt(hi, top))));
        }
    }
    None
}

fn detect(b: &Board, r: &Run, l: usize, parallel_only: bool) -> Res<Vec<(Pt, Pt)>> {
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
    let features: Vec<_> = items.iter().map(|&s| Feature(s, Kind::Pin)).collect();
    let mut spots = Vec::new();
    for (i, &a) in items.iter().enumerate() {
        for &z in &items[..i] {
            if let Some(bounds) = parallel_slot(a, z, &items, b.d.gap) {
                spots.push(bounds);
            } else if !parallel_only && let Some((p, q)) = witness(a, z, &features, b.d.gap) {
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
    for cells in pocket::diagonal::sealed(&items)? {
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
            && runs.iter().all(|r| {
                r.width_um.is_empty()
                    && r.vias.iter().all(|v| {
                        v.drill == Drill::Through
                            && (v.first, v.last) == (1, b.n())
                            && v.nfp.is_empty()
                            && v.backdrill.is_none()
                            && !v.vip
                            && !v.filled
                            && !v.capped
                    })
            }),
        "outer fill scope",
    )?;
    let mut excluded = protected.clone();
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
                    for edge in strokes(bounds, l, width) {
                        if checks >= 128 {
                            break 'next;
                        }
                        if parallel_only && !covers(bounds, edge, width) {
                            continue;
                        }
                        let Some(added) = anchor(&runs[i], edge, width) else {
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
                            actions.push(json!({"net":runs[i].net,"bounds":bounds,"before":spots.len(),"after":rem.len(),"added":added}));
                            spots = rem;
                            continue 'next;
                        }
                        runs[i].lines.truncate(n);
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
        report["scope"] = json!(
            "Parallel pad/trace openings only. Bounded search. Independent final DRC, CAM, mask, probe, power and thermal checks required."
        );
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    // Two parallel elbow routes on a test coupon. No board-specific library
    // record, pin number, electrical function or nominated target position.
    fn coupon(bottom: bool) -> (Board, Vec<Run>) {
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
        let deck = json!({"size":[10000,10000],"grid":100,"line":150,"gap":150,
            "process":"ML23","copper":[35,35,35,35],"dielectric":[100,1200,100],
            "parts":[part("A",4500,3000),part("B",5000,7500)],"ground":"REF","planes":{}});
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
            all.push(Shape::stroke(xy(-500, 310), xy(500, 310), 150));
            assert!(parallel_slot(trace, pad, &all, 150).is_none());
        }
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
