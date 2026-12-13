use super::*;
pub fn build(s: &Snapshot, meta: &Value) -> Value {
    let b = &s.d.board;
    let mut edges: BTreeSet<(String, String)> = BTreeSet::new();
    let mut link = |a: String, z: String| {
        edges.insert((a, z));
    };
    let mut bindings = json!({});
    for p in &b.parts {
        let id = &p.id;
        let role = meta["parts"][id]["why"].as_str().unwrap_or("declared");
        let f = format!("function/{role}");
        link("requirements".into(), f.clone());
        link(f, format!("part/{id}"));
        let mpn = b.electrical.devices.get(id);
        if let Some(m) = mpn {
            link(format!("part/{id}"), format!("mpn/{m}"));
            link(format!("mpn/{m}"), "bom".into())
        }
        let court = crate::footprint::geometry(p).1.shifted(p.center);
        bindings[id] = json!({"mpn":mpn,"role":role,"at":[p.center.0,p.center.1],"rotation":p.rot,"face":p.face,"bounds":[court.lo.0,court.lo.1,court.hi.0,court.hi.1]});
        for t in ["placement", "assembly", "electrical", "bom"] {
            link(format!("part/{id}"), t.into())
        }
    }
    for p in &b.pads {
        let owner = p.id.split('.').next().unwrap();
        link(format!("part/{owner}"), format!("pin/{}", p.id));
        link(format!("pin/{}", p.id), format!("net/{}", p.net));
        link(format!("net/{}", p.net), format!("pad/{}", p.id));
        link(format!("pad/{}", p.id), format!("route/{}", p.net));
        link(format!("net/{}", p.net), "electrical".into());
        link(format!("net/{}", p.net), "test".into());
    }
    for (n, r) in &s.d.routes {
        let trace = format!("route/{n}");
        link(trace.clone(), "geometry".into());
        for i in 0..r.vias.len() {
            let id = format!("via/{n}/{i}");
            link(trace.clone(), id.clone());
            link(id, "geometry".into())
        }
        for i in 0..r.lines.len() {
            let id = format!("trace/{n}/{i}");
            link(trace.clone(), id.clone());
            link(id, "manufacturing".into())
        }
    }
    for (i, z) in s.d.regions.iter().enumerate() {
        link(format!("net/{}", z.spec.net), format!("zone/{i}"));
        link(format!("zone/{i}"), "geometry".into())
    }
    edges.extend(domains());
    json!({"bindings":bindings,"edges":edges,"models":fab::models(b),"stack":b.stack.report(),"routes_sha256":fab::hash(&fab::routes(&s.d))})
}
pub fn domains() -> BTreeSet<(String, String)> {
    let mut edges = BTreeSet::new();
    let mut link = |a: String, b: String| {
        edges.insert((a, b));
    };
    for (a, domains) in [
        ("stack", "geometry SI PI thermal"),
        ("placement", "geometry assembly test"),
        ("geometry", "DRC manufacturing PI SI thermal test"),
        ("electrical", "ERC DC AC corners PI thermal"),
        ("manufacturing", "DFM panel"),
        ("assembly", "DFA panel"),
        ("test", "DFT"),
        ("panel", "cost"),
        ("bom", "procurement"),
        ("procurement", "cost"),
        ("supply", "procurement"),
        ("profile", "manufacturing assembly test"),
        ("mechanical", "geometry placement"),
    ] {
        for t in domains.split_whitespace() {
            link(a.into(), t.into())
        }
    }
    for k in "DFT DFM DFA DRC ERC DC AC corners PI SI thermal cost".split_whitespace() {
        link(k.into(), "evidence".into())
    }
    edges
}
pub fn explain(graph: &Value, target: &str, reverse: bool) -> Res<Value> {
    let mut adj: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    for row in list(&graph["edges"]) {
        adj.entry(text(&row[usize::from(reverse)])?)
            .or_default()
            .push(text(&row[usize::from(!reverse)])?)
    }
    let start = if graph["bindings"].get(target).is_some() {
        format!("part/{target}")
    } else {
        target.into()
    };
    let mut stack = vec![start.as_str()];
    let mut seen = BTreeSet::new();
    while let Some(a) = stack.pop() {
        if seen.insert(a)
            && let Some(z) = adj.get(a)
        {
            stack.extend(z)
        }
    }
    Ok(
        json!({"target":target,"binding":graph["bindings"][target],"direction":if reverse{"causes"}else{"impact"},"nodes":seen}),
    )
}

pub fn diagnostics(e: &Value) -> Value {
    let mut groups: BTreeMap<String, Value> = BTreeMap::new();
    for k in ["dfm", "dfa"] {
        for (i, x) in list(&e["manufacturing"][k]["issues"]).iter().enumerate() {
            let rule = x["rule"].as_str().unwrap_or("unknown");
            let root = match rule {
                "via_ring" | "via_pitch" => "via_spec",
                "mask_bridge" | "mask_expand" | "mask_exposure" => "mask",
                "paste_gap" | "paste_overhang" | "paste_min" => "stencil",
                "assembly_gap" => "courtyard",
                "edge" | "hole_edge" => "outline_clearance",
                _ => rule,
            };
            let z=groups.entry(root.into()).or_insert_with(||json!({"root":root,"confidence":"hypothesis","severity":x["severity"],"example":x,"evidence":[],"options":x["repair"]}));
            z["evidence"]
                .as_array_mut()
                .unwrap()
                .push(json!(format!("/manufacturing/{k}/issues/{i}")));
        }
    }
    for c in list(&e["constraints"]) {
        if c["status"] == "pass" || c["status"] == "not_applicable" {
            continue;
        }
        let id = c["id"].as_str().unwrap();
        if matches!(id, "dfm" | "dfa") && !groups.is_empty() {
            continue;
        }
        if let Some((_, rule)) = id.split_once('/')
            && matches!(id.split('/').next(), Some("dfm" | "dfa"))
            && groups.contains_key(rule)
        {
            continue;
        }
        let k = match id {
            "bias_v" | "gain" | "corner_misses" => "signal_chain",
            "coverage_ppm" => "probe_access",
            "cash" | "purchasable" => "availability",
            _ => id,
        };
        let z=groups.entry(k.into()).or_insert_with(||json!({"root":k,"confidence":"hypothesis","severity":c["status"],"example":c,"evidence":[],"options":"check dependency graph or provide missing model"}));
        z["evidence"].as_array_mut().unwrap().push(json!(id))
    }
    let mut rows: Vec<_> = groups.into_values().collect();
    rows.sort_by_key(|x| match x["severity"].as_str() {
        Some("error" | "fail") => 0,
        Some("unsupported" | "unconverged") => 1,
        Some("unknown") => 2,
        _ => 3,
    });
    json!(rows)
}
