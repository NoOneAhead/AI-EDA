//! Fold an alternating launch back towards the free side of its row.
//! Each primary sees one via at each end of its rear-face detour.
//! The two extra contacts use opposite sides of the row on the launch face.
use super::*;

fn add(r: &mut Run, f: &Ribbon, l: usize, path: &[(i32, i32)]) {
    for w in path.windows(2) {
        if w[0] != w[1] {
            let point = |(x, y)| f.point(y, x);
            r.lines.push((point(w[0]), point(w[1]), l));
        }
    }
}

#[derive(Clone, Copy)]
// Preserve through-pad behavior first. Where the remote contacts cannot
// stay on the trunk, release to pitch early and route physical taps instead.
enum Landing {
    Through,
    AtCenter,
    Before,
    Offset,
}

struct Launch<'a> {
    frame: Frame<'a>,
    sides: [usize; 2],
    spread: i32,
    back: i32,
    front: i32,
    clear: i32,
    face_lead: i32,
    tip: i32,
    guard: i32,
    stitch: i32,
}

impl<'a> Launch<'a> {
    fn new(b: &'a Board, c: &'a Pair, f: Ribbon) -> Res<Self> {
        require(
            c.transitions == Some(2)
                && c.max_stub_um.is_some()
                && f.shift == 0
                && !f.quarter
                && f.face[0] == f.face[1]
                && c.pitch % 2 == 0,
            "fold geometry",
        )?;
        let spread = c.via_pitch_um.ok_or("E_PAIR fold via pitch")? / 2;
        let ends = c.ends(b)?;
        let mut sides = [0; 2];
        let flank = f.flank[0];
        let half = |pt: Pt| proj(pt, f.u).abs() / 2;
        let mut tip = 0;
        let mut mask = 0;
        for (j, index) in sides.iter_mut().enumerate() {
            let sign = 1 - 2 * j as i32;
            let id = b.nets[&c.nets[j]]
                .iter()
                .copied()
                .find(|&i| {
                    let p = &b.pins[i];
                    p.l == f.face[0]
                        && p.at == f.point(0, -3 * sign * flank)
                        && p.id != c.pins[1][j]
                })
                .ok_or("E_PAIR no alternating tap")?;
            *index = id;
            for p in [ends[0][j], &b.pins[id]] {
                let pad = p.land.as_ref().ok_or("E_PAIR missing launch land")?;
                tip = tip.max(half(pad.size));
                mask = mask.max(half(pad.mask));
            }
        }
        let via = b.via(f.start, None);
        let reserve = c.fold_reserve_um.unwrap_or(0);
        let guard = b.d.gap + b.d.line / 2 + reserve;
        let face_lead = tip + guard;
        let clear = ((via.land + b.d.line) / 2 + b.d.gap).max((via.anti + b.d.line) / 2)
            + 2 * b.proc.etch
            + reserve;
        let stitch =
            ((via.land + via.anti) / 2 + b.proc.min_line).max(via.land + b.d.gap) + 2 * b.proc.etch;
        let diagonal = (2.0_f64.sqrt() * clear as f64).ceil() as i32;
        let height = (mask + via.land / 2 + b.proc.mask_bridge).max(tip + via.land / 2 + b.d.gap)
            + 2 * b.proc.etch;
        let back = height.max(tip + diagonal - (3 * flank - spread)) + 2 * reserve;
        let front = height.max(face_lead + clear);
        require(
            spread >= flank
                && spread + clear > 3 * flank
                && spread * 2 >= diagonal
                && back > spread - flank,
            "fold shape",
        )?;
        let far = ends[1]
            .iter()
            .filter_map(|p| p.land.as_ref())
            .map(|p| half(p.size))
            .max()
            .unwrap_or(0);
        let frame = Frame {
            b,
            c,
            path: f,
            lead: [tip, far],
            change: 2,
        };
        Ok(Self {
            frame,
            sides,
            spread,
            back,
            front,
            clear,
            face_lead,
            tip,
            guard,
            stitch,
        })
    }

    fn lane(&self) -> Option<(i32, i32, i32)> {
        let Frame { b, c, path: f, .. } = &self.frame;
        let mut lands = [None; 2];
        for (j, v) in lands.iter_mut().enumerate() {
            *v = b.nets[&c.nets[j]]
                .iter()
                .map(|&i| &b.pins[i])
                .filter_map(|p| {
                    let delta = p.at.minus(f.start);
                    let x = proj(delta, f.n) * (1 - 2 * j as i32);
                    let y = proj(delta, f.u);
                    if y <= self.front || y >= f.span || p.l != f.face[0] || x < self.clear {
                        return None;
                    }
                    let pad = p.land.as_ref()?;
                    Some((y, x, proj(pad.size, f.u).abs() / 2))
                })
                .min();
        }
        let (a, z) = (lands[0]?, lands[1]?);
        (a.0 == z.0 && a.1 == z.1).then_some((a.0, a.1, a.2.max(z.2)))
    }
    fn shield(&self, g: &mut Run, head: i32, tail: i32, front: i32, phase: i32) -> Res<()> {
        let Frame { b, path: f, .. } = &self.frame;
        let layer = if f.face[0] == 1 { b.n() - 1 } else { 2 };
        require(b.n() >= 4, "fold reference layer")?;
        if let Some(net) = b.d.planes.get(&layer) {
            // Both stitching vias have already been added. Preserve the
            // subsequent full geometry and return path checks.
            return require(*net == b.d.ground, "fold reference layer");
        }
        let outer = if f.face[0] == 1 { b.n() - 2 } else { 0 };
        let width = (8 * b.d.dielectric[outer]).max(self.clear + 2 * b.d.line);
        let radius = self.spread + width;
        let col = self.spread + self.clear;
        let step = (b.d.line - 2 * b.proc.etch) * 3 / 4;
        require(step > 0 && radius <= step * 100, "fold guard budget")?;
        let span = (2 * radius + step - 1) / step;
        for i in 0..=span {
            let x = i * 2 * radius / span - radius;
            let (a, z) = if x.abs() >= col {
                (head, tail)
            } else {
                (-self.back + self.clear, front - self.clear)
            };
            require(z > a, "fold shield span")?;
            g.lines
                .push((f.point(a, x + phase), f.point(z, x + phase), layer));
        }
        for y in [head, tail] {
            g.lines.push((
                f.point(y, phase - radius),
                f.point(y, phase + radius),
                layer,
            ));
        }
        Ok(())
    }
    fn candidate(
        &self,
        base: &[Run],
        moves: &[(i32, i32)],
        front_pole: usize,
        mode: Landing,
        landing: (i32, i32, i32),
    ) -> Res<Vec<Run>> {
        let Frame { b, c, path: f, .. } = &self.frame;
        let (face, other) = (f.face[0], b.n() + 1 - f.face[0]);
        let (s, d, h, a) = (self.spread, self.back, self.clear, self.front);
        let (tap, x, extent) = landing;
        // When a tap is close to the second via pair, displace both rows
        // together. The first and last shoulders have opposite imbalances.
        let (a, phase) = if matches!(mode, Landing::Offset) {
            let shift = (x - s)
                .min(s - f.flank[0])
                .min(h - 1)
                .min(s + h - 3 * f.flank[0]);
            require(shift > 0, "fold shift")?;
            let r = (h.pow(2) - shift.pow(2)) as f64;
            (
                self.face_lead + r.sqrt().ceil() as i32,
                (front_pole as i32 * 2 - 1) * shift,
            )
        } else {
            (a, 0)
        };
        require(tap > a + (x - s).abs() + phase.abs(), "fold landing depth")?;
        let stitch_y = tap.min(a + self.stitch);
        // A reserved escape normally turns at the terminal. With edge exit
        // enabled the extra straight segment avoids a narrow wedge at the
        // land corner. Both policies keep an explicit vertex on the pin.
        let release = if c.fold_reserve_um.is_some() {
            if c.fold_exit_at_edge == Some(true) {
                tap + extent
            } else {
                tap
            }
        } else {
            match mode {
                Landing::Through | Landing::Offset => (stitch_y + h).max(tap + extent),
                Landing::AtCenter => (stitch_y + h).max(tap),
                Landing::Before => {
                    let early = stitch_y + h;
                    require(
                        early + x - c.pitch / 2 < tap - extent,
                        "fold tap separation",
                    )?;
                    early
                }
            }
        };
        let mut runs = [Run::default(), Run::default()];
        for (j, r) in runs.iter_mut().enumerate() {
            let sign = 1 - 2 * j as i32;
            let flank = f.flank[0];
            let z = f.flank[1];
            let near = s + sign * phase;
            let opposite = s - sign * phase;
            require(near >= flank && d > near - flank, "fold breakout")?;
            let offset = c.pitch / 2;
            let point = |x: i32, y: i32| f.point(y, x * sign);
            r.net = c.nets[j].clone();
            r.vias.push(b.via(point(near, -d), None));
            r.vias.push(b.via(point(near, a), None));
            if c.fold_reserve_um.is_some() {
                let inset = near - offset;
                require(
                    inset > 0 && inset <= h && a + d > 2 * inset,
                    "fold paired span",
                )?;
                add(
                    r,
                    f,
                    other,
                    &[
                        (near * sign, -d),
                        (offset * sign, -d + inset),
                        (offset * sign, a - inset),
                        (near * sign, a),
                    ],
                );
            } else {
                r.lines.push((point(near, -d), point(near, a), other));
            }
            let insert = |r: &mut Run, path: &[(i32, i32)]| {
                let v: Vec<_> = path.iter().map(|&(x, y)| (x * sign, y)).collect();
                add(r, f, face, &v);
            };
            insert(r, &[(flank, 0), (flank, -d + near - flank), (near, -d)]);
            if j == front_pole {
                let u = self.face_lead;
                let clip = if c.fold_reserve_um.is_some() {
                    (flank * 3 / 4).min(u)
                } else {
                    0
                };
                let cut = if phase == 0 { clip } else { flank.min(u) };
                insert(
                    r,
                    &[
                        (flank, 0),
                        (flank, u - clip),
                        (flank - clip, u),
                        (-3 * flank + cut, u),
                        (-3 * flank, u - cut),
                        (-3 * flank, 0),
                    ],
                );
            } else {
                let k = (h as f64 * (2.0_f64.sqrt() - 1.)).ceil() as i32;
                let v = opposite + h - 3 * flank;
                let tip = self.tip + 2 * c.fold_reserve_um.unwrap_or(0);
                require(v >= 0 && tip + v < d + k, "fold reach")?;
                insert(
                    r,
                    &[
                        (-3 * flank, 0),
                        (-3 * flank, -tip),
                        (-opposite - h, -tip - v),
                        (-opposite - h, -d - k),
                        (-opposite - k, -d - h),
                        (near - h, -d - h),
                        (near, -d),
                    ],
                );
            }
            let mut line = vec![(near, a), (x, a + (x - near).abs())];
            if release > tap {
                line.push((x, tap));
            }
            line.extend([(x, release), (offset, release + x - offset)]);
            let mut lane = offset;
            for &(station, dy) in moves {
                let shift = dy * sign;
                let y = station - shift.signum() * offset;
                require(y > line.last().unwrap().1, "fold behind landing")?;
                line.push((lane, y));
                lane += shift;
                line.push((lane, y));
            }
            let leave = if c.fold_reserve_um.is_some() {
                f.span
            } else {
                f.span - self.frame.lead[1]
            };
            require(
                lane == offset && line.last().unwrap().1 < leave - (z - offset).abs(),
                "fold destination",
            )?;
            line.extend([
                (offset, leave - (z - offset).abs()),
                (z, leave),
                (z, f.span),
            ]);
            insert(r, &line);
            attach(b, c, j, r, &Set::from([self.sides[j]]))?;
            rail(b, c, r, j)?;
        }
        let mut all = base.to_vec();
        let ground = all
            .iter_mut()
            .find(|r| r.net == b.d.ground)
            .ok_or("E_PAIR no routed ground")?;
        ground
            .vias
            .push(b.via(f.point(-d - h - self.stitch, 0), None));
        ground.vias.push(b.via(f.point(stitch_y, 0), None));
        self.shield(ground, -d - h - self.stitch, stitch_y, a, phase)?;
        all.extend(runs);
        review(b, &all)?;
        route::replay(b, &all)?;
        Ok(all)
    }
}

pub(super) fn solve(
    b: &Board,
    c: &Pair,
    f: Ribbon,
    base: &[Run],
    budget: usize,
    spent: &mut usize,
) -> Res<Vec<Run>> {
    let launch = Launch::new(b, c, f)?;
    let tap = launch.lane().ok_or("E_PAIR no opposed landing")?;
    // One candidate contributes one refusal. Coalesce coordinates and
    // measured lengths into categories; distinct constraint types survive.
    let start = *spent;
    let mut rejected = Map::<String, usize>::new();
    let report = |total: usize, counts: Map<String, usize>| {
        debug_assert_eq!(total - start, counts.values().sum::<usize>());
        let labels: Vec<_> = counts
            .into_iter()
            .map(|(cause, n)| format!("{cause} x{n}"))
            .collect();
        format!("fold {} [{}]", total - start, labels.join(", "))
    };
    let mut candidates = launch.frame.candidates();
    let f = &launch.frame.path;
    let guard = c.pitch / 2 + launch.guard;
    for p in &b.pins {
        if candidates.len() >= 256 {
            break;
        }
        if c.nets.contains(&p.net) {
            continue;
        }
        let Some(land) = &p.land else { continue };
        let delta = p.at.minus(f.start);
        let station = proj(delta, f.u);
        let side = proj(delta, f.n);
        let x = proj(land.size, f.n).abs() / 2 + guard;
        let y = proj(land.size, f.u).abs() / 2 + guard;
        if station <= y || station >= f.span - y || side.abs() > x {
            continue;
        }
        for margin in [b.d.grid / 4, b.d.grid, 2 * b.d.grid] {
            for h in [side + x + margin, side - x - margin] {
                candidates.push(vec![(station - y - margin, h), (station + y + margin, -h)]);
            }
        }
    }
    for mode in [
        Landing::Through,
        Landing::AtCenter,
        Landing::Before,
        Landing::Offset,
    ] {
        if c.fold_reserve_um.is_some() && !matches!(mode, Landing::AtCenter) {
            continue;
        }
        for moves in &candidates {
            for pole in [0, 1] {
                if *spent >= budget {
                    return Err(report(*spent, rejected));
                }
                *spent += 1;
                match launch.candidate(base, moves, pole, mode, tap) {
                    Ok(r) => return Ok(r),
                    Err(e) => {
                        let kind = if e.starts_with("E_HDI spacing ") {
                            "copper spacing"
                        } else if e.starts_with("E_HDI via conflict ") {
                            "via conflict"
                        } else if e.ends_with("um exceeds budget") && e.contains(" stub ") {
                            "stub length"
                        } else {
                            e.strip_prefix("E_HDI ")
                                .or_else(|| e.strip_prefix("E_PAIR "))
                                .unwrap_or(&e)
                        };
                        *rejected.entry(kind.to_owned()).or_default() += 1;
                    }
                }
            }
        }
    }
    Err(report(*spent, rejected))
}
