//! Deterministic, bounded placement. A part's reference moves on the grid.
//! Actual SMT pads retain their exact offsets from the reference.
use crate::{footprint::geometry, model::*};

pub(crate) mod feedback;
mod graph;
mod repair;
#[cfg(test)]
mod tests;

pub type Wire<'a> = (Option<String>, Vec<&'a str>, usize);
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Placement {
    Fixed(Pt),
    Near(String, i32),
    Auto(Option<(Pt, Pt)>, bool),
}

struct Layout<'a> {
    board: &'a mut Board,
    bodies: Vec<(Shape, String)>,
    budget: usize,
    nearby: Option<(Vec<usize>, Vec<usize>)>,

    diversify: bool,
    targets: std::collections::BTreeMap<String, Pt>,
    hints: std::collections::BTreeMap<String, Pt>,
    guided: bool,
    pair_guide: bool,
    demand: Option<graph::Demand>,
}
pub(crate) fn validate(pads: &[Pad], r: &Rules) -> Res<()> {
    for (i, pad) in pads.iter().enumerate() {
        if !pad.shape().touches(Shape::circle(pad.entry(r.grid), 0)) {
            return Err(format!(
                "E_GRID {} has no grid point inside pad, use finer grid",
                pad.id
            ));
        }
        if let Some(other) = pads[..i].iter().find(|o| {
            let a = o.shape();
            let b = pad.shape();
            let edge = !pad.net.is_empty()
                && pad.net == o.net
                && a.radius == 0
                && b.radius == 0
                && a.touches(b)
                && (a.lo.0 == b.hi.0 || b.lo.0 == a.hi.0 || a.lo.1 == b.hi.1 || b.lo.1 == a.hi.1);
            !edge && a.too_close(b, r.gap)
        }) {
            return Err(format!("E_GAP {} and {} in footprint", pad.id, other.id));
        }
    }
    Ok(())
}
// Only declared, co-net rectangular land fragments may share an edge.
fn validate_bound(p: &Part, pads: &[Pad], rules: &Rules, wiring: &[Wire<'_>]) -> Res<()> {
    if !p.pattern.as_ref().is_some_and(|m| m.explicit_lands()) {
        return validate(pads, rules);
    }
    let mut bound = pads.to_vec();
    for a in &mut bound {
        if let Some((Some(k), _, _)) = wiring.iter().find(|v| v.1.contains(&a.id.as_str())) {
            a.net = k.clone()
        }
    }
    validate(&bound, rules)
}
impl Layout<'_> {
    fn body_conflict(&self, layer: Layer, courtyard: Shape, i: usize) -> bool {
        let b = &self.board;
        let s = self.bodies[i].0;
        let p = &b.parts[i];
        let other = if p.kind.starts_with("HDR") || p.pattern.as_ref().is_some_and(|v| v.drilled())
        {
            ALL
        } else {
            p.face
        };
        overlaps(layer, other)
            && (courtyard.touches(s)
                || courtyard
                    .too_close(s, b.mech.margin.max(if b.rules.optimize { 900 } else { 0 })))
    }
    fn fits(&self, pads: &[Pad], body: Shape, at: Pt) -> Result<(), &'static str> {
        let b = &self.board;
        let courtyard = body.shifted(at);
        let layer = pads[0].layers();
        if !b.mech.clear(courtyard, b.mech.margin, true)
            || b.mech.exclusions.iter().any(|(s, k)| {
                (layer == ALL || if layer == 1 { *k == 1 } else { *k == 2 })
                    && courtyard.touches(*s)
            })
        {
            return Err("E_MECHANICAL");
        }
        if !courtyard.inside(b.size, 0) {
            return Err("E_EDGE");
        }
        if b.constraints.blocked(courtyard, true) {
            return Err("E_KEEP_PLACE");
        }
        let collides = |i: usize| self.body_conflict(layer, courtyard, i);
        if match &self.nearby {
            Some((ids, _)) => ids.iter().copied().any(collides),
            None => (0..self.bodies.len()).any(collides),
        } {
            return Err("E_OVERLAP");
        }
        for p in pads {
            let shape = p.shape().shifted(at);
            if !shape.inside(b.size, b.rules.edge) || !b.mech.clear(shape, b.rules.edge, false) {
                return Err("E_EDGE");
            }
            let too_close = |i: usize| {
                let other = &b.pads[i];
                overlaps(layer, other.layers()) && shape.too_close(other.shape(), b.rules.gap)
            };
            if match &self.nearby {
                Some((_, ids)) => ids.iter().copied().any(too_close),
                None => (0..b.pads.len()).any(too_close),
            } {
                return Err("E_GAP");
            }
        }
        Ok(())
    }
    fn auto(
        &mut self,
        p: &mut Part,
        area: Option<(Pt, Pt)>,
        free: bool,
        wiring: &[Wire<'_>],
    ) -> Res<Pt> {
        let (lo, hi) = area.unwrap_or((Pt(0, 0), self.board.size));
        if lo.0 >= hi.0 || lo.1 >= hi.1 || hi.0 > self.board.size.0 || hi.1 > self.board.size.1 {
            return Err(format!("E_AREA invalid bounds for {}", p.id));
        }
        let g = self.board.rules.grid;
        let mut options = vec![];
        let graph = self.demand.is_some();
        let active = self.guided && self.diversify && free && !graph;
        let v = self.board.variant % 4;
        let guide = if active {
            let Pt(w, h) = hi.minus(lo);
            let shift = [Pt(0, 0), Pt(w / 16, 0), Pt(0, h / 16), Pt(-w / 16, -h / 16)][v as usize];
            // A bounded two-by-two placement sweep towards the common far end
            // of a constrained pair. The shorter axis follows the target quadrant.
            let common = wiring.iter().find_map(|(net, pins, _)| {
                if !self.pair_guide || pins.len() != 2 {
                    return None;
                }
                let mate = self.board.constraints.partner(net.as_ref()?)?.0;
                let other = &wiring.iter().find(|w| w.0.as_deref() == Some(mate))?.1;
                let owners = |terms: &[&str]| {
                    terms
                        .iter()
                        .filter_map(|id| id.split_once('.').map(|x| x.0.to_owned()))
                        .collect::<std::collections::BTreeSet<_>>()
                };
                let pair = owners(pins);
                if pair.len() != 2 || !pair.contains(&p.id) || pair != owners(other) {
                    return None;
                }
                self.hints.get(pair.iter().find(|s| **s != p.id)?).copied()
            });
            let shift = if let Some(target) = common {
                let delta = target.minus(Pt((hi.0 + lo.0) / 2, (hi.1 + lo.1) / 2));
                let direction = |d: i32| if d < 0 { -1 } else { 1 };
                let (advance, side) = [(2, 0), (1, 0), (1, 1), (2, 1)][v as usize];
                let (x, y) = if delta.0.abs() >= delta.1.abs() {
                    (advance, side)
                } else {
                    (side, advance)
                };
                Pt(
                    direction(delta.0) * x * w / 16,
                    direction(delta.1) * y * h / 16,
                )
            } else {
                shift
            };
            Some(Pt((lo.0 + hi.0) / 2, (lo.1 + hi.1) / 2).plus(shift))
        } else {
            None
        };
        // Local reservations are preferences. Do not let distant fanout pull
        // the first IC against the edge of a regional placement window.
        let escape = self.board.rules.escape || graph;
        let r = &self.board.rules;
        let lane = 2 * (r.via + r.gap) + r.width;
        let bounds = Shape {
            lo,
            hi,
            radius: 0,
            diagonal: 0,
        };
        let blockers: Vec<_> = self
            .board
            .constraints
            .keep
            .iter()
            .filter(|(place, s)| escape && !*place && s.too_close(bounds, lane))
            .map(|(_, s)| *s)
            .collect();
        let neighbours: Vec<_> = if escape {
            self.bodies
                .iter()
                .map(|x| x.0)
                .filter(|s| s.too_close(bounds, lane))
                .collect()
        } else {
            vec![]
        };
        let mut failure = String::new();
        for rot in if free {
            vec![0, 90, 180, 270]
        } else {
            vec![p.rot]
        } {
            p.rot = rot;
            let (pads, body) = geometry(p);
            if let Err(e) = validate_bound(p, &pads, &self.board.rules, wiring) {
                failure = e;
                continue;
            }
            let mut links = Vec::new();
            let mut future = vec![];
            for (name, pins, _) in wiring {
                if name.is_none() || (escape && pins.len() > 8) {
                    continue;
                }
                for pin in &pads {
                    if !pins.contains(&pin.id.as_str()) {
                        continue;
                    }
                    let targets: Vec<_> = pins
                        .iter()
                        .filter_map(|s| self.board.pad(s).ok().map(|other| other.at))
                        .collect();
                    if active
                        && pins.len() <= 4
                        && !self
                            .board
                            .constraints
                            .class(name.as_ref().unwrap())
                            .is_some_and(|c| c.power)
                    {
                        for id in pins {
                            if let Some((owner, _)) = id.split_once('.')
                                && owner != p.id
                                && let Some(&target) = self.hints.get(owner)
                            {
                                future.push((pin.at, target))
                            }
                        }
                    }
                    if !targets.is_empty() {
                        let w = if graph {
                            graph::weight(self.board, name.as_ref().unwrap())
                        } else {
                            1
                        };
                        links.push((pin.at, targets, w))
                    } else if graph {
                        let future = pins
                            .iter()
                            .filter_map(|id| {
                                let (owner, _) = id.split_once('.')?;
                                (owner != p.id)
                                    .then(|| self.hints.get(owner).copied())
                                    .flatten()
                            })
                            .collect::<Vec<_>>();
                        if !future.is_empty() {
                            links.push((pin.at, future, 1));
                        }
                    }
                }
            }
            let mut limits = vec![];
            for (a, b, d) in &self.board.checks {
                for (pin, target) in [(a, b), (b, a)] {
                    if let Some(local) = pads.iter().find(|p| p.id == *pin)
                        && let Ok(other) = self.board.pad(target)
                    {
                        limits.push((local.at, other.at, i64::from(*d).pow(2)));
                    }
                }
            }
            let ceil = |n: i32| (n + g - 1) / g;
            let mut x0 = ceil(lo.0 - body.lo.0);
            let mut y0 = ceil(lo.1 - body.lo.1);
            let mut x1 = (hi.0 - body.hi.0).div_euclid(g);
            let mut y1 = (hi.1 - body.hi.1).div_euclid(g);
            if self.board.rules.optimize || graph {
                for &(a, z, d) in &limits {
                    let radius = (d as f64).sqrt() as i32;
                    x0 = x0.max((z.0 - a.0 - radius).div_euclid(g));
                    y0 = y0.max((z.1 - a.1 - radius).div_euclid(g));
                    x1 = x1.min((z.0 - a.0 + radius).div_euclid(g));
                    y1 = y1.min((z.1 - a.1 + radius).div_euclid(g));
                }
            }
            if x1 < x0 || y1 < y0 {
                continue;
            }
            let center = Pt((lo.0 + hi.0) / 2, (lo.1 + hi.1) / 2);
            // First search the whole region on a coarse lattice, then refine
            // around the best point. If blocked, refine the whole lattice.
            let mut step = ((x1 - x0).max(y1 - y0) / 24).max(1);
            let mut best: Option<(i64, i64, Pt)> = None;
            let (mut xa, mut xb, mut ya, mut yb) = (x0, x1, y0, y1);
            loop {
                for x in (xa..=xb).step_by(step as usize) {
                    for y in (ya..=yb).step_by(step as usize) {
                        if self.budget == 0 {
                            return Err("E_BUDGET auto placement search exhausted".into());
                        }
                        self.budget -= 1;
                        if self.budget & 1023 == 0 {
                            crate::job::checkpoint()?
                        }
                        let at = Pt(x * g, y * g);
                        if limits.iter().any(|&(a, b, d)| at.plus(a).d2(b) > d) {
                            continue;
                        }
                        let score = links
                            .iter()
                            .map(|(o, targets, w)| {
                                let from = at.plus(*o);
                                targets
                                    .iter()
                                    .map(|&t| match &self.demand {
                                        Some(d) => d.cost(from, t, *w),
                                        None => from.d2(t),
                                    })
                                    .min()
                                    .unwrap()
                            })
                            .fold(0i64, i64::saturating_add);
                        let preferred = if self.board.rules.optimize || graph {
                            limits
                                .iter()
                                .map(|(a, z, _)| at.plus(*a).d2(*z))
                                .sum::<i64>()
                                * 8
                        } else {
                            0
                        };
                        let orient = if let Some(g) = guide {
                            // Facing endpoints with known placement windows scores rotations
                            // before their counterparts are placed. Translation stays near the
                            // regional anchor. No knowledge of component families or names.
                            let reference = future
                                .iter()
                                .map(|(pin, t)| g.plus(*pin).d2(*t))
                                .sum::<i64>();
                            reference + at.d2(g)
                        } else {
                            0
                        };
                        let spread = self.targets.get(&p.id).map_or(0, |z| at.d2(*z) * 64);
                        let mut key = (
                            score.saturating_add(preferred + orient + spread),
                            at.d2(center),
                            at,
                        );
                        if escape {
                            // Non-negative additions allow pruning the costly clearance tests.
                            if best.is_some_and(|prev| prev <= key) {
                                continue;
                            }
                            let shape = body.shifted(at);
                            let crowded = neighbours
                                .iter()
                                .filter(|s| shape.too_close(**s, lane))
                                .count();
                            // A single adjacent partner does not form a bottleneck.
                            let crowded = crowded.saturating_sub(usize::from(graph));
                            let blocked = blockers.iter().any(|s| {
                                pads.iter()
                                    .any(|p| p.shape().shifted(at).too_close(*s, r.gap + r.width))
                            });
                            key.0 = key.0.saturating_add(
                                i64::from(lane).pow(2)
                                    * (4 * crowded as i64 + 512 * i64::from(blocked)),
                            );
                        }
                        if best.is_some_and(|prev| prev <= key) {
                            continue;
                        }
                        if self.fits(&pads, body, at).is_ok() {
                            best = Some(key)
                        }
                    }
                }
                if step == 1 {
                    break;
                }
                if let Some((_, _, at)) = best {
                    xa = x0.max(at.0 / g - step);
                    xb = x1.min(at.0 / g + step);
                    ya = y0.max(at.1 / g - step);
                    yb = y1.min(at.1 / g + step);
                }
                step = (step / 2).max(1);
            }
            if let Some((cost, tie, at)) = best {
                options.push((cost, tie, rot, at))
            }
        }
        if options.is_empty() {
            return Err(format!(
                "E_AUTO {} no legal placement in area with current constraints {failure}",
                p.id
            ));
        }
        options.sort_unstable();
        let rank = if self.diversify && options.len() > 1 {
            self.diversify = false;
            if self.guided || graph {
                0
            } else {
                self.board.variant as usize % 4 % options.len()
            }
        } else {
            0
        };
        let (_, _, rot, at) = options[rank];
        p.rot = rot;
        Ok(at)
    }

    fn place(&mut self, mut p: Part, pose: Placement, wiring: &[Wire<'_>]) -> Res<()> {
        let grid = self.board.rules.grid;
        let at = match pose {
            Placement::Fixed(at) => {
                if at != at.snap(grid) {
                    return Err(format!(
                        "E_GRID {} reference must align to {}mm",
                        p.id,
                        mm(grid)
                    ));
                }
                at
            }
            Placement::Near(pin, d) => {
                let refpos = self.board.pad(&pin)?.at;
                let (pads, body) = geometry(&p);
                validate_bound(&p, &pads, &self.board.rules, wiring)?;
                let target = refpos.minus(pads[0].at);
                let origin = target.snap(grid);
                let radius = d / grid + 1;
                let mut choices = vec![];
                for i in -radius..=radius {
                    for j in -radius..=radius {
                        let at = origin.plus(Pt(i * grid, j * grid));
                        let d2 = at.d2(target);
                        if d2 <= i64::from(d).pow(2) {
                            choices.push((d2, at))
                        }
                    }
                }
                choices.sort_unstable();
                let at = choices
                    .into_iter()
                    .find(|&(_, at)| self.fits(&pads, body, at).is_ok())
                    .ok_or_else(|| {
                        format!(
                            "E_NEAR no legal position for {}.1 near {pin} within {}mm",
                            p.id,
                            mm(d)
                        )
                    })?
                    .1;
                self.board.checks.push((format!("{}.1", p.id), pin, d));
                at
            }
            Placement::Auto(area, free) => {
                // Restrict exact tests to obstacles intersecting the entire
                // possible swept envelope, including pad overhang at all rotations.
                if let Some((lo, hi)) = area
                    && self.bodies.len() > 64
                {
                    let (pads, body) = geometry(&p);
                    let radius = pads
                        .iter()
                        .map(|p| p.at.taxicab(Pt(0, 0)) + p.size.0 + p.size.1)
                        .max()
                        .unwrap_or(0)
                        .max(body.lo.taxicab(body.hi));
                    let delta = radius + self.board.rules.gap.max(self.board.mech.margin).max(900);
                    let rect = Shape {
                        lo,
                        hi,
                        radius: 0,
                        diagonal: 0,
                    };
                    self.nearby = Some((
                        self.bodies
                            .iter()
                            .enumerate()
                            .filter_map(|(i, (s, _))| rect.too_close(*s, delta).then_some(i))
                            .collect(),
                        self.board
                            .pads
                            .iter()
                            .enumerate()
                            .filter_map(|(i, p)| rect.too_close(p.shape(), delta).then_some(i))
                            .collect(),
                    ));
                }
                let first = self.auto(&mut p, area, free, wiring);
                if first.is_err()
                    && !p.kind.starts_with("HDR")
                    && !p.pattern.as_ref().is_some_and(|x| x.drilled())
                    && self.board.mech.spec["faces"][&p.id] == "auto"
                {
                    p.face = self.board.stack.count();
                    self.auto(&mut p, area, free, wiring)?
                } else {
                    first?
                }
            }
        };
        self.nearby = None;
        let (mut pads, body) = geometry(&p);
        validate_bound(&p, &pads, &self.board.rules, wiring)?;
        self.fits(&pads, body, at).map_err(|code| {
            let other = self
                .bodies
                .iter()
                .find(|(s, _)| s.touches(body.shifted(at)))
                .map_or("", |(_, id)| id.as_str());
            format!("{code} {} at {at:?} {other}", p.id)
        })?;
        for pin in &mut pads {
            pin.at = pin.at.plus(at)
        }
        if (self.board.pads.len() + pads.len()) * 1024 > crate::lang::PCB_BYTES {
            return Err("E_LIMIT placement memory".into());
        }
        p.center = at;
        if let Some(d) = &mut self.demand {
            d.add(&pads);
        }
        self.bodies.push((body.shifted(at), p.id.clone()));
        self.board.pads.extend(pads);
        self.board.parts.push(p);
        Ok(())
    }
}
#[derive(Clone, Copy, PartialEq)]
pub enum Profile {
    Classic,
    Regional,
    Coupled,
}
pub fn solve(
    b: &mut Board,
    mut parts: Vec<(Part, Placement)>,
    wiring: &[Wire<'_>],
    mut locks: std::collections::BTreeMap<String, (Pt, i32)>,
    profile: Profile,
) -> Res<()> {
    parts.sort_by_key(|(p, pose)| match pose {
        Placement::Fixed(_) => 0,
        _ if b.rules.optimize => {
            if b.electrical
                .links
                .iter()
                .any(|l| l.supply.split('.').next() == Some(&p.id))
            {
                1
            } else if b
                .electrical
                .links
                .iter()
                .any(|l| l.capacitor.split('.').next() == Some(&p.id))
            {
                2
            } else {
                3
            }
        }
        Placement::Auto(..)
            if b.electrical
                .links
                .iter()
                .any(|link| link.capacitor.split_once('.').unwrap().0 == p.id) =>
        {
            3
        }
        Placement::Auto(..) => 1,
        Placement::Near(..) => 2,
    });
    // Place an anchor with its bypass capacitors before reserving space for the
    // next group. Soft targets are derived from the legal regions, never board names.
    let mut targets = std::collections::BTreeMap::new();
    if b.rules.clustered {
        let mut order = std::collections::BTreeMap::new();
        let mut ids = vec![];
        for link in &b.electrical.links {
            if let (Some((a, _)), Some((c, _))) =
                (link.supply.split_once('.'), link.capacitor.split_once('.'))
            {
                if !order.contains_key(a) {
                    order.insert(a, ids.len() * 2 + 1);
                    ids.push(a)
                }
                order.insert(c, order[a] + 1);
            }
        }
        let cols = ((ids.len() as f64 * b.size.0 as f64 / b.size.1 as f64)
            .sqrt()
            .round() as usize)
            .clamp(1, ids.len().max(1));
        let rows = ids.len().div_ceil(cols).max(1);
        let anchor_count = ids.len();
        for (i, id) in ids.into_iter().enumerate() {
            let i = if b.variant.is_multiple_of(2) {
                i
            } else {
                (i + 1) % anchor_count
            };
            targets.insert(
                id.to_owned(),
                Pt(
                    b.size.0 * (2 * (i % cols) as i32 + 1) / (2 * cols as i32),
                    b.size.1 * (2 * (i / cols) as i32 + 1) / (2 * rows as i32),
                ),
            );
        }
        parts.sort_by_key(|(p, pose)| {
            if matches!(pose, Placement::Fixed(_)) || locks.contains_key(&p.id) {
                0
            } else {
                *order.get(p.id.as_str()).unwrap_or(&usize::MAX)
            }
        });
    }
    let mut hints = parts
        .iter()
        .filter_map(|(p, s)| match *s {
            Placement::Auto(Some((a, z)), _) => {
                Some((p.id.clone(), Pt((a.0 + z.0) / 2, (a.1 + z.1) / 2)))
            }
            Placement::Fixed(x) => Some((p.id.clone(), x)),
            _ => None,
        })
        .collect();
    let demand = b.rules.graph.then(|| {
        graph::plan(b, &mut parts, wiring, &locks, &mut hints);
        graph::Demand::new(b, wiring)
    });
    let mut layout = Layout {
        demand,
        hints,
        targets,
        guided: b.rules.optimize && profile != Profile::Classic,
        pair_guide: profile == Profile::Coupled,
        board: b,
        bodies: vec![],
        nearby: None,
        budget: (parts.len() * 6000).clamp(2_000_000, 64_000_000),
        diversify: true,
    };
    let mut incident = std::collections::BTreeMap::<&str, Vec<usize>>::new();
    if parts.len() > 256 || layout.board.rules.graph {
        for (i, (_, pins, _)) in wiring.iter().enumerate() {
            for pin in pins {
                if let Some((id, _)) = pin.split_once('.') {
                    let v = incident.entry(id).or_default();
                    if v.last() != Some(&i) {
                        v.push(i)
                    }
                }
            }
        }
    }
    let pair_search = layout.pair_guide
        && !layout.board.rules.graph
        && wiring.iter().any(|(n, _, _)| {
            n.as_ref()
                .is_some_and(|n| layout.board.constraints.partner(n).is_some())
        });
    // Removed pose overrides must remain immutable even during later recovery.
    let frozen = locks.keys().cloned().collect();
    for (mut p, mut pose) in parts {
        layout.board.poses.insert(p.id.clone(), pose.clone());
        if let Some((at, rot)) = locks.remove(&p.id) {
            validate_lock(&p, &pose, at, rot)?;
            if let Placement::Near(pin, d) = pose {
                layout.board.checks.push((format!("{}.1", p.id), pin, d))
            }
            p.rot = rot;
            pose = Placement::Fixed(at);
        }
        let local;
        let edges = if !incident.is_empty() && !pair_search {
            local = incident
                .get(p.id.as_str())
                .into_iter()
                .flatten()
                .map(|&i| wiring[i].clone())
                .collect::<Vec<_>>();
            &local[..]
        } else {
            wiring
        };
        if profile == Profile::Coupled
            && (layout.board.rules.optimize || layout.board.rules.graph)
            && !matches!(pose, Placement::Fixed(..))
        {
            if let Err(err) = layout.place(p.clone(), pose.clone(), edges)
                && (!(err.starts_with("E_AUTO ") || err.starts_with("E_NEAR "))
                    || !layout.repair(&p, &pose, wiring, &frozen)?)
            {
                return Err(err);
            }
        } else {
            layout.place(p, pose, edges)?
        }
    }
    if !locks.is_empty() {
        return Err("E_TARGET unknown pose target".into());
    }
    Ok(())
}
pub fn validate_lock(p: &Part, pose: &Placement, at: Pt, rot: i32) -> Res<()> {
    if !matches!(rot, 0 | 90 | 180 | 270) {
        return Err("E_ROTATION expected quarter turn".into());
    }
    if let Placement::Auto(area, free) = pose {
        if !*free && p.rot != rot {
            return Err(format!("E_ROTATION fixed orientation {}", p.id));
        }
        if let Some((lo, hi)) = area {
            let mut q = p.clone();
            q.center = at.minus(*lo);
            q.rot = rot;
            if !geometry(&q).1.inside(hi.minus(*lo), 0) {
                return Err(format!("E_AREA {} outside auto bounds", p.id));
            }
        }
    }
    if matches!(pose, Placement::Near(..)) && rot != p.rot {
        return Err(format!("E_ROTATION fixed orientation {}", p.id));
    }
    Ok(())
}
