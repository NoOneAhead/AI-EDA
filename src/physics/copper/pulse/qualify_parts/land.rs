use super::*;
use crate::footprint::{Pattern, geometry};

pub(super) fn explicit(spec: &str) -> Res<Part> {
    Ok(Part {
        id: "item".into(),
        face: 1,
        kind: "part".into(),
        center: Pt(0, 0),
        rot: 0,
        value: String::new(),
        pattern: Some(Pattern::parse(spec)?),
    })
}

pub(super) fn check(
    s: &Evidence,
    p: Option<&Part>,
    issues: &mut Vec<Value>,
) -> Res<(State, Option<String>)> {
    let Some(p) = p else {
        return Ok((Unknown, None));
    };
    // Compare the actual pattern in component coordinates. arity, mounting type,
    // adjacent pitch and vendor pad envelopes are separate screens.
    let mut local = p.clone();
    local.center = Pt(0, 0);
    local.rot = 0;
    local.face = 1;
    let pads = geometry(&local).0;
    if pads.len() != s.count {
        issues.push(json!({"check":"pad_count","actual":pads.len(),"expected":s.count}));
        return Ok((Fail, None));
    }
    if pads.iter().any(|p| (p.drill > 0) != (s.mount == "tht")) {
        issues.push(json!({"check":"mount","expected":s.mount}));
        return Ok((Fail, None));
    }
    let initial = issues.len();
    let mut branch = None;
    if let Some(nominal) = s.pitch_um {
        let tolerance = s.radial.as_ref().map_or(0, |d| d.pitch_tolerance_um);
        for (j, w) in pads
            .windows(2)
            .take(if s.line { s.count - 1 } else { 1 })
            .enumerate()
        {
            let a = w[0].at;
            let b = w[1].at;
            let actual = (a.d2(b) as f64).sqrt();
            if (actual - nominal as f64).abs() > tolerance as f64
                || s.line && (a.1 != b.1 || b.0 <= a.0)
            {
                issues.push(json!({"check":"pitch_um","pads":[j+1,j+2],"actual":actual,"expected":nominal,"tolerance":tolerance}))
            }
        }
        if let Some(d) = &s.radial {
            let body = p.pattern.as_ref().map(|x| x.body).unwrap_or(Pt(0, 0));
            let size = d.body_max_um;
            if body.0 < size || body.1 < size {
                issues
                    .push(json!({"check":"body_envelope_um","actual":body,"minimum":[size,size]}));
            }
            let (a, b) = (&pads[0], &pads[1]);
            if a.drill <= d.lead_nominal_um || b.drill <= d.lead_nominal_um {
                issues.push(json!({"check":"hole_um","actual":[a.drill,b.drill],"lead_nominal_um":d.lead_nominal_um}))
            } else if issues.len() != initial
                && a.size == b.size
                && a.drill == b.drill
                && a.round
                && b.round
                && a.at == Pt(-b.at.0, 0)
                && b.at.1 == 0
                && a.at.0 < 0
                && a.size.0 == a.size.1
                && a.size.0 < nominal
            {
                // Keep bore and pad diameter. Never shrink for clearance.
                let spec = format!(
                    "header(1,2,{}mm,{}mm,{}mm,{}mm,{}mm)",
                    mm(nominal),
                    mm(a.size.0),
                    mm(a.drill),
                    mm(size),
                    mm(size)
                );
                Pattern::parse(&spec)?;
                branch = Some(spec);
            }
        }
    }
    if let Some(limits) = s.land_um {
        // Two equal rectangular lands: gap, axial length, transverse width.
        let (a, b) = (&pads[0], &pads[1]);
        let metric = [(b.at.0 - a.at.0).abs() - a.size.0, a.size.0, a.size.1];
        if a.round
            || b.round
            || a.size != b.size
            || a.at.1 != b.at.1
            || metric
                .iter()
                .zip(limits)
                .any(|(&x, [lo, hi])| lo.is_some_and(|n| x < n) || hi.is_some_and(|n| x > n))
        {
            issues.push(
                json!({"check":"reflow_recommendation_um","actual":metric,"expected":limits}),
            );
            if let Some([x, y]) = s.body_max_um
                && let [
                    [Some(g0), Some(g1)],
                    [Some(w0), Some(w1)],
                    [Some(h0), Some(h1)],
                ] = limits
                && s.passive
                && !a.round
                && !b.round
                && a.size == b.size
                && a.at == Pt(-b.at.0, 0)
                && b.at.1 == 0
                && a.at.0 < 0
            {
                // Clamp width and preserve pitch first, subject to a valid vendor gap.
                let width = a.size.0.clamp(w0, w1);
                let span = (2 * b.at.0 - width).clamp(g0, g1) + width;
                let height = a.size.1.clamp(h0, h1);
                let body = p.pattern.as_ref().map_or(Pt(0, 0), |pat| pat.body);
                let spec = format!(
                    "chip({}mm,{}mm,{}mm,{}mm,{}mm)",
                    mm(span),
                    mm(width),
                    mm(height),
                    mm(x.max(body.0)),
                    mm(y.max(body.1))
                );
                Pattern::parse(&spec)?;
                branch = Some(spec);
            }
        }
    }
    let state = if issues.len() > initial {
        Fail
    } else if s.pitch_um.is_none() && s.land_um.is_none() {
        Unknown
    } else {
        Pass
    };
    Ok((state, branch))
}

pub(super) fn revised(text: &str, changes: &BTreeMap<String, String>, old: &Board) -> Res<String> {
    let mut output = String::new();
    let mut changed = 0;
    for line in text.lines() {
        let statement = line.split('#').next().unwrap_or("");
        if let Some((lhs, rhs)) = statement.split_once('=')
            && let Some(spec) = changes.get(lhs.trim())
        {
            let id = lhs.trim();
            let (part, ops) = rhs.split_once('|').ok_or("E_REVISION placement required")?;
            if !part.trim().starts_with("part(") {
                return Err("E_UNSUPPORTED revise explicit part only".into());
            }
            let p = old
                .parts
                .iter()
                .find(|p| p.id == id)
                .ok_or("E_REVISION unknown part")?;
            let kind = format!("P{}", &hash(spec)[..16]);
            let decl = format!("footprint {kind} = {spec}\n");
            if !output.contains(&decl) {
                output.push_str(&decl)
            }
            output.push_str(&format!(
                "{id} = part(\"{kind}\", \"{}\") |{ops}{}\n",
                p.value,
                &line[statement.len()..]
            ));
            changed += 1;
        } else {
            output.push_str(line);
            output.push('\n');
        }
    }
    if changed != changes.len() {
        return Err("E_REVISION expand module first".into());
    }
    let b = crate::lang::compile(&output, true)?;
    b.electrical.enforce()?;
    if b.parts.len() != old.parts.len() || b.pads.len() != old.pads.len() {
        return Err("E_REVISION topology".into());
    }
    for (a, z) in old.pads.iter().zip(&b.pads) {
        if a.id != z.id
            || a.net != z.net
            || a.size != z.size
                && !a
                    .id
                    .split_once('.')
                    .and_then(|(key, _)| changes.get(key))
                    .is_some_and(|spec| spec.starts_with("chip("))
            || a.drill != z.drill
            || a.face != z.face
        {
            return Err(format!("E_REVISION changed pad contract {}", a.id));
        }
    }
    for (a, z) in old.parts.iter().zip(&b.parts) {
        if a.id != z.id || a.value != z.value || a.rot != z.rot || a.face != z.face {
            return Err(format!("E_REVISION changed part {}", a.id));
        }
        if let Some(spec) = changes.get(&a.id) {
            if z.pattern != Some(Pattern::parse(spec)?) {
                return Err("E_REVISION lost geometry".into());
            }
        } else if a != z {
            return Err("E_REVISION unrelated part changed".into());
        }
    }
    Ok(output)
}
