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

fn detect(b: &Board, r: &Run, l: usize) -> Res<Vec<(Pt, Pt)>> {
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
            } else if let Some((p, q)) = witness(a, z, &features, b.d.gap) {
                spots.push((
                    Pt(p.0.min(q.0), p.1.min(q.1)),
                    Pt(p.0.max(q.0), p.1.max(q.1)),
                ));
            }
        }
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
    let before = hash(&json!(runs).to_string());
    let mut actions = vec![];
    let mut held = vec![];
    let mut checks = 0;
    for i in 0..runs.len() {
        if b.d.locked.contains(&runs[i].net) {
            continue;
        }
        let width = b.width(&runs[i].net);
        for l in [1, 2] {
            let mut spots = match detect(b, &runs[i], l) {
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
                        let Some(added) = anchor(&runs[i], edge, width) else {
                            continue;
                        };
                        checks += 1;
                        let n = runs[i].lines.len();
                        runs[i].lines.extend(&added);
                        if b.verify(runs).is_ok_and(|v| v.is_empty())
                            && let Ok(rem) = detect(b, &runs[i], l)
                            && rem.len() < spots.len()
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
    Ok(
        json!({"before_sha256":before,"after_sha256":hash(&json!(runs).to_string()),
        "actions":actions,"held":held,"checks":checks,
        "scope":"Local same-net geometry. Independent final DRC, CAM, mask, probe, power and thermal checks required."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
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
