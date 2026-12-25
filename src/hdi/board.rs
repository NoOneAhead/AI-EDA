use super::*;
mod banks;
mod composite;
pub(in crate::hdi) mod stencil;
pub(super) mod two_layer;
#[derive(Clone, Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Land {
    /// Signed equal setbacks from a single corner in the local pad frame.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub chamfer_um: Option<Pt>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub extra_copper_um: Vec<[i32; 4]>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub paste_windows_um: Vec<[i32; 4]>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pth_um: Option<[i32; 3]>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub vip_um: Vec<[i32; 5]>,
    pub size: Pt,
    pub mask: Pt,
    pub paste: Pt,
    #[serde(default)]
    pub paste_offsets: Option<Vec<Pt>>,
    #[serde(default)]
    pub rect: bool,
    #[serde(default)]
    pub smd: bool,
}
impl Land {
    pub fn shape(&self, at: Pt, size: Pt) -> Shape {
        if self.rect {
            Shape::rect(at, size)
        } else {
            Shape::circle(at, size.0)
        }
    }
    fn check(&self) -> Res<()> {
        if let Some(Pt(cx, cy)) = self.chamfer_um {
            let c = cx.unsigned_abs();
            let (sx, sy) = (cx.signum(), cy.signum());
            require(
                self.rect
                    && !self.smd
                    && self.pth_um.is_none()
                    && self.extra_copper_um.is_empty()
                    && self.paste_windows_um.is_empty()
                    && c == cy.unsigned_abs()
                    && (2..=30000).contains(&c)
                    && between(c as i32)
                    && (c as i32) * 2 < self.size.0.min(self.size.1)
                    && between(self.size.0)
                    && between(self.size.1)
                    && between(self.paste.0)
                    && between(self.paste.1),
                "unsupported pad chamfer",
            )?;
            // Contain each window and VIP land (including its entire bounding box)
            // in the kept half-plane. Do this in pad-local coordinates.
            let contained = |Pt(x, y): Pt, w: i32, h: i32| {
                bounds(Pt(x, y))
                    && between(w)
                    && between(h)
                    && 2 * (sx * x + sy * y + c as i32) + w + h <= self.size.0 + self.size.1
            };
            require(
                self.paste_offsets
                    .as_deref()
                    .unwrap_or(&[Pt(0, 0)])
                    .iter()
                    .all(|&p| contained(p, self.paste.0, self.paste.1))
                    && self
                        .vip_um
                        .iter()
                        .all(|&[x, y, _, _, d]| contained(Pt(x, y), d, d)),
                "chamfer cuts paste or via",
            )?;
        }
        if !self.extra_copper_um.is_empty() || !self.paste_windows_um.is_empty() {
            return self.compound();
        }
        if self.pth_um.is_some() {
            require(
                !self.rect
                    && !self.smd
                    && self.vip_um.is_empty()
                    && self.paste == Pt(0, 0)
                    && self.paste_offsets.as_deref() == Some(&[])
                    && self.size.0 == self.size.1
                    && between(self.size.0)
                    && self.mask.0 == self.mask.1
                    && between(self.mask.0)
                    && self.mask.0 >= self.size.0,
                "through land, mask or paste",
            )?;
            return Ok(());
        }
        require(
            self.vip_um.len() <= 64 && (self.rect || self.vip_um.is_empty()),
            "exposed pad via array",
        )?;
        for Pt(x, y) in [self.size, self.mask, self.paste] {
            require(
                between(x) && between(y) && (self.rect || x == y),
                "pad geometry",
            )?
        }
        let Pt(x, y) = self.size;
        if let Some(w) = &self.paste_offsets {
            require(w.len() <= 64, "windows")?;
            for (i, &p) in w.iter().enumerate() {
                require(
                    bounds(p)
                        && 2 * p.0.abs() + self.paste.0 <= x
                        && 2 * p.1.abs() + self.paste.1 <= y
                        && (self.rect || p == Pt(0, 0))
                        && w[..i].iter().all(|&u| {
                            !self
                                .shape(p, self.paste)
                                .too_close(self.shape(u, self.paste), 80)
                        }),
                    "stencil bridge",
                )?
            }
        }
        require(
            (if self.smd {
                self.mask.0 < x && self.mask.1 < y
            } else {
                self.mask.0 >= x && self.mask.1 >= y
            }) && self.paste.0 <= x
                && self.paste.1 <= y,
            "mask/paste",
        )
    }
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Package {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub overhang_um: Option<i32>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub route_exclusion_um: Vec<[i32; 4]>,
    pub body: Pt,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub body_offset: Option<Pt>,
    pub height: i32,
    pub tolerance: i32,
    pub court: i32,
    pub kind: String,
    pub lands: Map<String, Land>,
    // Label, manufacturer's function, role, local position, land group.
    pub sites: Vec<(String, String, String, Pt, String)>,
    pub source: Value,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Part {
    pub id: String,
    pub mpn: String,
    pub at: Pt,
    #[serde(default)]
    pub rot: i32,
    #[serde(default)]
    pub bottom: bool,
    #[serde(default)]
    pub package: Option<Package>,
    #[serde(default)]
    pub bind: Map<String, String>,
}
#[derive(Clone, Serialize, Debug)]
pub struct Pin {
    pub id: String,
    pub name: String,
    pub net: String,
    pub role: String,
    pub at: Pt,
    pub l: usize,
    pub land: Option<Land>,
    pub array: bool,
}
impl Pin {
    pub fn shape(&self) -> Shape {
        let a = self.land.as_ref().unwrap();
        a.shape(self.at, a.size)
    }
}
fn bounds(p: Pt) -> bool {
    p.0.abs_diff(0) <= 500000 && p.1.abs_diff(0) <= 500000
}
fn part_number(name: &str) -> bool {
    if ident(name) {
        return true;
    }
    if name.len() > 80 {
        return false;
    }
    if let Some((base, suffix)) = name.split_once('#') {
        return ident(base)
            && !suffix.is_empty()
            && suffix.bytes().all(|b| b.is_ascii_alphanumeric());
    }
    // Catalog order codes can have multiple independent finish/packaging
    // suffixes. Preserve the original spelling, never broaden net identifiers.
    let Some((base, suffixes)) = name.split_once('(') else {
        return false;
    };
    ident(base)
        && suffixes
            .split('(')
            .all(|s| s.strip_suffix(')').is_some_and(ident))
}

impl Part {
    pub fn map(&self, lib: &Value, n: usize, bind: bool) -> Res<(Shape, Vec<Pin>)> {
        require(part_number(&self.mpn), "component order code")?;
        require(
            ident(&self.id) && bounds(self.at) && matches!(self.rot, 0 | 90 | 180 | 270),
            "placement",
        )?;
        let known = &lib["entries"][&self.mpn];
        let pkg: Package = if let Some(a) = &self.package {
            super::revision::validate(lib, &self.mpn, a)?;
            a.clone()
        } else {
            parse(known)?
        };
        let array = matches!(pkg.kind.as_str(), "BGA" | "CSP" | "WLCSP" | "LGA");
        require(
            pkg.source.is_object()
                && !pkg.sites.is_empty()
                && pkg.sites.len() <= 4096
                && body_dim(pkg.body.0)
                && body_dim(pkg.body.1)
                && pkg.body_offset.is_none_or(bounds)
                && (1..=30000).contains(&pkg.height)
                && (0..=3000).contains(&pkg.tolerance)
                && (0..=5000).contains(&pkg.court),
            "package",
        )?;
        let tr = |Pt(x, y): Pt| {
            self.at
                .plus(Pt(if self.bottom { -x } else { x }, y).rotate(self.rot))
        };
        let sz = |Pt(x, y)| {
            if self.rot % 180 == 0 {
                Pt(x, y)
            } else {
                Pt(y, x)
            }
        };
        let mut ids = Set::new();
        let mut pts = Set::new();
        let mut pins = Vec::new();
        for (id, name, role, pos, group) in &pkg.sites {
            require(
                bounds(*pos) && ident(id) && !name.is_empty() && ids.insert(id) && pts.insert(*pos),
                "duplicate or malformed site",
            )?;
            let isolated = matches!(
                role.as_str(),
                "unused" | "missing" | "nc" | "dnu" | "reserved"
            );
            require(
                isolated
                    || matches!(
                        role.as_str(),
                        "power" | "ground" | "signal" | "source" | "passive" | "output" | "input"
                    ),
                "role",
            )?;
            let net = self.bind.get(id);
            require(
                if isolated {
                    net.is_none()
                } else {
                    !bind || net.is_some_and(|s| ident(s))
                },
                &format!("binding {}.{id}", self.id),
            )?;
            let land = if role == "missing" {
                None
            } else {
                let mut a = pkg.lands.get(group).ok_or("E_LAND")?.clone();
                a.check()?;
                for [x, y, _, _, diameter] in &mut a.vip_um {
                    require(
                        between(*diameter)
                            && bounds(Pt(*x, *y))
                            && x.abs() * 2 + *diameter <= a.size.0
                            && y.abs() * 2 + *diameter <= a.size.1,
                        "VIP outside pad",
                    )?;
                    let offset = tr(Pt(*x, *y)).minus(self.at);
                    (*x, *y) = (offset.0, offset.1);
                }
                for r in a.extra_copper_um.iter_mut().chain(&mut a.paste_windows_um) {
                    let Pt(x, y) = tr(Pt(r[0], r[1])).minus(self.at);
                    let Pt(w, h) = sz(Pt(r[2], r[3]));
                    *r = [x, y, w, h];
                }
                a.chamfer_um = a.chamfer_um.map(|v| tr(v).minus(self.at));
                a.size = sz(a.size);
                a.mask = sz(a.mask);
                a.paste = sz(a.paste);
                if let Some(w) = &mut a.paste_offsets {
                    for p in w {
                        *p = tr(*p).minus(self.at)
                    }
                }
                Some(a)
            };
            pins.push(Pin {
                id: format!("{}.{id}", self.id),
                name: name.clone(),
                role: role.clone(),
                at: tr(*pos),
                l: if self.bottom { n } else { 1 },
                net: net.cloned().unwrap_or_default(),
                land,
                array,
            })
        }
        require(
            self.bind.keys().all(|k| ids.contains(k))
                && (!array
                    || pins
                        .iter()
                        .any(|p| p.id.ends_with(".A1") && p.land.is_some())),
            "unknown site or missing A1",
        )?;
        let e = 2 * (pkg.court + pkg.tolerance);
        Ok((
            Shape::rect(
                tr(pkg.body_offset.unwrap_or_default()),
                sz(pkg.body.plus(Pt(e, e))),
            ),
            pins,
        ))
    }
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct PowerZone {
    pub layer: usize,
    pub net: String,
    pub lo: Pt,
    pub hi: Pt,
}
impl PowerZone {
    pub fn shape(&self) -> Shape {
        Shape::rect(
            Pt((self.lo.0 + self.hi.0) / 2, (self.lo.1 + self.hi.1) / 2),
            Pt(self.hi.0 - self.lo.0, self.hi.1 - self.lo.1),
        )
    }
}
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct DiffPair {
    pub nets: [String; 2],
    pub target_ohm: f64,
    pub width_um: i32,
    pub gap_um: i32,
    pub max_skew_um: i32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub group: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub group_skew_um: Option<i32>,
}
#[derive(Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Deck {
    pub size: Pt,
    pub grid: i32,
    pub line: i32,
    pub gap: i32,
    pub process: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub through_um: Option<[i32; 3]>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub min_finished_um: Option<i32>,
    pub copper: Vec<i32>,
    pub dielectric: Vec<i32>,
    pub planes: Map<usize, String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub zones: Vec<PowerZone>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub outline: Vec<Pt>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub cutouts: Vec<(Pt, Pt)>,
    pub ground: String,
    pub parts: Vec<Part>,
    #[serde(default)]
    pub probes: Set<String>,
    #[serde(default)]
    pub pairs: Vec<(String, String, i32)>,
    #[serde(default)]
    pub npth: Vec<(Pt, i32)>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub mounts: Vec<(String, Pt, i32)>,
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub overhang: Map<String, (String, i32)>,
    #[serde(default)]
    pub strategy: String,
    #[serde(default)]
    pub budget: usize,
    #[serde(default)]
    pub locked: Set<String>,
    #[serde(default)]
    pub max_height: Option<i32>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub coupled: Vec<pair::Pair>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub diff_pairs: Vec<DiffPair>,
    #[serde(default, skip_serializing_if = "rules::Rules::empty")]
    pub rules: rules::Rules,
}
impl Deck {
    // Two outer copper faces on the reviewed mechanical-only ML23 coupon.
    // No implicit inner reference or default 200 um finished bore.
    pub(super) fn stack_allowed(&self) -> bool {
        match self.copper.len() {
            2 => {
                self.process == "ML23"
                    && two_layer::stack_allowed(self)
                    && self
                        .min_finished_um
                        .is_some_and(|d| (250..=300).contains(&d))
                    && self.line >= 150
                    && self.gap >= 150
                    && self.planes.is_empty()
                    && self.coupled.is_empty()
            }
            4 | 6 | 8 | 10 | 12 => true,
            _ => false,
        }
    }
}
pub struct Board {
    pub d: Deck,
    pub proc: Process,
    pub pins: Vec<Pin>,
    pub nets: Map<String, Vec<usize>>,
    pub bodies: Vec<(Shape, usize)>,
    // Search state only. Serialized decks always compile to full artwork rules.
    terminal_guide: bool,
    barrels: Vec<(usize, Via)>,
    face_blocks: Vec<(usize, std::ops::Range<usize>, Shape)>,
    pub routing_keepout: Vec<(std::ops::Range<usize>, Shape)>,
    pub holes: Vec<(Pt, i32)>,
    pub key: String,
}
/// Axis-aligned courtyards include placement tolerance. Two touching edges
/// are a conflict, so use the next strictly separating grid multiple.
/// These are relative moves for this pair only, never pre-approved edits.
fn courtyard_conflict(
    first: (&str, Shape),
    second: (&str, Shape),
    face: usize,
    grid: i32,
) -> String {
    let (a, b) = (first.1, second.1);
    let axis = |lo: i32, hi: i32, other_lo: i32, other_hi: i32| {
        let overlap = hi.min(other_hi) - lo.max(other_lo);
        let (neg, pos) = (hi - other_lo, other_hi - lo);
        let shift = (neg.min(pos) / grid + 1) * grid;
        (overlap, if neg <= pos { -shift } else { shift })
    };
    let (x, dx) = axis(a.lo.0, a.hi.0, b.lo.0, b.hi.0);
    let (y, dy) = axis(a.lo.1, a.hi.1, b.lo.1, b.hi.1);
    format!(
        "E_HDI courtyard conflict parts={},{} layer={face} overlap_um=[{x},{y}] \
         first_relative_to_second_um=[[{dx},0],[0,{dy}]] recheck_required",
        first.0, second.0
    )
}

impl Board {
    pub fn barrels<'a>(&'a self, runs: &'a [Run]) -> impl Iterator<Item = (&'a str, &'a Via)> {
        runs.iter()
            .flat_map(|r| r.vias.iter().map(move |v| (r.net.as_str(), v)))
            .chain(
                self.barrels
                    .iter()
                    .map(|(i, v)| (self.pins[*i].net.as_str(), v)),
            )
    }
    pub fn fixed_barrels(&self) -> &[(usize, Via)] {
        &self.barrels
    }
    pub fn n(&self) -> usize {
        self.d.copper.len()
    }
    /// Effective process for both placement and final copper, including
    /// the supplier window chosen by this actual stack and drill schedule.
    pub(super) fn process(d: &Deck, lib: &Value) -> Res<Process> {
        let mut proc: Process = parse(&lib["entries"][&d.process])?;
        let n = d.copper.len();
        if n == 2 && two_layer::accepts(d.through_um) {
            // The legacy coupon is replayed under its original process only.
            let rule = &two_layer::with_copper(Some(&json!(d.copper)))?["laminate"]["supplier"];
            proc.hole_gap = proc
                .hole_gap
                .max(parse::<i32>(&rule["drill_spacing_min_um"])?);
            proc.mask_bridge = proc.mask_bridge.max(parse::<i32>(&rule["dam_min_um"])?);
        }
        Ok(proc)
    }
    pub fn compile(d: Deck, lib: &Value) -> Res<Self> {
        let proc = Self::process(&d, lib)?;
        let n = d.copper.len();
        require(
            d.stack_allowed()
                && matches!(d.rules.probe_opening(), 560 | 580 | 600)
                && d.rules
                    .drill_reserve_um
                    .is_none_or(|v| (1..=5000).contains(&v))
                && 2 * proc.buildup < n
                && d.dielectric.len() == n - 1
                && d.copper.iter().all(|&x| (9..=105).contains(&x))
                && d.dielectric.iter().all(|&x| (40..=2000).contains(&x)),
            "stack",
        )?;
        require(
            d.line >= proc.min_line + 2 * proc.etch
                && d.gap >= proc.min_gap + 2 * proc.etch
                && between(d.line)
                && d.line <= 1000
                && d.gap <= 1000
                && (25..=500).contains(&d.grid)
                && d.budget <= 2000000
                && matches!(
                    d.strategy.as_str(),
                    "" | "center" | "peripheral" | "channel"
                ),
            "process or budget",
        )?;
        require(
            bounds(d.size)
                && d.rules.edge_valid(d.size)
                && d.size.0 >= 2000
                && d.size.1 >= 2000
                && !d.parts.is_empty()
                && d.parts.len() <= 2000
                && d.planes.keys().all(|&l| 1 < l && l < n)
                && (d.outline.is_empty()
                    || ((4..=64).contains(&d.outline.len())
                        && d.outline.iter().all(|p| {
                            (0..=d.size.0).contains(&p.0) && (0..=d.size.1).contains(&p.1)
                        })))
                && d.cutouts.len() <= 32
                && d.cutouts.iter().all(|&(lo, hi)| {
                    lo.0 >= 0
                        && lo.1 >= 0
                        && hi.0 <= d.size.0
                        && hi.1 <= d.size.1
                        && lo.0 < hi.0
                        && lo.1 < hi.1
                }),
            "board or planes",
        )?;
        let mut nets: Map<String, Vec<usize>> = Map::new();
        let mut pins = Vec::new();
        let mut bodies: Vec<(Shape, usize)> = Vec::new();
        let mut access = Vec::new();
        let mut routing_keepout = Vec::new();
        let mut face_blocks = vec![];
        let mut ids = Set::new();
        let mut banks = banks::Banks::default();
        for part in &d.parts {
            banks.add(part)?;
            let (body, pp) = part.map(lib, n, true)?;
            let h = part.package.as_ref().map(|a| a.height).unwrap_or_else(|| {
                lib["entries"][&part.mpn]["height"]
                    .as_i64()
                    .unwrap_or_default() as i32
            });
            let face = if part.bottom { n } else { 1 };
            if !ids.insert(&part.id) {
                return Err(format!("E_HDI duplicate part id={}", part.id));
            }
            if !arrange::body_inside(&d, &part.id, body) {
                return Err(format!(
                    "E_HDI courtyard outside part={} bounds_um=[{},{},{},{}] board_um=[{},{}]",
                    part.id, body.lo.0, body.lo.1, body.hi.0, body.hi.1, d.size.0, d.size.1
                ));
            }
            if let Some(max) = d.max_height.filter(|&m| h > m) {
                return Err(format!(
                    "E_HDI height part={} height_um={h} max_um={max}",
                    part.id
                ));
            }
            let occupied = arrange::access_area(body, arrange::wire_exit(part), d.size);
            if let Some(i) = access
                .iter()
                .position(|&(s, l)| l == face && occupied.touches(s))
            {
                if !body.touches(bodies[i].0) {
                    return Err(format!(
                        "E_LAYOUT wire access obstructed between {} and {}",
                        d.parts[i].id, part.id
                    ));
                }
                return Err(courtyard_conflict(
                    (&d.parts[i].id, bodies[i].0),
                    (&part.id, body),
                    face,
                    d.grid,
                ));
            }
            access.push((occupied, face));
            bodies.push((body, face));
            let first = pins.len();
            for p in pp.into_iter().filter(|p| p.land.is_some()) {
                if !p.net.is_empty() {
                    nets.entry(p.net.clone()).or_default().push(pins.len())
                }
                pins.push(p)
            }
            let exclusions = if let Some(pkg) = part.package.as_ref() {
                pkg.route_exclusion_um.clone()
            } else {
                lib["entries"][&part.mpn]
                    .get("route_exclusion_um")
                    .map(parse)
                    .transpose()?
                    .unwrap_or_default()
            };
            require(exclusions.len() <= 32, "package exclusion count")?;
            for [x, y, z, t] in exclusions {
                let lo = Pt(x, y);
                let hi = Pt(z, t);
                require(
                    bounds(lo)
                        && bounds(hi)
                        && x < z
                        && y < t
                        && (z - x) % 2 == 0
                        && (t - y) % 2 == 0,
                    "package exclusion rectangle",
                )?;
                let center = Pt(
                    if part.bottom {
                        -(x + z) / 2
                    } else {
                        (x + z) / 2
                    },
                    (y + t) / 2,
                )
                .rotate(part.rot);
                let size = if part.rot % 180 == 0 {
                    Pt(z - x, t - y)
                } else {
                    Pt(t - y, z - x)
                };
                face_blocks.push((
                    face,
                    first..pins.len(),
                    Shape::rect(part.at.plus(center), size),
                ));
            }
            if let Some(&size) = d.rules.routing_keepout.get(&part.id) {
                require(
                    between(size.0) && between(size.1),
                    "routing keepout dimensions",
                )?;
                let span = if part.rot % 180 == 0 {
                    size
                } else {
                    Pt(size.1, size.0)
                };
                let window = Shape::rect(part.at, span);
                require(window.inside(d.size, 0), "routing keepout outside board")?;
                routing_keepout.push((first..pins.len(), window));
            }
        }
        require(pins.len() <= 12000, "geometry limit")?;
        if d.rules.guard_mounts {
            for (part, &(body, face)) in d.parts.iter().zip(&bodies) {
                let zone = arrange::mounting_zone(part, body, arrange::wire_exit(part), d.size);
                let own = format!("{}.", part.id);
                if let Some(pin) = pins
                    .iter()
                    .find(|p| arrange::covers(zone, face, p, Pt(0, 0)) && !p.id.starts_with(&own))
                {
                    return Err(format!(
                        "E_LAYOUT {} covers solder opening {} on layer {face}. Increase spacing or change orientation",
                        part.id, pin.id
                    ));
                }
            }
        }
        let holes = arrange::drills(&d, &bodies)?;
        require(
            face_blocks
                .iter()
                .all(|(_, _, w)| holes.iter().all(|&(p, d)| !w.touches(Shape::circle(p, d)))),
            "package exclusion hole",
        )?;
        require(
            routing_keepout.len() == d.rules.routing_keepout.len()
                && routing_keepout.iter().all(|(_, w)| {
                    holes
                        .iter()
                        .all(|&(p, dia)| !w.touches(Shape::circle(p, dia)))
                }),
            "routing keepout owner or hole",
        )?;
        for (name, ix) in &nets {
            let sources = banks.count(name, &pins, ix)?;
            let count = |role: &str| ix.iter().filter(|&&i| pins[i].role == role).count();
            require(
                ix.len() + usize::from(d.probes.contains(name)) >= 2
                    && count("output") <= 1
                    && sources <= 1
                    && (count("power") == 0 || (sources == 1 && *name != d.ground && !name.starts_with("GND_")))
                    && (count("ground") == 0 || (sources == 1 && (*name == d.ground || name.starts_with("GND_")))),
                &format!("ERC {name}"),
            )?
        }
        require(
            d.probes
                .iter()
                .chain(d.planes.values())
                .chain(d.zones.iter().map(|z| &z.net))
                .all(|k| nets.contains_key(k))
                && d.pairs.iter().all(|(a, b, x)| {
                    a != b
                        && *x >= 0
                        && nets.contains_key(a)
                        && nets.contains_key(b)
                        && !d.planes.values().any(|k| k == a || k == b)
                }),
            "unknown net or pair",
        )?;
        require(d.zones.len() <= 32, "too many power zones")?;
        require(d.diff_pairs.len() <= 64, "too many diff_pairs")?;
        let mut diff_nets = Set::new();
        for dp in &d.diff_pairs {
            require(
                dp.nets[0] != dp.nets[1]
                    && diff_nets.insert(&dp.nets[0])
                    && diff_nets.insert(&dp.nets[1])
                    && nets.contains_key(&dp.nets[0])
                    && nets.contains_key(&dp.nets[1])
                    && !d.planes.values().any(|k| k == &dp.nets[0] || k == &dp.nets[1])
                    && dp.target_ohm.is_finite()
                    && (50.0..=150.0).contains(&dp.target_ohm)
                    && dp.width_um >= d.line
                    && dp.width_um <= 1000
                    && dp.width_um % 2 == 0
                    && dp.gap_um >= d.gap
                    && dp.gap_um <= 1000
                    && dp.gap_um % 2 == 0
                    && (0..=50_000).contains(&dp.max_skew_um)
                    && dp.group.as_ref().is_none_or(|g| ident(g))
                    && dp.group_skew_um.is_none_or(|s| (0..=50_000).contains(&s)),
                "invalid diff_pair specification",
            )?;
        }
        for (i, z) in d.zones.iter().enumerate() {
            let s = z.shape();
            let w = z.hi.0 - z.lo.0;
            let h = z.hi.1 - z.lo.1;
            require(
                1 < z.layer
                    && z.layer < n
                    && !d.planes.contains_key(&z.layer)
                    && w >= 600
                    && h >= 600
                    && w % 2 == 0
                    && h % 2 == 0
                    && s.inside(d.size, d.rules.copper_edge()),
                "invalid split power zone",
            )?;
            for prev in &d.zones[..i] {
                if prev.layer == z.layer && prev.net != z.net {
                    let gap = d.gap.max(
                        d.rules
                            .clearance
                            .get(&z.net)
                            .copied()
                            .unwrap_or(d.gap)
                            .max(d.rules.clearance.get(&prev.net).copied().unwrap_or(d.gap)),
                    );
                    require(
                        !s.too_close(prev.shape(), gap),
                        "overlapping split power zones",
                    )?;
                }
            }
        }
        let key = hash(&json!([&d, &proc, &pins]).to_string());
        let mut barrels = vec![];
        for (i, p) in pins.iter().enumerate() {
            let land = p.land.as_ref().unwrap();
            let mut add = |at: Pt, tool: i32, finished: i32, diameter: i32, vip: bool| -> Res<()> {
                require(
                    between(tool)
                        && between(finished)
                        && between(diameter)
                        && tool > finished
                        && diameter > tool
                        && (tool - finished) % 2 == 0,
                    "component barrel sizing",
                )?;
                barrels.push((
                    i,
                    Via {
                        at,
                        tool,
                        finished,
                        land: diameter,
                        first: 1,
                        last: n,
                        plate: (tool - finished) / 2,
                        anti: (diameter
                            + 2 * d
                                .gap
                                .max(d.rules.clearance.get(&p.net).copied().unwrap_or(0)))
                        .max(tool + 2 * proc.hole_gap),
                        drill: Drill::Through,
                        filled: vip,
                        capped: vip,
                        vip,
                        nfp: Set::new(),
                        backdrill: None,
                    },
                ));
                Ok(())
            };
            if let Some([tool, finished, plate]) = land.pth_um {
                add(p.at, tool, finished, land.size.0, false)?;
                require((tool - finished) / 2 == plate, "component hole plating")?;
            }
            for &[x, y, tool, finished, diameter] in &land.vip_um {
                add(p.at.plus(Pt(x, y)), tool, finished, diameter, true)?;
            }
        }
        let b = Self {
            terminal_guide: false,
            barrels,
            face_blocks,
            d,
            proc,
            pins,
            nets,
            bodies,
            routing_keepout,
            holes,
            key,
        };
        if let Some(minimum) = b.d.min_finished_um {
            require((1..=30_000).contains(&minimum), "minimum finished bore")?;
        }
        if let Some(dimensions) = b.d.through_um {
            require(
                dimensions.into_iter().all(between),
                "through via dimensions",
            )?;
            b.validate(&b.via(Pt(0, 0), None))?;
        }
        b.constraints(lib)?;
        World::new(&b)?;
        Ok(b)
    }
    pub fn npth_voids(&self) -> impl Iterator<Item = Shape> + '_ {
        self.holes
            .iter()
            .map(|&(at, t)| Shape::circle(at, self.d.rules.npth_antipad(t)))
    }
    pub fn planes_for(&self, k: &str) -> Vec<usize> {
        self.d
            .planes
            .iter()
            .filter_map(|(&l, net)| (net == k).then_some(l))
            .collect()
    }
    // Distance is between copper centrelines in half micrometres. Ties use
    // the lower layer number. Nearest reference is geometric, not a field solution.
    pub fn reference(&self, k: &str, layer: usize) -> Option<usize> {
        let z = |l: usize| {
            self.d.copper[..l - 1]
                .iter()
                .chain(&self.d.dielectric[..l - 1])
                .sum::<i32>()
                * 2
                + self.d.copper[l - 1]
        };
        if !(1..=self.n()).contains(&layer) {
            return None;
        }
        let target = z(layer);
        self.d
            .planes
            .iter()
            .filter_map(|(&l, net)| (net == k).then_some(l))
            .min_by_key(|&l| target.abs_diff(z(l)))
    }
    // Only a temporary terminal template, never a manufacturing deck. Keep
    // the explicit web and process rules while placing coarse launches.
    // Transfer on a freshly compiled target must close all residual deficits.
    pub(super) fn terminal_template(mut self) -> Self {
        self.terminal_guide = true;
        self
    }
    pub fn plane_web(&self) -> i32 {
        let floor = self
            .d
            .rules
            .artwork_inspection
            .filter(|_| !self.terminal_guide)
            .map_or(self.proc.min_line, |spec| spec.plane_web(self.proc.etch));
        self.d
            .rules
            .plane_web_um
            .unwrap_or(self.proc.min_line)
            .max(self.proc.min_line)
            .max(floor)
    }
    pub fn web_clear(&self, l: usize, plane: &str, k: &str, v: &Via, net: &str, z: &Via) -> bool {
        if k == plane && net == plane {
            return true;
        }
        let a = if plane == k { v.pad(l) } else { v.anti };
        let c = if plane == net { z.pad(l) } else { z.anti };
        if self.d.rules.plane_web_um.is_some() || self.d.rules.artwork_inspection.is_some() {
            return v.at.d2(z.at) * 4 >= i64::from(a + c + 2 * self.plane_web()).pow(2);
        }
        v.at.d2(z.at) >= i64::from((a + c) / 2 + self.proc.min_line).pow(2)
    }
    pub fn plane(&self, k: &str) -> Option<usize> {
        self.d.planes.iter().find(|(_, s)| *s == k).map(|(&l, _)| l)
    }
}

#[derive(Clone, Serialize, Deserialize, Default, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Run {
    #[serde(default, skip_serializing_if = "Map::is_empty")]
    pub width_um: Map<usize, i32>,
    pub net: String,
    #[serde(default)]
    pub lines: Vec<(Pt, Pt, usize)>,
    #[serde(default)]
    pub vias: Vec<Via>,
    #[serde(default)]
    pub probe: Option<(Pt, usize)>,
}
impl Run {
    pub fn length(&self) -> i64 {
        self.lines
            .iter()
            .map(|(a, b, _)| (a.d2(*b) as f64).sqrt().round() as i64)
            .sum()
    }
}
#[derive(Clone)]
pub struct Mark {
    pub k: String,
    pub s: Shape,
    pub l: usize,
    pub pin: Option<usize>,
    pub via: Option<usize>,
    pub mask: Option<Shape>,
}
#[derive(Clone)]
pub struct World<'a> {
    pub b: &'a Board,
    pub marks: Vec<Mark>,
    pub holes: Vec<(String, Via)>,
    pub probes: Vec<Pt>,
    pub(super) max_antipad_excess: i32,
    bins: std::collections::HashMap<(usize, i32, i32), Vec<usize>>,
}
fn cells(s: Shape, g: i32) -> impl Iterator<Item = (i32, i32)> {
    let r = s.radius + g;
    ((s.lo.0 - r) / 800..=(s.hi.0 + r) / 800)
        .flat_map(move |x| ((s.lo.1 - r) / 800..=(s.hi.1 + r) / 800).map(move |y| (x, y)))
}
impl<'a> World<'a> {
    pub fn new(b: &'a Board) -> Res<Self> {
        let mut w = Self {
            b,
            marks: vec![],
            holes: vec![],
            bins: Default::default(),
            probes: vec![],
            max_antipad_excess: 0,
        };
        let dam = b.mask_dam();
        for (i, p) in b.pins.iter().enumerate() {
            let a = p.land.as_ref().unwrap();
            let m = a.shape(p.at, a.mask);
            let clear = w.clear_site("", p.shape(), p.l, Some(i));
            if !clear
                || w.near(m, p.l, dam)
                    .any(|(_, o)| o.mask.is_some_and(|u| m.too_close(u, dam)))
            {
                let mut cause = "boundary or exclusion".to_string();
                for other in w.marks.iter().filter(|mark| mark.l == p.l) {
                    let Some(j) = other.pin else { continue };
                    let gap = b.d.gap.max(b.spacing(&other.k));
                    if !clear && p.shape().too_close(other.s, gap) {
                        cause = format!(
                            "copper {} clearance_um={:.1} minimum={gap}",
                            b.pins[j].id,
                            p.shape().clearance(other.s)
                        );
                        break;
                    } else if let Some(mask) = other.mask
                        && m.too_close(mask, dam)
                    {
                        cause = format!(
                            "mask {} clearance_um={:.1} minimum={dam}",
                            b.pins[j].id,
                            m.clearance(mask)
                        );
                        break;
                    }
                }
                return Err(format!(
                    "E_HDI pad/bridge {} at {:?} layer {} {cause}",
                    p.id, p.at, p.l
                ));
            }
            w.add(Mark {
                k: p.net.clone(),
                s: p.shape(),
                l: p.l,
                pin: Some(i),
                via: None,
                mask: Some(m),
            });
            for &[dx, dy, cx, cy] in &a.extra_copper_um {
                let pt = p.at.plus(Pt(dx, dy));
                let copper = Shape::rect(pt, Pt(cx, cy));
                let opening = Shape::rect(pt, Pt(cx, cy).plus(a.mask.minus(a.size)));
                require(
                    w.clear_site("", copper, p.l, Some(i))
                        && w.near(opening, p.l, dam).all(|(_, o)| {
                            o.pin == Some(i) || o.mask.is_none_or(|s| !opening.too_close(s, dam))
                        }),
                    &format!("compound pad/bridge {}", p.id),
                )?;
                w.add(Mark {
                    k: p.net.clone(),
                    s: copper,
                    l: p.l,
                    pin: Some(i),
                    via: None,
                    mask: Some(opening),
                });
            }
        }
        // Fixed barrels live in the same spatial and connectivity index as
        // routed holes. They belong to the component and cannot be ripped up.
        for (i, v) in b.fixed_barrels() {
            let p = &b.pins[*i];
            b.check_barrel(v, true)?;
            require(
                w.can_drill(&p.net, v, Some(*i)),
                &format!("component hole conflict {} {:?}", p.id, v.at),
            )?;
            let h = w.holes.len();
            let land = p.land.as_ref().ok_or("E_PTH missing land")?;
            for l in v.layers() {
                let opposite = land.pth_um.is_some() && l != p.l && (l == 1 || l == b.n());
                let mask = opposite.then(|| land.shape(p.at, land.mask));
                if let Some(m) = mask {
                    require(
                        w.near(m, l, dam).all(|(_, other)| {
                            other.mask.is_none_or(|window| !m.too_close(window, dam))
                        }),
                        "component reverse mask bridge",
                    )?;
                }
                w.add(Mark {
                    k: p.net.clone(),
                    s: Shape::circle(v.at, v.pad(l)),
                    l,
                    pin: Some(*i),
                    via: Some(h),
                    mask,
                });
            }
            w.add_barrel(&p.net, v);
        }
        Ok(w)
    }
    fn add_barrel(&mut self, k: &str, v: &Via) {
        let smallest = if v.nfp.is_empty() { v.land } else { v.tool };
        self.max_antipad_excess = self.max_antipad_excess.max(v.anti - smallest);
        self.holes.push((k.to_owned(), v.clone()));
    }
    fn add(&mut self, m: Mark) {
        // An NSMD opening may cross a bin boundary even when its copper
        // does not. Index both extents for the opt-in mask rules.
        let rules = &self.b.d.rules;
        let halo = if (rules.mask_dam_um.is_some() || rules.through_opening_um.is_some())
            && let Some(window) = m.mask
        {
            let delta = window.hi.minus(m.s.hi);
            (window.radius - m.s.radius + delta.0.max(delta.1)).max(0)
        } else {
            0
        };
        for (x, y) in cells(m.s, halo) {
            self.bins
                .entry((m.l, x, y))
                .or_default()
                .push(self.marks.len())
        }
        self.marks.push(m)
    }
    pub fn near(&self, s: Shape, l: usize, g: i32) -> impl Iterator<Item = (usize, &Mark)> {
        cells(s, g)
            .filter_map(move |(x, y)| self.bins.get(&(l, x, y)))
            .flatten()
            .map(|&i| (i, &self.marks[i]))
    }
    pub fn clear(&self, k: &str, s: Shape, l: usize) -> bool {
        self.clear_site(k, s, l, None)
            && self.b.d.zones.iter().all(|z| {
                z.layer != l
                    || z.net == k
                    || !s.too_close(z.shape(), self.b.spacing(k).max(self.b.spacing(&z.net)))
            })
    }
    fn clear_site(&self, k: &str, s: Shape, l: usize, pad: Option<usize>) -> bool {
        let d = &self.b.d;
        s.inside(d.size, d.rules.copper_edge())
            && !self.b.no_trace(s, l, pad)
            && self.b.face_blocks.iter().all(|(layer, owner, window)| {
                *layer != l || pad.is_some_and(|i| owner.contains(&i)) || !window.touches(s)
            })
            && self
                .b
                .holes
                .iter()
                .all(|&(p, t)| !s.too_close(Shape::circle(p, t), d.rules.npth_clearance()))
            && self
                .near(
                    s,
                    l,
                    if d.rules.clearance.is_empty() {
                        d.gap
                    } else {
                        2000
                    },
                )
                .all(|(_, m)| {
                    (pad.is_some() && pad == m.pin && m.via.is_none())
                        || (!k.is_empty() && k == m.k)
                        || !s.too_close(m.s, self.b.spacing(k).max(self.b.spacing(&m.k)))
                })
    }
    pub fn drill(&self, k: &str, v: &Via) -> bool {
        self.can_drill(k, v, None)
    }
    fn can_drill(&self, k: &str, v: &Via, owner: Option<usize>) -> bool {
        let b = self.b;
        let opening = b.d.rules.through_opening_um.filter(|_| owner.is_none());
        if opening.is_some_and(|diameter| !v.accepts_opening(b.n(), diameter)) {
            return false;
        }
        let s = Shape::circle(v.at, v.anti);
        if k != b.d.ground
            && !b.d.coupled.is_empty()
            && self.marks.iter().any(|m| {
                m.k != k
                    && m.pin.is_none()
                    && m.via.is_none()
                    && s.touches(m.s)
                    && b.d
                        .coupled
                        .iter()
                        .any(|c| v.layers().contains(&c.reference) && c.nets.contains(&m.k))
            })
        {
            return false;
        }
        if !s.inside(b.d.size, 450) {
            return false;
        }
        for l in v.layers() {
            let t = Shape::circle(v.at, v.pad(l));
            if !self.clear_site(k, t, l, owner)
                || b.face_blocks
                    .iter()
                    .any(|(layer, _, w)| *layer == l && w.touches(t))
            {
                return false;
            }
            let extra = if b.d.rules.clearance.is_empty() {
                400.max(2 * b.d.gap + b.plane_web())
            } else {
                4200
            };
            let extra =
                if b.d.rules.plane_web_um.is_some() || b.d.rules.artwork_inspection.is_some() {
                    // The index contains actual pads, not the larger antipads.
                    // Include the worst previous pad-to-antipad delta and the
                    // independent mechanical drilling allowance.
                    extra
                        .max((v.anti - v.pad(l) + self.max_antipad_excess + 1) / 2 + b.plane_web())
                        .max(b.proc.hole_gap + b.d.rules.drill_reserve_um.unwrap_or(0))
                } else {
                    extra
                };
            let window = opening
                .filter(|_| l == 1 || l == b.n())
                .map(|d| Shape::circle(v.at, d));
            let reach = if window.is_some() {
                extra.max(b.mask_dam())
            } else {
                extra
            };
            for (_, m) in self.near(t, l, reach) {
                if owner.is_some() && m.pin == owner && m.via.is_none() {
                    continue;
                }
                if owner.is_some()
                    && m.pin != owner
                    && m.pin.is_some()
                    && t.too_close(m.s, b.spacing(k).max(b.spacing(&m.k)))
                {
                    return false;
                }
                if let Some(h) = m.via {
                    let (net, z) = &self.holes[h];
                    if !b.compatible(v, z) {
                        return false;
                    }
                    if let Some(plane) = b.d.planes.get(&l)
                        && !b.web_clear(l, plane, k, v, net, z)
                    {
                        return false;
                    }
                    for zone in b.d.zones.iter().filter(|zn| zn.layer == l) {
                        if (zone.shape().touches(t) || zone.shape().touches(m.s))
                            && !b.web_clear(l, &zone.net, k, v, net, z)
                        {
                            return false;
                        }
                    }
                }
                if let Some(a) = window
                    && (m.mask.is_some_and(|mask| a.too_close(mask, b.mask_dam()))
                        || m.via.is_some() && a.too_close(m.s, b.proc.mask_bridge))
                {
                    return false;
                }
                // Keep the original copper-to-opening rule even for a via
                // whose opening is smaller than its annular land.
                if let Some(mask) = m.mask
                    && t.too_close(mask, b.proc.mask_bridge)
                    && !(owner.is_none()
                        && v.vip
                        && k == m.k
                        && m.pin.is_some_and(|i| {
                            b.pins[i].at == v.at
                                && b.pins[i]
                                    .land
                                    .as_ref()
                                    .is_some_and(|a| a.pth_um.is_none() && a.vip_um.is_empty())
                        }))
                {
                    return false;
                }
                if v.nfp.contains(&l) && m.s.touches(t) {
                    return false;
                }
            }
        }
        true
    }
    pub fn terminal(&self, k: &str, p: Pt, l: usize) -> bool {
        let t = Shape::circle(p, 500);
        let window = Shape::circle(p, self.b.d.rules.probe_opening());
        let dam = self.b.mask_dam();
        self.clear(k, t, l)
            && self.b.bodies.iter().all(|(b, _)| !b.too_close(t, 250))
            && self.probes.iter().all(|&u| p.d2(u) >= 900 * 900)
            && self
                .near(t, l, 200.max(dam + window.radius - t.radius))
                .all(|(_, m)| {
                    m.mask.is_none_or(|a| !a.too_close(window, dam))
                        && (m.via.is_none()
                            || (!m.s.too_close(t, 100)
                                && (self.b.d.rules.through_opening_um.is_none()
                                    || !m.s.too_close(window, self.b.proc.mask_bridge))))
                })
    }
    pub fn insert(&mut self, r: &Run) -> Res<()> {
        let b = self.b;
        let k = &r.net;
        require(b.nets.contains_key(k), "unexpected net")?;
        let ceiling =
            b.d.rules
                .power
                .as_ref()
                .and_then(|p| p["spread_max_um"].as_i64())
                .filter(|v| (2..=1600).contains(v))
                .unwrap_or(0) as i32;
        require(
            r.width_um.iter().all(|(i, &width)| {
                let Some(&(_, _, l)) = r.lines.get(*i) else {
                    return false;
                };
                let ground = k == &b.d.ground
                    && (2..=b.n()).contains(&l)
                    && !b.d.planes.contains_key(&l)
                    && b.d.rules.ground_fill_width_um.is_some_and(|top| {
                        top == width
                            || l == b.n()
                                && width % 2 == 0
                                && width <= top
                                && b.d
                                    .rules
                                    .ground_pour_pitch_um
                                    .is_some_and(|p| width >= p.max(b.d.line))
                    });
                let power_pour = (b.plane(k).is_some()
                    || b.d.zones.iter().any(|zn| zn.net == *k))
                    && width % 2 == 0
                    && (b.d.line..=600).contains(&width);
                ground
                    || power_pour
                    || (b.d.rules.power.is_some()
                        && b.d.rules.width_um.contains_key(k)
                        && between(width)
                        && (b.d.line..=b.width(k).max(ceiling)).contains(&width))
            }),
            "invalid local width or trace index",
        )?;
        for (i, &(a, z, l)) in r.lines.iter().enumerate() {
            require(
                l > 0
                    && l <= b.n()
                    && !b.d.planes.contains_key(&l)
                    && bounds(a)
                    && bounds(z)
                    && a != z
                    && (a.0 == z.0 || a.1 == z.1 || a.0.abs_diff(z.0) == a.1.abs_diff(z.1)),
                "line",
            )?;
            let s = Shape::stroke(a, z, b.trace_width(r, i));
            require(
                self.clear(k, s, l)
                    && self.near(s, l, 0).all(|(_, m)| {
                        m.via
                            .is_none_or(|h| !self.holes[h].1.nfp.contains(&l) || !s.touches(m.s))
                    }),
                &format!("spacing {k} L{l} {a:?}"),
            )?;
            self.add(Mark {
                k: k.clone(),
                s,
                l,
                pin: None,
                via: None,
                mask: None,
            })
        }
        for v in &r.vias {
            b.validate(v)?;
            require(
                bounds(v.at) && self.drill(k, v),
                &format!("via conflict {k} {:?}", v.at),
            )?;
            let h = self.holes.len();
            for l in v.layers() {
                self.add(Mark {
                    k: k.clone(),
                    s: Shape::circle(v.at, v.pad(l)),
                    l,
                    pin: None,
                    via: Some(h),
                    mask: b
                        .d
                        .rules
                        .through_opening_um
                        .filter(|_| l == 1 || l == b.n())
                        .map(|d| Shape::circle(v.at, d)),
                })
            }
            self.add_barrel(k, v)
        }
        if let Some((p, l)) = r.probe {
            require(
                bounds(p)
                    && (l == 1 || l == b.n())
                    && self.b.d.probes.contains(k)
                    && self.terminal(k, p, l),
                "probe",
            )?;
            self.probes.push(p);
            self.add(Mark {
                k: k.clone(),
                s: Shape::circle(p, 500),
                l,
                pin: None,
                via: None,
                mask: Some(Shape::circle(p, self.b.d.rules.probe_opening())),
            })
        }
        Ok(())
    }
}
struct Union(Vec<usize>);
impl Union {
    fn root(&mut self, mut a: usize) -> usize {
        while self.0[a] != a {
            self.0[a] = self.0[self.0[a]];
            a = self.0[a]
        }
        a
    }
    fn join(&mut self, i: usize, j: usize) {
        let a = self.root(i);
        self.0[a] = self.root(j)
    }
}
/// Observe the existing checks before strict length violations join the open set.
#[derive(Default)]
pub(super) struct RouteChecks {
    pub disconnected: Set<String>,
    pub tested: usize,
    pub failed: Vec<(usize, f64)>,
}

impl Board {
    pub fn verify(&self, runs: &[Run]) -> Res<Vec<String>> {
        self.verify_observed(runs, None)
    }

    pub(super) fn verify_observed(
        &self,
        runs: &[Run],
        mut diagnostics: Option<&mut RouteChecks>,
    ) -> Res<Vec<String>> {
        let mut w = World::new(self)?;
        let mut seen = Set::new();
        for r in runs {
            require(
                seen.insert(&r.net) && self.d.probes.contains(&r.net) == r.probe.is_some(),
                "duplicate or missing terminal",
            )?;
            w.insert(r)?
        }
        let mut u = Union((0..w.marks.len()).collect());
        let mut barrels = Map::new();
        let mut planes = Map::new();
        let mut zone_marks = Map::new();
        // Clearance uses the larger envelope. A contact in the removed corner
        // cannot establish connectivity. Keep other copper out of the whole
        // corner square, including traces of this same net.
        for pin in &self.pins {
            let Some(a) = pin.land.as_ref() else { continue };
            if let Some(Pt(cx, cy)) = a.chamfer_um {
                let c = cx.abs();
                let edge = |span: i32, cut: i32| cut.signum() * ((span - c) / 2);
                let square = Shape::rect(
                    pin.at.plus(Pt(edge(a.size.0, cx), edge(a.size.1, cy))),
                    Pt(c, c),
                );
                require(
                    w.near(square, pin.l, 0).all(|(_, mark)| {
                        (mark.pin.is_some() && mark.via.is_none() && mark.s == pin.shape())
                            || !square.touches(mark.s)
                    }),
                    "copper touches chamfer reserve",
                )?;
            }
        }
        for (i, m) in w.marks.iter().enumerate() {
            for (j, a) in w.near(m.s, m.l, 0) {
                if j < i && m.s.touches(a.s) {
                    require(a.k == m.k, "short")?;
                    u.join(i, j)
                }
            }
            if let Some(h) = m.via {
                if let Some(j) = barrels.insert(h, i) {
                    u.join(i, j)
                }
                if self.d.planes.get(&m.l) == Some(&m.k) {
                    require(!w.holes[h].1.nfp.contains(&m.l), "NFP on plane")?;
                    if let Some(j) = planes.insert(m.l, i) {
                        u.join(i, j)
                    }
                }
            }
            for (zi, zone) in self.d.zones.iter().enumerate() {
                if zone.layer == m.l && zone.net == m.k && zone.shape().touches(m.s) {
                    if let Some(h) = m.via {
                        require(!w.holes[h].1.nfp.contains(&m.l), "NFP on power zone")?;
                    }
                    if let Some(j) = zone_marks.insert(zi, i) {
                        u.join(i, j);
                    }
                }
            }
        }
        let mut roots = Map::new();
        let mut open = Set::new();
        for (i, m) in w.marks.iter().enumerate().filter(|(_, m)| !m.k.is_empty()) {
            let root = u.root(i);
            if roots.insert(&m.k, root).is_some_and(|j| j != root) || !seen.contains(&m.k) {
                open.insert(m.k.clone());
            }
        }
        // Pins and vias are joined by physical spans above. Unused layers
        // must not become connected by equality of net labels.
        for (&l, k) in &self.d.planes {
            if !planes.contains_key(&l) {
                open.insert(k.clone());
            }
        }
        let mut lengths = Map::new();
        let mut mismatched = Set::new();
        if let Some(record) = &mut diagnostics {
            **record = RouteChecks {
                disconnected: open.clone(),
                ..RouteChecks::default()
            };
        }
        for (i, (a, z, max)) in self.d.pairs.iter().enumerate() {
            let mut len = |k: &str| -> Res<Option<f64>> {
                if let Some(&n) = lengths.get(k) {
                    return Ok(Some(n));
                }
                let Some(r) = runs.iter().find(|r| r.net == k) else {
                    return Ok(None);
                };
                if open.contains(k) {
                    return Ok(None);
                }
                let n = if self.nets[k].len() == 2 && r.probe.is_none() {
                    self.flight_length(r)?
                } else {
                    // Preserve the legacy aggregate copper constraint on
                    // trees and probe coupons, outside two-terminal timing.
                    (r.length() + r.vias.iter().map(|v| i64::from(self.depth(v))).sum::<i64>())
                        as f64
                };
                lengths.insert(k.to_owned(), n);
                Ok(Some(n))
            };
            if let (Some(p), Some(q)) = (len(a)?, len(z)?) {
                if let Some(record) = &mut diagnostics {
                    record.tested += 1;
                }
                let delta = (p - q).abs();
                if delta > f64::from(*max) + 1e-8 {
                    mismatched.insert(a.clone());
                    mismatched.insert(z.clone());
                    if let Some(record) = &mut diagnostics {
                        record.failed.push((i, delta));
                    }
                }
            }
        }
        open.extend(mismatched);
        pair::review(self, runs)?;
        if self.d.rules.power.is_some() && self.d.rules.width_um.keys().all(|k| !open.contains(k)) {
            route::power_audit(self, runs)?;
        }
        Ok(open.into_iter().collect())
    }
}

#[cfg(test)]
mod component_barrels {
    use super::*;
    #[test]
    fn chamfer_rejects_paste_via_and_malformed_corners() {
        let d = json!({"size":[2000,1600],"mask":[2120,1720],"paste":[400,400],"rect":true,
             "chamfer_um":[-350,350],"paste_offsets":[[-400,300],[400,300]]});
        parse::<Land>(&d).unwrap().check().unwrap();
        for (k, x) in [
            ("chamfer_um", json!([0, 0])),
            ("chamfer_um", json!([-350, 300])),
            ("chamfer_um", json!([-2147483648, 350])),
            ("chamfer_um", json!([-800, 800])),
            ("paste_offsets", json!([[-800, 600]])),
            ("vip_um", json!([[-700, 500, 340, 300, 600]])),
            ("smd", json!(true)),
            ("rect", json!(false)),
        ] {
            let mut m = d.clone();
            m[k] = x;
            assert!(parse::<Land>(&m).unwrap().check().is_err());
        }
    }
    #[test]
    fn through_pad_is_neither_smd_nor_stencilled() {
        let declaration = json!({"size":[1390,1390],"mask":[1490,1490],"paste":[0,0],"paste_offsets":[],"pth_um":[930,890,20]});
        let parsed: Land = parse(&declaration).unwrap();
        parsed.check().unwrap();
        for (field, value) in [
            ("paste_offsets", json!([[0, 0]])),
            ("vip_um", json!([[0, 0, 340, 300, 500]])),
            ("smd", json!(true)),
            ("mask", json!([1200, 1200])),
        ] {
            let mut changed = declaration.clone();
            changed[field] = value;
            assert!(parse::<Land>(&changed).unwrap().check().is_err());
        }
    }
}
