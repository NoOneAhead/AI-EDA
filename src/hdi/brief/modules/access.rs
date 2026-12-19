//! Additional test contacts for an expanded assembly. Mandatory power
//! rails and per-instance test obligations remain an independent minimum.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Access {
    #[serde(default = "both")]
    face: String,
    #[serde(default)]
    nets: Vec<String>,
    #[serde(default)]
    no_access: Vec<(usize, Pt, Pt)>,
}

fn both() -> String {
    "both".to_owned()
}

fn declared(spec: &Value) -> Res<Access> {
    let raw = &spec["access"];
    if spec["op"] != "module_assembly" || !raw.as_object().is_some_and(|o| !o.is_empty()) {
        return Err("E_MODULE_ACCESS use a nonempty access object on a module assembly".into());
    }
    let a: Access = parse(raw).map_err(|e| format!("E_MODULE_ACCESS {e}"))?;
    let mut names = Set::new();
    let nets = &spec["composition"]["ir"]["nets"];
    if a.nets.len() > 128 {
        return Err("E_MODULE_ACCESS at most 128 contact targets".into());
    }
    for net in &a.nets {
        if !names.insert(net)
            || !nets
                .get(net)
                .is_some_and(|v| v.as_array().is_some_and(|pins| pins.len() >= 2))
        {
            return Err(format!(
                "E_MODULE_ACCESS net={net} expected a unique connected net"
            ));
        }
    }
    Ok(a)
}

pub(in crate::hdi) fn apply(spec: &mut Value, raw: &Value) -> Res<()> {
    spec["access"] = raw.clone();
    fixture(spec)?;
    Ok(())
}

pub(in crate::hdi) fn fixture(spec: &Value) -> V {
    let a = declared(spec)?;
    let pressure = &spec["material"]["drill_design"];
    let layers = parse(&spec["layers"])?;
    let request = json!({"face":a.face,"no_access":a.no_access,
        "drill_pressure":{"xy_each_um":pressure["position_axis_um"],"tool_plus_um":pressure["tool_plus_um"]}});
    let f = dft::fixture(&request, layers).map_err(|e| format!("E_MODULE_ACCESS {e}"))?;
    exposed_area(&f, parse(&spec["size_um"])?, &a)?;
    Ok(f)
}
// Closed rectangles only. On the integer grid a lost column of
// coverage must occur at the inset edge or after a right edge.
// Ignore radius here: a gap is only a reason to keep searching.
fn exposed_area(f: &Value, size: Pt, access: &Access) -> Res<()> {
    if access.no_access.is_empty() {
        return Ok(());
    }
    let edge: i32 = parse(&f["edge_um"])?;
    for top in [true, false] {
        if (top && access.face == "bottom") || (!top && access.face == "top") {
            continue;
        }
        let mut regions: Vec<_> = access
            .no_access
            .iter()
            .filter(|(l, ..)| (*l == 1) == top)
            .map(|&(_, p, s)| (p.1 - s.1 / 2, p.1 + s.1 / 2, p.0 - s.0 / 2, p.0 + s.0 / 2))
            .collect();
        regions.sort_unstable();
        let xs = std::iter::once(edge).chain(regions.iter().map(|r| r.3 + 1));
        for x in xs.filter(|x| (edge..=size.0 - edge).contains(x)) {
            let mut y = edge;
            for &(lo, hi, left, right) in &regions {
                if lo <= y && left <= x && x <= right {
                    y = y.max(hi + 1);
                }
            }
            if y <= size.1 - edge {
                return Ok(());
            }
        }
    }
    Err(format!(
        "E_MODULE_ACCESS face={} exclusions={} cover all probe centres inside edge_um={edge}",
        access.face,
        access.no_access.len()
    ))
}

pub(super) fn required(spec: &Value) -> Res<Option<Value>> {
    let tests = &spec["composition"]["ir"]["test"];
    if spec.get("access").is_none() {
        return Ok(tests
            .as_array()
            .filter(|v| !v.is_empty())
            .map(|_| tests.clone()));
    }
    let mut obligations: Set<String> = parse(tests)?;
    obligations.extend(declared(spec)?.nets);
    Ok((!obligations.is_empty()).then(|| json!(obligations)))
}

pub(super) fn bind(d: &mut Value, spec: &Value) -> Res<()> {
    d["source"] = spec.clone();
    if spec.get("access").is_some() {
        d["fixture"] = fixture(spec)?;
    } else {
        d.as_object_mut()
            .ok_or("E_MODULE_ACCESS missing board")?
            .remove("fixture");
    }
    if let Some(nets) = required(spec)? {
        d["required_access"] = nets;
    } else {
        d.as_object_mut()
            .ok_or("E_MODULE_ACCESS missing board")?
            .remove("required_access");
    }
    Ok(())
}

// Prioritize connector edges with room for the declared fixture. This
// ranks edge assignments, never invents a part location or a test pad.
pub(super) fn orient(spec: &Value, size: Pt, sides: &mut [&str; 4], count: usize) -> Res<()> {
    if count == 0
        || spec["access"]["no_access"]
            .as_array()
            .is_none_or(|a| a.is_empty())
    {
        return Ok(());
    }
    let access = declared(spec)?;
    let fixture = fixture(spec)?;
    let radius: i32 = parse(&fixture["keepout_radius_um"])?;
    let allowed = |l| {
        if l == 1 {
            access.face != "bottom"
        } else {
            access.face != "top"
        }
    };
    let cost = |edge: &str| -> Res<usize> {
        let inset: i32 = parse(&analog::edge_options(size, edge)[0][1])?;
        let mid = match edge {
            "left" => Pt(inset, size.1 / 2),
            "right" => Pt(size.0 - inset, size.1 / 2),
            "top" => Pt(size.0 / 2, inset),
            _ => Pt(size.0 / 2, size.1 - inset),
        };
        Ok(access
            .no_access
            .iter()
            .filter(|&&(l, c, s)| {
                allowed(l) && Shape::rect(c, s).touches(Shape::circle(mid, 2 * radius))
            })
            .count())
    };
    let weights = [
        cost(sides[0])?,
        cost(sides[1])?,
        cost(sides[2])?,
        cost(sides[3])?,
    ];
    let order = [[0, 1, 2, 3], [1, 0, 3, 2], [2, 3, 0, 1], [3, 2, 1, 0]];
    let best = order
        .into_iter()
        .min_by_key(|seq| (0..count).map(|i| weights[seq[i % 4]]).sum::<usize>())
        .unwrap();
    *sides = best.map(|i| sides[i]);
    Ok(())
}
pub(in crate::hdi) fn summary(full: &Value) -> Value {
    let candidate = &full["review"]["candidate"];
    let f = &candidate["fixture"];
    let count = |v: &Value| v.as_array().map_or(0, Vec::len);
    let mut info = json!({"status":candidate["status"],"face":f["face"],"targets":count(&candidate["nets"]),
        "contacts":count(&candidate["contacts"]),"exclusions":count(&f["no_access"])});
    let vias = candidate["added"]
        .as_array()
        .map_or(0, |v| v.iter().filter(|a| a.get("entry").is_some()).count());
    if vias > 0 {
        info["added_vias"] = json!(vias);
    }
    if full["design"]["access_recovery"]["adopted"] == true {
        info["repositioned"] = json!(true);
    }
    info
}
// Only retry after a measured failure. One extra pose may use unspent
// placement, routing and contact budgets. The original remains the
// diagnostic if the alternative also fails.
pub(in crate::hdi) fn retry(d: &mut Value, review: &mut Value) -> Res<()> {
    let prior = &review["candidate"];
    if prior["status"] != "missing_access" || d["ok"] != true {
        return Ok(());
    }
    let Some(rows) = d["candidates"].as_array() else {
        return Ok(());
    };
    let poses = rows
        .iter()
        .filter_map(|r| r["positions_remaining"].as_u64())
        .collect::<Set<_>>()
        .len();
    let Some(left) = rows.last().and_then(|r| r["positions_remaining"].as_u64()) else {
        return Ok(());
    };
    let checks: usize = parse(&prior["checks"])?;
    let budget: usize = parse(&prior["budget"])?;
    let mut escape = Map::new();
    let board: Deck = parse(&d["board"])?;
    let Some([_, _, land]) = board.through_um else {
        return Ok(());
    };
    if poses >= 3 || left == 0 || checks >= budget || d["expanded"] == physical::ROUTE_LIMIT {
        return Ok(());
    }
    for net in prior["missing"]
        .as_array()
        .ok_or("E_MODULE_ACCESS missing list")?
    {
        let k = net.as_str().ok_or("E_MODULE_ACCESS missing name")?;
        if !matches!(
            prior["blocked"][k].as_str(),
            Some("via_search_exhausted" | "via_exit_blocked" | "surface_exhausted" | "no_anchor")
        ) {
            continue;
        }
        // Free the smaller package first. Its pad envelope must leave
        // one plated land plus copper clearance on either side.
        let part = board
            .parts
            .iter()
            .filter(|p| p.bind.values().any(|n| n == k))
            .min_by_key(|p| (p.bind.len(), &p.id));
        if let Some(p) = part {
            escape.insert(p.id.clone(), land + 2 * board.gap);
        }
    }
    if escape.is_empty() {
        return Ok(());
    }
    let mut note = json!({"prior_board":d["key"],"missing":prior["missing"],"reasons":prior["blocked"],
        "positions_remaining":left,"prior_expanded":d["expanded"],"prior_checks":checks,
        "prior_contact_budget":budget,"prior_rejected":prior["cold_rejections"],"escape_um":escape,"adopted":false});
    let spec = &d["source"];
    let trial = physical::reposition(spec, d, &escape);
    match trial {
        Err(reason) => note["reason"] = json!(reason),
        Ok(mut fresh) => {
            note["next_board"] = fresh["key"].clone();
            note["total_expanded"] = fresh["expanded"].clone();
            if fresh["ok"] != true {
                note["open"] = fresh["open"].clone();
                note["attempts"] = fresh["candidates"].take();
            } else {
                let result = fabrication::run(
                    &json!({"op":"fabrication_review","repair":true,
                      "budget":budget-checks,"design":fresh,"detail":true}),
                    None,
                )?;
                let candidate = &result["candidate"];
                note["next_checks"] = candidate["checks"].clone();
                if candidate["status"] == "geometry_pass" {
                    note["adopted"] = json!(true);
                    fresh["access_recovery"] = note;
                    *d = fresh;
                    *review = result;
                    return Ok(());
                }
                note["next_missing"] = candidate["missing"].clone();
                note["attempts"] = fresh["candidates"].take();
            }
        }
    }
    d["access_recovery"] = note;
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;

    fn spec() -> Value {
        json!({"op":"module_assembly","size_um":[40000,28000],"layers":4,
        "composition":{"ir":{"test":["SENSOR"],"nets":{
            "SENSOR":["R1.1","C1.1"],"AMP":["U1.1","C1.2"],"PIN":["U1.2"]}}},
        "material":{"drill_design":{"position_axis_um":50,"tool_plus_um":75}}})
    }

    #[test]
    fn exclusion_coverage_is_face_specific_and_never_rounds_away_a_gap() {
        let mut s = spec();
        let regions = json!([
            [1, [10000, 14000], [20000, 28000]],
            [1, [30000, 14000], [20000, 28000]]
        ]);
        assert!(
            apply(&mut s, &json!({"no_access":regions,"face":"top"}))
                .unwrap_err()
                .contains("cover all")
        );
        apply(&mut s, &json!({"no_access":regions,"face":"both"})).unwrap();
        let mut gap = regions.clone();
        gap[1][1][0] = json!(30002);
        apply(&mut s, &json!({"no_access":gap,"face":"top"})).unwrap();
        gap[1][1][0] = json!(30001);
        assert!(apply(&mut s, &json!({"no_access":gap,"face":"top"})).is_err());
    }

    #[test]
    fn preserves_required_contacts_and_material_pressure() {
        let mut s = spec();
        assert_eq!(required(&s).unwrap(), Some(json!(["SENSOR"])));
        let f = json!({"nets":["AMP","SENSOR"],"face":"bottom","no_access":[[4,[1000,1500],[2000,2500]]]});
        apply(&mut s, &f).unwrap();
        let mut d = json!({});
        bind(&mut d, &s).unwrap();
        assert_eq!(d["required_access"], json!(["AMP", "SENSOR"]));
        assert_eq!(d["fixture"]["face"], "bottom");
        assert_eq!(d["fixture"]["no_access"], f["no_access"]);
        assert_eq!(
            d["fixture"]["drill_pressure"],
            json!({"xy_each_um":50,"tool_plus_um":75})
        );
        apply(&mut s, &json!({"nets":[]})).unwrap();
        bind(&mut d, &s).unwrap();
        assert_eq!(d["required_access"], json!(["SENSOR"]));
        assert_eq!(d["fixture"]["face"], "both");
    }

    #[test]
    fn refuses_unbound_names_inner_faces_and_weaker_tooling() {
        for value in [
            Value::Null,
            json!({}),
            json!({"face":"back"}),
            json!({"nets":null}),
            json!({"nets":["AMP","AMP"]}),
            json!({"nets":["PIN"]}),
            json!({"nets":["NC"]}),
            json!({"no_access":[[2,[0,0],[120,100]]]}),
            json!({"no_access":[[1,[0,0],[120,0]]]}),
            json!({"no_access":[[1,[0,0],[120,11]]]}),
            json!({"drill_pressure":null}),
            json!({"tip_um":100}),
        ] {
            let e = apply(&mut spec(), &value).unwrap_err();
            assert!(e.starts_with("E_MODULE_ACCESS"), "{e}");
        }
        let mut other = spec();
        other["op"] = json!("mixed_capture");
        assert!(apply(&mut other, &json!({"face":"top"})).is_err());
    }
}
