//! Centre-line projections are geometric evidence, not an impedance model.
use crate::{model::*, zones::Region};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
pub(crate) fn continuous(a: Pt, z: Pt, rects: &[Shape], launch: &[Shape]) -> bool {
    let mut spans = vec![];
    let len = (z.0 - a.0).abs().max((z.1 - a.1).abs());
    for s in rects.iter().chain(launch) {
        let (mut lo, mut hi) = (0, len);
        for (v, d, x, y) in [
            (a.0, z.0 - a.0, s.lo.0, s.hi.0),
            (a.1, z.1 - a.1, s.lo.1, s.hi.1),
        ] {
            if d == 0 {
                if v < x || v > y {
                    hi = -1
                }
            } else if d > 0 {
                lo = lo.max(x - v);
                hi = hi.min(y - v)
            } else {
                lo = lo.max(v - y);
                hi = hi.min(v - x)
            }
        }
        if lo <= hi {
            spans.push((lo, hi))
        }
    }
    spans.sort_unstable();
    let mut end = 0;
    for (x, y) in spans {
        if x > end {
            return false;
        }
        end = end.max(y)
    }
    end == len
}
pub fn references(b: &Board, rt: &BTreeMap<String, Route>, regions: &[Region]) -> Res<Value> {
    walk(b, rt, regions, |_, _, _, _, _| {})
}
pub(crate) fn walk(
    b: &Board,
    rt: &BTreeMap<String, Route>,
    regions: &[Region],
    mut interrupt: impl FnMut(&str, Pt, Pt, usize, usize),
) -> Res<Value> {
    let mut planes: BTreeMap<usize, Vec<Shape>> = BTreeMap::new();
    for q in regions {
        if b.stack.copper[q.spec.layer - 1].plane.as_ref() == Some(&q.spec.net) {
            planes.entry(q.spec.layer).or_default().extend(&q.rects);
        }
    }
    let mut info = BTreeMap::new();
    let mut misses = 0;
    for (n, r) in rt {
        let path = b.stack.paths.get(n);
        let mut checked = 0;
        let mut cut = 0;
        let mut levels = BTreeSet::new();
        for &(a, z, l) in &r.lines {
            let required = path.and_then(|p| p.reference);
            let Some(reference) = required.or(b.stack.copper[l - 1].reference) else {
                continue;
            };
            levels.insert(reference);
            checked += 1;
            // Account only for the launch clearance of the signal's own plated
            // terminals. A reference split beyond the local antipad is still fatal.
            let neck = b
                .stack
                .zones
                .iter()
                .filter(|q| q.layer == reference)
                .map(|q| q.neck)
                .max()
                .unwrap_or(0);
            let halo = 2 * (b.gap_on(n, reference) + neck);
            let mut launch = b.nets[n]
                .iter()
                .filter_map(|&i| {
                    let p = &b.pads[i];
                    (p.drill > 0).then(|| Shape::rect(p.at, p.size.plus(Pt(halo, halo))))
                })
                .collect::<Vec<_>>();
            for &v in &r.vias {
                launch.push(Shape::rect(v, Pt(b.rules.via + halo, b.rules.via + halo)))
            }
            if !planes
                .get(&reference)
                .is_some_and(|rects| continuous(a, z, rects, &launch))
            {
                interrupt(n, a, z, l, reference);
                cut += 1;
                if required.is_some() {
                    return Err(format!(
                        "E_REFERENCE split net={n} layer={l} reference={reference} at={a:?}"
                    ));
                }
            }
        }
        if let Some(p) = path
            && let (Some(reference), Some(max)) = (p.reference, p.return_um)
        {
            let ground = b.stack.copper[reference - 1]
                .plane
                .as_ref()
                .ok_or("E_REFERENCE missing plane")?;
            if !b.stack.copper[reference - 1].ground || ground == n {
                return Err("E_REFERENCE return needs distinct ground".into());
            }
            for &v in &r.vias {
                if !rt[ground]
                    .vias
                    .iter()
                    .any(|&u| v.d2(u) <= i64::from(max).pow(2))
                {
                    return Err(format!(
                        "E_RETURN missing nearby ground via net={n} at={v:?}"
                    ));
                }
            }
        }
        misses += cut;
        if checked > 0 {
            info.insert(n,json!({"references":levels,"segments":checked,"interrupted":cut,"required":path.is_some_and(|p|p.reference.is_some())}));
        }
    }
    Ok(
        json!({"scope":"trace centerlines excluding own drilled launches (land + clearance + one zone cell)","nets":info,"interrupted":misses,"simulation":false}),
    )
}
pub fn report(d: &Design) -> Value {
    let b = &d.board;
    let mut used = BTreeMap::new();
    for (n, r) in &d.routes {
        used.insert(n, r.lines.iter().map(|s| s.2).collect::<BTreeSet<_>>());
    }
    let vias = d.routes.values().map(|r| r.vias.len()).sum::<usize>();
    let area = b
        .parts
        .iter()
        .map(|p| {
            let s = crate::footprint::geometry(p).1;
            let Pt(w, h) = s.hi.minus(s.lo);
            i64::from(w) * i64::from(h)
        })
        .sum::<i64>();
    let (soft, limits) = b.constraints.evaluate(&d.routes).expect("checked design");
    json!({"scope":"geometry_only","routed_nets":d.routes.len(),"nets":b.nets.len(),"layers":used,"parts":b.parts.len(),"pads":b.pads.len(),"board_area_um2":i64::from(b.size.0)*i64::from(b.size.1),"courtyard_um2":area,"vias":vias,"plated_via_length_um":vias*b.stack.height()as usize,"trace_length_um":d.routes.values().map(Route::length).sum::<i32>(),"soft_penalty_um":soft,"limits":limits,"congestion":crate::constraints::congestion(d),"return":references(b,&d.routes,&d.regions).expect("checked design"),"planes":d.regions.iter().map(|q|json!({"net":q.spec.net,"layer":q.spec.layer,"rectangles":q.rects.len(),"discarded_rectangles":q.removed,"neck_um":q.spec.neck,"area_um2":q.rects.iter().map(|s|i64::from(s.hi.0-s.lo.0)*i64::from(s.hi.1-s.lo.1)).sum::<i64>()})).collect::<Vec<_>>()})
}

// Keep the format-2 manufacturing evidence identical to the historical schema.
// Classification is derived only for an explicit review request.
pub fn classified(d: &Design) -> Value {
    let mut out = report(d);
    let b = &d.board;
    let mut totals = BTreeMap::<&str, u64>::new();
    for (n, r) in out["return"]["nets"].as_object_mut().unwrap() {
        let cut = r["interrupted"].as_u64().unwrap();
        let category = if cut == 0 {
            "continuous"
        } else if b.constraints.partner(n).is_some() {
            "differential"
        } else if b.stack.paths.get(n).is_some_and(|p| p.priority > 0) {
            "priority"
        } else if b.constraints.class(n).is_some_and(|c| c.power) {
            "supply"
        } else if r["references"].as_array().is_some_and(|a| a.len() > 1) {
            "multiple_references"
        } else {
            "single_reference"
        };
        *totals.entry(category).or_default() += cut;
        r["category"] = json!(category);
        r["affected_ppm"] = json!(cut * 1_000_000 / r["segments"].as_u64().unwrap());
    }
    out["return"]["cuts_by_category"] = json!(totals);
    out
}
