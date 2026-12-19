//! A shifted land can expose a thin opening beside the old end of a
//! straight trace. Pull that end back to the projected clearance boundary
//! and reconnect the two fresh strokes. Do not trim through another tap.
use super::*;

fn cut(at: Pt, far: Pt, pad: Shape, reserve: i32) -> Option<Pt> {
    let gap = reserve + pad.radius;
    let next = match far.minus(at) {
        Pt(x, 0) if x > 0 => Pt(pad.hi.0 + gap, at.1),
        Pt(x, 0) if x < 0 => Pt(pad.lo.0 - gap, at.1),
        Pt(0, y) if y > 0 => Pt(at.0, pad.hi.1 + gap),
        Pt(0, y) if y < 0 => Pt(at.0, pad.lo.1 - gap),
        _ => return None,
    };
    inside(next, at, far).then_some(next)
}

pub(super) struct Change {
    indices: [usize; 3],
    lines: [Line; 3],
    pin: String,
}

impl Change {
    pub(super) fn apply(&self, r: &mut Run, tested: usize) -> Value {
        let old = self.indices.map(|i| r.lines[i]);
        for (i, line) in self.indices.into_iter().zip(self.lines) {
            r.lines[i] = line;
        }
        json!({"net":r.net,"kind":"pad_exit","pin":self.pin,"indices":self.indices,
            "old":old,"new":self.lines,"tested":tested})
    }
}

pub(super) fn choices(b: &Board, r: &Run, old: &Run, issues: &slot_guard::Openings) -> Vec<Change> {
    let mut out = vec![];
    let retained: Set<_> = old.lines.iter().copied().collect();
    let width = b.width(&r.net);
    for (i, pair) in r.lines.windows(2).enumerate() {
        let (start, turn, layer) = pair[0];
        let (other, joint, side) = pair[1];
        if layer != side
            || turn != other
            || retained.contains(&pair[0])
            || retained.contains(&pair[1])
        {
            continue;
        }
        let Some(pin) = b.nets[&r.net].iter().map(|&idx| &b.pins[idx]).find(|p| {
            p.l == layer && p.at == start && p.land.as_ref().is_some_and(|l| l.pth_um.is_none())
        }) else {
            continue;
        };
        let pad = pin.shape();
        if !issues
            .slits
            .iter()
            .any(|&(l, p)| l == layer && pad.clearance(Shape::circle(p, 0)) <= f64::from(b.d.gap))
        {
            continue;
        }
        for (j, &(x, y, l)) in r.lines.iter().enumerate() {
            if l != layer || (x != joint && y != joint) || !retained.contains(&r.lines[j]) {
                continue;
            }
            let far = if joint == x { y } else { x };
            let Some(end) = cut(joint, far, pad, b.d.gap + width / 2) else {
                continue;
            };
            let trim = Shape::stroke(end, joint, width);
            if !pad.too_close(trim, b.d.gap)
                || r.lines.iter().enumerate().any(|(k, &(a, z, t))| {
                    t == l
                        && k != j
                        && k != i
                        && k != i + 1
                        && trim.touches(Shape::stroke(a, z, width))
                })
                || r.probe
                    .is_some_and(|(p, t)| t == l && trim.touches(Shape::circle(p, 500)))
                || r.vias
                    .iter()
                    .any(|v| v.layers().contains(&l) && trim.touches(Shape::circle(v.at, v.pad(l))))
                || b.nets[&r.net]
                    .iter()
                    .map(|&k| &b.pins[k])
                    .any(|p| p.at != start && trim.touches(p.shape()))
            {
                continue;
            }
            let line = if joint == x { (end, y, l) } else { (x, end, l) };
            for path in paths(start, end, l) {
                if let [a, z] = path.as_slice() {
                    out.push(Change {
                        indices: [i, i + 1, j],
                        lines: [*a, *z, line],
                        pin: pin.id.clone(),
                    });
                    if out.len() == MAX_PATHS {
                        return out;
                    }
                }
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn do_not_move_past_a_pad_clearance_or_a_branch() {
        let shape = Shape::rect(Pt(0, 0), Pt(1000, 800));
        assert_eq!(
            cut(Pt(0, 550), Pt(2000, 550), shape, 225),
            Some(Pt(725, 550))
        );
        assert_eq!(
            cut(Pt(0, 550), Pt(-2000, 550), shape, 225),
            Some(Pt(-725, 550))
        );
        assert_eq!(cut(Pt(0, 550), Pt(725, 550), shape, 225), None);
        assert_eq!(cut(Pt(0, 550), Pt(550, 1100), shape, 225), None);
    }
    #[test]
    fn staged_exit_keeps_fixed_taps() {
        let root = "output/composition-modules/probe-motion/dual_40_30";
        let load = |key: &str| -> Value {
            serde_json::from_slice(&fs::read(format!("{root}/{key}/design.json")).unwrap()).unwrap()
        };
        let seed = load("package");
        let moved = load("frozen_7/cold");
        let b = Board::compile(parse(&moved["board"]).unwrap(), &library().unwrap()).unwrap();
        let runs: Vec<Run> = parse(&moved["routes"]).unwrap();
        let parent: Vec<Run> = parse(&seed["routes"]).unwrap();
        let i = runs.iter().position(|r| r.net == b.d.ground).unwrap();
        let w = route::replay(&b, &runs).unwrap();
        let issues = slot_guard::survey(&w, &b.d.ground).unwrap();
        let r = &runs[i];
        let offered = choices(&b, r, &parent[i], &issues);
        assert!(!offered.is_empty());
        let mut branched = r.clone();
        let (p, q, l) = r.lines[offered[0].indices[2]];
        let at = r.lines[offered[0].indices[1]].1;
        assert!(at == p || at == q);
        branched.lines.push((at, at.plus(Pt(0, 100)), l));
        assert!(choices(&b, &branched, &parent[i], &issues).is_empty());
        assert!(offered.iter().any(|choice| {
            let mut changed = runs.clone();
            choice.apply(&mut changed[i], 1);
            assert_eq!(r.probe, changed[i].probe);
            assert!(r.vias == changed[i].vias);
            clear(&b, &changed, &b.d.ground, &moved["bypass"])
        }));
    }
}
