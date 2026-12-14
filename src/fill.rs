//! Solid pours are overlapping round-ended strokes. Clip complete spans,
//! then flood from the specified net's existing copper to discard islands.
use crate::model::*;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

// Cache raw (including disconnected) spans. Re-run the entire island flood:
// an edited neck can attach or detach remote copper even on clean rows.
#[derive(Debug, Default, Clone)]
pub struct Scan {
    blocks: BTreeSet<(Shape, i32)>,
    pub(crate) rows: Vec<Vec<(i32, i32)>>,
}
type Strokes = Vec<(Pt, Pt)>;
pub fn build(
    b: &Board,
    routes: &BTreeMap<String, Route>,
    prev: Option<&Design>,
    work: &mut Work,
) -> Res<(Strokes, Scan)> {
    let Some((net, layer)) = &b.pour else {
        return Ok(Default::default());
    };
    let mut anchors = vec![];
    let mut blocks = vec![];
    let mut push = |name: &str, s: Shape, mask: Layer| {
        if overlaps(*layer, mask) {
            if name == net {
                anchors.push(s)
            } else {
                blocks.push((s, b.gap_on(name, *layer).max(b.gap_on(net, *layer))))
            }
        }
    };
    for pad in &b.pads {
        push(&pad.net, pad.shape(), pad.layers())
    }
    for (name, route) in routes {
        for (s, l) in route.copper(b, name) {
            push(name, s, l)
        }
    }
    blocks.extend(
        b.constraints
            .keep
            .iter()
            .filter(|(place, _)| !*place)
            .map(|(_, s)| (*s, b.gap(net))),
    );
    if anchors.is_empty() {
        return Err(format!("E_POUR {net} has no copper on layer {layer}"));
    }
    let r = &b.rules;
    let pitch = r.width / 2;
    let low = r.edge + pitch;
    let Pt(xmax, ymax) = b.size.minus(Pt(low, low));
    if xmax <= low || ymax < low {
        return Err("E_POUR empty area".into());
    }
    let cells = i64::from((xmax - low) / pitch + 1) * i64::from((ymax - low) / pitch + 1);
    if cells > 1_000_000 {
        return Err("E_LIMIT pour grid exceeds one million cells".into());
    }
    let mut scan = Scan {
        blocks: blocks.iter().copied().collect(),
        rows: Vec::new(),
    };
    let old = prev.filter(|p| {
        p.board.mech == b.mech
            && p.board.constraints.keep == b.constraints.keep
            && p.board.pour == b.pour
            && p.board.rules == b.rules
            && p.board.size == b.size
    });
    let mut dirty = vec![old.is_none(); ((ymax - low) / pitch + 1) as usize];
    if let Some(d) = old {
        for (s, gap) in d.scan.blocks.symmetric_difference(&scan.blocks) {
            let halo = gap + s.radius + pitch;
            let y0 = (s.lo.1 - halo - low).div_euclid(pitch).max(0) as usize;
            let y1 = ((s.hi.1 + halo - low).div_euclid(pitch) + 1).max(0) as usize;
            let last = y1.min(dirty.len());
            if y0 < last {
                dirty[y0..last].fill(true)
            }
        }
    }
    let mut spans = Vec::new();
    let mut shapes: Vec<Shape> = Vec::new();
    let mut links: Vec<Vec<usize>> = Vec::new();
    let mut live = vec![];
    let mut queue = VecDeque::new();
    for (row, y) in (low..=ymax).step_by(pitch as usize).enumerate() {
        scan.rows.push(vec![]);
        let mut add = |x0: i32, x1: i32| -> Res<()> {
            if x1 <= x0 {
                return Ok(());
            }
            if spans.len() >= 16384 {
                return Err("E_LIMIT too many fill strokes".into());
            }
            let (a, z) = (Pt(x0, y), Pt(x1, y));
            let shape = Shape::stroke(a, z, r.width);
            let i = spans.len();
            let attached = anchors.iter().any(|s| shape.touches(*s));
            if attached {
                queue.push_back(i)
            }
            live.push(attached);
            links.push(vec![]);
            for (j, other) in shapes.iter().enumerate().rev() {
                if y - other.hi.1 >= r.width {
                    break;
                }
                // Avoid propagating through a single point of tangency.
                if shape.too_close(*other, 0) {
                    links[i].push(j);
                    links[j].push(i)
                }
            }
            shapes.push(shape);
            spans.push((a, z));
            scan.rows[row].push((x0, x1));
            Ok(())
        };
        if let Some(d) = old
            && !dirty[row]
        {
            work.cached_rows += 1;
            for &(x0, x1) in &d.scan.rows[row] {
                add(x0, x1)?
            }
            continue;
        }
        let entire = Shape::stroke(Pt(low, y), Pt(xmax, y), r.width);
        let nearby: Vec<_> = blocks
            .iter()
            .filter(|(s, g)| entire.too_close(*s, *g))
            .collect();
        if nearby.is_empty() && b.mech.clear(entire, r.edge, false) {
            add(low, xmax)?;
            continue;
        }
        let mut start = low;
        let mut x = low;
        while x < xmax {
            let next = (x + pitch).min(xmax);
            let stroke = Shape::stroke(Pt(x, y), Pt(next, y), r.width);
            if !b.mech.clear(stroke, r.edge, false)
                || nearby.iter().any(|(s, g)| stroke.too_close(*s, *g))
            {
                add(start, x)?;
                start = next;
            }
            x = next;
        }
        add(start, xmax)?;
    }
    while let Some(i) = queue.pop_front() {
        for &j in &links[i] {
            if !live[j] {
                live[j] = true;
                queue.push_back(j)
            }
        }
    }
    let out: Vec<_> = spans
        .into_iter()
        .zip(live)
        .filter_map(|(s, l)| l.then_some(s))
        .collect();
    if out.is_empty() {
        return Err(format!("E_POUR no connected fill for {net}"));
    }
    Ok((out, scan))
}
