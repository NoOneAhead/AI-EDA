//! Dry geometry review of exposed HDI contacts. No probe or fixture control.
//! A successful result is conditional on the declared 2D fixture assumptions.
use super::*;
mod across;
mod drill;
pub(super) mod motion;
mod walk;

#[derive(Clone, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
struct Fixture {
    tip_um: i32,
    position_um: i32,
    keepout_radius_um: i32,
    edge_um: i32,
    min_pitch_um: i32,
    face: String,
    no_access: Vec<(usize, Pt, Pt)>,
    #[serde(
        default,
        skip_serializing_if = "Option::is_none",
        deserialize_with = "drill::explicit"
    )]
    drill_pressure: Option<drill::Pressure>,
}

impl Default for Fixture {
    fn default() -> Self {
        Self {
            tip_um: 250,
            position_um: 60,
            keepout_radius_um: 750,
            edge_um: 1500,
            min_pitch_um: 1500,
            face: "both".into(),
            no_access: vec![],
            drill_pressure: None,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    board: Deck,
    routes: Vec<Run>,
    #[serde(default)]
    fixture: Fixture,
    #[serde(default)]
    repair: bool,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    nets: Set<String>,
    #[serde(default)]
    link: Option<Value>,
    #[serde(default)]
    budget: Option<usize>,
    #[serde(default)]
    search_reserve_um: Option<i32>,
    #[serde(default)]
    allow_bend: bool,
    #[serde(default)]
    allow_walk: bool,
}

#[derive(Clone, Serialize, PartialEq)]
struct Point {
    net: String,
    at: Pt,
    layer: usize,
    contact: String,
    copper_um: i32,
    opening_um: i32,
    margin_um: i32,
}

pub(super) fn fixture(q: &Value, n: usize) -> V {
    let f: Fixture = parse(q)?;
    f.validate(n)?;
    Ok(json!(f))
}

impl Fixture {
    fn validate(&self, n: usize) -> Res<()> {
        require(
            matches!(self.face.as_str(), "top" | "bottom" | "both")
                && (250..=5000).contains(&self.tip_um)
                && self.tip_um % 2 == 0
                && (60..=1500).contains(&self.position_um)
                && ((self.tip_um / 2 + self.position_um).max(750)..=10000)
                    .contains(&self.keepout_radius_um)
                && (self.keepout_radius_um.max(1500)..=50000).contains(&self.edge_um)
                && (self.keepout_radius_um * 2..=50000).contains(&self.min_pitch_um)
                && self.no_access.len() <= 256
                && self.no_access.iter().all(|&(l, p, s)| {
                    (l == 1 || l == n)
                        && p.0.abs_diff(0) <= 500000
                        && p.1.abs_diff(0) <= 500000
                        && between(s.0)
                        && between(s.1)
                }),
            "fixture dimensions, pitch, face or exclusion",
        )
    }
    fn allows(&self, l: usize, n: usize) -> bool {
        l == 1 && self.face != "bottom" || l == n && self.face != "top"
    }
    fn margin(&self, b: &Board, copper: i32, opening: i32) -> i32 {
        (copper / 2 - b.proc.etch).min(opening / 2 - b.proc.registration)
            - self.position_um
            - self.tip_um / 2
    }
    fn fits(&self, b: &Board, p: Pt, l: usize, other: &[Point], bare: Option<&str>) -> bool {
        if !self.allows(l, b.n()) || !Shape::circle(p, 0).inside(b.d.size, self.edge_um) {
            return false;
        }
        let cone = self.envelope(p);
        let pitch = i64::from(self.min_pitch_um).pow(2);
        let across = 900 * 900;
        if other
            .iter()
            .any(|x| x.at.d2(p) < if x.layer == l { pitch } else { across })
            || self
                .no_access
                .iter()
                .any(|&(f, at, sz)| l == f && cone.touches(Shape::rect(at, sz)))
            || b.d
                .rules
                .no_body
                .iter()
                .any(|&(f, at, sz, _)| l == f && cone.touches(Shape::rect(at, sz)))
            || b.holes
                .iter()
                .any(|&(x, d)| cone.too_close(Shape::circle(x, d), b.proc.registration))
        {
            return false;
        }
        for (part, (body, face)) in b.d.parts.iter().zip(&b.bodies) {
            if *face == l && bare != Some(part.id.as_str()) && body.too_close(cone, 0) {
                return false;
            }
        }
        for pin in &b.pins {
            if let Some(a) = &pin.land
                && (pin.l == l || a.pth_um.is_some())
                && pin.id.rsplit_once('.').map(|p| p.0) != bare
                && (pin.shape().too_close(cone, 0) || a.shape(pin.at, a.mask).too_close(cone, 0))
            {
                return false;
            }
        }
        true
    }
    fn envelope(&self, p: Pt) -> Shape {
        Shape::circle(p, 2 * self.keepout_radius_um)
    }
}

fn point(f: &Fixture, b: &Board, net: &str, p: Pt, l: usize) -> Point {
    Point {
        net: net.to_owned(),
        at: p,
        layer: l,
        contact: "probe".into(),
        copper_um: 500,
        opening_um: b.d.rules.probe_opening(),
        margin_um: f.margin(b, 500, b.d.rules.probe_opening()),
    }
}

fn exposed_pad(b: &Board, pin: &Pin) -> Option<String> {
    let id = pin.id.rsplit_once('.')?.0;
    let part = b.d.parts.iter().find(|part| part.id == id)?;
    let pkg = part.package.as_ref()?;
    let land = pin.land.as_ref()?;
    (matches!(pkg.kind.as_str(), "TP" | "testpoint")
        && pkg.sites.len() == 1
        && land.paste_offsets.as_ref().is_some_and(Vec::is_empty))
    .then(|| part.id.clone())
}

/// Mandatory external DC probes survive loss of a self-reported list.
pub(super) fn switched_ports(b: &Board) -> Res<Set<String>> {
    let exposed: Set<_> = b
        .pins
        .iter()
        .filter(|p| {
            !p.net.is_empty()
                && p.net != b.d.ground
                && p.land.as_ref().is_some_and(|v| v.pth_um.is_some())
        })
        .map(|p| p.net.as_str())
        .collect();
    if exposed.is_empty()
        && !b.d.parts.iter().any(|part| {
            part.package
                .as_ref()
                .and_then(|pkg| pkg.source["ref"].as_str())
                .is_some_and(|s| s.starts_with("power/devices/"))
        })
    {
        return Ok(Set::new());
    }
    buck::standard::external_ports(b, &exposed)
}

fn targets(b: &Board, extra: Set<String>) -> Res<Set<String>> {
    let mut nets = extra;
    for p in &b.pins {
        if matches!(p.role.as_str(), "source" | "power" | "ground") && !p.net.is_empty() {
            nets.insert(p.net.clone());
        }
    }
    nets.extend(b.d.planes.values().cloned());
    nets.extend(switched_ports(b)?);
    require(b.nets.contains_key(&b.d.ground), "missing ground return")?;
    nets.insert(b.d.ground.clone());
    require(
        !nets.is_empty() && nets.len() <= 128 && nets.iter().all(|k| b.nets.contains_key(k)),
        "power access targets",
    )?;
    Ok(nets)
}

fn via_clear(f: &Fixture, nominal: &Fixture, b: &Board, runs: &[Run], p: Pt, l: usize) -> bool {
    let tip = Shape::circle(p, f.tip_um + 2 * f.position_um);
    let cone = f.envelope(p);
    // An exposed via's mask aperture can exceed the drill diameter.
    // Search reserve and the nominal positioning allowance overlap.
    let mask =
        b.d.rules
            .through_opening_um
            .filter(|_| l == 1 || l == b.n())
            .map(|d| {
                (
                    d,
                    Shape::circle(
                        p,
                        2 * f.keepout_radius_um.max(
                            nominal.keepout_radius_um + nominal.position_um + b.proc.registration,
                        ),
                    ),
                )
            });
    runs.iter()
        .flat_map(|r| r.vias.iter())
        .filter(|v| v.layers().contains(&l))
        .all(|v| {
            !tip.touches(Shape::circle(v.at, v.pad(l)))
                && !cone.too_close(Shape::circle(v.at, v.tool), b.proc.registration)
                && mask.is_none_or(|(d, area)| !area.too_close(Shape::circle(v.at, d), 0))
        })
}

fn audit(b: &Board, runs: &[Run], f: &Fixture, wanted: &Set<String>) -> Vec<Point> {
    let mut points = vec![];
    for k in wanted {
        if let Some((at, l)) = runs.iter().find(|r| r.net == *k).and_then(|r| r.probe)
            && f.margin(b, 500, b.d.rules.probe_opening()) >= 0
            && f.fits(b, at, l, &points, None)
            && via_clear(f, f, b, runs, at, l)
            && f.drill_clear(b, runs, at, l)
        {
            points.push(point(f, b, k, at, l));
            continue;
        }
        for &idx in &b.nets[k] {
            let pin = &b.pins[idx];
            let Some(owner) = exposed_pad(b, pin) else {
                continue;
            };
            let Some(land) = &pin.land else { continue };
            let copper = land.size.0.min(land.size.1);
            let opening = land.mask.0.min(land.mask.1);
            let margin = f.margin(b, copper, opening);
            if margin >= 0
                && f.fits(b, pin.at, pin.l, &points, Some(&owner))
                && via_clear(f, f, b, runs, pin.at, pin.l)
                && f.drill_clear(b, runs, pin.at, pin.l)
            {
                points.push(Point {
                    net: k.clone(),
                    at: pin.at,
                    layer: pin.l,
                    contact: pin.id.clone(),
                    copper_um: copper,
                    opening_um: opening,
                    margin_um: margin,
                });
                break;
            }
        }
    }
    points
}

fn missing(nets: &Set<String>, points: &[Point]) -> Vec<String> {
    nets.iter()
        .filter(|k| !points.iter().any(|p| p.net.as_str() == k.as_str()))
        .cloned()
        .collect()
}

// Anchors are existing connected copper, including the plated pad at the *other*
// end of a through via. A floating disk in free board space cannot be an anchor.
fn anchors(b: &Board, r: &Run, f: &Fixture) -> Vec<(usize, Pt)> {
    let mut a = Set::new();
    for &id in &b.nets[&r.net] {
        let p = &b.pins[id];
        if f.allows(p.l, b.n()) {
            a.insert((p.l, p.at));
        }
    }
    for v in &r.vias {
        for l in v.layers() {
            if !v.nfp.contains(&l) && f.allows(l, b.n()) {
                a.insert((l, v.at));
            }
        }
    }
    for &(x, y, l) in &r.lines {
        if !f.allows(l, b.n()) {
            continue;
        }
        let Pt(dx, dy) = y.minus(x);
        let n = dx.abs().max(dy.abs());
        for t in (0..n).step_by(250).chain([n / 2, n]) {
            a.insert((l, x.plus(Pt(dx.signum() * t, dy.signum() * t))));
            if a.len() >= 8192 {
                return a.into_iter().collect();
            }
        }
    }
    a.into_iter().collect()
}

// Existing component leads also conduct across the board. A mounted
// component does not make the annulus on its back an exposed test point.
// Only use it to start an ordinary trace to a separately checked contact.
fn back_pads(b: &Board, r: &Run, f: &Fixture, primary: &[(usize, Pt)]) -> Vec<(usize, Pt)> {
    let mut pads = Set::new();
    for (i, barrel) in b.fixed_barrels() {
        let p = &b.pins[*i];
        if p.net != r.net
            || p.at != barrel.at
            || !p.land.as_ref().is_some_and(|v| v.pth_um.is_some())
        {
            continue;
        }
        let l = if p.l == 1 { b.n() } else { 1 };
        if f.allows(l, b.n())
            && barrel.layers().contains(&l)
            && !barrel.nfp.contains(&l)
            && primary.binary_search(&(l, p.at)).is_err()
        {
            pads.insert((l, p.at));
        }
    }
    pads.into_iter().collect()
}

fn certify(b: &Board, r: &[Run], q: &Value) -> V {
    screen(b, r, q, &mut crate::physics::Cache::default())
}

fn screen(b: &Board, r: &[Run], q: &Value, sections: &mut crate::physics::Cache) -> V {
    let open = b.verify(r)?;
    let mut link = Value::Null;
    if q.get("link").is_some() {
        link = pair::link::audit_sections(b, r, q, &open, sections)?;
    }
    Ok(json!({"ok":open.is_empty() && (link.is_null()||link["ok"]==true),"open":open,"link":link}))
}

pub(super) const DEFAULT_BUDGET: usize = 120000;
const ACCESS_STEP: usize = 250;
const MAX_BEND_LENGTH: i32 = 8000;

// Each pair gives relative displacement to the corner and to the contact.
// A zero corner preserves the original straight ordering, including zero length.
fn offsets(bent: bool) -> Vec<(Pt, Pt)> {
    let origin = Pt(0, 0);
    if !bent {
        let mut rays = vec![(origin, origin)];
        for d in (250..=6000).step_by(ACCESS_STEP) {
            for end in [Pt(-d, 0), Pt(0, -d), Pt(0, d), Pt(d, 0)] {
                rays.push((origin, end));
            }
        }
        return rays;
    }
    // Both legs must be positive. Enumerate by total added length, with
    // deterministic tie breaks and both orders of the orthogonal legs.
    let mut paths = Vec::new();
    for total in (500..=MAX_BEND_LENGTH).step_by(ACCESS_STEP) {
        for first in (250..total).step_by(ACCESS_STEP) {
            for u in [-first, first] {
                for v in [first - total, total - first] {
                    paths.push((Pt(u, 0), Pt(u, v)));
                    paths.push((Pt(0, u), Pt(v, u)));
                }
            }
        }
    }
    paths
}

// Scoped to one immutable World, layer, net and width. A longer stroke
// on the same ray contains the blocked prefix. Contact and fixture
// failures are never monotone, so they cannot close a ray.
#[derive(Default)]
struct Rays(Map<(usize, Pt, Pt), i32>);
impl Rays {
    fn key(l: usize, a: Pt, z: Pt) -> ((usize, Pt, Pt), i32) {
        let Pt(x, y) = z.minus(a);
        debug_assert!((x == 0) != (y == 0));
        ((l, a, Pt(x.signum(), y.signum())), x.abs() + y.abs())
    }
    fn closed(&self, l: usize, a: Pt, z: Pt) -> bool {
        let (id, len) = Self::key(l, a, z);
        self.0.get(&id).is_some_and(|&t| t <= len)
    }
    fn stop(&mut self, l: usize, a: Pt, z: Pt) {
        let (id, len) = Self::key(l, a, z);
        self.0
            .entry(id)
            .and_modify(|v| *v = (*v).min(len))
            .or_insert(len);
    }
}

// Move the departure point over existing same-net centreline only.
// Keep whole fixture increments and a non-empty first leg. The original
// routing stays immutable, including any intermediate branches.
fn departure(r: &Run, l: usize, a: Pt, z: Pt) -> Pt {
    let Pt(dx, dy) = z.minus(a);
    let dir = Pt(dx.signum(), dy.signum());
    let step = ACCESS_STEP as i32;
    let max = (dx.abs() + dy.abs() - step).max(0);
    let mut advance = 0;
    for &(x, y, layer) in &r.lines {
        if layer != l {
            continue;
        }
        let project = |p: Pt| {
            let Pt(i, j) = p.minus(a);
            (i * dir.1 == j * dir.0).then_some(i * dir.0 + j * dir.1)
        };
        if let (Some(u), Some(v)) = (project(x), project(y))
            && u.min(v) <= 0
            && u.max(v) > 0
        {
            advance = advance.max(u.max(v).min(max) / step * step);
        }
    }
    a.plus(Pt(dir.0 * advance, dir.1 * advance))
}

struct Search<'a> {
    library: &'a Value,
    sections: crate::physics::Cache,
    query: &'a Value,
    f: &'a Fixture,
    nominal: &'a Fixture,
    drill_rejections: usize,
    clipped: usize,
    budget: usize,
    checks: usize,
    rejected: usize,
    additions: Vec<Value>,
    blocked: Map<String, String>,
}

struct Trial {
    board: Board,
    runs: Vec<Run>,
    edit: Value,
    clear: bool,
}

impl Search<'_> {
    // All searches commit through the same manufacturing, electrical and
    // geometry checks. An edit can only append surface copper to one net.
    fn contact(
        &mut self,
        world: &World,
        runs: &[Run],
        index: usize,
        l: usize,
        path: &[Pt],
        require_clear: bool,
    ) -> Res<Option<Trial>> {
        let b = world.b;
        let r = &runs[index];
        let k = &r.net;
        let a = path[0];
        let p = *path.last().ok_or("empty probe path")?;
        if !self.nominal.drill_clear(b, runs, p, l) {
            self.drill_rejections += 1;
            return Ok(None);
        }
        let mut deck = b.d.clone();
        deck.probes.insert(k.clone());
        let mut candidate = runs.to_vec();
        let run = &mut candidate[index];
        run.probe = Some((p, l));
        run.lines.extend(
            path.windows(2)
                .filter(|pair| pair[0] != pair[1])
                .map(|pair| (pair[0], pair[1], l)),
        );
        let added = run.length() - r.length();
        let clear = self.f.drill_pressure.is_none()
            || carrier::slot_guard::contact_clear(world, run, r.lines.len());
        if require_clear && !clear {
            return Ok(None);
        }
        let board = Board::compile(deck, self.library)?;
        if !matches!(screen(&board,&candidate,self.query,&mut self.sections),Ok(v) if v["ok"]==true)
        {
            self.rejected += 1;
            return Ok(None);
        }
        let mut edit = json!({"net":k,"from":a,"at":p,"layer":l,"added_um":added});
        if let Some(terminal) = b.nets[k].iter().map(|&i| &b.pins[i]).find(|pin| {
            pin.at == a && pin.l != l && pin.land.as_ref().is_some_and(|land| land.pth_um.is_some())
        }) {
            edit["from_terminal"] = json!(terminal.id);
        }
        if path.len() == 3 {
            edit["bend"] = json!(path[1]);
        }
        if path.len() > 3 {
            edit["path"] = json!(path);
        }
        Ok(Some(Trial {
            board,
            runs: candidate,
            edit,
            clear,
        }))
    }

    // Retry provisional straight contacts only after coverage has been
    // established. Every other accepted contact stays fixed. Restoring
    // the run from the input also removes the previous probe stub.
    fn refine_contacts(
        &mut self,
        b: &Board,
        runs: &mut [Run],
        original: &[Run],
        points: &mut Vec<Point>,
        wanted: &Set<String>,
    ) -> Res<Vec<Value>> {
        let mut trials = vec![];
        let mut bends = vec![];
        for i in 0..self.additions.len() {
            if self.additions[i]["surface_review"] != "unresolved"
                || self.checks >= self.budget
                || self.rejected >= 128
            {
                continue;
            }
            let k: String = parse(&self.additions[i]["net"])?;
            let j = original
                .iter()
                .position(|r| r.net == k)
                .ok_or("probe run")?;
            let mut deck = b.d.clone();
            require(
                deck.probes.remove(&k) && runs[j].net == k && original[j].probe.is_none(),
                "probe retry state",
            )?;
            let bare = Board::compile(deck, self.library)?;
            let mut trial = runs.to_vec();
            trial[j] = original[j].clone();
            let retained = audit(&bare, &trial, self.nominal, wanted);
            if bends.is_empty() {
                bends = offsets(true);
            }
            let previous = self.checks;
            let next = self.attempt(&bare, &trial, &k, &retained, &bends)?;
            self.blocked.remove(&k);
            let mut replaced = false;
            if let Some((updated, copper)) = next {
                let new = self.additions.pop().ok_or("missing probe record")?;
                let contacts = audit(&updated, &copper, self.nominal, wanted);
                if new.get("surface_review").is_none()
                    && updated.key == b.key
                    && missing(wanted, &contacts).is_empty()
                {
                    self.additions[i] = new;
                    runs[j] = copper[j].clone();
                    *points = contacts;
                    replaced = true;
                }
            }
            trials.push(json!({"net":k,"checks":self.checks-previous,"replaced":replaced}));
        }
        Ok(trials)
    }

    fn attempt(
        &mut self,
        b: &Board,
        runs: &[Run],
        k: &str,
        points: &[Point],
        paths: &[(Pt, Pt)],
    ) -> Res<Option<(Board, Vec<Run>)>> {
        let f = self.f;
        let idx = runs
            .iter()
            .position(|r| r.net == k)
            .ok_or("E_HDI net not routed")?;
        let r = &runs[idx];
        let protected = b.d.locked.contains(k)
            || b.d.pairs.iter().any(|(a, z, _)| a == k || z == k)
            || b.d.coupled.iter().any(|p| p.nets.contains(&r.net));
        let reason = if protected {
            Some("locked_or_matched")
        } else if r.probe.is_some() {
            Some("retain_inaccessible_probe")
        } else if f.margin(b, 500, b.d.rules.probe_opening()) < 0 {
            Some("tip_too_large")
        } else {
            None
        };
        if let Some(message) = reason {
            self.blocked.insert(k.into(), message.into());
            return Ok(None);
        }
        let world = route::replay(b, runs)?;
        let seeds = anchors(b, r, f);
        // The DC rail extractor requires Manhattan conductors. Preserve this
        // invariant when adding copper so its electrothermal audit can be rerun.
        let width = b.width(k);
        let mut rays = Rays::default();
        let retry = self.additions.iter().any(|p| p["net"] == k);
        let mut fallback = None;
        let mut limit = self.budget;
        let mut deferred = 0;
        // Keep precedence and cost for existing exits. The second pass
        // consumes the same global allowance and repeats every guard.
        let rear = back_pads(b, r, f, &seeds);
        let passes = [&seeds, &rear]
            .into_iter()
            .filter(|s| !s.is_empty())
            .flat_map(|s| paths.iter().map(move |path| (path, s)));
        'search: for (&(turn, d), sources) in passes {
            for &(l, a) in sources {
                if self.checks >= limit || self.rejected >= 128 || deferred >= 8 {
                    if fallback.is_some() {
                        break 'search;
                    }
                    self.blocked.insert(k.into(), "budget".into());
                    return Ok(None);
                }
                let p = a.plus(d);
                let corner = a.plus(turn);
                let bent = corner != a;
                if bent && (rays.closed(l, a, corner) || rays.closed(l, corner, p)) {
                    self.clipped += 1;
                    continue;
                }
                self.checks += 1;
                if bent {
                    if !world.clear(k, Shape::stroke(a, corner, width), l) {
                        rays.stop(l, a, corner);
                        continue;
                    }
                    if !world.clear(k, Shape::stroke(corner, p, width), l) {
                        rays.stop(l, corner, p);
                        continue;
                    }
                }
                if !f.fits(b, p, l, points, None)
                    || !via_clear(f, self.nominal, b, runs, p, l)
                    || !world.terminal(k, p, l)
                    || (!bent && p != a && !world.clear(k, Shape::stroke(a, p, b.d.line), l))
                {
                    continue;
                }
                // One check has been charged. The contact is still subject
                // to the nominal drill pressure and full-board checks.
                let a = if bent { departure(r, l, a, corner) } else { a };
                let path = [a, corner, p];
                let direct = [a, p];
                let line = if bent { &path[..] } else { &direct[..] };
                let Some(Trial {
                    board: cold,
                    runs: candidate,
                    mut edit,
                    clear,
                }) = self.contact(&world, runs, idx, l, line, retry || fallback.is_some())?
                else {
                    continue;
                };
                // Retain the first certified contact while comparing nearby
                // alternatives. Never spend beyond the declared search budget.
                if !clear {
                    limit = limit.min(self.checks + 128);
                    deferred += 1;
                    edit["surface_review"] = json!("unresolved");
                    fallback = Some((cold, candidate, edit));
                    continue;
                }
                if deferred > 0 {
                    edit["deferred_for_surface"] = json!(deferred);
                }
                self.blocked.remove(k);
                self.additions.push(edit);
                return Ok(Some((cold, candidate)));
            }
        }
        if let Some((board, runs, edit)) = fallback {
            self.blocked.remove(k);
            self.additions.push(edit);
            return Ok(Some((board, runs)));
        }
        self.blocked.insert(
            k.into(),
            if seeds.is_empty() && rear.is_empty() {
                "no_anchor"
            } else {
                "search_exhausted"
            }
            .into(),
        );
        Ok(None)
    }
}

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    solve(q, out, None)
}

pub(super) fn solve(q: &Value, out: Option<&Path>, assembly: Option<&Value>) -> V {
    let refine = assembly.is_some();
    let cross = assembly.is_some_and(|spec| spec.get("access").is_some());
    let Request {
        op,
        board,
        routes,
        fixture,
        repair,
        detail,
        nets,
        link,
        budget,
        search_reserve_um,
        allow_bend,
        allow_walk,
    } = parse(q)?;
    let mut allow_walk = allow_walk || cross;
    let mut allow_bend = allow_bend || allow_walk;
    let budget = budget.unwrap_or(DEFAULT_BUDGET);
    require(
        op == "power_access" && (1..=1000000).contains(&budget),
        "power access budget",
    )?;
    let lib = library()?;
    let mut b = Board::compile(board, &lib)?;
    fixture.validate(b.n())?;
    if let Some(v) = link.as_ref() {
        require(!b.d.coupled.is_empty(), "link needs pairs")?;
        require(
            !b.d.coupled.iter().any(|c| c.via_pitch_um.is_some()) || v["full_trunk"] == true,
            "launch needs full_trunk",
        )?;
        pair::link::validate(v, b.proc.etch, b.d.coupled.len())?;
    } else {
        require(
            b.d.coupled.is_empty() && q.get("link").is_none(),
            "coupled board requires original link spec",
        )?;
    }
    let wanted = targets(&b, nets)?;
    let original = b.key.clone();
    let original_runs = (allow_walk || (refine && repair && b.n() == 2)).then(|| routes.clone());
    let mut r = routes;
    let mut sections = crate::physics::Cache::default();
    let start = screen(&b, &r, q, &mut sections)?;
    let mut points = audit(&b, &r, &fixture, &wanted);
    let before = missing(&wanted, &points);
    // Additional search reserve only, never change the declared acceptance
    // dimensions or reject an existing contact that meets the supplied spec.
    let reserve = search_reserve_um.unwrap_or(fixture.position_um + b.proc.registration);
    require((0..=5000).contains(&reserve), "search reserve")?;
    let approach = Fixture {
        keepout_radius_um: fixture.keepout_radius_um + reserve,
        edge_um: fixture.edge_um + reserve,
        min_pitch_um: fixture.min_pitch_um + 2 * reserve,
        ..fixture.clone()
    };
    let mut search = Search {
        library: &lib,
        sections,
        query: q,
        f: &approach,
        nominal: &fixture,
        drill_rejections: 0,
        clipped: 0,
        budget,
        checks: 0,
        rejected: 0,
        additions: vec![],
        blocked: Map::new(),
    };
    let mut straight_checks = 0;
    let mut walk_start = None;
    let mut survey = 0;
    let mut order = vec![];
    if repair && start["ok"] == true {
        // Give every net its original straight pass first. A bend can spend
        // only the remaining global checks and cold rejection allowance.
        for bent in [false, true] {
            if bent && (!allow_bend || !search.blocked.values().any(|v| v == "search_exhausted")) {
                break;
            }
            let paths = offsets(bent);
            for net in &before {
                if bent && search.blocked.get(net).map(String::as_str) != Some("search_exhausted") {
                    continue;
                }
                if let Some((new_board, new_runs)) = search.attempt(&b, &r, net, &points, &paths)? {
                    b = new_board;
                    r = new_runs;
                    points = audit(&b, &r, &fixture, &wanted);
                }
            }
            if !bent {
                straight_checks = search.checks;
                // Required rail access merits the same bounded recovery
                // even if the brief does not repeat it as a signal port.
                if refine
                    && search
                        .blocked
                        .values()
                        .any(|reason| reason == "search_exhausted")
                {
                    allow_walk = true;
                    allow_bend = true;
                }
            }
        }
        if allow_walk {
            let position = search.checks;
            walk_start = Some(position);
            order = search.walk_order(&b, &r, &points)?;
            survey = search.checks - position;
            for (net, _) in &order {
                if let Some((fresh, next)) = search.walk(&b, &r, net, &points)? {
                    b = fresh;
                    r = next;
                    points = audit(&b, &r, &fixture, &wanted);
                }
            }
        }
    }
    let via_start = search.checks;
    let mut transfer = vec![];
    if repair && start["ok"] == true && refine {
        for net in missing(&wanted, &points) {
            let count = search.checks;
            let prior = search.blocked.get(&net).cloned();
            let solved = search.across(&b, &r, &net, &points)?;
            transfer.push(json!({"net":net,"checks":search.checks-count,"before":prior,"attached":solved.is_some()}));
            if let Some((fresh, next)) = solved {
                b = fresh;
                r = next;
                points = audit(&b, &r, &fixture, &wanted);
            }
        }
    }
    let surface_start = search.checks;
    let mut improvements = vec![];
    if let Some(original) = original_runs
        && missing(&wanted, &points).is_empty()
    {
        improvements = search.refine_contacts(&b, &mut r, &original, &mut points, &wanted)?;
    }
    let end = if search.additions.is_empty() {
        start
    } else {
        let rebuilt = Board::compile(b.d.clone(), &lib)?;
        require(
            audit(&rebuilt, &r, &fixture, &wanted) == points,
            "cold access mismatch",
        )?;
        certify(&rebuilt, &r, q)?
    };
    let left = missing(&wanted, &points);
    let status = if !end["open"].as_array().is_some_and(Vec::is_empty) {
        "input_open"
    } else if end["ok"] != true {
        "link_failed"
    } else if !left.is_empty() {
        "missing_access"
    } else {
        "geometry_pass"
    };
    let ok = status == "geometry_pass";
    if let Some(dir) = out
        && ok
    {
        cam::emit(dir, &b, &r)?;
    }
    let mut result = json!({"ok":ok,"status":status,"qualified":false,"measured":false,
        "limits":["2d fixture assumptions","no Z clearance, force, tolerance calibration or physical contact test"],
        "base_key":original,"key":b.key,"nets":wanted,"before_missing":before,"missing":left,"open":end["open"],
        "fixture":fixture,"search_reserve_um":reserve,"contacts":points,"added":search.additions,"blocked":search.blocked,
        "checks":search.checks,"cold_rejections":search.rejected,"budget":budget,"cam":ok&&out.is_some()});
    if allow_bend {
        result["bend_search"] = json!({"max_length_um":MAX_BEND_LENGTH,
            "step_um":ACCESS_STEP,"checks":walk_start.unwrap_or(search.checks) - straight_checks});
        if search.clipped > 0 {
            result["bend_search"]["pruned_by_prefix"] = json!(search.clipped);
        }
    }
    if let Some(start) = walk_start {
        result["walk_search"] = json!({"max_length_um":MAX_BEND_LENGTH,"step_um":walk::step(&b),"checks":via_start-start,
        "survey_checks":survey,"order_net_shortest_um":order});
    }
    if !transfer.is_empty() {
        result["via_search"] = json!({"checks":surface_start-via_start,"trials":transfer});
    }
    if !improvements.is_empty() {
        result["surface_search"] =
            json!({"checks":search.checks-surface_start,"trials":improvements});
    }
    if let Some(pressure) = fixture.drill_pressure {
        result["drill_rejections"] = json!(search.drill_rejections);
        result["drill_pressure_audit"] = pressure.report(&fixture, &b, &r, &points, &wanted);
    }
    if detail {
        result["board"] = json!(b.d);
        result["routes"] = json!(r);
        result["verification"] = end;
        if let Some(spec) = link {
            result["link"] = spec;
        }
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn opposite_component_land_needs_a_real_barrel_and_free_access() {
        let root = "output/composition-modules/probe-motion/dual_50_36/blocked.json";
        let stored: Value = serde_json::from_slice(&fs::read(root).unwrap()).unwrap();
        let d = &stored["detail"]["design"];
        let candidate = &stored["detail"]["review"]["candidate"];
        let mut q = json!({"op":"power_access","board":d["board"],"routes":d["routes"],
            "fixture":candidate["fixture"],"nets":candidate["nets"],"detail":true,"repair":true,
            "search_reserve_um":candidate["search_reserve_um"]});
        let cold = run(&q, None).unwrap();
        assert_eq!(cold["ok"], true);
        assert_eq!(
            cold["routes"].as_array().unwrap().len(),
            d["routes"].as_array().unwrap().len()
        );
        let edit = cold["added"]
            .as_array()
            .unwrap()
            .iter()
            .find(|x| x["net"] == "REF")
            .unwrap();
        assert_eq!(edit["layer"], 2);
        assert_eq!(edit["from_terminal"], "header_J.2");
        let b = Board::compile(parse(&d["board"]).unwrap(), &library().unwrap()).unwrap();
        let runs: Vec<Run> = parse(&d["routes"]).unwrap();
        let r = runs.iter().find(|r| r.net == "REF").unwrap();
        let f: Fixture = parse(&candidate["fixture"]).unwrap();
        let origins = back_pads(&b, r, &f, &anchors(&b, r, &f));
        assert_eq!(origins, vec![(2, parse(&edit["from"]).unwrap())]);
        assert!(back_pads(&b, r, &f, &origins).is_empty());
        for (before, after) in d["routes"]
            .as_array()
            .unwrap()
            .iter()
            .zip(cold["routes"].as_array().unwrap())
        {
            assert_eq!(before["vias"], after["vias"]);
            assert!(
                after["lines"]
                    .as_array()
                    .unwrap()
                    .starts_with(before["lines"].as_array().unwrap())
            );
        }
        let mut limited = q.clone();
        limited["budget"] = json!(1);
        assert_eq!(run(&limited, None).unwrap()["ok"], false);
        q["fixture"]["face"] = json!("top");
        let denied = run(&q, None).unwrap();
        assert_eq!(denied["missing"], json!(["REF"]));
        assert_eq!(denied["status"], "missing_access");
        q["fixture"]["face"] = json!("both");
        q["fixture"]["no_access"] = json!([[2, edit["from"], [14000, 14000]]]);
        let denied = run(&q, None).unwrap();
        assert_eq!(denied["missing"], json!(["REF"]));
    }

    #[test]
    fn blocked_ray_is_local_and_inclusive() {
        let mut rays = Rays::default();
        let a = Pt(1500, 1750);
        let z = Pt(1000, 1750);
        rays.stop(1, a, z);
        assert!(rays.closed(1, a, z));
        assert!(rays.closed(1, a, Pt(500, 1750)));
        assert!(!rays.closed(1, a, Pt(1250, 1750)));
        assert!(!rays.closed(2, a, z));
        assert!(!rays.closed(1, z, a));
        assert!(!rays.closed(1, a, Pt(1500, 500)));
        rays.stop(1, a, Pt(1250, 1750));
        rays.stop(1, a, Pt(500, 1750));
        assert!(rays.closed(1, a, Pt(1250, 1750)));
    }
    #[test]
    fn tap_trims_only_same_layer_collinear_copper() {
        let a = Pt(5000, 6000);
        let z = Pt(5000, 4000);
        let r = Run {
            lines: vec![
                (Pt(5000, 4400), Pt(5000, 6500), 8),
                (a, z, 1),
                (a, Pt(3000, 4000), 8),
            ],
            ..Default::default()
        };
        assert_eq!(departure(&r, 8, a, z), Pt(5000, 4500));
        assert_eq!(departure(&r, 1, a, z), Pt(5000, 4250));
        assert_eq!(departure(&r, 2, a, z), a);
        assert_eq!(departure(&r, 8, a, Pt(3000, 6000)), a);
        assert_eq!(departure(&r, 8, a, Pt(5000, 5750)), a);
        assert_eq!(departure(&r, 8, a, Pt(5000, 7000)), Pt(5000, 6500));
    }

    // Two isolated, routed conductors. No open land on the starting board.
    fn coupon() -> Value {
        let mut parts = vec![];
        let mut wires = vec![];
        for (y, net, role) in [(4000, "ALPHA", "power"), (11000, "RETURN", "ground")] {
            for (x, purpose) in [(3000, "source"), (17000, role)] {
                parts.push(
                    json!({"id":format!("{net}{x}"),"mpn":"customCoupon","at":[x,y],
                    "bind":{"1":net},"package":{"kind":"1pad","body":[1800,1800],"height":600,
                    "court":100,"tolerance":100,"source":{"basis":"synthetic"},
                    "sites":[["1",net,purpose,[0,0],"m"]],
                    "lands":{"m":{"size":[1000,1000],"mask":[1060,1060],"paste":[900,900]}}}}),
                );
            }
            wires.push(json!({"net":net,"lines":[[[3000,y],[17000,y],1]]}));
        }
        json!({"op":"power_access","detail":true,"board":{"parts":parts,"line":150,"gap":150,
            "grid":100,"size":[20000,16000],"copper":[35,35,35,35],"dielectric":[180,1100,180],
            "planes":{},"process":"ML23","ground":"RETURN"},"routes":wires})
    }

    // A short rail in a cross-shaped fixture shadow. Its reference rail
    // still has a straight contact, which must be retained in the second pass.
    fn corner_case() -> Value {
        let mut q = coupon();
        q["repair"] = json!(true);
        q["board"]["parts"][1]["at"] = json!([6000, 4000]);
        q["routes"][0]["lines"][0][1] = json!([6000, 4000]);
        q["fixture"] = json!({"face":"top","no_access":[
             [1,[5000,7000],[7000,12000]],[1,[10500,4000],[18000,1000]]]});
        q
    }

    #[test]
    fn surface_escape_respects_a_fixture_on_the_other_face() {
        let mut q = coupon();
        q["repair"] = json!(true);
        q["allow_walk"] = json!(true);
        q["fixture"] = json!({"face":"bottom"});
        let resp = run(&q, None).unwrap();
        assert_eq!(resp["ok"], false);
        assert_eq!(resp["blocked"]["ALPHA"], "no_anchor");
        assert_eq!(resp["added"], json!([]));
        assert_eq!(resp["checks"], 0);
    }

    #[test]
    fn surface_escape_uses_remaining_budget_and_replays_contacts() {
        let mut q = corner_case();
        q["routes"][1]["lines"] = json!([
            [[3000, 11000], [7900, 11000], 1],
            [[7900, 11000], [7900, 3500], 1],
            [[7900, 3500], [8700, 3500], 1],
            [[8700, 3500], [8700, 11000], 1],
            [[8700, 11000], [17000, 11000], 1]
        ]);
        q["fixture"]["no_access"][1] = json!([1, [10500, 2500], [18000, 4000]]);
        q["allow_bend"] = json!(true);
        let base = run(&q, None).unwrap();
        assert_eq!(base["missing"], json!(["ALPHA"]));
        q["allow_walk"] = json!(true);
        let full = run(&q, None).unwrap();
        assert_eq!(full["ok"], true);
        assert_eq!(full["routes"][1], base["routes"][1]);
        let row = &full["added"][1];
        assert_eq!(row["walk"], true);
        let path: Vec<Pt> = parse(&row["path"]).unwrap();
        assert!(
            path.len() > 3
                && path
                    .windows(2)
                    .all(|a| (a[0].0 == a[1].0) ^ (a[0].1 == a[1].1))
        );
        let length = path.windows(2).map(|a| a[0].taxicab(a[1])).sum::<i32>();
        assert!(length <= MAX_BEND_LENGTH);
        assert_eq!(row["added_um"], length);
        let checks = full["checks"].as_u64().unwrap();
        assert_eq!(
            full["walk_search"]["checks"],
            checks - base["checks"].as_u64().unwrap()
        );
        q["budget"] = json!(checks - 1);
        let stalled = run(&q, None).unwrap();
        assert_eq!(stalled["blocked"]["ALPHA"], "budget");
        assert_eq!(stalled["routes"], base["routes"]);
        q["budget"] = json!(checks);
        assert_eq!(run(&q, None).unwrap()["routes"], full["routes"]);
        q["board"] = full["board"].clone();
        q["routes"] = full["routes"].clone();
        q["repair"] = json!(false);
        let replay = run(&q, None).unwrap();
        assert_eq!(replay["contacts"], full["contacts"]);
        assert_eq!(replay["added"], json!([]));
    }

    #[test]
    fn bend_follows_straight_pass_and_replays_without_edits() {
        let mut q = corner_case();
        let original = run(&q, None).unwrap();
        assert_eq!(original["blocked"]["ALPHA"], "search_exhausted");
        assert_eq!(original["missing"], json!(["ALPHA"]));
        q["allow_bend"] = json!(false);
        assert_eq!(run(&q, None).unwrap(), original);
        q["allow_bend"] = json!(true);
        let fixed = run(&q, None).unwrap();
        assert_eq!(fixed["ok"], true);
        assert_eq!(fixed["blocked"], json!({}));
        assert_eq!(fixed["routes"][1], original["routes"][1]);
        assert_eq!(fixed["added"][0], original["added"][0]);
        assert_eq!(
            fixed["checks"].as_u64().unwrap(),
            original["checks"].as_u64().unwrap() + fixed["bend_search"]["checks"].as_u64().unwrap()
        );
        let a = &fixed["added"][1];
        let from: Pt = parse(&a["from"]).unwrap();
        let turn: Pt = parse(&a["bend"]).unwrap();
        let end: Pt = parse(&a["at"]).unwrap();
        assert_ne!(turn, from);
        assert_ne!(turn, end);
        assert_ne!(from.0, end.0);
        assert_ne!(from.1, end.1);
        assert!(turn == Pt(from.0, end.1) || turn == Pt(end.0, from.1));
        assert_eq!(
            a["added_um"],
            json!(from.0.abs_diff(end.0) + from.1.abs_diff(end.1))
        );
        assert_eq!(fixed["routes"][0]["lines"][1], json!([from, turn, 1]));
        assert_eq!(fixed["routes"][0]["lines"][2], json!([turn, end, 1]));
        q["board"] = fixed["board"].clone();
        q["routes"] = fixed["routes"].clone();
        let again = run(&q, None).unwrap();
        assert_eq!(again["checks"], 0);
        assert_eq!(again["added"], json!([]));
        assert_eq!(again["contacts"], fixed["contacts"]);
        assert_eq!(again["key"], fixed["key"]);
    }

    #[test]
    fn bend_rejects_exhaustion_lock_and_blocked_access() {
        let mut q = corner_case();
        let direct = run(&q, None).unwrap();
        q["budget"] = direct["checks"].clone();
        q["allow_bend"] = json!(true);
        let stopped = run(&q, None).unwrap();
        assert_eq!(stopped["blocked"]["ALPHA"], "budget");
        assert_eq!(stopped["bend_search"]["checks"], 0);
        assert_eq!(stopped["routes"], direct["routes"]);
        q["budget"] = json!(120000);
        q["board"]["locked"] = json!(["ALPHA"]);
        let locked = run(&q, None).unwrap();
        assert_eq!(locked["blocked"]["ALPHA"], "locked_or_matched");
        assert_eq!(locked["routes"][0], direct["routes"][0]);
        q["board"]["locked"] = json!([]);
        q["fixture"]["no_access"] = json!([[1, [10000, 8000], [20000, 16000]]]);
        let closed = run(&q, None).unwrap();
        assert_eq!(closed["ok"], false);
        assert_eq!(closed["added"], json!([]));
        assert!(closed["checks"].as_u64().unwrap() <= 120000);
    }

    #[test]
    fn bend_honors_explicit_hole_pressure() {
        let mut q = corner_case();
        q["allow_bend"] = json!(true);
        let initial = run(&q, None).unwrap();
        let at: Pt = parse(&initial["routes"][0]["probe"][0]).unwrap();
        q["board"]["npth"] = json!([[at.plus(Pt(1125, 0)), 500]]);
        let nominal = run(&q, None).unwrap();
        assert_eq!(nominal["routes"][0]["probe"][0], json!(at));
        q["fixture"]["drill_pressure"] = json!({"xy_each_um":50,"tool_plus_um":75});
        let checked = run(&q, None).unwrap();
        assert!(checked["drill_rejections"].as_u64().unwrap() > 0);
        assert_ne!(checked["routes"][0]["probe"][0], json!(at));
        assert_eq!(checked["ok"], true);
        assert_eq!(checked["drill_pressure_audit"]["worst"]["clear"], true);
    }

    #[test]
    fn shared_contact_topology_keeps_loads_and_meshes_independent() {
        use physics::rail::batch::{Scope, ordered};
        let mut q = coupon();
        q["board"]["parts"][0]["package"]["lands"]["m"]["rect"] = json!(true);
        let b = Board::compile(parse(&q["board"]).unwrap(), &library().unwrap()).unwrap();
        let runs: Vec<Run> = parse(&q["routes"]).unwrap();
        let scope = Scope::new(&b, &runs);
        let rows: Vec<_> = [
            (1000, 250, 0.03, 1),
            (1000, 250, 0.12, 1),
            (500, 125, 0.09, 2),
            (1000, 250, 0.02, 2),
            (1000, 60, 0.04, 1),
        ]
        .into_iter()
        .map(|(pitch, step, amps, refine)| {
            json!({"op":"rail_audit","detail":true,
            "conditions":{"basis":"DC coupon","pitch_um":pitch,"ambient_c":25.,
            "plane_refinement":refine,"child_pitch_um":step,"heat_model":"refined",
            "wall_anchor":true,"face_copper":true,
            "h_w_m2k":12.,"loads":[{"source":["ALPHA3000.1","RETURN3000.1"],
            "sink":["ALPHA17000.1","RETURN17000.1"],"voltage_v":5.,"amps":amps}],
            "watts":{"ALPHA3000.1":amps},"max_rise_c":30.,"max_drop_fraction":0.03}})
        })
        .collect();
        let cold: Vec<_> = rows
            .iter()
            .map(|r| physics::rail::audit(&b, &runs, r))
            .collect();
        for c in &cold[..4] {
            assert_eq!(c.as_ref().unwrap()["converged"], true);
        }
        assert_ne!(
            cold[0].as_ref().unwrap()["copper_w"],
            cold[1].as_ref().unwrap()["copper_w"]
        );
        assert!(cold[4].is_err());
        for cpu in [1, 2, 4] {
            let mut seen = vec![];
            let budget = json!({"logical_cpus":cpu,"rss_mib":8192});
            let complete = ordered(
                &budget,
                true,
                &[0, 1, 2, 3, 4, 0],
                |i| scope.audit(&rows[i]),
                |i, v| {
                    assert_eq!(v, cold[i]);
                    seen.push(i);
                    Ok(v.is_ok())
                },
            )
            .unwrap();
            assert!(!complete);
            assert_eq!(seen, [0, 1, 2, 3, 4]);
        }
    }

    #[test]
    fn batched_rails_rebuild_loads_reject_bad_polarity_and_match_cold() {
        let q = coupon();
        let b = Board::compile(parse(&q["board"]).unwrap(), &library().unwrap()).unwrap();
        let runs: Vec<Run> = parse(&q["routes"]).unwrap();
        assert!(b.verify(&runs).unwrap().is_empty());
        let mut batch = physics::rail::case_auditor(&b, &runs);
        let low = json!({"basis":"DC coupon","pitch_um":1000,"ambient_c":20.,
            "h_w_m2k":12.,"loads":[{"source":["ALPHA3000.1","RETURN3000.1"],
            "sink":["ALPHA17000.1","RETURN17000.1"],"voltage_v":5.,"amps":0.02}],
            "watts":{},"max_rise_c":30.,"max_drop_fraction":0.03});
        let mut high = low.clone();
        high["loads"][0]["amps"] = json!(0.125);
        high["ambient_c"] = json!(40.);
        high["h_w_m2k"] = json!(7.);
        let mut fine = high.clone();
        fine["pitch_um"] = json!(500);
        fine["plane_refinement"] = json!(2);
        let mut wrong = low.clone();
        wrong["loads"][0]["sink"] = json!(["RETURN17000.1", "ALPHA17000.1"]);
        let mut limit = high.clone();
        limit["max_drop_fraction"] = json!(1e-8);
        let mut loss = Vec::new();
        for c in [&low, &high, &wrong, &low, &fine, &limit, &high, &low] {
            let reference = physics::rail::audit(&b, &runs, &json!({"conditions":c}));
            let replay = batch(c);
            assert_eq!(reference, replay);
            if *c == wrong {
                assert!(replay.unwrap_err().contains("polarity"));
            } else {
                let v = replay.unwrap();
                assert_eq!(v["ok"], *c != limit);
                assert_eq!(v["converged"], true);
                loss.push(v["copper_w"].as_f64().unwrap());
            }
        }
        assert!(loss[1] > loss[0] && loss[0] == loss[2]);
        let mut changed = high.clone();
        changed["watts"] = json!({"ALPHA3000.1":0.002});
        changed["ambient_c"] = json!(15.);
        let mut slices = changed.clone();
        slices["heat_model"] = json!("slices");
        let mut invalid = slices.clone();
        invalid["watts"] = json!({"NO_SUCH_PORT.1":0.01});
        let mut no_convergence = high.clone();
        no_convergence["max_iterations"] = json!(1);
        for c in [
            &high,
            &changed,
            &slices,
            &slices,
            &invalid,
            &slices,
            &no_convergence,
            &high,
        ] {
            let rechecked = batch(c);
            let cold = physics::rail::audit(&b, &runs, &json!({"conditions":c}));
            assert_eq!(rechecked, cold);
            if c == &invalid {
                assert!(cold.unwrap_err().contains("E_PORT"));
            } else {
                assert_eq!(cold.unwrap()["converged"], c != &no_convergence);
            }
        }

        // Interleave domain errors and valid cases. Even uneven partitions
        // must retain the cold answer, including which error came first.
        let rows: Vec<Value> = [
            &low,
            &high,
            &wrong,
            &fine,
            &invalid,
            &slices,
            &no_convergence,
            &limit,
            &low,
        ]
        .into_iter()
        .map(|c| json!({"conditions":c}))
        .collect();
        let cold: Vec<_> = rows
            .iter()
            .map(|r| physics::rail::audit(&b, &runs, r))
            .collect();
        for cpu in [1, 2, 3, 4, 8] {
            let budget = json!({"logical_cpus":cpu,"rss_mib":8192});
            let (n, answers) =
                physics::rail::batch::schedule(&b, &runs, &rows, &budget, false, true).unwrap();
            assert!((1..=cpu).contains(&n));
            let actual: Vec<_> = answers
                .map(|(answer, timing)| {
                    assert!(timing.unwrap()["total"].is_u64());
                    answer
                })
                .collect();
            assert_eq!(actual, cold);
            let (n, mut skipped) =
                physics::rail::batch::schedule(&b, &runs, &rows, &budget, true, true).unwrap();
            assert_eq!(n, 0);
            assert!(skipped.next().is_none());
        }
    }

    #[test]
    fn repair_cold_replay_and_reuse() {
        let mut q = coupon();
        q["nets"] = json!(["ALPHA"]);
        let v = run(&q, None).unwrap();
        assert_eq!(v["missing"], json!(["ALPHA", "RETURN"]));
        assert_eq!(v["contacts"], json!([]));
        q["repair"] = json!(true);
        let fixed = run(&q, None).unwrap();
        assert_eq!(fixed["ok"], true);
        assert_eq!(fixed["qualified"], false);
        assert_eq!(fixed["contacts"][0]["margin_um"], 64);
        assert_ne!(fixed["key"], fixed["base_key"]);
        for a in fixed["added"].as_array().unwrap() {
            assert_eq!(a["added_um"], 0);
        }
        q["board"] = fixed["board"].clone();
        q["routes"] = fixed["routes"].clone();
        let again = run(&q, None).unwrap();
        assert_eq!(again["added"], json!([]));
        assert_eq!(again["contacts"], fixed["contacts"]);
        assert_eq!(again["routes"], fixed["routes"]);
        assert_eq!(again["key"], fixed["key"]);
        // A geometrically valid but electrically isolated disk cannot pass.
        q["routes"][0]["probe"] = json!([[10000, 7200], 1]);
        let floating = run(&q, None).unwrap();
        assert_eq!(floating["status"], "input_open");
        assert_eq!(floating["checks"], 0);
    }

    #[test]
    fn drill_pressure_reselects_without_moving_retained_copper() {
        let mut q = coupon();
        q["repair"] = json!(true);
        let baseline = run(&q, None).unwrap();
        assert!(baseline["fixture"].get("drill_pressure").is_none());
        assert!(baseline.get("drill_pressure_audit").is_none());
        let at: Pt = parse(&baseline["routes"][0]["probe"][0]).unwrap();
        let b = Board::compile(parse(&q["board"]).unwrap(), &library().unwrap()).unwrap();
        // Bring the nominal contact within the uncertainty envelope of a
        // real routed hole. The unchanged nominal search must still accept it.
        let via = b.via(at.plus(Pt(1000, 0)), None);
        q["routes"][0]["vias"] = json!([via]);
        let nominal = run(&q, None).unwrap();
        assert_eq!(nominal["routes"][0]["probe"][0], json!(at));
        q["fixture"] = json!({"drill_pressure":{"xy_each_um":50,"tool_plus_um":75}});
        let revised = run(&q, None).unwrap();
        assert_eq!(revised["ok"], true);
        assert!(revised["drill_rejections"].as_u64().unwrap() > 0);
        assert_ne!(revised["routes"][0]["probe"][0], json!(at));
        assert_eq!(revised["routes"][0]["vias"], json!([via]));
        assert_eq!(revised["drill_pressure_audit"]["worst"]["clear"], true);
        let mut limited = q.clone();
        limited["budget"] = json!(1);
        let exhausted = run(&limited, None).unwrap();
        assert_eq!(exhausted["checks"], 1);
        assert_eq!(exhausted["ok"], false);
        assert_eq!(exhausted["blocked"]["ALPHA"], "budget");
        q["fixture"] = revised["fixture"].clone();
        for candidate in [&nominal, &revised] {
            q["board"] = candidate["board"].clone();
            q["routes"] = candidate["routes"].clone();
            let replay = run(&q, None).unwrap();
            assert_eq!(replay["routes"], candidate["routes"]);
            assert_eq!(replay["added"], json!([]));
            if candidate == &nominal {
                assert_eq!(replay["status"], "missing_access");
                assert_eq!(replay["blocked"]["ALPHA"], "retain_inaccessible_probe");
                assert_eq!(replay["drill_pressure_audit"]["worst"]["clear"], false);
            } else {
                assert_eq!(replay["ok"], true);
                assert_eq!(
                    replay["drill_pressure_audit"],
                    revised["drill_pressure_audit"]
                );
            }
        }
    }

    #[test]
    fn drill_pressure_covers_fixed_and_bare_holes_and_respects_span() {
        let mut q = coupon();
        let land = &mut q["board"]["parts"][0]["package"]["lands"]["m"];
        land["rect"] = json!(true);
        land["vip_um"] = json!([[0, 0, 340, 300, 600]]);
        q["board"]["npth"] = json!([[[10000, 8000], 500]]);
        let b = Board::compile(parse(&q["board"]).unwrap(), &library().unwrap()).unwrap();
        let f: Fixture =
            parse(&json!({"drill_pressure":{"xy_each_um":50,"tool_plus_um":75}})).unwrap();
        let p = b.fixed_barrels()[0].1.at.plus(Pt(1088, 0));
        assert!(!f.drill_clear(&b, &[], p, 4));
        assert!(f.drill_clear(&b, &[], p.plus(Pt(1, 0)), 4));
        assert!(!f.drill_clear(&b, &[], Pt(11100, 8000), 1));
        let at = Pt(7000, 7000);
        let runs = [Run {
            vias: vec![b.via(at, Some(1))],
            ..Run::default()
        }];
        assert!(!f.drill_clear(&b, &runs, at, 1));
        assert!(f.drill_clear(&b, &runs, at, 4));
    }

    #[test]
    fn drill_pressure_rejects_ambiguous_or_negative_inputs() {
        for invalid in [
            Value::Null,
            json!([50, 75]),
            json!({"xy_each_um":50}),
            json!({"xy_each_um":-1,"tool_plus_um":75}),
            json!({"xy_each_um":50,"tool_plus_um":-1}),
            json!({"xy_each_um":50,"tool_plus_um":75,"extra":1}),
        ] {
            assert!(parse::<Fixture>(&json!({"drill_pressure":invalid})).is_err());
        }
    }

    #[test]
    fn explicit_no_stencil_testpoint_only() {
        let mut q = coupon();
        let p = &mut q["board"]["parts"][1]["package"];
        p["kind"] = json!("TP");
        p["lands"]["m"]["paste_offsets"] = json!([]);
        let v = run(&q, None).unwrap();
        assert_eq!(v["contacts"][0]["contact"], "ALPHA17000.1");
        assert_eq!(v["missing"], json!(["RETURN"]));
        q["board"]["parts"][1]["package"]["lands"]["m"]["paste_offsets"] = json!([[0, 0]]);
        assert_eq!(run(&q, None).unwrap()["contacts"], json!([]));
    }

    #[test]
    fn blockers_and_protected_runs() {
        let mut q = coupon();
        q["repair"] = json!(true);
        q["board"]["locked"] = json!(["RETURN"]);
        q["fixture"] = json!({"no_access":[[1,[10000,8000],[20000,16000]]]});
        let v = run(&q, None).unwrap();
        assert_eq!(v["ok"], false);
        assert_eq!(v["blocked"]["RETURN"], "locked_or_matched");
        assert_eq!(v["blocked"]["ALPHA"], "search_exhausted");
        assert_eq!(v["base_key"], v["key"]);
        q["fixture"] = json!({"face":"bottom"});
        assert_eq!(run(&q, None).unwrap()["blocked"]["ALPHA"], "no_anchor");
        q["fixture"] = json!({"tip_um":400});
        assert_eq!(run(&q, None).unwrap()["blocked"]["ALPHA"], "tip_too_large");
        q["fixture"] = json!({});
        q["budget"] = json!(1);
        assert_eq!(run(&q, None).unwrap()["blocked"]["ALPHA"], "budget");
        q["fixture"] = json!({"no_access":[[2,[10000,8000],[5000,5000]]]});
        assert!(run(&q, None).is_err());
        q["fixture"] = json!({"keepout_radius_um":100});
        assert!(run(&q, None).is_err());
    }

    #[test]
    fn exposed_via_reserves_its_actual_mask_window_on_both_faces() {
        let mut q = coupon();
        q["board"]["through_um"] = json!([390, 350, 740]);
        q["board"]["rules"]["through_opening_um"] = json!(650);
        let mut b = Board::compile(parse(&q["board"]).unwrap(), &library().unwrap()).unwrap();
        let f = Fixture::default();
        let at = Pt(8000, 7500);
        let via = b.via(at, None);
        let runs = [Run {
            vias: vec![via],
            ..Default::default()
        }];
        let required = f.keepout_radius_um + f.position_um + b.proc.registration + 325;
        let search = Fixture {
            keepout_radius_um: f.keepout_radius_um + f.position_um + b.proc.registration,
            ..f.clone()
        };
        for face in [1, b.n()] {
            let edge = at.plus(Pt(required, 0));
            let close = at.plus(Pt(required - 1, 0));
            assert!(via_clear(&f, &f, &b, &runs, edge, face));
            assert!(via_clear(&search, &f, &b, &runs, edge, face));
            assert!(!via_clear(&f, &f, &b, &runs, close, face));
            assert!(!via_clear(&search, &f, &b, &runs, close, face));
            b.d.rules.through_opening_um = None;
            assert!(via_clear(&f, &f, &b, &runs, close, face));
            b.d.rules.through_opening_um = Some(650);
        }
    }

    #[test]
    fn shaft_and_drill_clearance_are_checked_beyond_copper() {
        let q = coupon();
        let mut b = Board::compile(parse(&q["board"]).unwrap(), &library().unwrap()).unwrap();
        let f = Fixture::default();
        assert!(!f.fits(&b, Pt(4800, 4000), 1, &[], None));
        let at = Pt(10000, 7200);
        assert!(f.fits(&b, at, 1, &[], None));
        let p = point(&f, &b, "ALPHA", at, 1);
        assert!(!f.fits(&b, at.plus(Pt(1499, 0)), 1, std::slice::from_ref(&p), None));
        assert!(!f.fits(&b, at.plus(Pt(899, 0)), 4, std::slice::from_ref(&p), None));
        assert!(f.fits(&b, at.plus(Pt(1500, 0)), 1, &[p], None));
        let via = b.via(at.plus(Pt(850, 0)), None);
        let runs = [Run {
            vias: vec![via],
            ..Default::default()
        }];
        assert!(!via_clear(&f, &f, &b, &runs, at, 1));
        b.holes.push((at.plus(Pt(1000, 0)), 500));
        assert!(!f.fits(&b, at, 1, &[], None));
    }

    fn access_search<'a>(
        query: &'a Value,
        library: &'a Value,
        fixture: &'a Fixture,
        budget: usize,
    ) -> Search<'a> {
        Search {
            library,
            sections: crate::physics::Cache::default(),
            query,
            f: fixture,
            nominal: fixture,
            budget,
            drill_rejections: 0,
            clipped: 0,
            checks: 0,
            rejected: 0,
            additions: vec![],
            blocked: Map::new(),
        }
    }

    #[test]
    fn screen_contact_on_short_bend_and_retain_it_at_budget() {
        let mut q = coupon();
        q["board"]["parts"][0]["at"] = json!([3000, 4600]);
        q["board"]["parts"][1]["at"] = json!([17000, 3400]);
        let path = [
            [3000, 4600],
            [5200, 4600],
            [5600, 4200],
            [5800, 4200],
            [6200, 3800],
            [6400, 3800],
            [6800, 3400],
            [17000, 3400],
        ];
        q["routes"][0]["lines"] =
            json!(path.windows(2).map(|p| (p[0], p[1], 1)).collect::<Vec<_>>());
        let lib = library().unwrap();
        let b = Board::compile(parse(&q["board"]).unwrap(), &lib).unwrap();
        let rows: Vec<Run> = parse(&q["routes"]).unwrap();
        let f: Fixture = parse(&json!({"no_access":[[1,[2600,4000],[5100,8000]]],
            "drill_pressure":{"xy_each_um":50,"tool_plus_um":75}}))
        .unwrap();
        let seeds = anchors(&b, &rows[0], &f);
        let first = 1 + seeds
            .iter()
            .position(|s| *s == (1, Pt(6000, 4000)))
            .unwrap();
        for (extra, expected) in [(0, Pt(6000, 4000)), (1, Pt(6050, 3950))] {
            let mut search = access_search(&q, &lib, &f, first + extra);
            let (cold, out) = search
                .attempt(&b, &rows, "ALPHA", &[], &offsets(false))
                .unwrap()
                .unwrap();
            assert_eq!(out[0].probe, Some((expected, 1)));
            assert_eq!(search.checks, first + extra);
            assert_eq!(
                search.additions[0].get("surface_review").is_some(),
                extra == 0
            );
            assert_eq!(out[0].lines, rows[0].lines);
            assert!(cold.verify(&out).unwrap().is_empty());
        }
    }

    #[test]
    fn prefix_clipping_matches_fresh_world_and_charges_both_legs_once() {
        let q = coupon();
        let lib = library().unwrap();
        let b = Board::compile(parse(&q["board"]).unwrap(), &lib).unwrap();
        let rows: Vec<Run> = parse(&q["routes"]).unwrap();
        let f = Fixture::default();
        let n = anchors(&b, &rows[0], &f).len();
        assert!(n > 1);
        // First leg then second leg beyond the board. In each case the
        // longer blocked prefix may be pruned but a shorter one is legal.
        // Use deliberate non-length order to exercise both sides of the bound.
        for paths in [
            [
                (Pt(0, -4000), Pt(250, -4000)),
                (Pt(0, -4250), Pt(250, -4250)),
                (Pt(0, -1500), Pt(2500, -1500)),
            ],
            [
                (Pt(250, 0), Pt(250, -4000)),
                (Pt(250, 0), Pt(250, -4250)),
                (Pt(250, 0), Pt(250, -2000)),
            ],
        ] {
            // Same candidates with an empty ray table per call.
            let mut exact = access_search(&q, &lib, &f, 2 * n + 1);
            for step in &paths[..2] {
                assert!(
                    exact
                        .attempt(&b, &rows, "ALPHA", &[], std::slice::from_ref(step))
                        .unwrap()
                        .is_none()
                );
            }
            let (control, expected) = exact
                .attempt(&b, &rows, "ALPHA", &[], &paths[2..])
                .unwrap()
                .unwrap();
            assert_eq!(
                (exact.checks, exact.clipped, exact.rejected),
                (2 * n + 1, 0, 0)
            );
            let mut reuse = access_search(&q, &lib, &f, n + 1);
            let (candidate, out) = reuse
                .attempt(&b, &rows, "ALPHA", &[], &paths)
                .unwrap()
                .unwrap();
            assert_eq!((reuse.checks, reuse.clipped, reuse.rejected), (n + 1, n, 0));
            assert_eq!(reuse.additions, exact.additions);
            assert_eq!(candidate.key, control.key);
            assert!(out == expected);
            assert!(candidate.verify(&out).unwrap().is_empty());

            let mut exhausted = access_search(&q, &lib, &f, n);
            assert!(
                exhausted
                    .attempt(&b, &rows, "ALPHA", &[], &paths)
                    .unwrap()
                    .is_none()
            );
            assert_eq!(exhausted.checks, n);
            assert_eq!(exhausted.blocked["ALPHA"], "budget");
            assert!(exhausted.additions.is_empty());
            let mut cold = access_search(&q, &lib, &f, n + 1);
            cold.rejected = 128;
            assert!(
                cold.attempt(&b, &rows, "ALPHA", &[], &paths)
                    .unwrap()
                    .is_none()
            );
            assert_eq!(cold.checks, 0);
            assert_eq!(cold.blocked["ALPHA"], "budget");
        }
    }

    #[test]
    fn fixture_failure_does_not_close_a_longer_copper_ray() {
        let q = coupon();
        let lib = library().unwrap();
        let b = Board::compile(parse(&q["board"]).unwrap(), &lib).unwrap();
        let rows: Vec<Run> = parse(&q["routes"]).unwrap();
        let f = Fixture {
            no_access: vec![(1, Pt(10000, 3750), Pt(20000, 500))],
            ..Default::default()
        };
        f.validate(b.n()).unwrap();
        let n = anchors(&b, &rows[0], &f).len();
        let mut s = access_search(&q, &lib, &f, n + 1);
        let paths = [
            (Pt(0, -250), Pt(2500, -250)),
            (Pt(0, -2000), Pt(2500, -2000)),
        ];
        let (candidate, out) = s.attempt(&b, &rows, "ALPHA", &[], &paths).unwrap().unwrap();
        assert_eq!((s.checks, s.clipped, s.rejected), (n + 1, 0, 0));
        assert_eq!(out[0].probe, Some((Pt(5500, 2000), 1)));
        assert!(candidate.verify(&out).unwrap().is_empty());
    }

    #[test]
    fn departure_uses_actual_append_length_and_keeps_the_power_graph() {
        let mut q = coupon();
        q["board"]["rules"] = json!({"width_um":{"ALPHA":150},
            "power":{"neck_max_um":0,"paths":[{"net":"ALPHA",
              "terminals":["ALPHA3000.1","ALPHA17000.1"],"vias":1}]}});
        let lib = library().unwrap();
        let b = Board::compile(parse(&q["board"]).unwrap(), &lib).unwrap();
        let rows: Vec<Run> = parse(&q["routes"]).unwrap();
        assert_eq!(certify(&b, &rows, &q).unwrap()["ok"], true);
        let f = Fixture::default();
        let paths = [(Pt(2000, 0), Pt(2000, -2000))];
        let mut s = access_search(&q, &lib, &f, 1);
        let (candidate, out) = s.attempt(&b, &rows, "ALPHA", &[], &paths).unwrap().unwrap();
        assert_eq!(s.checks, 1);
        assert_eq!(s.additions[0]["added_um"], 2250);
        assert_eq!(s.additions[0]["from"], json!([4750, 4000]));
        assert_eq!(out[0].lines[0], rows[0].lines[0]);
        assert_eq!(out[0].lines[1], (Pt(4750, 4000), Pt(5000, 4000), 1));
        assert_eq!(out[0].lines[2], (Pt(5000, 4000), Pt(5000, 2000), 1));
        assert!(out[1] == rows[1]);
        assert_eq!(certify(&candidate, &out, &q).unwrap()["ok"], true);

        // Keep the same valid geometry but inject an invalid terminal graph.
        // The candidate's cold certification has to reject it, even with clear rays.
        q["board"]["rules"]["power"]["paths"][0]["terminals"][1] = json!("ALPHA3000.1");
        let bad = Board::compile(parse(&q["board"]).unwrap(), &lib).unwrap();
        assert!(certify(&bad, &rows, &q).is_err());
        let mut s = access_search(&q, &lib, &f, 1);
        assert!(
            s.attempt(&bad, &rows, "ALPHA", &[], &paths)
                .unwrap()
                .is_none()
        );
        assert_eq!((s.checks, s.rejected), (1, 1));
        assert!(s.additions.is_empty());
        assert!(run(&q, None).is_err());
    }
}
