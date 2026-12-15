use crate::{
    footprint::{self, Pattern},
    model::*,
    place::{self, Placement},
};
use std::collections::{BTreeMap, BTreeSet};

pub const SOURCE_BYTES: usize = 2 << 20;
pub const PCB_BYTES: usize = 384 << 20;
pub const ANALOG: &str = include_str!("../examples/analog.board");
pub const MCU: &str = include_str!("../examples/mcu.board");
pub const SPEC: &str = include_str!("../examples/filter.board");

pub(crate) fn ident(s: &str) -> Res<String> {
    if s.is_empty()
        || s.len() > 32
        || !s.as_bytes()[0].is_ascii_alphabetic()
        || !s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
    {
        return Err(format!("E_NAME expected ASCII identifier, got {s:?}"));
    }
    Ok(s.into())
}
pub(crate) fn dimension(s: &str) -> Res<i32> {
    measure(s, 200)
}
pub(crate) fn measure(s: &str, limit: i32) -> Res<i32> {
    let err = || format!("E_UNIT expected 0..{limit}mm with at most 3 decimal places: {s:?}");
    let number = s.trim().strip_suffix("mm").ok_or_else(err)?;
    let (a, b) = number.split_once('.').unwrap_or((number, ""));
    if a.is_empty() || b.len() > 3 || !a.bytes().chain(b.bytes()).all(|c| c.is_ascii_digit()) {
        return Err(err());
    }
    let whole: i32 = a.parse().map_err(|_| err())?;
    if whole > limit {
        return Err(err());
    }
    let frac: i32 = format!("{b:0<3}").parse().map_err(|_| err())?;
    let um = whole * 1000 + frac;
    if um > limit * 1000 {
        return Err(err());
    }
    Ok(um)
}
fn pair(s: &str, c: char) -> Res<(&str, &str)> {
    s.split_once(c)
        .map(|(a, b)| (a.trim(), b.trim()))
        .ok_or_else(|| format!("E_SYNTAX expected {c} in {s}"))
}
fn call<'a>(s: &'a str, key: &str) -> Res<&'a str> {
    s.trim()
        .strip_prefix(key)
        .and_then(|v| v.strip_prefix('('))
        .and_then(|v| v.strip_suffix(')'))
        .map(str::trim)
        .ok_or_else(|| format!("E_SYNTAX expected {key}(...), got {s}"))
}
fn coords(s: &str) -> Res<Pt> {
    let (x, y) = pair(s, ',')?;
    Ok(Pt(measure(x, 500)?, measure(y, 500)?))
}
pub(crate) fn quoted(s: &str) -> Res<String> {
    let val = s
        .trim()
        .strip_prefix('"')
        .and_then(|s| s.strip_suffix('"'))
        .ok_or("E_STRING expected quoted text")?;
    if val.is_empty()
        || val.len() > 40
        || !val
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || "._-+/% ".contains(c))
        || !val.as_bytes()[0].is_ascii_alphanumeric()
    {
        return Err(format!("E_STRING invalid part or value {val}"));
    }
    Ok(val.into())
}
fn parse_rules(s: &str) -> Res<Rules> {
    let mut r = Rules::default();
    let mut seen = BTreeSet::new();
    for field in s.split_whitespace() {
        let (k, v) = pair(field, '=')?;
        if !seen.insert(k) {
            return Err(format!("E_RULE duplicate {k}"));
        }
        match k {
            "grid" => r.grid = dimension(v)?,
            "width" => r.width = dimension(v)?,
            "gap" => r.gap = dimension(v)?,
            "edge" => r.edge = dimension(v)?,
            "via" => r.via = dimension(v)?,
            "drill" => r.drill = dimension(v)?,
            "nodes" => {
                r.nodes = Some(
                    v.parse()
                        .ok()
                        .filter(|n| (1..=500_000_000).contains(n))
                        .ok_or("E_RULE nodes 1..500000000")?,
                )
            }
            "time_ms" => {
                r.time_ms = Some(
                    v.parse()
                        .ok()
                        .filter(|n| (1..=3600000).contains(n))
                        .ok_or("E_RULE time_ms 1..3600000")?,
                )
            }
            "via_cost" => {
                r.via_cost = v
                    .parse()
                    .ok()
                    .filter(|n| (1..=1000000).contains(n))
                    .ok_or("E_RULE via_cost")?
            }
            "heuristic" => {
                r.heuristic = v
                    .parse()
                    .ok()
                    .filter(|n| (100..=500).contains(n))
                    .ok_or("E_RULE heuristic percent 100..500")?
            }
            "cluster" if v == "bypass" => r.clustered = true,
            "placement" if v == "escape" => r.escape = true,
            "placement" if v == "graph" => r.graph = true,
            "strategy" => {
                r.optimize = match v {
                    "balanced" => true,
                    "quick" => {
                        r.mode = 0;
                        true
                    }
                    "deep" => {
                        r.mode = 2;
                        true
                    }
                    "classic" => false,
                    _ => return Err("E_RULE strategy=classic|quick|balanced|deep".into()),
                }
            }
            "angles" => {
                r.diagonal = match v {
                    "45" => true,
                    "90" => false,
                    _ => return Err("E_RULE angles=45|90".into()),
                }
            }
            "vias" => {
                r.vias = match v {
                    "on" => true,
                    "off" => false,
                    _ => return Err("E_RULE vias=on|off".into()),
                }
            }
            _ => return Err(format!("E_RULE unknown {k}")),
        }
    }
    if !matches!(r.grid, 100 | 125 | 200 | 250 | 500)
        || !(100..=600).contains(&r.width)
        || r.width % 2 != 0
        || r.gap < 100
        || r.edge < 100
        || r.drill < 100
        || r.via < r.drill + 200
        || r.via > 1200
        || r.via % 2 != 0
        || r.drill % 2 != 0
    {
        return Err("E_RULE unsupported grid, track, clearance or via dimensions".into());
    }
    Ok(r)
}
fn part(id: &str, s: &str, library: &BTreeMap<String, Pattern>) -> Res<(Part, Placement)> {
    let mut ops = s.split('|').map(str::trim);
    let mut values = call(ops.next().unwrap_or_default(), "part")?.split(',');
    let kind = quoted(values.next().unwrap_or_default())?;
    let value = values.next().map(quoted).transpose()?.unwrap_or_default();
    let pattern = library
        .get(&kind)
        .cloned()
        .or_else(|| footprint::builtin(&kind));
    if values.next().is_some() || (pattern.is_none() && !footprint::legacy(&kind)) {
        return Err(format!(
            "E_LIBRARY unsupported footprint or arguments on {id}"
        ));
    }
    if matches!(kind.as_str(), "R0805" | "C0805") && value.is_empty() {
        return Err(format!("E_VALUE {id} needs a value"));
    }
    let mut pose = None;
    let mut rot = None;
    for op in ops {
        if op.starts_with("rotate(") && rot.is_none() {
            rot = Some(match call(op, "rotate")? {
                "0" => 0,
                "90" => 90,
                "180" => 180,
                "270" => 270,
                _ => return Err("E_ROTATION expected quarter turn".into()),
            });
        } else if op.starts_with("at(") && pose.is_none() {
            pose = Some(Placement::Fixed(coords(call(op, "at")?)?));
        } else if op.starts_with("auto(") && pose.is_none() {
            let args = call(op, "auto")?;
            let area = if args.is_empty() {
                None
            } else {
                let dims = args
                    .split(',')
                    .map(|s| measure(s, 500))
                    .collect::<Res<Vec<_>>>()?;
                if dims.len() != 4 {
                    return Err("E_AREA auto(xmin,ymin,xmax,ymax)".into());
                }
                Some((Pt(dims[0], dims[1]), Pt(dims[2], dims[3])))
            };
            pose = Some(Placement::Auto(area, true));
        } else if op.starts_with("near(") && pose.is_none() {
            let (pin, m) = pair(call(op, "near")?, ',')?;
            let d = dimension(m.strip_prefix("max=").ok_or("E_SYNTAX near(pin,max=...)")?)?;
            if d > 10000 {
                return Err("E_LIMIT near radius exceeds 10mm".into());
            }
            pose = Some(Placement::Near(pin.to_owned(), d))
        } else {
            return Err(format!("E_PLACEMENT unknown or repeated operation {op}"));
        }
    }
    if let Some(Placement::Auto(_, free)) = &mut pose {
        *free = rot.is_none()
    }
    let p = Part {
        face: 1,
        pattern,
        id: ident(id)?,
        kind,
        value,
        rot: rot.unwrap_or(0),
        center: Pt::default(),
    };
    Ok((
        p,
        pose.ok_or_else(|| format!("E_PLACEMENT {id} needs at, auto or near"))?,
    ))
}

pub fn parse(text: &str) -> Res<Board> {
    compile(text, false)
}
pub fn erc(text: &str) -> Res<serde_json::Value> {
    let b = compile(text, true)?;
    Ok(b.electrical.report(&b, None))
}
pub(crate) fn compile(text: &str, logic_only: bool) -> Res<Board> {
    timed(text, logic_only, &mut serde_json::Value::Null)
}
pub fn timed(text: &str, logic_only: bool, timing: &mut serde_json::Value) -> Res<Board> {
    compile_version(text, logic_only, timing, place::Profile::Coupled)
}
pub fn archived(text: &str) -> Res<Board> {
    compile_version(
        text,
        false,
        &mut serde_json::Value::Null,
        place::Profile::Classic,
    )
}
pub fn regional(text: &str) -> Res<Board> {
    compile_version(
        text,
        false,
        &mut serde_json::Value::Null,
        place::Profile::Regional,
    )
}
fn compile_version(
    text: &str,
    logic_only: bool,
    timing: &mut serde_json::Value,
    archived: place::Profile,
) -> Res<Board> {
    let start = std::time::Instant::now();
    use crate::{catalog, erc, modules};
    if text.len() > crate::lang::SOURCE_BYTES {
        return Err("E_LIMIT source exceeds 2 MiB".into());
    }
    let text = modules::expand(text.trim_start_matches('\u{feff}'))?;
    let mut explicit = vec![];
    let mut assigned = vec![];
    let mut locks = BTreeMap::new();
    let mut seen_stack = BTreeSet::new();
    let mut b = Board {
        partitions: Default::default(),
        mech: Default::default(),
        stack: Default::default(),
        electrical: Default::default(),
        poses: Default::default(),
        constraints: Default::default(),
        name: String::new(),
        size: Pt(0, 0),
        rules: Rules::default(),
        parts: vec![],
        pads: vec![],
        nets: BTreeMap::new(),
        checks: vec![],
        variant: 0,
        pour: None,
    };
    let mut parts = vec![];
    let mut ids = BTreeSet::new();
    let mut wiring = vec![];
    let mut has_rules = false;
    let mut has_variant = false;
    let mut library = BTreeMap::new();
    for (idx, line) in text.trim_start_matches('\u{feff}').lines().enumerate() {
        let s = line.split('#').next().unwrap_or_default().trim();
        if s.is_empty() {
            continue;
        }
        let mut parse_line = || -> Res<()> {
            if b.name.is_empty()
                && matches!(
                    s.split_whitespace().next(),
                    Some("layer" | "via" | "dielectric" | "path" | "zone" | "stitch")
                )
            {
                return Err("E_STACK declare board before stack options".into());
            }
            if b.stack.parse(s, &mut seen_stack)? || b.constraints.parse_line(s)? {
                return Ok(());
            }
            if let Some(plan) = s.strip_prefix("partition ") {
                if !b.partitions.is_null() {
                    return Err("E_PARTITION duplicate".into());
                }
                b.partitions = serde_json::from_str(plan).map_err(|_| "E_PARTITION JSON")?;
                if !b.partitions.is_object() {
                    return Err("E_PARTITION type".into());
                }
            } else if let Some(j) = s.strip_prefix("manufacture ") {
                if b.size.0 == 0 || !b.mech.spec.is_null() {
                    return Err("E_MANUFACTURING declare once after board".into());
                }
                let v: serde_json::Value =
                    serde_json::from_str(j).map_err(|e| format!("E_MANUFACTURING {e}"))?;
                b.mech = crate::mfg::mechanical::Domain::parse(&v, b.size)?;
            } else if let Some(s) = s.strip_prefix("pose ") {
                let (key, rhs) = pair(s, '=')?;
                let (xy, r) = rhs.rsplit_once(',').ok_or("E_POSE x,y,rotation")?;
                let rot = r
                    .trim()
                    .parse::<i32>()
                    .map_err(|_| "E_ROTATION expected quarter turn")?;
                if !matches!(rot, 0 | 90 | 180 | 270)
                    || locks.insert(ident(key)?, (coords(xy)?, rot)).is_some()
                {
                    return Err("E_POSE duplicate or invalid rotation".into());
                }
            } else if let Some(s) = s.strip_prefix("board ") {
                if !b.name.is_empty() {
                    return Err("E_BOARD duplicate board".into());
                }
                let (id, rhs) = pair(s, '=')?;
                b.name = ident(id)?;
                let (rect, layers) = pair(rhs, '|')?;
                b.size = coords(call(rect, "rect")?)?;
                b.stack = crate::stack::Stack::new(
                    call(layers, "layers")?
                        .parse()
                        .map_err(|_| "E_LAYERS count")?,
                )?;
            } else if let Some(s) = s.strip_prefix("bypass ") {
                let (c, v) = pair(s, '=')?;
                assigned.push((c.to_owned(), v.to_owned()));
            } else if let Some(s) = s.strip_prefix("pin ") {
                let (id, rule) = pair(s, '=')?;
                explicit.push((id.to_string(), erc::Role::parse(rule)?));
            } else if let Some(s) = s.strip_prefix("footprint ") {
                let (k, v) = pair(s, '=')?;
                let name = ident(k)?;
                if k == "SOIC8_SN"
                    || k.starts_with("HDR")
                    || footprint::legacy(k)
                    || footprint::builtin(k).is_some()
                    || library.insert(name, Pattern::parse(v)?).is_some()
                {
                    return Err(format!("E_LIBRARY duplicate or reserved footprint {k}"));
                }
            } else if let Some(s) = s.strip_prefix("pour ") {
                let (k, v) = pair(s, '=')?;
                if b.pour.is_some() {
                    return Err("E_POUR one pour supported".into());
                }
                b.pour = Some((
                    ident(k)?,
                    match v {
                        "top" => 1,
                        "bottom" => b.stack.count().max(2),
                        _ => return Err("E_POUR use top or bottom".into()),
                    },
                ));
            } else if let Some(s) = s.strip_prefix("rules ") {
                if has_rules {
                    return Err("E_RULE duplicate rules".into());
                }
                has_rules = true;
                b.rules = parse_rules(s)?;
            } else if let Some(s) = s.strip_prefix("require ") {
                let (args, max) = s
                    .split_once("<=")
                    .ok_or("E_SYNTAX expected distance(A,B) <= max")?;
                let (p, q) = pair(call(args, "distance")?, ',')?;
                b.checks.push((p.into(), q.into(), dimension(max)?));
            } else {
                let (lhs, rhs) = pair(s, '=')?;
                if lhs == "variant" {
                    if has_variant {
                        return Err("E_VARIANT duplicate variant".into());
                    }
                    b.variant = rhs
                        .parse::<u8>()
                        .ok()
                        .filter(|n| *n < 8)
                        .ok_or("E_VARIANT expected 0..7")?;
                    has_variant = true;
                } else if lhs.starts_with("net ") || lhs == "nc" {
                    let net = if lhs == "nc" {
                        None
                    } else {
                        Some(ident(lhs[4..].trim())?)
                    };
                    let pins = rhs
                        .strip_prefix('[')
                        .and_then(|r| r.strip_suffix(']'))
                        .ok_or("E_SYNTAX expected [pin, ...]")?
                        .split(',')
                        .map(str::trim)
                        .collect::<Vec<_>>();
                    if net.is_some() && pins.len() < 2 {
                        return Err("E_NET must connect at least two terminals".into());
                    }
                    wiring.push((net, pins, idx + 1));
                } else {
                    if !ids.insert(lhs) {
                        return Err(format!("E_NAME repeated part {lhs}"));
                    }
                    if rhs.starts_with("device(") {
                        let (mpn, ops) = pair(rhs, '|')?;
                        let name = quoted(call(mpn, "device")?)?;
                        let d = match b.electrical.models.get(&name) {
                            Some(m) => m.clone(),
                            None => catalog::load(&name, false)?,
                        };
                        let model = BTreeMap::from([(d.package.clone(), d.pattern.clone())]);
                        let value = d.raw["parameters"]["value"].as_str().unwrap_or(&d.mpn);
                        let proto = format!("part(\"{}\", \"{}\") | {ops}", d.package, value);
                        parts.push(part(lhs, &proto, &model)?);
                        b.electrical.register(lhs, d);
                    } else {
                        parts.push(part(lhs, rhs, &library)?);
                    }
                }
            }
            Ok(())
        };
        parse_line().map_err(|e| format!("line {}: {e}", idx + 1))?;
    }
    let grid = b.rules.grid;
    if b.name.is_empty() || b.size.0 < 4000 || b.size.1 < 4000 || parts.is_empty() {
        return Err("E_BOARD expected board >=4mm and parts".into());
    }
    let test = &b.mech.spec["test"];
    let new_pads = crate::mfg::testpads(test)?;
    for (n, id, pin) in &new_pads {
        if !ids.insert(id) {
            return Err(format!("E_PROBE duplicate {id}"));
        }
        let net = wiring
            .iter_mut()
            .find(|(k, _, _)| k.as_ref() == Some(n))
            .ok_or(format!("E_PROBE unknown net {n}"))?;
        net.1.push(pin);
        let p = Part {
            id: id.clone(),
            kind: "TP".into(),
            center: Pt(0, 0),
            value: String::new(),
            pattern: None,
            rot: 0,
            face: if test["face"] == "bottom" {
                b.stack.count()
            } else {
                1
            },
        };
        parts.push((p, Placement::Auto(None, false)));
    }
    crate::mfg::configure(&mut b, &mut parts)?;
    if b.rules.via_cost == 0 {
        b.rules.via_cost = if b.rules.optimize && b.stack.count() == 2 {
            32000
        } else {
            20000
        }
    }
    if b.rules.heuristic == 0 && b.rules.optimize && b.stack.count() == 2 && b.rules.mode == 1 {
        b.rules.heuristic = 200
    }
    b.stack.finish(&b.rules, b.size)?;
    let cells = (b.size.0 / grid + 1) as usize * (b.size.1 / grid + 1) as usize;
    // Predict live dense search arrays plus frontier, model and adjacency storage.
    // Reserve room for exact copper validation independently at the artwork stage.
    let ends = wiring.iter().map(|(_, p, _)| p.len()).sum::<usize>();
    let active = cells * b.stack.signals.len();
    let planned =
        active * 32 + ends * (640 + 64 * b.stack.count()) + parts.len() * 4096 + text.len() * 6;
    timing["resource"] = serde_json::json!({"forecast_bytes":planned,"budget_bytes":PCB_BYTES,"active_cells":active,"terminals":ends});
    if planned > PCB_BYTES {
        return Err(format!(
            "E_LIMIT stage=preflight requested_bytes={planned} budget_bytes={PCB_BYTES} cells={active} parts={} terminals={ends} resume=partition_or_coarsen",
            parts.len()
        ));
    }
    let owned: Vec<Vec<String>>;
    if !b.electrical.devices.is_empty() {
        let resolve = |name: &str| b.electrical.resolve(name);
        owned = wiring
            .iter()
            .map(|(_, pins, _)| pins.iter().map(|s| resolve(s)).collect())
            .collect();
        for ((_, pins, _), resolved) in wiring.iter_mut().zip(&owned) {
            *pins = resolved.iter().map(String::as_str).collect()
        }
        for (a, z, _) in &mut b.checks {
            *a = resolve(a);
            *z = resolve(z);
        }
        for (_, pose) in &mut parts {
            if let Placement::Near(pin, _) = pose {
                *pin = resolve(pin)
            }
        }
    }
    timing["parse_ns"] = serde_json::json!(start.elapsed().as_nanos());
    let start = std::time::Instant::now();
    if logic_only || b.electrical.active() || !explicit.is_empty() || !assigned.is_empty() {
        for (p, _) in &parts {
            b.parts.push(p.clone());
            b.pads.extend(footprint::geometry(p).0);
            if b.pads.len() * 640 + planned > PCB_BYTES {
                return Err(format!(
                    "E_LIMIT stage=pads count={} budget_bytes={PCB_BYTES}",
                    b.pads.len()
                ));
            }
        }
        bind(&mut b, &wiring)?;
        erc::analyze(&mut b, explicit, assigned)?;
        if logic_only {
            return Ok(b);
        }
        b.electrical.enforce()?;
        b.parts.clear();
        b.pads.clear();
        b.nets.clear();
    }
    timing["erc_ns"] = serde_json::json!(start.elapsed().as_nanos());
    let start = std::time::Instant::now();
    place::solve(&mut b, parts, &wiring, locks, archived)?;
    // A component-relative routing exclusion follows placement and rotation.
    for p in &b.parts {
        if let Some(mpn) = b.electrical.devices.get(&p.id)
            && let Some(v) = b.electrical.models[mpn].raw.get("route_keepout_um")
        {
            let [x, y]: [i32; 2] =
                serde_json::from_value(v.clone()).map_err(|_| "E_DEVICE routing exclusion")?;
            if !(100..=50000).contains(&x) || !(100..=50000).contains(&y) {
                return Err("E_DEVICE routing exclusion size".into());
            }
            let s = Pt(x, y).rotate(p.rot);
            b.constraints
                .keep
                .push((false, Shape::rect(p.center, Pt(s.0.abs(), s.1.abs()))));
        }
    }
    for (a, z, d) in &b.checks {
        let d2 = b.pad(a)?.at.d2(b.pad(z)?.at);
        if d2 > i64::from(*d).pow(2) {
            return Err(format!(
                "E_DISTANCE {a} {z} actual_um={:.2} max_um={d}",
                (d2 as f64).sqrt()
            ));
        }
    }
    bind(&mut b, &wiring)?;
    b.constraints.validate(&b)?;
    for net in b
        .stack
        .paths
        .keys()
        .chain(b.stack.zones.iter().map(|z| &z.net))
        .chain(b.stack.stitches.iter().map(|v| &v.0))
    {
        if !b.nets.contains_key(net) {
            return Err(format!("E_STACK unknown net {net}"));
        }
    }
    for (name, policy) in &b.stack.paths {
        if !b.stack.signals.iter().any(|&l| b.allowed(name, l))
            || (policy.max_vias == Some(0)
                && b.nets[name]
                    .iter()
                    .any(|&i| b.pads[i].drill == 0 && !b.allowed(name, b.pads[i].face)))
        {
            return Err(format!("E_PATH no accessible layer net={name}"));
        }
    }
    crate::zones::validate(&b)?;
    timing["placement_ns"] = serde_json::json!(start.elapsed().as_nanos());
    Ok(b)
}

fn bind(b: &mut Board, wiring: &[place::Wire<'_>]) -> Res<()> {
    let refs = b.parts.iter().map(|p| &p.id).collect::<BTreeSet<_>>();
    let ids = b
        .pads
        .iter()
        .enumerate()
        .map(|(i, p)| (p.id.clone(), i))
        .collect::<BTreeMap<_, _>>();
    if ids.len() != b.pads.len() {
        return Err("E_DUP_PAD physical identifier".into());
    }
    for (net, pins, line) in wiring.iter().cloned() {
        if let Some(name) = &net
            && refs.contains(name)
        {
            return Err(format!("line {line}: E_NAME net and part share {name}"));
        }
        let mut indices = vec![];
        for pin in pins {
            let i = ids
                .get(pin)
                .copied()
                .ok_or_else(|| format!("line {line}: E_PIN unknown {pin}"))?;
            if !b.pads[i].net.is_empty() {
                return Err(format!("line {line}: E_DUP_PIN {pin}"));
            }
            b.pads[i].net = net.clone().unwrap_or_else(|| format!("~{pin}"));
            indices.push(i);
        }
        if let Some(n) = net
            && b.nets.insert(n.clone(), indices).is_some()
        {
            return Err(format!("line {line}: E_DUP_NET {n}"));
        }
    }
    if let Some(p) = b.pads.iter().find(|t| t.net.is_empty()) {
        return Err(format!("E_UNASSIGNED {} add to net or nc", p.id));
    }
    if b.nets.is_empty() {
        return Err("E_NET no connections".into());
    }
    if let Some((ref name, _)) = b.pour
        && !b.nets.contains_key(name)
    {
        return Err(format!("E_POUR unknown net {name}"));
    }

    Ok(())
}
