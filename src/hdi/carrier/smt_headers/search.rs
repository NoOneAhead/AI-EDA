//! Search disjoint interface windows and only release passives that actually
//! obstruct a selected port. Hard geometry, near links, frozen items and
//! previously supplied probe coordinates remain active throughout.
use super::*;

const MAX_SCANS: usize = 200_000;
const MAX_MOBILE: usize = 8;
const MAX_PASSIVE_POSES: usize = 40_000;
const MAX_TUPLES: usize = 30_000;
const LOCAL_UM: i32 = 5000;

#[derive(Default, Serialize)]
pub(super) struct Stats {
    scans: usize,
    tuples: usize,
    valid: Map<String, usize>,
    clashes: Map<String, Vec<String>>,
    released: Vec<String>,
    probes: usize,
}

#[derive(Clone)]
struct Pose {
    at: Pt,
    rot: i32,
    body: Shape,
    pads: Vec<Shape>,
}
impl Pose {
    fn conflicts(&self, other: &Pose, gap: i32) -> bool {
        self.body.touches(other.body)
            || self
                .pads
                .iter()
                .any(|a| other.pads.iter().any(|z| a.too_close(*z, gap)))
    }
}

fn owner(term: &str) -> Res<&str> {
    term.split_once('.')
        .map(|x| x.0)
        .ok_or_else(|| "E_HEADER ordinal".to_owned())
}

struct Constraints<'a> {
    board: &'a Board,
    lib: &'a Value,
    probes: Vec<Shape>,
    // All movable and replacement geometry is drawn from Part::map.
    fixed: Vec<Shape>,
    pads: Vec<Shape>,
    loose: Map<String, Pose>,
    positions: Map<String, Pt>,
}

fn limits(b: &Board, contacts: &Value, fixture: &Value) -> Res<Vec<Shape>> {
    if contacts.is_null() && fixture.is_null() {
        return Ok(vec![]);
    }
    let r: i32 = parse(&fixture["keepout_radius_um"])?;
    let t: i32 = parse(&fixture["position_um"])?;
    require(
        (0..=10000).contains(&r) && (0..=5000).contains(&t),
        "fixture radius",
    )?;
    let mut seen = Set::new();
    let mut probes = vec![];
    for c in contacts.as_array().ok_or("E_HEADER probes")? {
        let l: usize = parse(&c["layer"])?;
        let xy: Pt = parse(&c["at"])?;
        let dia: i32 = parse(&c["copper_um"])?;
        let net = text(c, "net")?;
        require(
            (l == 1 || l == b.n())
                && b.d.probes.contains(net)
                && seen.insert(net.to_owned())
                && between(dia)
                && xy.0 >= 0
                && xy.1 >= 0
                && xy.0 <= b.d.size.0
                && xy.1 <= b.d.size.1,
            "probe position or net",
        )?;
        probes.push(Shape::circle(
            xy,
            (dia + 500).max(if l == 1 { 2 * (r + t) } else { 0 }),
        ));
    }
    require(seen == b.d.probes, "incomplete probe geometry")?;
    Ok(probes)
}

fn current(p: &Part, lib: &Value, layers: usize) -> Res<Pose> {
    let (body, pins) = p.map(lib, layers, true)?;
    let mut pads = vec![];
    for pin in pins {
        if let Some(land) = &pin.land {
            require(land.extra_copper_um.is_empty(), "compound SMT obstacle")?;
            pads.push(pin.shape());
        }
    }
    Ok(Pose {
        at: p.at,
        rot: p.rot,
        body,
        pads,
    })
}

fn movable(p: &Part, d: &Deck, protected: &Set<String>) -> bool {
    p.package.as_ref().is_some_and(|q| {
        q.kind
            .strip_prefix('R')
            .is_some_and(|s| !s.is_empty() && s.bytes().all(|x| x.is_ascii_digit()))
            && q.sites.len() == 2
            && q.sites.iter().all(|s| s.2 == "passive")
            && q.lands.values().all(|x| x.pth_um.is_none())
            && q.body_offset.is_none()
            && q.route_exclusion_um.is_empty()
    }) && !protected.contains(&p.id)
        && !d.rules.fixed.contains(&p.id)
        && !d.rules.window.contains_key(&p.id)
        && !p.bind.values().any(|k| d.locked.contains(k))
}

fn protect(d: &Deck, ports: &Set<String>, bypass: &Value) -> Res<Set<String>> {
    let mut protected = Set::new();
    for (a, z, _, _) in parse::<Vec<(String, String, i32, i32)>>(bypass)? {
        protected.insert(owner(&a)?.to_owned());
        protected.insert(owner(&z)?.to_owned());
    }
    for (a, z, _, _) in &d.rules.distance {
        for term in [a, z] {
            protected.insert(
                term.split_once('.')
                    .map_or(term.as_str(), |x| x.0)
                    .to_owned(),
            );
        }
    }
    for (a, z, _) in &d.rules.near {
        let (a, z) = (owner(a)?, owner(z)?);
        if ports.contains(a) {
            protected.insert(z.to_owned());
        }
        if ports.contains(z) {
            protected.insert(a.to_owned());
        }
    }
    require(
        ports.is_disjoint(&protected),
        "protected or interdependent header",
    )?;
    Ok(protected)
}

fn inside_grid(lo: i32, grid: i32) -> i32 {
    (lo + grid - 1).div_euclid(grid) * grid
}

fn overlaps(a: Shape, b: Shape) -> bool {
    a.lo.0 <= b.hi.0 && b.lo.0 <= a.hi.0 && a.lo.1 <= b.hi.1 && b.lo.1 <= a.hi.1
}

impl Constraints<'_> {
    /// Common local enumeration. Test broad rectangle exclusions before
    /// exact pad distance. No allocation per fixed obstacle.
    fn scan(
        &self,
        part: &Part,
        port: bool,
        stats: &mut Stats,
        mut save: impl FnMut(Pose) -> Res<()>,
    ) -> Res<()> {
        let d = &self.board.d;
        let rules = &d.rules;
        let g = d.grid;
        let angles = rules
            .rotation
            .get(&part.id)
            .map(Vec::as_slice)
            .unwrap_or(&[0, 90, 180, 270]);
        let mut trial = part.clone();
        trial.at = Pt(0, 0);
        let mut count = 0;
        for &rot in angles {
            trial.rot = rot;
            let (body, sites) = trial.map(self.lib, self.board.n(), true)?;
            let mut near = vec![];
            let mut pads = vec![];
            for pin in sites {
                let land = pin.land.as_ref().ok_or("E_HEADER missing land")?;
                require(
                    land.extra_copper_um.is_empty() && land.pth_um.is_none(),
                    "SMT site",
                )?;
                pads.push(pin.shape());
                for (a, z, max) in &rules.near {
                    let target = if *a == pin.id {
                        z
                    } else if *z == pin.id {
                        a
                    } else {
                        continue;
                    };
                    let point = self
                        .positions
                        .get(target)
                        .ok_or("E_HEADER movable near endpoint")?;
                    near.push((pin.at, *point, i64::from(*max).pow(2)));
                }
            }
            let mut low = Pt(300, 300).minus(body.lo);
            let mut high = d.size.minus(Pt(300, 300)).minus(body.hi);
            if port {
                let (a, z) = rules.window.get(&part.id).ok_or("E_HEADER no window")?;
                // Strict interiors allow two neighboring windows to share an edge.
                low.0 = low.0.max(a.0 + 1 - body.lo.0);
                low.1 = low.1.max(a.1 + 1 - body.lo.1);
                high.0 = high.0.min(z.0 - 1 - body.hi.0);
                high.1 = high.1.min(z.1 - 1 - body.hi.1);
            } else {
                low.0 = low.0.max(part.at.0 - LOCAL_UM);
                low.1 = low.1.max(part.at.1 - LOCAL_UM);
                high.0 = high.0.min(part.at.0 + LOCAL_UM);
                high.1 = high.1.min(part.at.1 + LOCAL_UM);
            }
            if low.0 > high.0 || low.1 > high.1 {
                continue;
            }
            let bound = Shape {
                lo: low.plus(body.lo),
                hi: high.plus(body.hi),
                ..body
            };
            let fixed: Vec<_> = self
                .fixed
                .iter()
                .copied()
                .filter(|x| overlaps(bound, *x))
                .collect();
            // SMD lands can extend past package keepouts. Bound the swept
            // copper independently so a narrow obstacle is never culled.
            let mut swept = bound;
            for pad in &pads {
                swept.lo.0 = swept.lo.0.min(low.0 + pad.lo.0 - pad.radius);
                swept.lo.1 = swept.lo.1.min(low.1 + pad.lo.1 - pad.radius);
                swept.hi.0 = swept.hi.0.max(high.0 + pad.hi.0 + pad.radius);
                swept.hi.1 = swept.hi.1.max(high.1 + pad.hi.1 + pad.radius);
            }
            let obstacles: Vec<_> = self
                .pads
                .iter()
                .copied()
                .filter(|x| x.too_close(swept, d.gap))
                .collect();
            for x in (inside_grid(low.0, g)..=high.0).step_by(g as usize) {
                for y in (inside_grid(low.1, g)..=high.1).step_by(g as usize) {
                    let at = Pt(x, y);
                    if !port && part.at.d2(at) > i64::from(LOCAL_UM).pow(2) {
                        continue;
                    }
                    stats.scans += 1;
                    require(stats.scans <= MAX_SCANS, "SMT local search limit")?;
                    let rect = body.shifted(at);
                    if fixed.iter().any(|&item| overlaps(rect, item))
                        || self.probes.iter().any(|&p| rect.too_close(p, 0))
                        || near.iter().any(|(p, z, r)| p.plus(at).d2(*z) > *r)
                        || pads.iter().any(|pad| {
                            let v = pad.shifted(at);
                            !v.inside(d.size, rules.copper_edge())
                                || obstacles.iter().any(|&s| v.too_close(s, d.gap))
                        })
                    {
                        continue;
                    }
                    count += 1;
                    save(Pose {
                        at,
                        rot,
                        body: rect,
                        pads: pads.iter().map(|v| v.shifted(at)).collect(),
                    })?;
                }
            }
        }
        stats.valid.insert(part.id.clone(), count);
        Ok(())
    }
}

fn joint(
    pool: &[(String, Vec<Pose>)],
    selected: &mut Vec<Pose>,
    gap: i32,
    stats: &mut Stats,
) -> Res<bool> {
    if selected.len() == pool.len() {
        return Ok(true);
    }
    for pose in &pool[selected.len()].1 {
        stats.tuples += 1;
        require(stats.tuples <= MAX_TUPLES, "joint passive limit")?;
        if selected.iter().any(|s| s.conflicts(pose, gap)) {
            continue;
        }
        selected.push(pose.clone());
        if joint(pool, selected, gap, stats)? {
            return Ok(true);
        }
        selected.pop();
    }
    Ok(false)
}

pub(super) fn place(
    b: &Board,
    d: &mut Deck,
    ports: &Set<String>,
    bypass: &Value,
    (contacts, fixture): (&Value, &Value),
    lib: &Value,
    stats: &mut Stats,
) -> Res<()> {
    let rules = &d.rules;
    require(
        d.grid > 0
            && ports.len() <= 16
            && d.parts.len() <= 512
            && b.pins.len() <= 2048
            && d.parts.iter().all(|p| !p.bottom)
            && rules.edge.is_empty()
            && rules.exclusion.is_empty()
            && rules.no_body.is_empty()
            && rules.routing_keepout.is_empty()
            && rules.clearance.is_empty()
            && d.npth.is_empty()
            && d.mounts.is_empty()
            && d.overhang.is_empty(),
        "unsupported local SMT geometry",
    )?;
    let protected = protect(d, ports, bypass)?;
    let mut ctx = Constraints {
        board: b,
        lib,
        probes: limits(b, contacts, fixture)?,
        fixed: vec![],
        pads: vec![],
        loose: Map::new(),
        positions: Map::new(),
    };
    stats.probes = ctx.probes.len();
    let mut windows = vec![];
    for p in &d.parts {
        if ports.contains(&p.id) {
            let &(lo, hi) = d
                .rules
                .window
                .get(&p.id)
                .ok_or("E_HEADER missing placement window")?;
            require(
                windows.iter().all(|&(a, z): &(Pt, Pt)| {
                    a.0 >= hi.0 || a.1 >= hi.1 || z.0 <= lo.0 || z.1 <= lo.1
                }),
                "overlapping header windows",
            )?;
            windows.push((lo, hi));
            continue;
        }
        let shape = current(p, lib, b.n())?;
        if movable(p, d, &protected) {
            ctx.loose.insert(p.id.clone(), shape);
        } else {
            ctx.fixed.push(shape.body);
            ctx.pads.extend(shape.pads);
        }
    }
    for pin in &b.pins {
        if !ports.contains(owner(&pin.id)?) {
            ctx.positions.insert(pin.id.clone(), pin.at);
        }
    }
    let mut release = Set::new();
    for p in &mut d.parts {
        if !ports.contains(&p.id) {
            continue;
        }
        let mut best = None;
        ctx.scan(p, true, stats, |pose| {
            let hits: Vec<_> = ctx
                .loose
                .iter()
                .filter(|(_, old)| pose.conflicts(old, b.d.gap))
                .map(|(id, _)| id.clone())
                .collect();
            let key = (
                hits.len(),
                pose.rot != p.rot,
                p.at.d2(pose.at),
                pose.rot,
                pose.at,
            );
            if best.as_ref().is_none_or(|(old, _, _)| key < *old) {
                best = Some((key, pose, hits));
            }
            Ok(())
        })?;
        let (_, pose, hits) = best.ok_or_else(|| format!("E_HEADER window blocked {}", p.id))?;
        release.extend(hits.iter().cloned());
        stats.clashes.insert(p.id.clone(), hits);
        p.at = pose.at;
        p.rot = pose.rot;
        ctx.fixed.push(pose.body);
        ctx.pads.extend(pose.pads);
    }
    require(release.len() <= MAX_MOBILE, "too many obstructing passives")?;
    stats.released = release.iter().cloned().collect();
    for (id, pose) in &ctx.loose {
        if !release.contains(id) {
            ctx.fixed.push(pose.body);
            ctx.pads.extend_from_slice(&pose.pads);
        }
    }
    ctx.positions.retain(|k, _| {
        k.split_once('.')
            .is_some_and(|(id, _)| !release.contains(id))
    });
    let mut pool = vec![];
    let mut saved = 0;
    for p in &d.parts {
        if !release.contains(&p.id) {
            continue;
        }
        let mut list = vec![];
        ctx.scan(p, false, stats, |pose| {
            saved += 1;
            require(saved <= MAX_PASSIVE_POSES, "passive retention limit")?;
            list.push(pose);
            Ok(())
        })?;
        list.sort_by_key(|a| (p.at.d2(a.at), a.rot != p.rot, a.rot, a.at));
        pool.push((p.id.clone(), list));
    }
    pool.sort_by(|a, b| a.1.len().cmp(&b.1.len()).then_with(|| a.0.cmp(&b.0)));
    let mut selected = vec![];
    require(
        joint(&pool, &mut selected, b.d.gap, stats)?,
        "passive assignment failed",
    )?;
    for ((key, _), pose) in pool.into_iter().zip(selected) {
        let p = d
            .parts
            .iter_mut()
            .find(|p| p.id == key)
            .ok_or("E_HEADER disappeared")?;
        p.at = pose.at;
        p.rot = pose.rot;
    }
    Ok(())
}
