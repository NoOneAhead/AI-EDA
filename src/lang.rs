use crate::model::*;
use std::collections::{BTreeMap, BTreeSet};

pub const SPEC: &str = include_str!("../examples/filter.board");

fn ident(s: &str) -> Res<String> {
    if s.is_empty()
        || s.len() > 32
        || !s.as_bytes()[0].is_ascii_alphabetic()
        || !s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
    {
        return Err(format!("E_NAME expected ASCII identifier, got {s:?}"));
    }
    Ok(s.into())
}
fn dimension(s: &str) -> Res<i32> {
    let err = || format!("E_UNIT expected 0..200mm with at most 3 decimal places: {s:?}");
    let number = s.trim().strip_suffix("mm").ok_or_else(err)?;
    let (a, b) = number.split_once('.').unwrap_or((number, ""));
    if a.is_empty() || b.len() > 3 || !a.bytes().chain(b.bytes()).all(|c| c.is_ascii_digit()) {
        return Err(err());
    }
    let whole: i32 = a.parse().map_err(|_| err())?;
    if whole > 200 {
        return Err(err());
    }
    let frac: i32 = format!("{b:0<3}").parse().map_err(|_| err())?;
    let um = whole * 1000 + frac;
    if um > 200000 {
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
    Ok(Pt(dimension(x)?, dimension(y)?))
}
fn quoted(s: &str) -> Res<String> {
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
#[derive(Debug)]
enum Placement {
    Fixed(Pt),
    Near(String, i32),
}
fn part(id: &str, s: &str) -> Res<(Part, Placement)> {
    let mut ops = s.split('|').map(str::trim);
    let mut values = call(ops.next().unwrap_or_default(), "part")?.split(',');
    let kind = quoted(values.next().unwrap_or_default())?;
    let value = values.next().map(quoted).transpose()?.unwrap_or_default();
    if values.next().is_some()
        || !matches!(
            kind.as_str(),
            "R0805" | "C0805" | "TP" | "HDR2" | "HDR3" | "HDR4" | "HDR5" | "HDR6" | "HDR8"
        )
    {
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
    let p = Part {
        id: ident(id)?,
        kind,
        value,
        rot: rot.unwrap_or(0),
        center: Pt::default(),
    };
    Ok((
        p,
        pose.ok_or_else(|| format!("E_PLACEMENT {id} needs at or near"))?,
    ))
}

fn footprint(p: &Part) -> (Vec<Pad>, Shape) {
    let mut pads = vec![];
    let mut add = |offset: Pt, size: Pt, round: bool, drill: i32| {
        let wh = size.rotate(p.rot);
        pads.push(Pad {
            id: format!("{}.{}", p.id, pads.len() + 1),
            at: p.center.plus(offset.rotate(p.rot)),
            size: Pt(wh.0.abs(), wh.1.abs()),
            round,
            drill,
            net: String::new(),
        });
    };
    let (offset, size) = match p.kind.as_str() {
        "R0805" | "C0805" => {
            for x in [-1000, 1000] {
                add(Pt(x, 0), Pt(1200, 1400), false, 0)
            }
            (Pt(0, 0), Pt(3600, 1800))
        }
        "TP" => {
            add(Pt(0, 0), Pt(1200, 1200), true, 0);
            (Pt(0, 0), Pt(1600, 1600))
        }
        _ => {
            let count = i32::from(p.kind.as_bytes()[3] - b'0');
            for j in 0..count {
                add(Pt(0, -2000 * j), Pt(1400, 1400), true, 800)
            }
            (Pt(0, 1000 * (1 - count)), Pt(2200, 2000 * count + 200))
        }
    };
    let size = size.rotate(p.rot);
    (
        pads,
        Shape::rect(
            p.center.plus(offset.rotate(p.rot)),
            Pt(size.0.abs(), size.1.abs()),
        ),
    )
}

fn place(
    b: &mut Board,
    p: &mut Part,
    pose: &Placement,
    bodies: &mut Vec<(Shape, String)>,
) -> Res<()> {
    let grid = b.rules.grid;
    let mut candidates = Vec::new();
    match pose {
        Placement::Fixed(at) => candidates.push((0, *at)),
        Placement::Near(pin, d) => {
            let refpos = b.pad(pin)?.at;
            let offset = footprint(p).0[0].at;
            for i in -d / grid..=d / grid {
                for j in -d / grid..=d / grid {
                    let delta = Pt(i * grid, j * grid);
                    let d2 = delta.d2(Pt(0, 0));
                    if d2 <= i64::from(*d).pow(2) {
                        candidates.push((d2, refpos.plus(delta).minus(offset)))
                    }
                }
            }
            candidates.sort_unstable();
        }
    }
    let mut reason = String::new();
    for (_, at) in candidates {
        p.center = at;
        let (pads, body) = footprint(p);
        if !body.inside(b.size, 0) || pads.iter().any(|t| !t.shape().inside(b.size, b.rules.edge)) {
            reason = format!("E_EDGE {} outside board or edge clearance", p.id);
            continue;
        }
        if pads
            .iter()
            .any(|t| t.at.0 % grid != 0 || t.at.1 % grid != 0)
        {
            return Err(format!("E_GRID {} pads must align to {}mm", p.id, mm(grid)));
        }
        if let Some((_, other)) = bodies.iter().find(|(s, _)| body.touches(*s)) {
            reason = format!("E_OVERLAP {} courtyard intersects {}", p.id, other);
            continue;
        }
        if let Some(other) = b.pads.iter().find(|old| {
            pads.iter()
                .any(|new| old.shape().too_close(new.shape(), b.rules.gap))
        }) {
            reason = format!("E_GAP {} too close to {}", p.id, other.id);
            continue;
        }
        bodies.push((body, p.id.clone()));
        b.pads.extend(pads);
        if let Placement::Near(pin, max) = pose {
            b.checks.push((format!("{}.1", p.id), pin.clone(), *max))
        }
        b.parts.push(p.clone());
        return Ok(());
    }
    Err(if let Placement::Near(pin, max) = pose {
        format!(
            "E_NEAR no local placement for {}.1 near {pin} within {}mm, last conflict: {reason}",
            p.id,
            mm(*max)
        )
    } else {
        reason
    })
}

pub fn parse(text: &str) -> Res<Board> {
    if text.len() > 131072 {
        return Err("E_LIMIT source exceeds 128 KiB".into());
    }
    let mut b = Board {
        name: String::new(),
        size: Pt(0, 0),
        rules: Rules::default(),
        parts: vec![],
        pads: vec![],
        nets: BTreeMap::new(),
        checks: vec![],
    };
    let mut parts = vec![];
    let mut ids = BTreeSet::new();
    let mut wiring = vec![];
    let mut has_rules = false;
    for (idx, line) in text.trim_start_matches('\u{feff}').lines().enumerate() {
        let s = line.split('#').next().unwrap_or_default().trim();
        if s.is_empty() {
            continue;
        }
        let mut parse_line = || -> Res<()> {
            if let Some(s) = s.strip_prefix("board ") {
                if !b.name.is_empty() {
                    return Err("E_BOARD duplicate board".into());
                }
                let (id, rhs) = pair(s, '=')?;
                b.name = ident(id)?;
                let (rect, layers) = pair(rhs, '|')?;
                b.size = coords(call(rect, "rect")?)?;
                if call(layers, "layers")? != "2" {
                    return Err("E_LAYERS two layers supported".into());
                }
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
                if lhs.starts_with("net ") || lhs == "nc" {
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
                    parts.push(part(lhs, rhs)?);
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
    if parts.len() > 96 || (b.size.0 / grid + 1) * (b.size.1 / grid + 1) > 400000 {
        return Err("E_LIMIT 96 parts or 400000 grid cells per layer".into());
    }
    let mut bodies = vec![];
    parts.sort_by_key(|(_, pose)| matches!(pose, Placement::Near(..)));
    for (mut p, pose) in parts {
        place(&mut b, &mut p, &pose, &mut bodies)?
    }
    if b.pads.len() > 256 {
        return Err("E_LIMIT 256 pads".into());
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
    for (net, pins, line) in wiring {
        if let Some(name) = &net
            && ids.contains(name.as_str())
        {
            return Err(format!("line {line}: E_NAME net and part share {name}"));
        }
        let mut indices = vec![];
        for pin in pins {
            let i = b
                .pads
                .iter()
                .position(|p| p.id == pin)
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
    Ok(b)
}
