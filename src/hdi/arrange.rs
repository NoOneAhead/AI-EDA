//! Bounded constraint-driven placement of HDI parts, in integer micrometres.
//! These checks also run on a cold board load and on incremental edits.
use super::*;
mod search;
#[cfg(test)]
mod tests;

// A mux can enable a previously unused pad. Check its new electrical role
// against the new schematic, and preserve every physical field and pin name.
fn land_pattern(part: &Part) -> Value {
    let mut pkg = part.package.clone();
    if let Some(data) = &mut pkg {
        for site in &mut data.sites {
            site.2.clear();
        }
    }
    json!(pkg)
}

/// The model can release specific reference designators in a verified parent.
/// Only the parent supplies positions. An edit may not silently unlock a part.
#[derive(Clone, Copy)]
pub(in crate::hdi) struct Retention<'a> {
    pub parent: &'a Value,
    pub before_probes: Option<&'a Value>,
    pub released: &'a Set<String>,
}

impl Retention<'_> {
    pub(in crate::hdi) fn place(&self, plan: &mut Value) -> Res<()> {
        retain_poses(&self.parent["board"]["parts"], plan, self.released)
    }
}

/// Select unchanged physical identities even when their pad bindings change.
/// Parent coordinates never enter the public declaration or its library objects.
pub(in crate::hdi) fn retain_poses(
    parent: &Value,
    plan: &mut Value,
    released: &Set<String>,
) -> Res<()> {
    let old: Vec<Part> = parse(parent)?;
    let by_id: Map<_, _> = old.iter().map(|p| (p.id.as_str(), p)).collect();
    let mut fixed = Set::new();
    let mut free = Set::new();
    let rows = plan["board"]["parts"]
        .as_array_mut()
        .ok_or("E_MODULE placements")?;
    for part in rows {
        if let Some(original) = by_id.get(part["id"].as_str().ok_or("E_MODULE part ID")?) {
            if released.contains(&original.id) {
                free.insert(&original.id);
                continue;
            }
            require(
                original.mpn == part["mpn"],
                &format!(
                    "keep_placement changed device {}. List changed refs in release_placement or remove keep_placement",
                    original.id
                ),
            )?;
            fixed.insert(&original.id);
            part["at"] = json!(original.at);
            part["rot"] = json!(original.rot);
        }
    }
    require(
        free.len() == released.len(),
        "release_placement must name surviving parent parts",
    )?;
    require(!fixed.is_empty(), "keep_placement has no surviving parts")?;
    plan["placement"]["fixed"] = json!(fixed);
    Ok(())
}

/// Recheck actual installed components after routing, fixture recovery and on
/// preview commit. Temporary fixed flags must never constrain a subsequent edit.
pub(in crate::hdi) fn check_retained(
    parent: &Value,
    child: &Value,
    released: &Set<String>,
) -> Res<usize> {
    let old: Vec<Part> = parse(parent)?;
    let new: Vec<Part> = parse(child)?;
    let by_id: Map<_, _> = old.iter().map(|p| (p.id.as_str(), p)).collect();
    let mut n = 0;
    let mut free = Set::new();
    for p in new {
        if let Some(prior) = by_id.get(p.id.as_str()) {
            if released.contains(&prior.id) {
                free.insert(&prior.id);
                continue;
            }
            require(
                prior.mpn == p.mpn
                    && prior.at == p.at
                    && prior.rot == p.rot
                    && prior.bottom == p.bottom
                    && land_pattern(prior) == land_pattern(&p),
                &format!(
                    "keep_placement could not retain {}. Remove keep_placement to allow a new layout",
                    p.id
                ),
            )?;
            n += 1;
        }
    }
    require(
        free.len() == released.len(),
        "release_placement did not match the final parts",
    )?;
    require(n > 0, "keep_placement has no surviving parts")?;
    Ok(n)
}

fn project(p: &Part, offset: Pt) -> Pt {
    let Pt(x, y) = offset;
    p.at.plus(Pt(if p.bottom { -x } else { x }, y).rotate(p.rot))
}

fn by_edge(side: &str, p: Pt, size: Pt) -> Option<i32> {
    match side {
        "top" => Some(p.1),
        "bottom" => Some(size.1 - p.1),
        "left" => Some(p.0),
        "right" => Some(size.0 - p.0),
        _ => None,
    }
}

pub(super) const BODY_EDGE_UM: i32 = 300;

pub(super) fn body_inside(d: &Deck, id: &str, body: Shape) -> bool {
    let Some((side, extra)) = d.overhang.get(id) else {
        return body.inside(d.size, BODY_EDGE_UM);
    };
    if !(0..=5000).contains(extra) || by_edge(side, Pt(0, 0), d.size).is_none() {
        return false;
    }
    // Permit a single specified side only. The other three margins, lands,
    // mask, drill and trace rules keep their original meaning.
    let margin = |dir: &str| if dir == side { -extra } else { 300 };
    body.lo.0 >= margin("left")
        && body.lo.1 >= margin("top")
        && d.size.0 - body.hi.0 >= margin("right")
        && d.size.1 - body.hi.1 >= margin("bottom")
        && body.hi.0 > 0
        && body.hi.1 > 0
        && body.lo.0 < d.size.0
        && body.lo.1 < d.size.1
}

fn bounded(p: Pt) -> bool {
    p.0.abs_diff(0) <= 500000 && p.1.abs_diff(0) <= 500000
}
fn hole_ok(at: Pt, diameter: i32, size: Pt) -> bool {
    bounded(at) && between(diameter) && Shape::circle(at, diameter).inside(size, 300)
}

pub(super) fn drills(d: &Deck, bodies: &[(Shape, usize)]) -> Res<Vec<(Pt, i32)>> {
    require(d.npth.len() + d.mounts.len() <= 500, "geometry limit")?;
    let owners: Map<_, _> = d
        .parts
        .iter()
        .enumerate()
        .map(|(i, p)| (&p.id, i))
        .collect();
    require(
        d.overhang.keys().all(|k| owners.contains_key(k)),
        "overhang owner",
    )?;
    let mut holes = d.npth.clone();
    let mut owner = vec![None; holes.len()];
    for (id, local, dia) in &d.mounts {
        let &i = owners.get(id).ok_or("E_HDI mount owner")?;
        require(bounded(*local), "mount position")?;
        let p = project(&d.parts[i], *local);
        let body = bodies[i].0;
        require(
            body.lo.0 <= p.0 && p.0 <= body.hi.0 && body.lo.1 <= p.1 && p.1 <= body.hi.1,
            "mount outside owner",
        )?;
        holes.push((p, *dia));
        owner.push(Some(i));
    }
    for (i, &(p, dia)) in holes.iter().enumerate() {
        require(hole_ok(p, dia, d.size), "geometry limit")?;
        let drill = Shape::circle(p, dia);
        require(
            holes[..i]
                .iter()
                .all(|&(q, t)| !drill.too_close(Shape::circle(q, t), 300))
                && bodies
                    .iter()
                    .enumerate()
                    .all(|(index, (body, _))| owner[i] == Some(index) || !body.touches(drill)),
            "NPTH keepout",
        )?;
    }
    Ok(holes)
}

// A side-entry block has a local -Y wire exit. Reserve the full width of
// the expanded case to the board edge for straight wire entry. This is a
// placement constraint. It does not prohibit traces under the wires.
pub(super) fn wire_exit(p: &Part) -> Option<i32> {
    let source = &p.package.as_ref()?.source;
    (source.get("termination_sha256").is_some() && source["mating"]["entry"] == "edge")
        .then_some(p.rot)
}

pub(super) fn access_area(mut body: Shape, exit: Option<i32>, size: Pt) -> Shape {
    match exit {
        Some(0) => body.lo.1 = 0,
        Some(90) => body.hi.0 = size.0,
        Some(180) => body.hi.1 = size.1,
        Some(270) => body.lo.0 = 0,
        _ => {}
    }
    body
}

// The body courtyard and the solder openings are separate sets. Two
// packages may pass both pairwise tests while a gull-wing toe is under
// the neighboring housing. Reserve its actual projection plus tolerance,
// retaining the separate courtyard rule between bodies.
pub(super) fn mounting_zone(p: &Part, mut body: Shape, exit: Option<i32>, size: Pt) -> Shape {
    if let Some(pkg) = &p.package {
        let c = Pt(pkg.court, pkg.court);
        body.lo = body.lo.plus(c);
        body.hi = body.hi.minus(c);
    }
    access_area(body, exit, size)
}
pub(super) fn covers(zone: Shape, face: usize, pin: &Pin, offset: Pt) -> bool {
    pin.land.as_ref().is_some_and(|land| {
        (pin.l == face || land.pth_um.is_some())
            && zone.touches(land.shape(pin.at.plus(offset), land.mask))
    })
}

fn edge_allowed(d: &Deck, p: &Part) -> bool {
    if let Some(rot) = wire_exit(p) {
        let side = match rot {
            0 => "top",
            90 => "right",
            180 => "bottom",
            270 => "left",
            _ => return false,
        };
        if p.bottom
            || !d
                .rules
                .edge
                .get(&p.id)
                .is_some_and(|opts| matches!(opts.as_slice(), [(s,_,_)] if s == side))
        {
            return false;
        }
    }
    d.rules.edge.get(&p.id).is_none_or(|options| {
        options.iter().any(|(side, dist, rot)| {
            p.rot == *rot
                && by_edge(side, p.at, d.size) == Some(*dist)
                && d.overhang.get(&p.id).is_none_or(|(name, _)| name == side)
        })
    })
}

fn valid_constraints(d: &Deck) -> Res<()> {
    for (k, options) in &d.rules.edge {
        require(
            d.parts.iter().any(|p| p.id == *k)
                && !options.is_empty()
                && options.len() <= 16
                && options.iter().all(|(side, dist, rot)| {
                    by_edge(side, Pt(0, 0), d.size).is_some()
                        && matches!(rot, 0 | 90 | 180 | 270)
                        && (0..=500000).contains(dist)
                }),
            "edge options",
        )?;
    }
    require(
        d.rules.near.len() <= 2048
            && d.rules
                .near
                .iter()
                .all(|(a, b, n)| a != b && (0..=1000000).contains(n)),
        "proximity limits",
    )
}

pub(super) fn verify(b: &Board) -> Res<()> {
    let d = &b.d;
    valid_constraints(d)?;
    for p in &d.parts {
        require(edge_allowed(d, p), &format!("edge {}", p.id))?;
    }
    if d.rules.near.is_empty() && d.rules.distance.is_empty() {
        return Ok(());
    }
    let mut names = Map::new();
    for (key, at) in d
        .parts
        .iter()
        .map(|p| (&p.id, p.at))
        .chain(b.pins.iter().map(|p| (&p.id, p.at)))
    {
        require(names.insert(key, at).is_none(), "ambiguous proximity key")?;
    }
    // Search and final replay must measure the same part origins or
    // transformed pad centres, including mirrored packages.
    for (x, y, lo, hi) in &d.rules.distance {
        let a = names.get(x).ok_or("E_HDI unknown distance target")?;
        let z = names.get(y).ok_or("E_HDI unknown distance target")?;
        require(
            x != y
                && *lo >= 0
                && lo <= hi
                && (i64::from(*lo).pow(2)..=i64::from(*hi).pow(2)).contains(&a.d2(*z)),
            &format!("part distance {x} {y}"),
        )?;
    }
    for (x, y, n) in &d.rules.near {
        let a = names.get(x).ok_or("E_HDI unknown proximity target")?;
        let z = names.get(y).ok_or("E_HDI unknown proximity target")?;
        require(
            a.d2(*z) <= i64::from(*n).pow(2),
            &format!("proximity {x} {y}"),
        )?;
    }
    Ok(())
}

type EdgeChoices = Map<String, Vec<(String, i32, i32)>>;

#[derive(Default, serde::Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Settings {
    step: Option<i32>,
    beam: Option<usize>,
    budget: Option<usize>,
    edge: EdgeChoices,
    near: Vec<(String, String, i32)>,
    fixed: Set<String>,
    npth: Vec<(String, Pt, i32)>,
    corridor: Option<i32>,
    escape_um: Map<String, i32>,
}

pub(super) struct EdgeTrial {
    pub name: &'static str,
    pub edges: EdgeChoices,
    pub beam: usize,
    pub spread: bool,
}

#[derive(Default)]
pub(super) struct SearchBudget {
    limit: usize,
    pub tried: usize,
    pub blocked: Option<String>,
    pub perimeter: bool,
    pub fitted: Vec<EdgeTrial>,
    pub guide: Option<(String, String)>,
    spread: bool,
    pack: bool,
    pocket_tried: usize,
    depth: usize,
}

pub(super) fn arrange(q: &Value) -> Res<Value> {
    measured(q, &mut SearchBudget::default(), false)
}

// Only an exhausted geometric frontier admits a new placement attempt.
// Malformed decks and exhausted budgets keep their original error.
pub(super) fn measured(q: &Value, meter: &mut SearchBudget, spread: bool) -> Res<Value> {
    *meter = SearchBudget {
        guide: meter.guide.take(),
        perimeter: meter.perimeter,
        fitted: std::mem::take(&mut meter.fitted),
        spread,
        ..SearchBudget::default()
    };
    let lib = library()?;
    let mut board = q["board"].clone();
    let parts = board["parts"].as_array_mut().ok_or("E_HDI_INPUT parts")?;
    let grouped = q.get("groups").is_some();
    require(
        (1..=if grouped { 384 } else { 128 }).contains(&parts.len()),
        "placement part count",
    )?;
    let mut unstated = Set::new();
    for p in parts {
        if p.get("at").is_none() {
            unstated.insert(p["id"].as_str().ok_or("E_HDI_INPUT id")?.to_owned());
            p["at"] = json!([0, 0]);
        }
    }
    let mut d: Deck = parse(&board)?;
    let opt: Settings = q
        .get("placement")
        .map(parse)
        .transpose()?
        .unwrap_or_default();
    for (id, sides) in opt.edge {
        require(
            d.rules.edge.insert(id, sides).is_none(),
            "duplicate edge constraint",
        )?;
    }
    d.rules.near.extend(opt.near);
    d.rules.fixed.extend(opt.fixed);
    d.mounts.extend(opt.npth);
    for p in &d.parts {
        if p.bind.values().any(|net| d.locked.contains(net)) {
            d.rules.fixed.insert(p.id.clone());
        }
    }
    require(
        d.rules.fixed.is_disjoint(&unstated),
        "fixed part missing at",
    )?;
    let step = opt.step.unwrap_or(250);
    let beam = opt.beam.unwrap_or(4);
    let budget = opt.budget.unwrap_or(600000);
    let corridor = opt.corridor.unwrap_or(4000);
    require(
        (50..=3000).contains(&step)
            && (1..=24).contains(&beam)
            && (1..=2_000_000).contains(&budget)
            && (0..=50000).contains(&corridor),
        "placement limits",
    )?;
    valid_constraints(&d)?;
    require(
        opt.escape_um
            .iter()
            .all(|(k, v)| !grouped && (0..=5000).contains(v) && d.parts.iter().any(|p| p.id == *k)),
        "escape reserve",
    )?;
    if grouped {
        return search::groups::solve(d, &lib, step, beam, budget, corridor, &q["groups"]);
    }
    meter.limit = budget;
    search::solve(d, &lib, step, beam, meter, corridor, &opt.escape_um)
}
