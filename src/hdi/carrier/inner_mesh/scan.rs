//! Integer row sweep. Each forbidden box spans at least one entire pitch
//! on both axes, so a lattice edge cannot cross it with both ends marked free.
use super::*;

struct Block {
    lo: Pt,
    hi: Pt,
    owner: Option<Pt>,
}
impl Block {
    fn hits(&self, a: Pt, z: Pt) -> bool {
        self.lo.0 <= a.0.max(z.0)
            && self.hi.0 >= a.0.min(z.0)
            && self.lo.1 <= a.1.max(z.1)
            && self.hi.1 >= a.1.min(z.1)
    }
}
pub(super) struct Field {
    inset: i32,
    size: Pt,
    pub pitch: i32,
    blocks: Vec<Block>,
    seeds: Vec<(Pt, i32)>,
}
impl Field {
    fn put(&mut self, a: Pt, z: Pt, pad: i32, owner: Option<Pt>) -> Res<()> {
        require(
            self.blocks.len() < 4096 && pad * 2 >= self.pitch,
            "inner mesh obstacle limit or span",
        )?;
        self.blocks.push(Block {
            lo: Pt(a.0.min(z.0) - pad, a.1.min(z.1) - pad),
            hi: Pt(a.0.max(z.0) + pad, a.1.max(z.1) + pad),
            owner,
        });
        Ok(())
    }
    pub fn new(b: &Board, runs: &[Run], layer: usize) -> Res<Self> {
        Self::for_width(b, runs, layer, b.width(&b.d.ground))
    }
    pub fn for_width(b: &Board, runs: &[Run], layer: usize, w: i32) -> Res<Self> {
        let net = &b.d.ground;
        let gap = b.d.gap;
        let extra = 2 * b.proc.etch;
        let pitch =
            b.d.rules
                .ground_pour_pitch_um
                .unwrap_or(w + gap + extra + 2);
        let mut f = Self {
            inset: b.d.rules.copper_edge() + w / 2,
            size: b.d.size,
            pitch,
            blocks: vec![],
            seeds: vec![],
        };
        let margin = w / 2 + gap + extra;
        for &(p, dia) in &b.holes {
            f.put(
                p,
                p,
                (dia + w + 1) / 2 + b.d.rules.npth_clearance() + extra + DRILL_ALLOWANCE,
                None,
            )?;
        }
        for (_, rect) in &b.routing_keepout {
            f.put(rect.lo, rect.hi, margin, None)?;
        }
        for &(l, at, size) in &b.d.rules.exclusion {
            if l == layer {
                let block = Shape::rect(at, size);
                f.put(block.lo, block.hi, margin, None)?;
            }
        }
        for (k, v) in b.barrels(runs) {
            let radius = w / 2 + extra + hole_reserve(v, gap, b.proc.hole_gap);
            f.put(v.at, v.at, radius, Some(v.at))?;
            if k == net.as_str() && !b.fixed_barrels().iter().any(|(_, p)| p.at == v.at) {
                f.seeds.push((v.at, radius));
            }
        }
        for run in runs {
            for (i, &(a, z, l)) in run.lines.iter().enumerate() {
                if l != layer {
                    continue;
                }
                require(
                    &run.net != net,
                    "inner mesh would change existing return channel",
                )?;
                let pad = margin + b.trace_width(run, i) / 2;
                let Pt(dx, dy) = z.minus(a);
                let count = if dx != 0 && dy != 0 {
                    (dx.abs() + pitch - 1) / pitch
                } else {
                    1
                };
                // Exact integer interpolation of an octilinear centreline.
                let part = |n: i32| {
                    let scale =
                        |v: i32| (i64::from(n) * i64::from(v)).div_euclid(i64::from(count)) as i32;
                    a.plus(Pt(scale(dx), scale(dy)))
                };
                for j in 0..count {
                    f.put(part(j), part(j + 1), pad, None)?;
                }
            }
        }
        require(
            (2..=256).contains(&f.seeds.len()) && pitch > 0,
            "inner mesh via scope",
        )?;
        require(
            (i64::from(f.size.0 / pitch) + 1) * (i64::from(f.size.1 / pitch) + 1) <= 160000,
            "inner mesh grid budget",
        )?;
        Ok(f)
    }

    fn inside(&self, p: Pt) -> bool {
        self.inset <= p.0
            && p.0 <= self.size.0 - self.inset
            && self.inset <= p.1
            && p.1 <= self.size.1 - self.inset
    }
    fn reachable(&self, a: Pt, z: Pt) -> bool {
        self.inside(a)
            && self.inside(z)
            && self
                .blocks
                .iter()
                .all(|r| r.owner == Some(a) || !r.hits(a, z))
    }
    pub fn origins(&self) -> Vec<Pt> {
        let mut order: Vec<_> = self
            .seeds
            .iter()
            .map(|&(p, r)| {
                let t = (r / self.pitch + 1) * self.pitch;
                let open = [Pt(t, 0), Pt(0, t), Pt(-t, 0), Pt(0, -t)]
                    .into_iter()
                    .filter(|&q| self.reachable(p, p.plus(q)))
                    .count();
                (4 - open, p)
            })
            .collect();
        order.sort_unstable();
        order.into_iter().take(OFFSETS).map(|(_, p)| p).collect()
    }

    fn base(&self, seed: Pt) -> Pt {
        let align = |v: i32| self.inset + (v - self.inset).rem_euclid(self.pitch);
        Pt(align(seed.0), align(seed.1))
    }

    // Sibling module keeps the same inflated foreign obstacles. Only
    // routed ground barrels can become anchors of a continuous pour.
    pub(super) fn pour_rows(mut self) -> Option<Vec<Vec<Span>>> {
        let roots: Set<_> = self.seeds.iter().map(|v| v.0).collect();
        self.blocks
            .retain(|r| !r.owner.is_some_and(|a| roots.contains(&a)));
        self.rows(Pt(self.inset, self.inset))
    }

    fn rows(&self, base: Pt) -> Option<Vec<Vec<Span>>> {
        let s = self.pitch;
        let right = self.size.0 - self.inset;
        let mut rows = vec![];
        let mut total = 0;
        for y in (base.1..=self.size.1 - self.inset).step_by(s as usize) {
            let mut blocked = vec![];
            for rect in &self.blocks {
                if y < rect.lo.1 || y > rect.hi.1 {
                    continue;
                }
                let l = rect.lo.0 + (base.0 - rect.lo.0).rem_euclid(s);
                let h = rect.hi.0 - (rect.hi.0 - base.0).rem_euclid(s);
                if l <= right && h >= base.0 {
                    blocked.push((l, h));
                }
            }
            let end = right - (right - base.0).rem_euclid(s) + s;
            blocked.sort_unstable();
            blocked.push((end, end));
            let mut spans = vec![];
            let mut x = base.0;
            for (a, z) in blocked {
                if x < a - s {
                    spans.push(Span { x, stop: a - s, y });
                    total += 1;
                    if total > 4096 {
                        return None;
                    }
                }
                x = x.max(z + s);
            }
            rows.push(spans);
        }
        Some(rows)
    }

    pub fn plan(&self, seed: Pt) -> Option<Plan> {
        self.plan_with_stride(seed, STRIDE)
    }

    pub fn plan_with_stride(&self, seed: Pt, stride: i32) -> Option<Plan> {
        let s = self.pitch;
        let base = self.base(seed);
        let rows = self.rows(base)?;
        let mut entries = vec![];
        // Reach exactly one existing row from each usable ground barrel.
        for &(a, r) in &self.seeds {
            for row in &rows {
                let Some(band) = row.iter().find(|p| p.x <= a.0 && a.0 <= p.stop) else {
                    continue;
                };
                let length = (a.1 - band.y).abs();
                if length <= r || length > r + 2 * s {
                    continue;
                }
                let z = Pt(a.0, band.y);
                if self.reachable(a, z)
                    && rows.iter().flatten().all(|other| {
                        other == band
                            || other.y <= a.1.min(z.1) - s
                            || other.y >= a.1.max(z.1) + s
                            || a.0 <= other.x - s
                            || a.0 >= other.stop + s
                    })
                {
                    entries.push((length, a, *band));
                }
            }
        }
        entries.sort_unstable();
        let mut roots = Set::new();
        let mut columns: Vec<(i32, i32, i32)> = vec![];
        let mut links: Vec<Edge> = vec![];
        let mut split = Map::<Span, Set<i32>>::new();
        let separate = |x: i32, lo: i32, hi: i32, cols: &[(i32, i32, i32)]| {
            cols.iter()
                .all(|&(v, a, z)| (x - v).abs() >= s || z <= lo - s || a >= hi + s)
        };
        for (_, a, span) in entries {
            let (lo, hi) = (a.1.min(span.y), a.1.max(span.y));
            if !roots.contains(&a) && separate(a.0, lo, hi, &columns) {
                roots.insert(a);
                columns.push((a.0, lo, hi));
                split.entry(span).or_default().insert(a.0);
                links.push((a, Pt(a.0, span.y)));
            }
        }
        if roots.len() < 2 {
            return None;
        }
        let period = stride * s;
        for pair in rows.windows(2) {
            let (mut i, mut j) = (0, 0);
            while let (Some(&a), Some(&b)) = (pair[0].get(i), pair[1].get(j)) {
                let (start, end) = (a.x.max(b.x), a.stop.min(b.stop));
                let first = start + (base.0 - start).rem_euclid(period);
                let allowed = |&x: &i32| separate(x, a.y, b.y, &columns);
                let mut xs: Vec<_> = (first..=end)
                    .step_by(period as usize)
                    .filter(allowed)
                    .collect();
                if stride > STRIDE && start <= end {
                    xs.extend([start, end].into_iter().filter(allowed));
                    xs.sort_unstable();
                    xs.dedup();
                }
                if xs.is_empty() {
                    xs.extend(
                        (start..=end)
                            .step_by(s as usize)
                            .filter(allowed)
                            .min_by_key(|x| (2 * x - start - end).abs()),
                    );
                }
                for x in xs {
                    links.push((Pt(x, a.y), Pt(x, b.y)));
                    split.entry(a).or_default().insert(x);
                    split.entry(b).or_default().insert(x);
                }
                if links.len() > 2 * SEGMENTS {
                    return None;
                }
                if a.stop <= b.stop {
                    i += 1;
                }
                if b.stop <= a.stop {
                    j += 1;
                }
            }
        }
        for (band, cuts) in split {
            links.extend(
                cuts.iter()
                    .zip(cuts.iter().skip(1))
                    .map(|(&a, &z)| (Pt(a, band.y), Pt(z, band.y))),
            );
        }
        graph::bound(links, roots)
    }
}

#[derive(Clone, Copy, Eq, PartialEq, Ord, PartialOrd)]
pub(super) struct Span {
    pub x: i32,
    pub stop: i32,
    pub y: i32,
}
