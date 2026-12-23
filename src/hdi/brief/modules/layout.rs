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

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Layout {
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
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Bank {
    side: Side,
    signals: Vec<String>,
    gap_um: Option<i32>,
    inset_um: Option<i32>,
    #[serde(default)]
    reverse: bool,
    #[serde(default)]
    compact: bool,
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
    require(
        (1..=4).contains(&layout.banks.len()),
        "E_LAYOUT one to four connector banks",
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
            edges.insert(row.side.edge())
                && (1..=24).contains(&row.signals.len())
                && row.signals.iter().all(|s| Selector::parse(s).is_some())
                && (300..=20000).contains(&row.gap_um.unwrap_or(2000))
                && (500..=20000).contains(&row.inset_um.unwrap_or(1200)),
            "E_LAYOUT duplicate edge or invalid bank range",
        )?;
    }
    require(
        layout.row_weight.is_none_or(|w| (1..=100).contains(&w))
            && layout.repeat_weight.is_none_or(|w| (1..=100).contains(&w))
            && layout.connectors.len() <= 96
            && layout
                .connectors
                .keys()
                .all(|net| layout.banks.iter().any(|b| b.signals.contains(net)))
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
            .find(|b| b.signals.contains(net))
            .ok_or_else(|| format!("E_LAYOUT no bank for label {net}"))?;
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
        require(
            pkg.body_offset.is_none()
                && !part.bottom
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
        require(
            min_y >= 0 && max_y <= extent && lo <= hi,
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
    let mut floor = [0; 2];
    let primary = if spec["op"] == "mixed_capture" {
        Some(carrier::compose::primary_window(d)?)
    } else {
        None
    };
    for row in read_layout(v)?.banks {
        let axis = usize::from(matches!(row.side, Side::West | Side::East));
        let total = row.side.axes(d.size).0;
        let mut length = (row.signals.len() as i32 - 1) * row.gap_um.unwrap_or(2000);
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
    let mut used = Set::new();
    let rows = layout
        .banks
        .into_iter()
        .map(|row| corners::Row::new(spec, &d, row, &mut used))
        .collect::<Res<Vec<_>>>()?;
    corners::place(plan, &rows)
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
}
