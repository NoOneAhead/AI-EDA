//! Solid pours are overlapping round-ended strokes. Clip complete spans,
//! then flood from the specified net's existing copper to discard islands.
use crate::model::*;
use std::collections::{BTreeMap, VecDeque};

pub fn build(b: &Board, routes: &BTreeMap<String, Route>) -> Res<Vec<(Pt, Pt)>> {
    let Some((net, layer)) = &b.pour else {
        return Ok(vec![]);
    };
    let mut anchors = vec![];
    let mut blocks = vec![];
    let mut push = |name: &str, s: Shape, mask: u8| {
        if layer & mask != 0 {
            if name == net {
                anchors.push(s)
            } else {
                blocks.push(s)
            }
        }
    };
    for pad in &b.pads {
        push(&pad.net, pad.shape(), pad.layers())
    }
    for (name, route) in routes {
        for (s, l) in route.copper(&b.rules) {
            push(name, s, l)
        }
    }
    if anchors.is_empty() {
        return Err(format!("E_POUR {net} has no copper on layer {layer}"));
    }
    let r = &b.rules;
    let pitch = r.width / 2;
    let low = r.edge + pitch;
    let Pt(xmax, ymax) = b.size.minus(Pt(low, low));
    let cells = i64::from((xmax - low) / pitch + 1) * i64::from((ymax - low) / pitch + 1);
    if cells > 1_000_000 {
        return Err("E_LIMIT pour grid exceeds one million cells".into());
    }
    let mut spans = Vec::new();
    let mut shapes: Vec<Shape> = Vec::new();
    let mut links: Vec<Vec<usize>> = Vec::new();
    let mut live = vec![];
    let mut queue = VecDeque::new();
    for y in (low..=ymax).step_by(pitch as usize) {
        let entire = Shape::stroke(Pt(low, y), Pt(xmax, y), r.width);
        let nearby: Vec<_> = blocks
            .iter()
            .filter(|s| entire.too_close(**s, r.gap))
            .collect();
        let mut add = |x0: i32, x1: i32| -> Res<()> {
            if x1 <= x0 {
                return Ok(());
            }
            if spans.len() >= 4096 {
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
            Ok(())
        };
        if nearby.is_empty() {
            add(low, xmax)?;
            continue;
        }
        let mut start = low;
        let mut x = low;
        while x < xmax {
            let next = (x + pitch).min(xmax);
            let stroke = Shape::stroke(Pt(x, y), Pt(next, y), r.width);
            if nearby.iter().any(|s| stroke.too_close(**s, r.gap)) {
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
    Ok(out)
}
