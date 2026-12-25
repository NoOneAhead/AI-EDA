//! Declarative connector banks. Select by signal and optional instance,
//! never by component coordinates. Y increases upward in the assembly view.
//! The legacy arrangement engine calls Y=0 "top". Translate once here.
use super::*;
mod corners;
mod termination;
pub(in crate::hdi) use termination::{catalog, swd, terminate};

fn eligible(kind: &str) -> bool {
    kind.starts_with("TSW") || kind == "TSM-SV"
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
struct MountingHoles {
    diameter_um: i32,
    inset_um: Option<i32>,
    #[serde(default)]
    positions_um: Vec<[i32; 2]>,
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
struct PowerZoneSpec {
    layer: usize,
    net: String,
    rect_mm: [f64; 4],
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
struct PlacementZoneSpec {
    rect_mm: [f64; 4],
    parts: Vec<String>,
    #[serde(default)]
    rotations: Vec<i32>,
}

#[derive(Deserialize, Clone)]
#[serde(deny_unknown_fields)]
struct DiffPairSpec {
    nets: [String; 2],
    target_ohm: f64,
    width_um: Option<i32>,
    gap_um: Option<i32>,
    max_skew_um: Option<i32>,
    group: Option<String>,
    group_skew_um: Option<i32>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Layout {
    #[serde(default)]
    banks: Vec<Bank>,
    #[serde(default)]
    connectors: Map<String, String>,
    connector_sha256: Option<String>,
    #[serde(default)]
    near_um: Map<String, i32>,
    row_weight: Option<u8>,
    repeat_weight: Option<u8>,
    #[serde(default)]
    labels: Map<String, String>,
    #[serde(default)]
    pinout: rules::Pinout,
    mounting_holes: Option<MountingHoles>,
    #[serde(default)]
    bottom_parts: Vec<String>,
    #[serde(default)]
    auto_bottom: bool,
    #[serde(default)]
    planes: Map<usize, String>,
    #[serde(default)]
    power_zones: Vec<PowerZoneSpec>,
    #[serde(default)]
    rail_widths_um: Map<String, i32>,
    #[serde(default)]
    zones: Vec<PlacementZoneSpec>,
    #[serde(default)]
    cutouts_mm: Vec<[f64; 4]>,
    #[serde(default)]
    outline_mm: Vec<[f64; 2]>,
    #[serde(default)]
    diff_pairs: Vec<DiffPairSpec>,
    #[serde(default)]
    overhang: Map<String, (Side, i32)>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Bank {
    side: Side,
    signals: Vec<String>,
    gap_um: Option<i32>,
    inset_um: Option<i32>,
    overhang_um: Option<i32>,
    #[serde(default)]
    reverse: bool,
    #[serde(default)]
    compact: bool,
    #[serde(default)]
    bottom: bool,
}

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Side {
    West,
    East,
    South,
    North,
}

impl Side {
    fn edge(self) -> &'static str {
        match self {
            Self::West => "left",
            Self::East => "right",
            Self::South => "top",
            Self::North => "bottom",
        }
    }
    fn axes(self, p: Pt) -> Pt {
        match self {
            Self::West | Self::East => Pt(p.1, p.0),
            _ => p,
        }
    }
    fn low(self) -> bool {
        matches!(self, Self::West | Self::South)
    }
    fn turn(self) -> i32 {
        match self {
            Self::West => 270,
            Self::East => 90,
            Self::South => 0,
            Self::North => 180,
        }
    }
}

// A port can share every net with another connector. Qualify a net by
// the declaring top-level instance. Never infer ownership from a generated
// reference prefix, which is lossy when instance names contain underscores.
struct Selector<'a> {
    owner: Option<&'a str>,
    net: &'a str,
}
impl<'a> Selector<'a> {
    fn parse(key: &'a str) -> Option<Self> {
        if let Some((owner, net)) = key.split_once(':') {
            (ident(owner) && !owner.contains('/') && ident(net)).then_some(Self {
                owner: Some(owner),
                net,
            })
        } else {
            ident(key).then_some(Self {
                owner: None,
                net: key,
            })
        }
    }
    fn includes(&self, spec: &Value, id: &str) -> bool {
        let Some(owner) = self.owner else { return true };
        spec["composition"]["ir"]["owner"][id]
            .as_str()
            .and_then(|s| s.strip_prefix("root/"))
            .and_then(|s| s.split('/').next())
            .and_then(|s| s.strip_suffix("[0]"))
            == Some(owner)
    }
}

fn read_layout(v: &Value) -> Res<Layout> {
    require(
        v.as_object()
            .is_some_and(|m| m.values().all(|x| !x.is_null()))
            && v["banks"].as_array().is_none_or(|rows| {
                rows.iter().all(|row| {
                    row.as_object()
                        .is_some_and(|m| m.values().all(|x| !x.is_null()))
                })
            }),
        "E_LAYOUT null or invalid layout field",
    )?;
    let mut layout: Layout = parse(v)?;
    let has_extra = layout.mounting_holes.is_some()
        || !layout.bottom_parts.is_empty()
        || layout.auto_bottom
        || !layout.planes.is_empty()
        || !layout.power_zones.is_empty()
        || !layout.rail_widths_um.is_empty()
        || !layout.zones.is_empty()
        || !layout.cutouts_mm.is_empty()
        || !layout.outline_mm.is_empty()
        || !layout.diff_pairs.is_empty()
        || !layout.overhang.is_empty();
    require(
        layout.banks.len() <= 8 && (!layout.banks.is_empty() || has_extra),
        "E_LAYOUT one to eight connector banks (max one top and one bottom per edge) or explicit mechanical/layer directives",
    )?;
    if let Some(mh) = &layout.mounting_holes {
        require(
            (1000..=8000).contains(&mh.diameter_um)
                && mh.diameter_um % 2 == 0
                && mh.inset_um.is_none_or(|x| (1500..=25000).contains(&x))
                && mh.positions_um.len() <= 16
                && mh
                    .positions_um
                    .iter()
                    .all(|&[x, y]| (1000..=199000).contains(&x) && (1000..=199000).contains(&y)),
            "E_LAYOUT invalid mounting_holes diameter (even 1000..=8000 um) or coordinates",
        )?;
    }
    require(
        layout.bottom_parts.len() <= 256
            && layout.bottom_parts.iter().all(|id| ident(id))
            && layout.planes.len() <= 10
            && layout
                .planes
                .iter()
                .all(|(&l, net)| (2..=11).contains(&l) && ident(net))
            && layout.power_zones.len() <= 32
            && layout.power_zones.iter().all(|z| {
                (2..=11).contains(&z.layer)
                    && ident(&z.net)
                    && z.rect_mm.iter().all(|x| x.is_finite())
                    && z.rect_mm[0] < z.rect_mm[2]
                    && z.rect_mm[1] < z.rect_mm[3]
            })
            && layout.rail_widths_um.len() <= 32
            && layout
                .rail_widths_um
                .iter()
                .all(|(net, &w)| ident(net) && (150..=3000).contains(&w) && w % 2 == 0)
            && layout.zones.len() <= 64
            && layout.zones.iter().all(|z| {
                !z.parts.is_empty()
                    && z.parts.len() <= 128
                    && z.parts.iter().all(|id| ident(id))
                    && z.rotations.len() <= 4
                    && z.rotations.iter().all(|r| matches!(r, 0 | 90 | 180 | 270))
                    && z.rect_mm.iter().all(|x| x.is_finite())
                    && z.rect_mm[0] < z.rect_mm[2]
                    && z.rect_mm[1] < z.rect_mm[3]
            })
            && layout.cutouts_mm.len() <= 16
            && layout.cutouts_mm.iter().all(|r| {
                r.iter().all(|x| x.is_finite()) && r[0] < r[2] && r[1] < r[3]
            })
            && (layout.outline_mm.is_empty()
                || ((4..=64).contains(&layout.outline_mm.len())
                    && layout
                        .outline_mm
                        .iter()
                        .all(|p| p[0].is_finite() && p[1].is_finite())))
            && layout.diff_pairs.len() <= 64
            && {
                let mut used_dp = Set::new();
                layout.diff_pairs.iter().all(|dp| {
                    dp.nets[0] != dp.nets[1]
                        && ident(&dp.nets[0])
                        && ident(&dp.nets[1])
                        && used_dp.insert(dp.nets[0].as_str())
                        && used_dp.insert(dp.nets[1].as_str())
                        && dp.target_ohm.is_finite()
                        && (50.0..=150.0).contains(&dp.target_ohm)
                        && dp
                            .width_um
                            .is_none_or(|w| (100..=1000).contains(&w) && w % 2 == 0)
                        && dp
                            .gap_um
                            .is_none_or(|g| (100..=1000).contains(&g) && g % 2 == 0)
                        && dp.max_skew_um.is_none_or(|s| (0..=50_000).contains(&s))
                        && dp.group.as_ref().is_none_or(|g| ident(g))
                        && dp.group_skew_um.is_none_or(|s| (0..=50_000).contains(&s))
                })
            },
        "E_LAYOUT invalid bottom_parts, planes, power_zones, zones, cutouts, outline, diff_pairs or rail_widths_um",
    )?;
    require(
        layout.connector_sha256.as_ref().is_none_or(|digest| {
            !layout.connectors.is_empty()
                && digest.len() == 64
                && digest.bytes().all(|b| b.is_ascii_hexdigit())
        }),
        "E_LAYOUT invalid connector catalog lock",
    )?;
    let mut edges = Set::new();
    for row in &layout.banks {
        require(
            edges.insert((row.side.edge(), row.bottom))
                && (1..=24).contains(&row.signals.len())
                && row.signals.iter().all(|s| Selector::parse(s).is_some())
                && (300..=20000).contains(&row.gap_um.unwrap_or(2000))
                && (500..=20000).contains(&row.inset_um.unwrap_or(1200))
                && row.overhang_um.is_none_or(|oh| (0..=5000).contains(&oh))
                && !(row.overhang_um.is_some() && row.inset_um.is_some()),
            "E_LAYOUT duplicate edge or invalid bank range",
        )?;
    }
    require(
        layout.overhang.len() <= 32
            && layout
                .overhang
                .iter()
                .all(|(id, &(_, extra))| ident(id) && !id.contains('/') && (0..=5000).contains(&extra)),
        "E_LAYOUT invalid overhang part id or range (0..=5000 um)",
    )?;
    require(
        layout.row_weight.is_none_or(|w| (1..=100).contains(&w))
            && layout.repeat_weight.is_none_or(|w| (1..=100).contains(&w))
            && layout.connectors.len() <= 96
            && layout
                .connectors
                .keys()
                .all(|net| layout.banks.iter().any(|b| !b.bottom && b.signals.contains(net)))
            && layout.near_um.len() <= 64
            && layout
                .near_um
                .iter()
                .all(|(net, d)| ident(net) && (500..=100000).contains(d)),
        "E_LAYOUT unbanked termination or invalid cluster limit or row weight",
    )?;
    for (net, tag) in &layout.labels {
        let bank = layout
            .banks
            .iter_mut()
            .find(|b| !b.bottom && b.signals.contains(net))
            .ok_or_else(|| format!("E_LAYOUT no top-side bank for label {net}"))?;
        require(
            bank.overhang_um.is_none(),
            &format!("E_LAYOUT {net} label cannot be used on an overhanging bank"),
        )?;
        let inset = *bank.inset_um.get_or_insert(1850);
        require(
            inset >= 1750 && cam::ports::valid(tag),
            &format!(
                "E_LAYOUT {net} needs a 1–12 character uppercase legend and at least 1750 um bank inset"
            ),
        )?;
    }
    let tables = layout.pinout.groups();
    let labels = tables.iter().flatten();
    let labelled: Set<_> = labels
        .clone()
        .filter_map(|k| layout.labels.get(k))
        .collect();
    require(
        tables.len() <= 4
            && tables.iter().all(|r| !r.is_empty())
            && labelled.len() <= 12
            && labelled.len() == labels.count(),
        "E_LAYOUT pinout needs distinct labelled ports",
    )?;
    Ok(layout)
}

pub(in crate::hdi) fn declare(spec: &mut Value, v: &Value) -> Res<()> {
    require(
        spec["composition"]["instances"].is_array()
            && matches!(
                spec["op"].as_str(),
                Some("module_assembly" | "mixed_capture")
            ),
        "E_LAYOUT structured module project required",
    )?;
    read_layout(v)?;
    spec["layout"] = v.clone();
    Ok(())
}

/// Project explicit bank order onto existing, provider-generated channel
/// slots. Only permute the subset named in a bank. Keep the same region
/// and slot widths, and do not translate or override any fixed coordinates.
pub(in crate::hdi) fn slots(spec: &Value, channels: &[String]) -> Res<Vec<i32>> {
    let mut result: Vec<_> = (1..=channels.len() as i32).collect();
    let Some(raw) = spec.get("layout") else {
        return Ok(result);
    };
    let mut used = Set::new();
    for bank in read_layout(raw)?.banks {
        let order: Vec<_> = bank
            .signals
            .iter()
            .filter_map(|net| channels.iter().position(|known| known == net))
            .collect();
        require(
            order.iter().all(|&i| used.insert(i)),
            "E_LAYOUT repeated channel",
        )?;
        let mut available = order.clone();
        available.sort_unstable();
        for (i, slot) in order.into_iter().zip(available) {
            result[i] = slot as i32 + 1;
        }
    }
    Ok(result)
}

struct Member {
    name: String,
    radius: i32,
    depth: i32,
    lo: i32,
    hi: i32,
    min_y: i32,
    max_y: i32,
}

fn find<'a>(spec: &Value, parts: &'a [Part], net: &str) -> Res<&'a Part> {
    let key = Selector::parse(net).ok_or("E_LAYOUT invalid port selector")?;
    let mut candidates = parts.iter().filter(|p| {
        key.includes(spec, &p.id)
            && p.bind.values().any(|n| n == key.net)
            && p.package.as_ref().is_some_and(|pkg| {
                eligible(&pkg.kind)
                    || pkg.source.get("termination_sha256").is_some()
                    || pkg.source.get("connector") == Some(&json!(true))
            })
    });
    let p = candidates
        .next()
        .ok_or_else(|| format!("E_LAYOUT no connector for {net}"))?;
    require(
        candidates.next().is_none(),
        &format!("E_LAYOUT ambiguous connector signal {net}. Use instance:net"),
    )?;
    Ok(p)
}

// Work in a one-dimensional edge frame, intersect all pre-existing
// placement windows and propagate space constraints in both directions.
fn seats(spec: &Value, d: &Deck, row: &Bank, used: &mut Set<String>) -> Res<Vec<Member>> {
    let side = row.side;
    let Pt(limit, extent) = side.axes(d.size);
    let mut out = Vec::new();
    let mut least = 1000;
    let gap = row.gap_um.unwrap_or(2000);
    for signal in &row.signals {
        let part = find(spec, &d.parts, signal)?;
        let name = part.id.clone();
        require(
            used.insert(name.clone()),
            &format!("E_LAYOUT repeated connector {name}"),
        )?;
        let pkg = part.package.as_ref().ok_or("E_LAYOUT missing body")?;
        let has_pth = pkg.lands.values().any(|l| l.pth_um.is_some());
        require(
            pkg.body_offset.is_none()
                && !part.bottom
                && (!row.bottom || (!has_pth && pkg.source.get("termination_sha256").is_none()))
                && pkg.body.0 > 0
                && pkg.body.1 > 0
                && pkg.body.0 <= 200000
                && pkg.body.1 <= 200000,
            "E_LAYOUT unsupported footprint",
        )?;
        let extra = pkg.court + pkg.tolerance;
        let radius = pkg.body.0 / 2 + extra;
        let depth = pkg.body.1 / 2 + extra;
        let (a, b) = d
            .rules
            .window
            .get(&name)
            .copied()
            .unwrap_or((Pt(0, 0), d.size));
        let Pt(start, min_y) = side.axes(a);
        let Pt(end, max_y) = side.axes(b);
        let lo = least.max(start) + radius;
        let hi = (limit - 1000).min(end) - radius;
        let oh = row.overhang_um.unwrap_or(0);
        let ok_lo = min_y >= if side.low() { -oh } else { 0 };
        let ok_hi = max_y <= if side.low() { extent } else { extent + oh };
        require(
            ok_lo && ok_hi && lo <= hi,
            &format!("E_LAYOUT no room on {} for {signal}", side.edge()),
        )?;
        out.push(Member {
            name,
            radius,
            depth,
            lo,
            hi,
            min_y,
            max_y,
        });
        least = lo + radius + gap;
    }
    let mut end = limit - 1000;
    for item in out.iter_mut().rev() {
        item.hi = item.hi.min(end - item.radius);
        require(
            item.hi >= item.lo,
            "E_LAYOUT bank order or width conflicts with existing windows",
        )?;
        end = item.hi - item.radius - gap;
    }
    Ok(out)
}

/// Soft estimate of the edge lengths occupied by the declared rows. The
/// mixed provider can limit an entire row to one side of its analogue split.
/// Exact windows and corner conflicts are still checked at every trial.
pub(in crate::hdi) fn span(spec: &Value, d: &Deck) -> Res<[i32; 2]> {
    let Some(v) = spec.get("layout") else {
        return Ok([0; 2]);
    };
    let parsed = read_layout(v)?;
    let hole_corner = parsed
        .mounting_holes
        .as_ref()
        .filter(|mh| mh.positions_um.is_empty())
        .map_or(0, |mh| {
            let inset = mh
                .inset_um
                .unwrap_or(((mh.diameter_um / 2 + 2000 + 99) / 100) * 100);
            inset + mh.diameter_um / 2 + 600
        });
    let mut floor = if hole_corner > 0 {
        [2 * hole_corner + 4000; 2]
    } else {
        [0; 2]
    };
    let primary = if spec["op"] == "mixed_capture" {
        Some(carrier::compose::primary_window(d)?)
    } else {
        None
    };
    for row in parsed.banks {
        let axis = usize::from(matches!(row.side, Side::West | Side::East));
        let total = row.side.axes(d.size).0;
        let mut length =
            (row.signals.len() as i32 - 1) * row.gap_um.unwrap_or(2000) + 2 * hole_corner;
        let mut all_primary = primary.is_some();
        for signal in &row.signals {
            let p = find(spec, &d.parts, signal)?;
            let pkg = p.package.as_ref().ok_or("E_LAYOUT missing package")?;
            length += pkg.body.0 + 2 * (pkg.court + pkg.tolerance);
            if let Some((lo, hi)) = primary {
                all_primary &=
                    d.rules.window.get(&p.id).is_some_and(|(a, b)| {
                        a.0 >= lo.0 && b.0 <= hi.0 && a.1 >= lo.1 && b.1 <= hi.1
                    });
            }
        }
        let share = primary
            .filter(|_| all_primary)
            .map_or(total, |(a, b)| row.side.axes(b.minus(a)).0);
        require(share > 0, "E_LAYOUT empty edge window")?;
        let estimate = (i64::from(length) * i64::from(total) / i64::from(share)) + 2000;
        floor[axis] = floor[axis].max(estimate.min(200_000) as i32);
    }
    Ok(floor)
}

pub(in crate::hdi) fn constrain(spec: &Value, plan: &mut Value) -> Res<()> {
    let Some(v) = spec.get("layout") else {
        let graph = &spec["composition"];
        if graph.get("swd").is_some()
            || graph["ir"]["hierarchy"]["instances"]
                .as_object()
                .is_some_and(|rows| rows.values().any(|v| v["constraints"].get("swd").is_some()))
        {
            plan["board"]["rules"]["guard_mounts"] = json!(true);
        }
        return Ok(());
    };
    let layout = read_layout(v)?;
    let mut d = carrier::compose::source(plan)?;
    if spec["op"] == "mixed_capture" {
        // Preserve the normal controller/ADC split even when a formerly
        // free header now gets a narrow user-requested edge window.
        let primary = carrier::compose::primary_window(&d)?;
        for part in &d.parts {
            d.rules.window.entry(part.id.clone()).or_insert(primary);
        }
    }
    plan["board"]["rules"]["guard_mounts"] = json!(true);
    if !layout.pinout.is_empty() {
        let ids = layout
            .pinout
            .groups()
            .iter()
            .map(|row| {
                row.iter()
                    .map(|name| find(spec, &d.parts, name).map(|p| &p.id))
                    .collect::<Res<Vec<_>>>()
            })
            .collect::<Res<Vec<_>>>()?;
        plan["board"]["rules"]["port_pinout"] = match layout.pinout {
            rules::Pinout::One(_) => json!(ids[0]),
            rules::Pinout::Groups(_) => json!(ids),
        };
    }
    for (net, tag) in layout.labels {
        let p = find(spec, &d.parts, &net)?;
        plan["board"]["rules"]["port_labels"][&p.id] = json!(tag);
    }
    if let Some(weight) = layout.row_weight {
        plan["board"]["rules"]["row_weight"] = json!(weight);
    }
    if let Some(weight) = layout.repeat_weight {
        plan["board"]["rules"]["repeat_weight"] = json!(weight);
    }
    if !layout.near_um.is_empty() {
        let mut near: Vec<(String, String, i32)> =
            parse(&plan["placement"].get("near").cloned().unwrap_or(json!([])))?;
        for (net, um) in layout.near_um {
            let mut terms = vec![];
            for part in &d.parts {
                for (pin, bound) in &part.bind {
                    if bound == &net {
                        terms.push((part.id.as_str(), format!("{}.{pin}", part.id)));
                    }
                }
            }
            require(
                (2..=8).contains(&terms.len())
                    && terms.iter().any(|t| t.0 != terms[0].0)
                    && net != d.ground
                    && !d.planes.values().any(|name| name == &net)
                    && !d
                        .rules
                        .power
                        .as_ref()
                        .and_then(|x| x["paths"].as_array())
                        .is_some_and(|p| p.iter().any(|x| x["net"] == net)),
                &format!("E_LAYOUT {net} needs a signal with 2 to 8 pins on multiple parts"),
            )?;
            for (i, (a, pa)) in terms.iter().enumerate() {
                for (b, pb) in &terms[..i] {
                    if a != b {
                        near.push((pb.clone(), pa.clone(), um));
                    }
                }
            }
        }
        plan["placement"]["near"] = json!(near);
    }
    if !layout.planes.is_empty() {
        let layers = d.copper.len();
        let mut map = serde_json::Map::new();
        for (l, net) in &layout.planes {
            require(
                *l > 1 && *l < layers,
                &format!("E_LAYOUT plane layer {l} must be inner layer 2..{}", layers - 1),
            )?;
            map.insert(l.to_string(), json!(net));
        }
        plan["board"]["planes"] = Value::Object(map);
    }
    if !layout.rail_widths_um.is_empty() {
        let mut paths = Vec::with_capacity(layout.rail_widths_um.len());
        for (net, w) in &layout.rail_widths_um {
            let mut terms = vec![];
            for part in &d.parts {
                for (pin, bound) in &part.bind {
                    if bound == net {
                        terms.push(format!("{}.{pin}", part.id));
                    }
                }
            }
            terms.sort();
            require(
                terms.len() >= 2,
                &format!("E_LAYOUT rail_widths_um {net} needs at least 2 terminals"),
            )?;
            plan["board"]["rules"]["width_um"][net] = json!(w);
            paths.push(json!({"net": net, "terminals": terms, "vias": 1}));
        }
        // Only activate the dedicated legacy power-path solver when no differential pairs
        // are declared; when diff_pairs are present, carrier::fanout natively routes each
        // rail at `rules.width_um[net]` while preserving coupled diff-pair routing & audit.
        if layout.diff_pairs.is_empty() {
            plan["board"]["rules"]["power"] = json!({"paths": paths, "neck_max_um": 1200});
        }
    }
    if !layout.power_zones.is_empty() {
        let layers = d.copper.len();
        let mut zones = Vec::with_capacity(layout.power_zones.len());
        for z in &layout.power_zones {
            require(
                z.layer > 1 && z.layer < layers,
                &format!("E_LAYOUT power_zone layer {} must be inner 2..{}", z.layer, layers - 1),
            )?;
            if layout.planes.is_empty()
                && let Some(planes) = plan["board"]["planes"].as_object_mut()
            {
                planes.remove(&z.layer.to_string());
            }
            let snap = |mm: f64| -> Res<i32> {
                let u = units::exact(mm * 1000.0, "power_zone um")? as i32;
                Ok((u / 2) * 2)
            };
            let lo = Pt(snap(z.rect_mm[0])?, snap(z.rect_mm[1])?);
            let hi = Pt(snap(z.rect_mm[2])?, snap(z.rect_mm[3])?);
            zones.push(board::PowerZone {
                layer: z.layer,
                net: z.net.clone(),
                lo,
                hi,
            });
        }
        plan["board"]["zones"] = json!(zones);
    }
    let mut corner_keepout = 0i32;
    if let Some(mh) = &layout.mounting_holes {
        let dia = mh.diameter_um;
        let holes: Vec<(Pt, i32)> = if mh.positions_um.is_empty() {
            let inset = mh
                .inset_um
                .unwrap_or(((dia / 2 + 2000 + 99) / 100) * 100);
            let Pt(w, h) = d.size;
            require(
                2 * (inset + dia / 2 + 300) < w && 2 * (inset + dia / 2 + 300) < h,
                "E_LAYOUT mounting_holes do not fit inside board outline",
            )?;
            corner_keepout = inset + dia / 2 + 600;
            vec![
                (Pt(inset, inset), dia),
                (Pt(w - inset, inset), dia),
                (Pt(inset, h - inset), dia),
                (Pt(w - inset, h - inset), dia),
            ]
        } else {
            mh.positions_um
                .iter()
                .map(|&[x, y]| (Pt(x, y), dia))
                .collect()
        };
        plan["board"]["npth"] = json!(holes);
    }
    let snap_even = |mm: f64| -> Res<i32> {
        require(
            mm.is_finite() && (0.0..=200.0).contains(&mm),
            "E_LAYOUT coordinate out of range",
        )?;
        let scaled = mm * 1000.0;
        let rounded = scaled.round();
        require(
            (scaled - rounded).abs() <= 1e-4,
            "E_LAYOUT coordinate must be whole micrometers",
        )?;
        Ok(((rounded as i32) / 2) * 2)
    };
    if !layout.zones.is_empty() {
        let known: Set<&str> = d.parts.iter().map(|p| p.id.as_str()).collect();
        for z in &layout.zones {
            let lo = Pt(snap_even(z.rect_mm[0])?, snap_even(z.rect_mm[1])?);
            let hi = Pt(snap_even(z.rect_mm[2])?, snap_even(z.rect_mm[3])?);
            require(
                lo.0 >= 0 && lo.1 >= 0 && hi.0 <= d.size.0 && hi.1 <= d.size.1 && lo.0 < hi.0 && lo.1 < hi.1,
                "E_LAYOUT zone rect outside board outline",
            )?;
            for id in &z.parts {
                require(known.contains(id.as_str()), &format!("E_LAYOUT unknown part {id} in zone"))?;
                let (wlo, whi) = if let Some(&(elo, ehi)) = d.rules.window.get(id) {
                    (Pt(elo.0.max(lo.0), elo.1.max(lo.1)), Pt(ehi.0.min(hi.0), ehi.1.min(hi.1)))
                } else {
                    (lo, hi)
                };
                require(wlo.0 < whi.0 && wlo.1 < whi.1, &format!("E_LAYOUT empty window intersection for {id}"))?;
                d.rules.window.insert(id.clone(), (wlo, whi));
                plan["board"]["rules"]["window"][id] = json!([wlo, whi]);
                if !z.rotations.is_empty() {
                    plan["board"]["rules"]["rotation"][id] = json!(z.rotations);
                }
            }
        }
    }
    if !layout.cutouts_mm.is_empty() {
        let layers = d.copper.len();
        let edge_pad = d.rules.copper_edge();
        let active_planes: Set<usize> = plan["board"]["planes"]
            .as_object()
            .into_iter()
            .flat_map(|m| m.keys().filter_map(|k| k.parse::<usize>().ok()))
            .collect();
        let mut cutouts = Vec::with_capacity(layout.cutouts_mm.len());
        let mut no_body: Vec<(usize, Pt, Pt, i32)> =
            parse(&plan["board"]["rules"].get("no_body").cloned().unwrap_or(json!([])))?;
        let mut excl: Vec<(usize, Pt, Pt)> =
            parse(&plan["board"]["rules"].get("exclusion").cloned().unwrap_or(json!([])))?;
        for r in &layout.cutouts_mm {
            let lo = Pt(snap_even(r[0])?, snap_even(r[1])?);
            let hi = Pt(snap_even(r[2])?, snap_even(r[3])?);
            require(
                lo.0 >= 0 && lo.1 >= 0 && hi.0 <= d.size.0 && hi.1 <= d.size.1 && lo.0 < hi.0 && lo.1 < hi.1,
                "E_LAYOUT cutout outside board outline",
            )?;
            cutouts.push((lo, hi));
            let center = Pt((lo.0 + hi.0) / 2, (lo.1 + hi.1) / 2);
            let bsize = Pt(((hi.0 - lo.0) / 2) * 2, ((hi.1 - lo.1) / 2) * 2);
            no_body.push((1, center, bsize, 0));
            no_body.push((layers, center, bsize, 0));
            let ex0 = (lo.0 - edge_pad).max(0);
            let ey0 = (lo.1 - edge_pad).max(0);
            let ex1 = (hi.0 + edge_pad).min(d.size.0);
            let ey1 = (hi.1 + edge_pad).min(d.size.1);
            let ecenter = Pt((ex0 + ex1) / 2, (ey0 + ey1) / 2);
            let esize = Pt((((ex1 - ex0) / 2) * 2).max(2), (((ey1 - ey0) / 2) * 2).max(2));
            for l in 1..=layers {
                if !active_planes.contains(&l) {
                    excl.push((l, ecenter, esize));
                }
            }
        }
        plan["board"]["cutouts"] = json!(cutouts);
        plan["board"]["rules"]["no_body"] = json!(no_body);
        plan["board"]["rules"]["exclusion"] = json!(excl);
    }
    if !layout.outline_mm.is_empty() {
        let mut pts = Vec::with_capacity(layout.outline_mm.len());
        for p in &layout.outline_mm {
            let pt = Pt(snap_even(p[0])?, snap_even(p[1])?);
            require(
                (0..=d.size.0).contains(&pt.0) && (0..=d.size.1).contains(&pt.1),
                "E_LAYOUT outline vertex outside board bounds",
            )?;
            pts.push(pt);
        }
        plan["board"]["outline"] = json!(pts);
    }
    if !layout.diff_pairs.is_empty() {
        let h_outer = d.dielectric.first().copied().unwrap_or(120);
        let snap2 = |v: i32, lo: i32| ((v.max(lo) + 1) / 2) * 2;
        let mut pairs = Vec::with_capacity(layout.diff_pairs.len());
        for dp in &layout.diff_pairs {
            let (def_w, def_g) = if h_outer <= 105 {
                // Thin outer prepreg (~80-100 um)
                if dp.target_ohm <= 87.5 {
                    (110, 120)
                } else if dp.target_ohm <= 95.0 {
                    (104, 130)
                } else {
                    (100, 160)
                }
            } else if h_outer <= 145 {
                // Standard 1.60 mm 8L PCI-SIG CEM (h = 120 um, t = 35 um, er = 4.2)
                if dp.target_ohm <= 87.5 {
                    (140, 120)
                } else if dp.target_ohm <= 95.0 {
                    (130, 126)
                } else {
                    (114, 166)
                }
            } else {
                // Thicker 4L/6L outer prepreg (~180-210 um)
                if dp.target_ohm <= 87.5 {
                    (220, 150)
                } else if dp.target_ohm <= 95.0 {
                    (200, 160)
                } else {
                    (180, 200)
                }
            };
            let width_um = snap2(dp.width_um.unwrap_or(def_w), d.line);
            let gap_um = snap2(dp.gap_um.unwrap_or(def_g), d.gap);
            let max_skew_um = dp.max_skew_um.unwrap_or(500);
            for net in &dp.nets {
                let cur = plan["board"]["rules"]["priority"]
                    .get(net)
                    .and_then(Value::as_i64)
                    .unwrap_or(0);
                if cur < 20 {
                    plan["board"]["rules"]["priority"][net] = json!(20);
                }
            }
            pairs.push(board::DiffPair {
                nets: dp.nets.clone(),
                target_ohm: dp.target_ohm,
                width_um,
                gap_um,
                max_skew_um,
                group: dp.group.clone(),
                group_skew_um: dp.group_skew_um,
            });
        }
        plan["board"]["diff_pairs"] = json!(pairs);
    }
    let mut used = Set::new();
    let rows = layout
        .banks
        .into_iter()
        .map(|row| corners::Row::new(spec, &d, row, &mut used))
        .collect::<Res<Vec<_>>>()?;
    if !rows.is_empty() {
        corners::place(plan, &rows, corner_keepout)?;
    }
    if !layout.overhang.is_empty() {
        let parts_by_id: Map<&str, &Part> = d.parts.iter().map(|p| (p.id.as_str(), p)).collect();
        for (id, (side, extra)) in layout.overhang {
            let part = parts_by_id
                .get(id.as_str())
                .ok_or_else(|| format!("E_LAYOUT unknown part {id} in overhang"))?;
            require(
                !used.contains(&id),
                &format!("E_LAYOUT {id} overhang is controlled by its bank; use bank.overhang_um"),
            )?;
            let pkg = part
                .package
                .as_ref()
                .ok_or_else(|| format!("E_LAYOUT missing body for overhang part {id}"))?;
            require(
                pkg.body_offset.is_none()
                    && pkg.body.0 > 0
                    && pkg.body.1 > 0
                    && pkg.body.0 <= 200000
                    && pkg.body.1 <= 200000,
                &format!("E_LAYOUT unsupported footprint for overhang part {id}"),
            )?;
            let extent = side.axes(d.size).1;
            let depth = pkg.body.1 / 2 + pkg.court + pkg.tolerance;
            let setback = depth - extra;
            require(
                setback >= 0 && setback <= extent,
                &format!("E_LAYOUT {id} overhang {extra} um exceeds body depth {depth} um"),
            )?;
            let rot = side.turn();
            require(
                d.rules.rotation.get(&id).is_none_or(|r| r.contains(&rot)),
                &format!("E_LAYOUT {id} overhang side conflicts with rotation constraint"),
            )?;
            if let Some(&(lo, hi)) = d.rules.window.get(&id) {
                let (wlo, whi) = expand_overhang_window(lo, hi, d.size, side, extra);
                let Pt(_, min_y) = side.axes(wlo);
                let Pt(_, max_y) = side.axes(whi);
                let y = if side.low() { setback } else { extent - setback };
                require(
                    y - depth >= min_y && y + depth <= max_y,
                    &format!("E_LAYOUT {id} overhang outside zone window"),
                )?;
                d.rules.window.insert(id.clone(), (wlo, whi));
                plan["board"]["rules"]["window"][&id] = json!([wlo, whi]);
            }
            plan["board"]["overhang"][&id] = json!([side.edge(), extra]);
            plan["placement"]["edge"][&id] = json!([[side.edge(), setback, rot]]);
        }
    }
    if layout.auto_bottom || !layout.bottom_parts.is_empty() {
        let explicit: Set<&str> = layout.bottom_parts.iter().map(String::as_str).collect();
        let bypass_caps: Set<String> = spec["composition"]["instances"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|inst| inst.get("bypass").is_some())
            .filter_map(|inst| inst["id"].as_str().map(String::from))
            .collect();
        let mut matched = Set::new();
        if let Some(parts) = plan["board"]["parts"].as_array_mut() {
            for p in parts.iter_mut() {
                let id = p["id"].as_str().unwrap_or("").to_string();
                let pkg = &p["package"];
                let has_pth = pkg["lands"]
                    .as_object()
                    .is_some_and(|m| m.values().any(|l| l.get("pth_um").is_some()));
                let is_conn = pkg["source"]["connector"] == true
                    || pkg["source"].get("termination_sha256").is_some()
                    || pkg["kind"].as_str().is_some_and(eligible)
                    || used.contains(&id);
                if explicit.contains(id.as_str()) {
                    require(
                        !has_pth && !is_conn && !bypass_caps.contains(&id),
                        &format!("E_LAYOUT bottom_parts {id} must be a non-connector, non-bypass SMD part"),
                    )?;
                    p["bottom"] = json!(true);
                    matched.insert(id);
                } else if layout.auto_bottom && !has_pth && !is_conn && !bypass_caps.contains(&id) {
                    let two_pin = pkg["sites"].as_array().is_some_and(|s| s.len() == 2);
                    let small = pkg["body"].as_array().is_some_and(|b| {
                        b.len() == 2
                            && b[0].as_i64().is_some_and(|x| x <= 3500)
                            && b[1].as_i64().is_some_and(|y| y <= 3500)
                    });
                    if two_pin && small {
                        p["bottom"] = json!(true);
                    }
                }
            }
        }
        require(
            matched.len() == explicit.len(),
            "E_LAYOUT unknown part id in bottom_parts",
        )?;
    }
    Ok(())
}

fn expand_overhang_window(lo: Pt, hi: Pt, size: Pt, side: Side, extra: i32) -> (Pt, Pt) {
    match side {
        Side::West => (Pt(lo.0.min(-extra), lo.1), hi),
        Side::East => (lo, Pt(hi.0.max(size.0 + extra), hi.1)),
        Side::South => (Pt(lo.0, lo.1.min(-extra)), hi),
        Side::North => (lo, Pt(hi.0, hi.1.max(size.1 + extra))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bank_order_permutes_only_named_slots() {
        let names = ["P", "Q", "R", "S"].map(String::from);
        assert_eq!(slots(&json!({}), &names).unwrap(), [1, 2, 3, 4]);
        let mut spec = json!({"layout":{"banks":[
            {"side":"west","signals":["R","UNRELATED","P"]},
            {"side":"south","signals":["Q"]}] }});
        assert_eq!(slots(&spec, &names).unwrap(), [3, 2, 1, 4]);
        spec["layout"]["banks"][1]["signals"] = json!(["P"]);
        assert!(slots(&spec, &names).is_err());
    }

    #[test]
    fn shared_rail_requires_an_exact_declaring_owner() {
        let spec = json!({"composition":{"ir":{"owner":{
            "port":"root/io[0]/socket[0]","other":"root/io_level[0]"
        }}}});
        let plain = Selector::parse("VCC").unwrap();
        assert!(plain.includes(&spec, "port") && plain.includes(&spec, "other"));
        let select = Selector::parse("io:VCC").unwrap();
        assert_eq!(select.net, "VCC");
        assert!(select.includes(&spec, "port"));
        assert!(!select.includes(&spec, "other") && !select.includes(&spec, "io_J1"));
        for name in ["io:", ":VCC", "io:bad:VCC", "io/child:VCC", "io[0]:VCC"] {
            assert!(Selector::parse(name).is_none());
        }
    }

    #[test]
    fn banks_require_identifiable_ports_and_sane_units() {
        let mut q = json!({"banks":[{"side":"east","signals":["TX","RX"]}],
            "labels":{"TX":"A","RX":"B"},"pinout":["RX","TX"]});
        let ok = read_layout(&q).unwrap();
        assert_eq!(ok.banks[0].inset_um, Some(1850));
        for (key, bad) in [
            ("repeat_weight", json!(0)),
            ("repeat_weight", json!(101)),
            ("repeat_weight", Value::Null),
            ("row_weight", json!(0)),
            ("row_weight", json!(101)),
            ("near_um", json!({"TX":-1})),
            ("labels", json!({"VCC":"UNPLACED"})),
            ("connectors", json!({"VCC":"1843622"})),
            ("pinout", json!(["VCC"])),
            ("pinout", json!(["RX", "RX"])),
            ("labels", json!({"TX":"SAME","RX":"SAME"})),
            ("labels", json!({"TX":"Bad!","RX":"X"})),
            ("positions", json!({})),
        ] {
            let mut invalid = q.clone();
            invalid[key] = bad;
            assert!(read_layout(&invalid).is_err(), "{key}");
        }
        for (key, bad) in [
            ("side", json!("E")),
            ("gap_um", json!(100)),
            ("inset_um", json!(1400)),
            ("x_um", json!(1)),
        ] {
            let mut invalid = q.clone();
            invalid["banks"][0][key] = bad;
            assert!(read_layout(&invalid).is_err(), "{key}");
        }
        let mut dual = json!({"banks":[
            {"side":"south","signals":["PCIE_A"],"inset_um":600},
            {"side":"south","signals":["PCIE_B"],"inset_um":600,"bottom":true}
        ]});
        let parsed_dual = read_layout(&dual).unwrap();
        assert_eq!(parsed_dual.banks.len(), 2);
        assert!(!parsed_dual.banks[0].bottom && parsed_dual.banks[1].bottom);
        dual["banks"].as_array_mut().unwrap().push(json!({"side":"south","signals":["DUP"],"bottom":true}));
        assert!(read_layout(&dual).is_err());

        let extra = q["banks"][0].clone();
        q["banks"].as_array_mut().unwrap().push(extra);
        assert!(read_layout(&q).is_err());
    }

    #[test]
    fn edge_frames_preserve_real_wire_entry() {
        let size = Pt(40000, 30000);
        let body = Shape::rect(Pt(16000, 14000), Pt(9000, 5000));
        assert_eq!(arrange::access_area(body, None, size), body);
        for (side, inside, back) in [
            (Side::West, Pt(0, 14000), Pt(35000, 14000)),
            (Side::East, Pt(39000, 14000), Pt(0, 14000)),
            (Side::South, Pt(16000, 1000), Pt(16000, 25000)),
            (Side::North, Pt(16000, 28000), Pt(16000, 1000)),
        ] {
            let exit = arrange::access_area(body, Some(side.turn()), size);
            assert!(exit.touches(Shape::circle(inside, 400)));
            assert!(!exit.touches(Shape::circle(back, 400)));
            assert!(!exit.touches(Shape::circle(Pt(2000, 2000), 400)));
        }
    }

    #[test]
    fn overhang_validation_rejects_invalid_ranges_and_conflicts() {
        for bad in [
            json!({"banks":[{"side":"east","signals":["TX"],"overhang_um":5001}]}),
            json!({"banks":[{"side":"east","signals":["TX"],"overhang_um":-1}]}),
            json!({"banks":[{"side":"east","signals":["TX"],"overhang_um":1000,"inset_um":800}]}),
            json!({"banks":[{"side":"east","signals":["TX"],"overhang_um":1000}],"labels":{"TX":"A"}}),
            json!({"overhang":{"J_SD":["west",5001]}}),
            json!({"overhang":{"J_SD":["west",-100]}}),
            json!({"overhang":{"bad/id":["west",1000]}}),
        ] {
            assert!(read_layout(&bad).is_err(), "{bad}");
        }
        let ok = read_layout(&json!({
            "banks":[{"side":"south","signals":["CC1"],"overhang_um":1300}],
            "overhang":{"J_WEST":["west",1300]}
        }))
        .unwrap();
        assert_eq!(ok.banks[0].overhang_um, Some(1300));
        assert_eq!(ok.overhang["J_WEST"].1, 1300);
    }

    #[test]
    fn overhang_bank_and_standalone_align_front_faces_and_verify() {
        // South bank pairs two certified connectors with very different depths:
        // USB4110-GF-A (body_y=8.6 mm) and HR911105A (body_y=21.4 mm).
        // West standalone USB4110-GF-A uses layout.overhang + an on-board zone.
        let req = json!({
            "op": "hardware_project",
            "brief": {
                "op": "hardware_brief",
                "stage": "review",
                "layers": 4,
                "size_mm": [56, 44],
                "instances": [
                    {
                        "id": "j_usbc",
                        "mpn": "USB4110-GF-A",
                        "bind": {
                            "GND1": "GND", "VBUS1": "V5V0", "SBU2": "-", "CC1": "CC_A",
                            "DN2": "-", "DP1": "-", "DN1": "-", "DP2": "-",
                            "SBU1": "-", "CC2": "-", "VBUS2": "V5V0", "GND2": "GND",
                            "SH1": "GND", "SH2": "GND", "SH3": "GND", "SH4": "GND"
                        },
                        "roles": {"VBUS1": "source(5V)", "GND1": "ground"}
                    },
                    {
                        "id": "j_rj45",
                        "mpn": "HR911105A",
                        "bind": {
                            "TD_P": "ETH_TDP", "TD_N": "-", "RD_P": "-", "TCT": "V5V0",
                            "RCT": "-", "RD_N": "-", "NC7": "-", "CHS_GND": "GND",
                            "LED_Y_A": "-", "LED_Y_K": "-", "LED_G_A": "-", "LED_G_K": "-",
                            "SH1": "GND", "SH2": "GND"
                        }
                    },
                    {
                        "id": "j_west",
                        "mpn": "USB4110-GF-A",
                        "bind": {
                            "GND1": "GND", "VBUS1": "V5V0", "SBU2": "-", "CC1": "CC_W",
                            "DN2": "-", "DP1": "-", "DN1": "-", "DP2": "-",
                            "SBU1": "-", "CC2": "-", "VBUS2": "V5V0", "GND2": "GND",
                            "SH1": "GND", "SH2": "GND", "SH3": "GND", "SH4": "GND"
                        }
                    },
                    {
                        "id": "r_cc",
                        "mpn": "RC0603FR-075K1L",
                        "bind": {"A": "CC_A", "B": "GND"}
                    },
                    {
                        "id": "r_cc_w",
                        "mpn": "RC0603FR-075K1L",
                        "bind": {"A": "CC_W", "B": "GND"}
                    },
                    {
                        "id": "r_eth",
                        "mpn": "RC0603FR-075K1L",
                        "bind": {"A": "ETH_TDP", "B": "GND"}
                    }
                ],
                "layout": {
                    "banks": [
                        {"side": "south", "signals": ["CC_A", "ETH_TDP"], "overhang_um": 1300, "gap_um": 2000, "compact": true}
                    ],
                    "overhang": {
                        "j_west": ["west", 1300]
                    },
                    "zones": [
                        {"rect_mm": [10.0, 0.0, 54.0, 26.0], "parts": ["j_usbc", "j_rj45"]},
                        {"rect_mm": [0.0, 14.0, 14.0, 34.0], "parts": ["j_west"], "rotations": [270]}
                    ],
                    "planes": {"2": "GND"}
                }
            },
            "common": {
                "ambient_c": [0, 45],
                "outline": "rect",
                "solder_mask": "both",
                "finish": "ENIG",
                "max_temperature_rise_c": 30,
                "minimum_trace_gap_mm": [0.15, 0.15],
                "min_finished_via_mm": 0.25,
                "dc_path_drop_fraction_max": 0.05,
                "interface": "overhang-test",
                "manufacture": "4L-1.6mm",
                "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
            },
            "detail": true
        });
        let out = std::env::temp_dir().join(format!("aieda-overhang-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&out);
        let ans = crate::hdi::query(&req, Some(&out)).unwrap();
        assert_eq!(ans["ok"], true, "{ans}");

        let design: Value =
            serde_json::from_str(&std::fs::read_to_string(out.join("design.json")).unwrap())
                .unwrap();
        let _ = std::fs::remove_dir_all(&out);

        let deck: Deck = parse(&design["board"]).unwrap();
        let routes: Vec<Run> = parse(&design["routes"]).unwrap();
        assert_eq!(deck.overhang.get("j_usbc"), Some(&("top".into(), 1300)));
        assert_eq!(deck.overhang.get("j_rj45"), Some(&("top".into(), 1300)));
        assert_eq!(deck.overhang.get("j_west"), Some(&("left".into(), 1300)));

        let by_id: Map<&str, &Part> = deck.parts.iter().map(|p| (p.id.as_str(), p)).collect();
        let usbc = by_id["j_usbc"];
        let rj45 = by_id["j_rj45"];
        let west = by_id["j_west"];
        let usbc_ymin = usbc.at.1 - usbc.package.as_ref().unwrap().body.1 / 2;
        let rj45_ymin = rj45.at.1 - rj45.package.as_ref().unwrap().body.1 / 2;
        let west_xmin = west.at.0 - west.package.as_ref().unwrap().body.1 / 2;
        // Both heterogeneous-depth connectors share the exact same nominal front face (-1050 um).
        assert_eq!(usbc_ymin, -1050, "j_usbc ymin={usbc_ymin}");
        assert_eq!(rj45_ymin, -1050, "j_rj45 ymin={rj45_ymin}");
        assert_eq!(west_xmin, -1050, "j_west xmin={west_xmin}");

        let lib = library().unwrap();
        let board = Board::compile(deck, &lib).unwrap();
        assert!(board.verify(&routes).unwrap().is_empty());
    }
}
