//! Find a narrow gate next to a two-ended array lead, then fit the
//! original lanes and one additional escape around its remote hole.
use super::*;

// Local coordinates: +y follows the lead, +x points toward the far array.
#[derive(Clone, Copy)]
struct Frame {
    origin: Pt,
    x: Pt,
    y: Pt,
}
impl Frame {
    fn new(origin: Pt, axis: Pt, far: Pt) -> Self {
        let mut x = axis.rotate(90);
        if dot(x, far.minus(origin)) < 0 {
            x = scaled(x, -1)
        }
        Self { origin, x, y: axis }
    }
    fn local(self, pt: Pt) -> Pt {
        let d = pt.minus(self.origin);
        Pt(dot(d, self.x), dot(d, self.y))
    }
    fn point(self, x: i32, y: i32) -> Pt {
        self.origin.plus(scaled(self.x, x)).plus(scaled(self.y, y))
    }
    fn append(self, r: &mut Run, l: usize, start: Pt, steps: &[Pt]) {
        let mut a = start;
        for &Pt(x, y) in steps {
            let z = self.point(x, y);
            if z != a {
                r.lines.push((a, z, l));
            }
            a = z;
        }
    }
}
#[derive(Clone, Copy)]
struct Lane {
    index: usize,
    segment: usize,
    x: i32,
}
struct Gate {
    frame: Frame,
    post: usize,
    via: usize,
    layer: usize,
    left: i32,
    right: i32,
    lanes: Vec<Lane>,
    rail: i32,
    land: i32,
    shift: i32,
}
fn gate_shift(left: i32, right: i32, land: i32, rail: i32, lanes: &[Lane]) -> Option<i32> {
    // Each clipped run owns just one segment index. A folded path
    // crossing this cut twice would invalidate the second removal.
    if lanes.is_empty()
        || lanes.len() > 4
        || lanes
            .iter()
            .map(|lane| lane.index)
            .collect::<Set<_>>()
            .len()
            != lanes.len()
    {
        return None;
    }
    let shift = left + 2 * land + rail * lanes.len() as i32;
    (0..=right - 2 * land).contains(&shift).then_some(shift)
}

fn profile(b: &Board, m: &Meter, g: &Goals, runs: &[Run], h: i32) -> Option<Gate> {
    let signal = runs.last()?;
    let near = signal.vias[0].at;
    let far = signal.vias[1].at;
    // Round both clearances outward on the same sub-grid. A post
    // may move only if the adjacent opening still fits another line.
    let step = (b.d.grid / 20).max(1);
    let round = |v: i32| ((v + step - 1) / step) * step;
    let land = round(signal.vias[0].land / 2 + b.d.line / 2 + b.d.gap);
    let rail = round(b.d.line + b.d.gap);
    if h < land {
        return None;
    }
    for (post, r) in runs.iter().enumerate() {
        if !ordinary(b, g, r) || r.vias.len() != 2 {
            continue;
        }
        for (via, v) in r.vias.iter().enumerate() {
            let origin = v.at;
            let delta = origin.minus(near);
            let axis = if delta.0.abs() > delta.1.abs() {
                Pt(delta.0.signum(), 0)
            } else {
                Pt(0, delta.1.signum())
            };
            let frame = Frame::new(origin, axis, far);
            let a = frame.local(near);
            let z = frame.local(far);
            if a.0 <= 0 || a.0 > 2 * h || a.1 >= -2 * h || a.1 < -16 * h || z.0 < 4 * h || z.1 < 0 {
                continue;
            }
            let Some((_, _, layer)) = touches(r, origin)
                .into_iter()
                .find(|&(_, _, l)| l != 1 && l != b.n())
            else {
                continue;
            };
            if m.layers.as_ref().is_some_and(|s| !s.contains(&layer))
                || !r.lines.iter().any(|&(x, y, l)| {
                    l == layer
                        && Shape::stroke(x, y, 0).too_close(Shape::circle(near, 2 * (h + 1)), 0)
                })
            {
                continue;
            }
            let mut left = i32::MIN;
            let mut right = i32::MAX;
            for v in runs.iter().flat_map(|r| &r.vias) {
                let Pt(x, y) = frame.local(v.at);
                if y.abs() > h || x == 0 {
                    continue;
                }
                if x < 0 {
                    left = left.max(x)
                } else {
                    right = right.min(x)
                }
            }
            if left < -6 * h || right > 3 * h || right < 2 * land {
                continue;
            }
            let mut lanes = vec![];
            for (index, s) in runs.iter().enumerate() {
                if index == post || !ordinary(b, g, s) {
                    continue;
                }
                for (segment, &(p, q, l)) in s.lines.iter().enumerate() {
                    let [p, q] = [p, q].map(|pt| frame.local(pt));
                    if l == layer
                        && p.0 == q.0
                        && p.0 > left
                        && p.0 < 0
                        && p.1.min(q.1) < 0
                        && p.1.max(q.1) >= 0
                    {
                        lanes.push(Lane {
                            index,
                            segment,
                            x: p.0,
                        });
                    }
                }
            }
            lanes.sort_by_key(|s| s.x);
            // Insert one more wire between the existing ordered lanes and
            // the post, leaving a return lane on the opposite side.
            if let Some(shift) = gate_shift(left, right, land, rail, &lanes) {
                return Some(Gate {
                    frame,
                    post,
                    via,
                    layer,
                    left,
                    right,
                    lanes,
                    land,
                    rail,
                    shift,
                });
            }
        }
    }
    None
}

// Cut an unbranched section to the next fixed endpoint or outside
// the intended bend area. Never cut beyond a barrel.
fn take(r: &mut Run, mut pt: Pt, l: usize, stop: impl Fn(Pt) -> bool) -> Res<Pt> {
    while !stop(pt) && !hole(r, pt) {
        let (i, z, _) = edge(r, pt, Some(l)).ok_or("channel fork")?;
        r.lines.remove(i);
        pt = z;
    }
    Ok(pt)
}
impl Gate {
    fn enter(&self, b: &Board, runs: &mut [Run], m: &mut Meter, h: i32) -> Res<Vec<Gap>> {
        let f = self.frame;
        let l = self.layer;
        let delta = self.shift;
        let tip = f.point(delta, 0);
        let lead = &mut runs[self.post];
        charge(m, &lead.net)?;
        let (_, p, face) = touches(lead, f.origin)
            .into_iter()
            .find(|&(_, _, k)| k != l)
            .ok_or("face")?;
        require(
            m.layers
                .as_ref()
                .is_none_or(|layers| layers.contains(&face)),
            "excluded entry layer",
        )?;
        let (index, _, _) = edge(lead, f.origin, Some(face)).ok_or("face branch")?;
        lead.lines.remove(index);
        lead.lines
            .extend(paths(tip, p, face).into_iter().next().ok_or("tip")?);
        lead.vias.remove(self.via);
        let bend = take(lead, f.origin, l, |pt| f.local(pt).0 >= self.right)?;
        lead.vias.insert(self.via, b.via(tip, None));
        let Pt(x, y) = f.local(bend);
        require(x > delta && y <= delta - x, "short approach")?;
        f.append(lead, l, bend, &[Pt(x, delta - x), Pt(delta, 0)]);
        let d = self.land;
        let first = self.left + d;
        let inner = delta - d;
        let outer = self.right - d;
        let floor = h;
        let bevel = h / 2;
        let mut jobs = vec![];
        let mut sum = delta - ((d as f64) * std::f64::consts::SQRT_2).ceil() as i32;
        let snap = |n: i32| n.div_euclid(b.d.grid) * b.d.grid;
        sum = snap(sum);
        let t = runs.last_mut().unwrap();
        charge(m, &t.net)?;
        let a = t.vias[0].at;
        let Pt(u, y) = f.local(a);
        require(
            y < sum - u && inner < u && sum - inner < floor - bevel,
            "short entry",
        )?;
        f.append(
            t,
            l,
            a,
            &[
                Pt(u, sum - u),
                Pt(inner, sum - inner),
                Pt(inner, floor - bevel),
                Pt(inner + bevel, floor),
                Pt(outer - bevel, floor),
                Pt(outer, floor - bevel),
                Pt(outer, 0),
            ],
        );
        for (rank, lane) in self.lanes.iter().enumerate().rev() {
            let r = &mut runs[lane.index];
            charge(m, &r.net)?;
            let (mut a, mut z, _) = r.lines.remove(lane.segment);
            if f.local(a).1 > f.local(z).1 {
                std::mem::swap(&mut a, &mut z)
            }
            let x = first + rank as i32 * self.rail;
            sum = snap(sum - ((self.rail as f64) * std::f64::consts::SQRT_2).ceil() as i32);
            a = take(r, a, l, |w| f.local(w).1 <= sum - f.local(w).0)?;
            z = take(r, z, l, |w| f.local(w).1 > 2 * h && f.local(w).0 > 0)?;
            let Pt(u, y) = f.local(a);
            require(x <= u && y <= sum - u && sum - x < h / 2, "entry pinch")?;
            f.append(r, l, a, &[Pt(u, sum - u), Pt(x, sum - x), Pt(x, h / 2)]);
            jobs.push(Gap {
                index: lane.index,
                a: f.point(x, h / 2),
                z,
                layer: l,
            });
        }
        Ok(jobs)
    }
}

pub(super) fn connect(
    b: &Board,
    m: &mut Meter,
    g: &Goals,
    runs: &mut [Run],
    h: i32,
    row: &mut Value,
) -> Res<()> {
    let gate = profile(b, m, g, runs, h).ok_or("no channel")?;
    let f = gate.frame;
    let l = gate.layer;
    row["gate"] = json!({"layer":l,"via":runs[gate.post].net,"old":f.origin,"new":f.point(gate.shift,0),"owners":gate.lanes.iter().map(|s|&runs[s.index].net).collect::<Vec<_>>()});
    let jobs = gate.enter(b, runs, m, h)?;
    let mut world = replay(b, runs)?;
    let last = jobs.len() - 1;
    for (n, mut gap) in jobs.into_iter().enumerate() {
        if n == last {
            // The outside lane can go around the back of an offset
            // barrel instead of crossing the lanes that just turned.
            let x = f.local(gap.a).0;
            let corner = world
                .holes
                .iter()
                .filter(|(k, _)| g.planes.contains(k))
                .map(|(_, v)| f.local(v.at))
                .filter(|p| p.0 > x && p.0 < x + gate.land && p.1 > h && p.1 <= 3 * h)
                .min_by_key(|p| p.1);
            if let Some(Pt(side, level)) = corner {
                let land = gate.land;
                let at = f.point(side - land, level);
                link(&mut world, m, runs, Gap { z: at, ..gap })?;
                let end = f.point(side - land + h / 2, level + land);
                let start = f.point(side - land, level + land - h / 2);
                let r = &mut runs[gap.index];
                charge(m, &r.net)?;
                let mut corner = Run {
                    net: r.net.clone(),
                    lines: vec![(at, start, l), (start, end, l)],
                    ..Default::default()
                };
                for path in paths(end, gap.z, l) {
                    charge(m, &r.net)?;
                    if path
                        .iter()
                        .all(|&(a, z, l)| world.clear(&r.net, Shape::stroke(a, z, b.d.line), l))
                    {
                        corner.lines.extend(path);
                        break;
                    }
                }
                world.insert(&corner)?;
                let linked = corner.lines.len() > 2;
                r.lines.extend(corner.lines);
                if linked {
                    continue;
                }
                gap.a = end;
            }
        }
        link(&mut world, m, runs, gap)?;
    }
    row["entrance"] = json!(true);
    gate.pass(b, g, m, runs, h, row)
}

// Find an ordinary dogleg crossing the target chord on this layer.
// Prefer to keep both launch holes and route the two traces past the
// same tuning loop, rather than moving the matched signal.
struct Crossing {
    peer: usize,
    near: Pt,
    far: Pt,
    left: i32,
    right: i32,
    peak: i32,
}
impl Gate {
    fn crossing(&self, b: &Board, g: &Goals, runs: &[Run], h: i32) -> Option<Crossing> {
        let f = self.frame;
        let l = self.layer;
        let target = f.local(runs.last()?.vias[1].at);
        for (peer, r) in runs.iter().enumerate() {
            if peer == self.post || !ordinary(b, g, r) || r.vias.len() != 2 {
                continue;
            }
            let mut ends = [r.vias[0].at, r.vias[1].at];
            ends.sort_by_key(|pt| f.local(*pt).0);
            let [a, z] = ends.map(|pt| f.local(pt));
            if a.0 <= self.right
                || a.0 >= target.0
                || z.0 <= target.0
                || a.1 >= 0
                || z.1 != target.1
                || !r.lines.iter().any(|&(p, q, d)| {
                    let [p, q] = [p, q].map(|pt| f.local(pt));
                    d == l && p.0 == a.0 && q.0 == a.0 && p.1.max(q.1) > target.1
                })
            {
                continue;
            }
            for line in runs.iter().filter(|s| g.protected.contains(&s.net)) {
                for group in line.lines.windows(3) {
                    let [(p, u, k), (v, w, d), (x, y, o)]: [Line; 3] = group.try_into().unwrap();
                    if k != l || d != l || o != l || v != u || w != x {
                        continue;
                    }
                    let [p, u, w, y] = [p, u, w, y].map(|pt| f.local(pt));
                    let (left, right) = (u.0.min(w.0), u.0.max(w.0));
                    if p.0 == u.0
                        && u.1 == w.1
                        && w.0 == y.0
                        && p.1.max(y.1) < u.1 - h
                        && u.1.abs() <= h
                        && left > a.0 + 2 * h
                        && right < target.0 - 2 * h
                    {
                        return Some(Crossing {
                            peer,
                            near: ends[0],
                            far: ends[1],
                            left,
                            right,
                            peak: u.1,
                        });
                    }
                }
            }
        }
        None
    }
    fn pass(
        &self,
        b: &Board,
        g: &Goals,
        m: &mut Meter,
        runs: &mut [Run],
        h: i32,
        row: &mut Value,
    ) -> Res<()> {
        let f = self.frame;
        let l = self.layer;
        let index = runs.len() - 1;
        let z = runs[index].vias[1].at;
        let crossing = self.crossing(b, g, runs, h).ok_or("no ordinary crossing")?;
        let Crossing {
            peer,
            near,
            far,
            left,
            right,
            peak,
        } = crossing;
        row["peer"] = json!(runs[peer].net);
        let r = &mut runs[peer];
        charge(m, &r.net)?;
        r.lines.retain(|s| s.2 != l);
        // Seed two parallel lanes along the exposed end of the tuning
        // loop. The outer trace starts its 45 degree bend earlier.
        let mut jobs = vec![];
        let pitch = self.rail;
        let bevel = ((std::f64::consts::SQRT_2 - 1.) * f64::from(pitch)).ceil() as i32;
        let t = f.local(z);
        for (n, i) in [peer, index].into_iter().enumerate() {
            let r = &mut runs[i];
            charge(m, &r.net)?;
            let reach = h / 2 + n as i32 * bevel;
            let y = peak + n as i32 * pitch;
            let top = y + pitch;
            let lo = left - reach;
            let hi = right + reach;
            let step = |x: i32| (x + h / 2).div_euclid(h) * h;
            let a = f.point(step(left - 2 * h), y);
            let d = f.point(step(right + 2 * h), y);
            f.append(
                r,
                l,
                a,
                &[
                    Pt(lo - pitch, y),
                    Pt(lo, top),
                    Pt(hi, top),
                    Pt(hi + pitch, y),
                    f.local(d),
                ],
            );
            let first = if i == peer {
                near
            } else {
                f.point(self.right - self.land, 0)
            };
            jobs.push(Gap {
                index: i,
                a,
                z: first,
                layer: l,
            });
            if i == peer {
                let throat = f.point(t.0, t.1 - h);
                jobs.push(Gap {
                    index: i,
                    a: d,
                    z: throat,
                    layer: l,
                });
                jobs.push(Gap {
                    index: i,
                    a: throat,
                    z: far,
                    layer: l,
                });
            } else {
                jobs.push(Gap {
                    index: i,
                    a: d,
                    z,
                    layer: l,
                });
            }
        }
        // Finish the new trace before restoring the outside route at the far end.
        jobs[1..].rotate_left(2);
        let mut w = replay(b, runs)?;
        for (j, gap) in jobs.into_iter().enumerate() {
            row["joined"] = json!(j);
            link(&mut w, m, runs, gap)?;
        }
        row["joined"] = json!(5);
        Ok(())
    }
}

#[test]
fn local_channel_axes_follow_rotations_and_reflections() {
    let origin = Pt(773, -1295);
    for axis in [Pt(1, 0), Pt(0, -1), Pt(-1, 0), Pt(0, 1)] {
        for sign in [-1, 1] {
            let along = scaled(axis.rotate(90), sign);
            let f = Frame::new(origin, axis, origin.plus(along));
            assert_eq!(f.local(origin.plus(along)), Pt(1, 0));
            assert_eq!(f.local(f.point(307, -119)), Pt(307, -119));
            let mut r = Run::default();
            f.append(&mut r, 3, origin, &[Pt(0, 0), Pt(0, 67), Pt(5, 72)]);
            assert_eq!(r.lines.len(), 2);
            assert_eq!(r.lines[0], (origin, origin.plus(scaled(axis, 67)), 3));
            assert_eq!(r.lines[1].1, f.point(5, 72));
        }
    }
}

#[test]
fn extra_lane_must_leave_room_on_both_sides() {
    let lanes = [
        Lane {
            index: 1,
            segment: 4,
            x: -85,
        },
        Lane {
            index: 2,
            segment: 5,
            x: -38,
        },
    ];
    assert_eq!(gate_shift(-96, 64, 30, 20, &lanes), Some(4));
    assert_eq!(gate_shift(-96, 63, 30, 20, &lanes), None);
    assert_eq!(gate_shift(-96, 64, 30, 21, &lanes), None);
    assert_eq!(gate_shift(-96, 64, 30, 20, &[lanes[0], lanes[0]]), None);
    assert_eq!(gate_shift(-96, 64, 30, 20, &[]), None);
}
