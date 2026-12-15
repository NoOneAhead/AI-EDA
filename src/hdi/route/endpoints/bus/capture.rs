use super::*;

#[derive(Copy, Clone)]
struct Frame {
    u: Pt,
    v: Pt,
}
impl Frame {
    fn new(a: Pt, z: Pt) -> Self {
        let d = z.minus(a);
        let u = if d.0.abs() >= d.1.abs() {
            Pt(d.0.signum(), 0)
        } else {
            Pt(0, d.1.signum())
        };
        Self { u, v: u.rotate(90) }
    }
    fn map(self, p: Pt) -> Pt {
        let dot = |a: Pt| p.0 * a.0 + p.1 * a.1;
        Pt(dot(self.u), dot(self.v))
    }
    fn point(self, p: Pt) -> Pt {
        Pt(
            p.0 * self.u.0 + p.1 * self.v.0,
            p.0 * self.u.1 + p.1 * self.v.1,
        )
    }
}

#[derive(Clone, Copy)]
struct Launch {
    pin: [Pt; 2],
    via: [Pt; 2],
}
impl Launch {
    fn mid(self) -> Pt {
        let t = self.via[0].plus(self.via[1]);
        Pt(t.0 / 2, t.1 / 2)
    }
}
fn charge(c: &Pair, m: &mut Meter) -> bool {
    if c.nets.iter().any(|k| m.left(k) == 0) || m.cap - m.work < 2 {
        return false;
    }
    for k in &c.nets {
        m.spend(k, 1);
    }
    true
}

fn launch(w: &World, c: &Pair, frame: Frame, pin: [Pt; 2], m: &mut Meter) -> Vec<Launch> {
    let pitch = c.via_pitch_um.unwrap_or(c.pitch);
    let h = pitch / 2;
    let b = w.b;
    let offset = [Pt(h, h), Pt(h, -h), Pt(-h, h), Pt(-h, -h)];
    let mut list = vec![];
    for a in offset {
        for z in offset {
            if !charge(c, m) {
                return list;
            }
            let via = [pin[0].plus(a), pin[1].plus(z)];
            if via[0].d2(via[1]) != i64::from(pitch).pow(2) {
                continue;
            }
            if (0..2).all(|j| {
                let v = b.via(via[j], None);
                b.validate(&v).is_ok()
                    && w.drill(&c.nets[j], &v)
                    && w.clear(&c.nets[j], Shape::stroke(pin[j], via[j], b.d.line), 1)
            }) {
                list.push(Launch {
                    pin: pin.map(|p| frame.map(p)),
                    via: via.map(|p| frame.map(p)),
                })
            }
        }
    }
    list
}

struct Lane {
    side: [Launch; 2],
    frame: Frame,
    y: i32,
    sign: i32,
    lead: [i32; 2],
}
impl Lane {
    fn connect(&self, b: &Board, c: &Pair, j: usize, extra: i32) -> Option<Run> {
        let net = c.nets[j].clone();
        let n = b.n();
        let mut r = Run {
            net,
            ..Run::default()
        };
        let side = self.sign * (if j == 0 { 1 } else { -1 });
        let y = self.y + side * (c.pitch / 2);
        let mut points = [Pt(0, 0); 2];
        let p = |v: Pt| self.frame.point(v);
        for (i, s) in self.side.iter().enumerate() {
            let direction = if i == 0 { 1 } else { -1 };
            let a = s.via[j];
            // When both tap pairs turn in the same direction, stagger the
            // two elbows by one pitch to preserve the perpendicular ribbon.
            let parallel = self.lead[i] < 0 && s.via[0].0 == s.via[1].0;
            let setback = if parallel && side != (self.y - s.mid().1).signum() {
                c.pitch
            } else {
                0
            };
            let x = a.0 + direction * (self.lead[i].abs() + setback);
            let elbow = Pt(x, a.1);
            let entry = Pt(x, y);
            append(&mut r, p(s.pin[j]), p(a), 1);
            r.vias.push(b.via(p(a), None));
            append(&mut r, p(a), p(elbow), n);
            append(&mut r, p(elbow), p(entry), n);
            points[i] = entry;
        }
        let [a, z] = points;
        if z.0 - a.0 <= 2 * c.pitch {
            return None;
        }
        if extra > 0 {
            let extent = (extra + 1) / 2;
            let mid = (a.0 + z.0) / 2;
            let d = b.d.line + b.spacing(&r.net);
            let x = Pt(mid - d, y);
            let e = Pt(mid + d, y);
            let u = x.plus(Pt(0, extent * side));
            let v = e.plus(Pt(0, extent * side));
            for (l, h) in [(a, x), (x, u), (u, v), (v, e), (e, z)] {
                append(&mut r, p(l), p(h), n);
            }
        } else {
            append(&mut r, p(a), p(z), n);
        }
        Some(r)
    }
    fn pair(&self, b: &Board, c: &Pair) -> Option<[Run; 2]> {
        let mut pair = [self.connect(b, c, 0, 0)?, self.connect(b, c, 1, 0)?];
        let [x, y] = pair.each_ref().map(|r| r.length());
        if x.abs_diff(y) > c.skew as u64 {
            let j = usize::from(x > y);
            let extra = i32::try_from(x.abs_diff(y)).ok()?;
            // A correction shorter than a legal same-net detour is not a delay line.
            if extra < 2 * (b.d.line + b.spacing(&c.nets[j])) {
                return None;
            }
            pair[j] = self.connect(b, c, j, extra)?;
        }
        let gap = c.nets.iter().map(|k| b.spacing(k)).max()?;
        let stroke = |a: Pt, z: Pt| Shape::stroke(a, z, b.d.line);
        for (j, r) in pair.iter().enumerate() {
            let z = &pair[1 - j];
            for &(a, t, l) in &r.lines {
                let s = stroke(a, t);
                if z.lines
                    .iter()
                    .any(|&(x, y, k)| k == l && s.too_close(stroke(x, y), gap))
                    || z.vias
                        .iter()
                        .any(|v| s.touches(Shape::circle(v.at, v.anti)))
                {
                    return None;
                }
            }
        }
        Some(pair)
    }
}

fn tails(b: &Board, c: &Pair, m: &mut Meter, runs: &mut [Run], offset: usize) -> Res<()> {
    if c.nets.iter().all(|k| b.nets[k].len() == 2) {
        return Ok(());
    }
    let mut w = replay(b, runs)?;
    let mut branches = vec![];
    for j in 0..2 {
        let net = &c.nets[j];
        let mut from = None;
        let mut to = None;
        for &i in &b.nets[net] {
            let pin = &b.pins[i];
            require(pin.l == 1, "bus receiving branch face")?;
            if pin.id == c.pins[1][j] {
                from = Some(pin.at);
            } else if pin.id != c.pins[0][j] {
                to = Some(pin.at);
            }
        }
        let quota = m.left(net).min(2048);
        let mut fuel = quota;
        let tail = connect(
            &w,
            net,
            from.ok_or("E_BUS sink")?,
            to.ok_or("E_BUS termination")?,
            1,
            &mut fuel,
            &mut Map::new(),
        );
        m.spend(net, quota - fuel);
        let tail = tail.ok_or("E_BUS termination access")?;
        w.insert(&tail)?;
        branches.push(tail);
    }
    if let Some(limit) = c.stub_skew_um {
        let delta = branches[0].length() - branches[1].length();
        if delta.abs() > i64::from(limit) {
            let j = usize::from(delta > 0);
            branches[j] = super::tune::one(&w, &branches[j], m, delta.abs(), i64::from(limit))
                .ok_or("E_BUS termination length")?;
        }
    }
    for (j, tail) in branches.into_iter().enumerate() {
        runs[offset + j].lines.extend(tail.lines);
    }
    Ok(())
}
fn commit(b: &Board, c: &Pair, m: &mut Meter, base: &[Run], proposed: [Run; 2]) -> Res<Vec<Run>> {
    let mut all = base.to_vec();
    all.extend(proposed);
    tails(b, c, m, &mut all, base.len())?;
    let mut w = replay(b, &all)?;
    let mut returns = vec![];
    for j in (1..all.len()).step_by(2) {
        let spec =
            b.d.coupled
                .iter()
                .find(|v| v.nets[0] == all[j].net)
                .ok_or("E_BUS missing pair")?;
        let pitch = spec.via_pitch_um.unwrap_or(spec.pitch);
        for i in 0..2 {
            let [a, z] = [all[j].vias[i].at, all[j + 1].vias[i].at];
            let close = |p: Pt| p.d2(a).max(p.d2(z)) <= i64::from(spec.stitch).pow(2);
            if w.holes.iter().any(|(k, v)| *k == b.d.ground && close(v.at)) {
                continue;
            }
            let mut options = Set::new();
            for origin in [a, z] {
                for dx in -2..=2 {
                    for dy in -2..=2 {
                        let p = origin.plus(Pt(dx * pitch, dy * pitch));
                        if close(p) && p != a && p != z {
                            options.insert((a.d2(p).max(z.d2(p)), p));
                        }
                    }
                }
            }
            let mut added = false;
            for (_, p) in options {
                if m.left(&b.d.ground) == 0 {
                    break;
                }
                m.spend(&b.d.ground, 1);
                let via = b.via(p, None);
                if w.drill(&b.d.ground, &via) {
                    w.insert(&Run {
                        net: b.d.ground.clone(),
                        vias: vec![via.clone()],
                        ..Run::default()
                    })?;
                    returns.push(via);
                    added = true;
                    break;
                }
            }
            require(added, "bus stitch clearance or ground budget")?;
        }
    }
    all[0].vias.extend(returns);
    pair::review(b, &all)?;
    Ok(all)
}

// Rank legal ribbon placements by the number of terminals which would
// lose all or almost all interstitial captures. Count each pin once.
// The estimate only orders candidates; the exact reservation and DRC below
// use the actual process, masks, holes, clearances and both outside faces.
fn exposure(
    b: &Board,
    all: &[Run],
    pitch: i32,
    matching: bool,
) -> (usize, usize, usize, usize, i64) {
    let mut hits = [0; 3];
    let half = pitch / 2;
    let v = b.via(Pt(0, 0), None);
    let protected = all.iter().skip(1).map(|r| &r.net).collect::<Set<_>>();
    let strokes = all
        .iter()
        .flat_map(|r| {
            r.lines
                .iter()
                .map(|&(a, z, _)| Shape::stroke(a, z, b.d.line))
        })
        .collect::<Vec<_>>();
    let taps = all.iter().flat_map(|r| r.vias.iter()).collect::<Vec<_>>();
    let mut known = Map::new();
    let mut choices = Map::new();
    let mut owner = Map::new();
    for (i, pin) in b.pins.iter().enumerate() {
        if !pin.array || pin.net.is_empty() || protected.contains(&pin.net) {
            continue;
        }
        let mut left = 0;
        for dx in [-half, half] {
            for dy in [-half, half] {
                let p = pin.at.plus(Pt(dx, dy));
                let clear = known.entry(p).or_insert_with(|| {
                    let land = Shape::circle(p, v.anti);
                    !strokes.iter().any(|&s| s.touches(land))
                        && !taps.iter().any(|t| {
                            t.at.d2(p) < i64::from((v.anti + t.anti) / 2 + b.proc.min_line).pow(2)
                        })
                });
                if *clear {
                    left += 1;
                    if matching {
                        choices.entry(i).or_insert_with(Vec::new).push(p);
                    }
                }
            }
        }
        if left < 3 {
            hits[left] += 1;
        }
    }
    for &i in choices.keys() {
        assign(i, &choices, &mut owner, &mut Set::new());
    }
    (
        if matching {
            choices.len() + hits[0] - owner.len()
        } else {
            0
        },
        hits[0],
        hits[1],
        hits[2],
        all.iter().map(Run::length).sum(),
    )
}
pub(super) fn search(
    b: &Board,
    base: &[Run],
    c: &Pair,
    m: &mut Meter,
    policy: &str,
) -> Res<(Option<Vec<Run>>, String)> {
    let count = b.nets[&c.nets[0]].len();
    require(
        c.transitions == Some(2)
            && c.via_pitch_um.is_some()
            && (2..=3).contains(&count)
            && c.nets.iter().all(|k| b.nets[k].len() == count),
        "bus requires two fixed terminals, via pitch and two transitions",
    )?;
    let pins: Map<_, _> = b.pins.iter().map(|p| (&p.id, p)).collect();
    let ends = c.pins.each_ref().map(|p| p.each_ref().map(|id| pins[id]));
    require(
        ends.iter().flatten().all(|p| p.l == 1),
        "bus requires top endpoints",
    )?;
    let f = Frame::new(ends[0][0].at, ends[1][0].at);
    let mut base = base.to_vec();
    base[0].vias.clear();
    let w = replay(b, &base)?;
    let [a, z] = ends.map(|v| launch(&w, c, f, v.map(|p| p.at), m));
    let mut reason = if a.is_empty() || z.is_empty() {
        "capture clearance"
    } else {
        "pitch, polarity or skew"
    }
    .to_string();
    let mut corners = vec![];
    for p in a {
        for q in &z {
            for sign in [-1, 1] {
                let a = p.via[0].1 - p.via[1].1;
                let z = q.via[0].1 - q.via[1].1;
                if (a != 0 && a.signum() != sign) || (z != 0 && z.signum() != sign) {
                    continue;
                }
                let y = (p.mid().1 + q.mid().1) / 2;
                let distance = (p.mid().1 - q.mid().1).abs();
                corners.push((distance, p, *q, y, sign));
            }
        }
    }
    corners.sort_by_key(|x| x.0);
    let pitch = c.via_pitch_um.unwrap_or(c.pitch);
    let mut trials = 0;
    let mut best = None;
    let mut viable = 0;
    let matching = policy == "matching";
    let mut best_key = (usize::MAX, usize::MAX, usize::MAX, usize::MAX, i64::MAX);
    'style: for folded in [false, true] {
        for step in 0..=12 {
            for &(_, p, z, y, sign) in &corners {
                let centers = match step {
                    0 => vec![y],
                    1 => vec![p.mid().1, z.mid().1],
                    k => vec![y + k * pitch / 2, y - k * pitch / 2],
                };
                for center in centers {
                    for lead in [
                        [0, 0],
                        [pitch, pitch],
                        [0, pitch],
                        [pitch, 0],
                        [pitch * 2, pitch * 2],
                        [-pitch, -pitch],
                        [-pitch, 0],
                        [0, -pitch],
                        [-pitch * 2, -pitch * 2],
                    ] {
                        if (lead[0] < 0 || lead[1] < 0) != folded {
                            continue;
                        }
                        if !charge(c, m) {
                            reason = "pair budget".into();
                            break 'style;
                        }
                        if best.is_some() {
                            trials += 1;
                            if trials
                                > if m.cluster && matching {
                                    4500
                                } else if matching {
                                    2200
                                } else {
                                    768
                                }
                            {
                                break 'style;
                            }
                        }
                        let lane = Lane {
                            side: [p, z],
                            frame: f,
                            y: center,
                            sign,
                            lead,
                        };
                        let Some(r) = lane.pair(b, c) else { continue };
                        if !r.iter().all(|r| {
                            r.lines
                                .iter()
                                .all(|&(a, z, l)| w.clear(&r.net, Shape::stroke(a, z, b.d.line), l))
                        }) {
                            continue;
                        }
                        match commit(b, c, m, &base, r) {
                            Ok(result) => {
                                if policy == "first" {
                                    return Ok((Some(result), "paired".into()));
                                }
                                viable += 1;
                                let key = exposure(b, &result, pitch, matching);
                                if key < best_key {
                                    best = Some(result);
                                    best_key = key;
                                }
                                if viable
                                    >= if m.cluster && matching {
                                        96
                                    } else if matching {
                                        32
                                    } else {
                                        8
                                    }
                                    || (key.0 == 0 && key.1 == 0 && key.2 == 0)
                                {
                                    break 'style;
                                }
                            }
                            Err(e) => reason = e,
                        }
                    }
                }
            }
        }
    }
    if best.is_some() {
        return Ok((best, "paired".into()));
    }
    if c.nets.iter().any(|k| m.left(k) == 0) {
        reason = "pair budget".into();
    }
    Ok((None, reason))
}
