//! Optional isolation pressure on two-terminal crystal shunts. Only a terminal
//! branch and its own ground escape may move. Recompute clock, power and CAM
//! on the returned board before promotion. A clean proposal is not a signoff.
use super::*;

fn unique<T>(mut xs: impl Iterator<Item = T>, field: &str) -> Res<T> {
    let a = xs
        .next()
        .ok_or_else(|| format!("E_ISOLATE missing {field}"))?;
    require(xs.next().is_none(), &format!("ambiguous {field}"))?;
    Ok(a)
}

fn indexed(b: &Board, pin: &str) -> Res<usize> {
    b.pins
        .iter()
        .position(|p| p.id == pin)
        .ok_or_else(|| format!("E_ISOLATE terminal {pin}"))
}

fn permit(fixed: &Set<String>, locked: &Set<String>, id: &str, n: &str, g: &str) -> Res<()> {
    require(
        !fixed.contains(id) && !locked.contains(n) && !locked.contains(g),
        "isolation blocked by fixed part or locked copper",
    )
}

// Walk uniquely from the shunt pad to the crystal pad. A fork, loop,
// non-top route or a source merged into an intermediate pad is unsupported.
fn leaf(r: &Run, mut at: Pt, target: Pt) -> Res<Set<usize>> {
    require(
        r.vias.is_empty()
            && r.probe.is_none()
            && r.width_um.is_empty()
            && r.lines.iter().all(|x| x.2 == 1)
            && at != target,
        "unsupported crystal branch",
    )?;
    let mut cut = Set::new();
    while at != target {
        let (i, next) = unique(
            r.lines.iter().enumerate().filter_map(|(i, &(p, q, _))| {
                if cut.contains(&i) {
                    None
                } else if p == at {
                    Some((i, q))
                } else if q == at {
                    Some((i, p))
                } else {
                    None
                }
            }),
            "shunt continuation",
        )?;
        cut.insert(i);
        at = next;
    }
    require(cut.len() < r.lines.len(), "missing oscillator trunk")?;
    Ok(cut)
}

struct Target {
    part: usize,
    sig: usize,
    ret: usize,
    lines: Set<usize>,
    ground_line: usize,
    ground_via: usize,
    offset: Pt,
    via_offset: Pt,
    anchor: Pt,
    max: i32,
}

fn target(b: &Board, runs: &[Run], clock: &Value, net: &str, id: &str) -> Res<Target> {
    let g = &b.d.ground;
    permit(&b.d.rules.fixed, &b.d.locked, id, net, g)?;
    let part = unique(
        b.d.parts
            .iter()
            .enumerate()
            .filter(|(_, p)| p.id == id)
            .map(|(i, _)| i),
        "shunt",
    )?;
    let c = &b.d.parts[part];
    let pkg = c
        .package
        .as_ref()
        .ok_or("E_ISOLATE explicit shunt geometry required")?;
    require(
        !c.bottom
            && pkg.sites.len() == 2
            && c.bind.len() == 2
            && c.mpn
                == clock["selected"]["mpn"]
                    .as_str()
                    .ok_or("E_ISOLATE unknown selected shunt")?
            && pkg
                .lands
                .values()
                .all(|p| p.pth_um.is_none() && p.vip_um.is_empty()),
        "not a fitted two-terminal surface shunt",
    )?;
    let contact = |n: &str| -> Res<&Pin> {
        let key = unique(
            c.bind
                .iter()
                .filter(|(_, v)| v.as_str() == n)
                .map(|(k, _)| k),
            "shunt assignment",
        )?;
        Ok(&b.pins[indexed(b, &format!("{id}.{key}"))?])
    };
    let a = contact(net)?;
    let z = contact(g)?;
    let (peer, max) = unique(
        b.d.rules.near.iter().filter_map(|(p, q, limit)| {
            if p == &a.id {
                Some((q, *limit))
            } else if q == &a.id {
                Some((p, *limit))
            } else {
                None
            }
        }),
        "shunt proximity",
    )?;
    let xtal = &b.pins[indexed(b, peer)?];
    let xid = peer.rsplit_once('.').ok_or("E_ISOLATE crystal terminal")?.0;
    require(
        a.l == 1
            && z.l == 1
            && xtal.l == 1
            && xtal.net == net
            && max > 0
            && b.d
                .parts
                .iter()
                .any(|p| p.id == xid && clock["contract"]["crystal"] == p.mpn),
        "clock assignment drift",
    )?;
    let offset = a.at.minus(c.at).rotate((360 - c.rot) % 360);
    require((offset.0 == 0) ^ (offset.1 == 0), "off-axis shunt")?;
    let idx = |n: &str| {
        runs.iter()
            .position(|r| r.net == n)
            .ok_or("E_ISOLATE missing route")
    };
    let sig = idx(net)?;
    let ret = idx(g)?;
    let lines = leaf(&runs[sig], a.at, xtal.at)?;
    let gr = &runs[ret];
    let (ground_line, via) = unique(
        gr.lines.iter().enumerate().filter_map(|(i, &(p, q, l))| {
            if l != 1 {
                None
            } else if p == z.at {
                Some((i, q))
            } else if q == z.at {
                Some((i, p))
            } else {
                None
            }
        }),
        "ground escape",
    )?;
    let ground_via = unique(
        gr.vias
            .iter()
            .enumerate()
            .filter(|(_, v)| v.at == via)
            .map(|(i, _)| i),
        "ground hole",
    )?;
    let v = &gr.vias[ground_via];
    let old = Shape::stroke(z.at, via, b.trace_width(gr, ground_line));
    // A widened return, a stitched backside route or any attachment to the
    // same hole is not a movable leaf. Check physical contact, not just nodes.
    require(
        !v.vip
            && v.first == 1
            && gr.lines.iter().enumerate().all(|(i, &(p, q, l))| {
                if i == ground_line {
                    return true;
                }
                let line = Shape::stroke(p, q, b.trace_width(gr, i));
                !(l == 1 && old.touches(line)
                    || v.layers().contains(&l) && Shape::circle(via, v.pad(l)).touches(line))
            })
            && b.pins
                .iter()
                .all(|p| p.id == z.id || p.l != 1 || !p.shape().touches(old))
            && gr.vias.iter().enumerate().all(|(i, h)| {
                i == ground_via || h.first > 1 || !Shape::circle(h.at, h.land).touches(old)
            })
            && gr.probe.is_none_or(|(p, l)| {
                l != 1 || !old.touches(Shape::circle(p, b.d.rules.probe_opening()))
            }),
        "shared shunt return, isolate before balancing",
    )?;
    Ok(Target {
        part,
        sig,
        ret,
        lines,
        ground_line,
        ground_via,
        offset,
        via_offset: via.minus(z.at).rotate((360 - c.rot) % 360),
        anchor: xtal.at,
        max,
    })
}

#[derive(Serialize)]
struct Exposure {
    net: String,
    power: String,
    gap_um: f64,
    required_um: i32,
    pressure_margin_um: f64,
    reference_gap_um: Option<f64>,
}

fn exposure(b: &Board, runs: &[Run], nets: &[String; 2]) -> Res<[Exposure; 2]> {
    let paths =
        b.d.rules
            .power
            .as_ref()
            .ok_or("E_ISOLATE missing power groups")?["paths"]
            .as_array()
            .ok_or("E_ISOLATE missing rated paths")?;
    let rails: Set<_> = paths
        .iter()
        .filter_map(|p| p["net"].as_str())
        .filter(|n| *n != b.d.ground)
        .collect();
    require(
        !rails.is_empty() && b.d.planes.get(&2) == Some(&b.d.ground),
        "no inner ground or supply paths",
    )?;
    let mut w = World::new(b)?;
    for r in runs {
        w.insert(r)?;
    }
    let inspect = |net: &str| -> Res<Exposure> {
        let mut best = None;
        let mut cut: Option<f64> = None;
        for m in w.marks.iter().filter(|m| m.k == net) {
            require(m.l == 1 && m.via.is_none(), "nonplanar HSE")?;
            for p in w
                .marks
                .iter()
                .filter(|v| v.l == 1 && rails.contains(v.k.as_str()))
            {
                let gap = m.s.clearance(p.s);
                // One additional design gap is a sensitivity target, not a
                // manufacturing rule and not a bound on capacitive coupling.
                let required = b.spacing(net).max(b.spacing(&p.k)) + b.d.gap;
                let margin = gap - f64::from(required);
                if best
                    .as_ref()
                    .is_none_or(|z: &Exposure| margin < z.pressure_margin_um)
                {
                    best = Some(Exposure {
                        net: net.into(),
                        power: p.k.clone(),
                        gap_um: gap,
                        required_um: required,
                        pressure_margin_um: margin,
                        reference_gap_um: None,
                    });
                }
            }
            for (_, h) in w
                .holes
                .iter()
                .filter(|(k, h)| k != &b.d.ground && h.layers().contains(&2))
            {
                let clearance = m.s.clearance(Shape::circle(h.at, h.anti));
                cut = Some(cut.map_or(clearance, |x| x.min(clearance)));
            }
        }
        let mut row = best.ok_or("E_ISOLATE no top features")?;
        row.reference_gap_um = cut;
        Ok(row)
    };
    Ok([inspect(&nets[0])?, inspect(&nets[1])?])
}

// Search along the four axial rays, preserving the shunt return lead offsets.
// The nearest eligible branch length wins before any tie break on isolation.
fn pose(anchor: Pt, offset: Pt, rot: i32, radius: i32) -> Option<Pt> {
    let p = offset.rotate(rot);
    let sign = Pt(p.0.signum(), p.1.signum());
    if (p.0 == 0) == (p.1 == 0) || radius <= p.0.abs() + p.1.abs() {
        return None;
    }
    Some(anchor.minus(Pt(radius * sign.0, radius * sign.1)))
}

fn place(b: &Board, t: &Target, at: Pt, rot: i32, lib: &Value) -> Res<Board> {
    let mut deck = b.d.clone();
    let part = &mut deck.parts[t.part];
    part.at = at;
    part.rot = rot;
    let (body, _) = part.map(lib, b.n(), true)?;
    require(
        !b.bodies
            .iter()
            .enumerate()
            .any(|(j, &(s, l))| j != t.part && l == 1 && body.touches(s)),
        "courtyard",
    )?;
    Board::compile(deck, lib)
}

fn route_leaf(b: &Board, runs: &[Run], t: &Target, bypass: &Value) -> Res<Vec<Run>> {
    let p = &b.d.parts[t.part];
    let moved = |name: &str| -> Res<Pt> {
        let pin = unique(
            p.bind
                .iter()
                .filter(|(_, n)| n.as_str() == name)
                .map(|(k, _)| k),
            "moved pin",
        )?;
        Ok(b.pins[indexed(b, &format!("{}.{pin}", p.id))?].at)
    };
    let mut out = runs.to_vec();
    let s = &mut out[t.sig];
    let a = moved(&s.net)?;
    s.lines = runs[t.sig]
        .lines
        .iter()
        .enumerate()
        .filter_map(|(i, &x)| (!t.lines.contains(&i)).then_some(x))
        .collect();
    s.lines.push((a, t.anchor, 1));
    let r = &mut out[t.ret];
    let z = moved(&r.net)?;
    let via = z.plus(t.via_offset.rotate(p.rot));
    r.lines[t.ground_line] = (z, via, 1);
    r.vias[t.ground_via].at = via;
    require(b.verify(&out)?.is_empty(), "open after shunt move")?;
    check_links(b, &out, bypass)?;
    Ok(out)
}

type Proposal = (Board, Vec<Run>, Value);

/// clock is the fitted clock_margin report. The incoming and outgoing copper
/// may differ from that report, so only use its identities and recompute all
/// distances. None = no pressure. Err = diagnostic, keep the original board.
pub(super) fn isolate(
    b: &Board,
    runs: &[Run],
    bypass: &Value,
    clock: &Value,
) -> Res<Option<Proposal>> {
    let nets: [String; 2] = parse(&clock["copper"]["nets"])?;
    let refs: [String; 2] = parse(&clock["conditions"]["refs"])?;
    require(
        clock["candidate_key"] == b.key && nets[0] != nets[1] && refs[0] != refs[1],
        "isolation source mismatch",
    )?;
    require(b.verify(runs)?.is_empty(), "open isolation input")?;
    check_links(b, runs, bypass)?;
    let before = exposure(b, runs, &nets)?;
    if before.iter().all(|x| x.pressure_margin_um >= 0.) {
        return Ok(None);
    }
    let i = unique(
        (0..2).filter(|&i| before[i].pressure_margin_um < 0.),
        "single exposed shunt",
    )?;
    let t = target(b, runs, clock, &nets[i], &refs[i])?;
    let old = &b.d.parts[t.part];
    let lib = library()?;
    let mut skipped = Map::<String, usize>::new();
    let mut best = None;
    let mut rank = None;
    let offset = t.offset.0.abs() + t.offset.1.abs();
    let max = t.max.min(b.d.size.0.max(b.d.size.1));
    let steps = (max + offset) / b.d.grid;
    require((1..=4096).contains(&steps), "isolation search budget")?;
    let mut tried = 0;
    for step in 1..=steps {
        let radius = step * b.d.grid;
        for rot in [0, 90, 180, 270] {
            let Some(at) = pose(t.anchor, t.offset, rot, radius) else {
                continue;
            };
            tried += 1;
            let trial = (|| -> Res<_> {
                let next = place(b, &t, at, rot, &lib)?;
                let copper = route_leaf(&next, runs, &t, bypass)?;
                let after = exposure(&next, &copper, &nets)?;
                require(
                    after.iter().all(|x| {
                        x.pressure_margin_um >= 0.
                            && x.reference_gap_um.is_none_or(|value| value >= 0.)
                    }),
                    "pressure or reference not restored",
                )?;
                require(next.key != b.key, "stale shunt board")?;
                Ok((next, copper, after))
            })();
            match trial {
                Err(e) => {
                    *skipped.entry(e).or_default() += 1;
                }
                Ok((next, copper, after)) => {
                    let merit = (
                        -(after[i].pressure_margin_um * 1e6).round() as i64,
                        at.d2(old.at),
                        rot,
                    );
                    if rank.is_none_or(|k| merit < k) {
                        rank = Some(merit);
                        best = Some((next, copper, after));
                    }
                }
            }
        }
        if best.is_some() {
            break;
        }
    }
    let Some((board, copper, after)) = best else {
        return Err(format!(
            "E_ISOLATE {}",
            json!({"part":old.id,"before":before,
            "tried":tried,"rejected":skipped,"qualified":false})
        ));
    };
    let new = &board.d.parts[t.part];
    let trace = json!({"part":new.id,"net":nets[i],"before":before,"after":after,
        "parent":b.key,"key":board.key,"routes_before_sha256":hash(&json!(runs).to_string()),
        "routes_sha256":hash(&json!(copper).to_string()),"from":[old.at,old.rot],"to":[new.at,new.rot],
        "old_via":runs[t.ret].vias[t.ground_via].at,"new_via":copper[t.ret].vias[t.ground_via].at,
        "delta_um":copper[t.sig].length()-runs[t.sig].length(),
        "tried":tried,"rejected":skipped,"qualified":false,"measured":false,
        "scope":"One extra nominal spacing on top copper. Rerun clock, power, thermal, assembly and manufacturing before accepting."});
    Ok(Some((board, copper, trace)))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn leaf_stops_at_anchor_and_refuses_branch_or_gap() {
        let (s, j, a, trunk) = (Pt(0, 1), Pt(0, 5), Pt(0, 8), Pt(3, 8));
        let mut r = Run {
            lines: vec![(j, s, 1), (trunk, a, 1), (j, a, 1)],
            ..Run::default()
        };
        assert_eq!(leaf(&r, s, a).unwrap(), Set::from([0, 2]));
        r.lines.push((j, Pt(2, 5), 1));
        assert!(leaf(&r, s, a).is_err());
        r.lines.truncate(2);
        assert!(leaf(&r, s, a).is_err());
    }
    #[test]
    fn no_locked_terminal_move() {
        let none = Set::new();
        let fixed = Set::from(["part".to_string()]);
        assert!(permit(&fixed, &none, "part", "out", "return").is_err());
        for n in ["out", "return"] {
            let locked = Set::from([n.to_string()]);
            assert!(permit(&none, &locked, "part", "out", "return").is_err());
        }
        assert!(permit(&none, &none, "part", "out", "return").is_ok());
    }
    #[test]
    fn first_pad_faces_crystal_for_all_rotations() {
        let q = Pt(21, 23);
        let offset = Pt(-3, 0);
        for rot in [0, 90, 180, 270] {
            let center = pose(q, offset, rot, 10).unwrap();
            assert_eq!(q.d2(center.plus(offset.rotate(rot))), 49);
            assert_eq!(q.d2(center.minus(offset.rotate(rot))), 169);
        }
        assert!(pose(q, offset, 90, 3).is_none());
        assert!(pose(q, Pt(1, 1), 0, 10).is_none());
    }
}
