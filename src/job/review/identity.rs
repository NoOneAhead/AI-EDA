use super::*;
type Links = BTreeMap<String, String>;
pub(super) struct Alignment {
    pub pairs: Links, // candidate -> base
    pub uncertain: BTreeMap<String, Names>,
    pub basis: Links,
}
fn parts(p: &Project) -> impl Iterator<Item = (&str, &Value)> {
    p.rows
        .iter()
        .filter_map(|(k, v)| k.strip_prefix("part/").map(|s| (s, v)))
}
fn fingerprint(p: &Project, rounds: usize) -> Links {
    // Bipartite colour refinement, retaining the terminal number on each edge.
    let mut colors = Links::new();
    for (id, v) in parts(p) {
        colors.insert(
            format!("part/{id}"),
            short(&json!([v["package"], obj(&v["pins"]).count()])),
        );
    }
    for _ in 0..rounds {
        for (k, v) in p.rows.iter().filter(|(k, _)| k.starts_with("net/")) {
            let mut s = vec![];
            for pin in list(v) {
                if let Some((id, n)) = string(pin).split_once('.') {
                    s.push((
                        colors
                            .get(&format!("part/{id}"))
                            .cloned()
                            .unwrap_or_default(),
                        n,
                    ));
                }
            }
            s.sort();
            colors.insert(k.clone(), short(&json!(s)));
        }
        for (id, v) in parts(p) {
            let k = format!("part/{id}");
            let graph = obj(&v["pins"])
                .map(|(n, z)| (n, colors.get(&format!("net/{}", string(z)))))
                .collect::<Vec<_>>();
            let c = short(&json!([colors[&k], graph]));
            colors.insert(k, c);
        }
    }
    colors
}
fn by_value(m: &Links) -> BTreeMap<&str, Names> {
    let mut result = BTreeMap::new();
    for (k, v) in m {
        result
            .entry(v.as_str())
            .or_insert_with(Names::new)
            .insert(k.clone());
    }
    result
}
pub(super) fn align(a: &Project, b: &Project, q: &Value) -> Res<Alignment> {
    let mut pairs = Links::new();
    let mut basis = Links::new();
    let mut taken = Names::new();
    let mut uncertain = BTreeMap::new();
    for (k, v) in obj(&q["mapping"]) {
        let z = text(v)?;
        check(
            a.rows.contains_key(k)
                && b.rows.contains_key(z)
                && k.split('/').next() == z.split('/').next()
                && taken.insert(k.clone())
                && pairs.insert(z.into(), k.clone()).is_none(),
            "mapping must be bijective and typed",
        )?;
        basis.insert(z.into(), "explicit".into());
    }
    let old_ids: Links = a.rows.keys().map(|k| (a.id(k), k.clone())).collect();
    for (k, v) in &b.ids {
        if let Some(z) = old_ids.get(v) {
            check(
                k.split('/').next() == z.split('/').next()
                    && taken.insert(z.clone())
                    && pairs.insert(k.clone(), z.clone()).is_none(),
                "conflicting persistent identity",
            )?;
            basis.insert(k.clone(), "persistent".into());
        }
    }
    let same_names = a
        .rows
        .keys()
        .filter(|x| x.starts_with("part/") || x.starts_with("net/"))
        .eq(b
            .rows
            .keys()
            .filter(|x| x.starts_with("part/") || x.starts_with("net/")));
    let refine = !same_names || q["match"] == "structural";
    let (ca, cb) = if refine {
        (fingerprint(a, 5), fingerprint(b, 5))
    } else {
        (Links::new(), Links::new())
    };
    let (ia, ib) = (by_value(&ca), by_value(&cb));
    for (k, v) in &cb {
        if pairs.contains_key(k) {
            continue;
        }
        if let Some(old) = ia
            .get(v.as_str())
            .filter(|x| x.len() == 1 && ib[v.as_str()].len() == 1)
        {
            let z = old.first().unwrap();
            if z != k
                && a.rows.contains_key(k)
                && b.rows.contains_key(z)
                && q["match"] != "structural"
            {
                continue;
            }
            if taken.insert(z.clone()) {
                pairs.insert(k.clone(), z.clone());
                basis.insert(k.clone(), "graph".into());
            }
        }
    }
    for (k, v) in b
        .rows
        .iter()
        .filter(|(k, _)| k.starts_with("part/") || k.starts_with("net/"))
    {
        if pairs.contains_key(k) || taken.contains(k) {
            continue;
        }
        if let Some(old) = a.rows.get(k) {
            let stable = if k.starts_with("net/") {
                list(old).iter().any(|pin| list(v).contains(pin))
                    || ca.get(k).is_some_and(|c| Some(c) == cb.get(k))
            } else {
                let shared =
                    obj(&old["pins"]).any(|(n, x)| !string(x).is_empty() && v["pins"][n] == *x);
                old["pins"] == v["pins"]
                    || shared
                    || (old["package"] == v["package"]
                        && old["value"] == v["value"]
                        && old["mpn"] == v["mpn"])
            };
            if stable && q["match"] != "structural" {
                taken.insert(k.clone());
                pairs.insert(k.clone(), k.clone());
                basis.insert(k.clone(), "anchor+signature".into());
            } else {
                uncertain.insert(k.clone(), Names::from([k.clone()]));
            }
        }
    }
    for (k, c) in &cb {
        if pairs.contains_key(k) {
            continue;
        }
        if let Some(choices) = ia.get(c.as_str()) {
            let remaining: Names = choices.difference(&taken).cloned().collect();
            if !remaining.is_empty() {
                uncertain.insert(k.clone(), remaining);
            }
        }
    }
    for k in b.rows.keys() {
        if pairs.contains_key(k) || uncertain.contains_key(k) {
            continue;
        }
        let mut id = k.clone();
        if let Some((kind, tail)) = k.split_once('/') {
            let parent = match kind {
                "pin" | "pad" | "position" | "place" | "function" | "package" | "channel"
                | "bypass" => "part",
                "via" | "zone" | "route" | "pour" | "test" => "net",
                _ => "",
            };
            if !parent.is_empty() {
                let name = tail.split(['.', '/']).next().unwrap_or("");
                if let Some((_, old)) = pairs
                    .get(&format!("{parent}/{name}"))
                    .and_then(|s| s.split_once('/'))
                {
                    id = format!("{kind}/{old}{}", &tail[name.len()..]);
                }
            }
        }
        if a.rows.contains_key(&id) && taken.insert(id.clone()) {
            pairs.insert(k.clone(), id);
        }
    }
    Ok(Alignment {
        pairs,
        uncertain,
        basis,
    })
}
pub(super) fn translate(s: &str, kind: &str, links: &Links) -> String {
    if kind == "net" {
        if let Some(id) = links
            .get(&format!("net/{s}"))
            .and_then(|n| n.strip_prefix("net/"))
        {
            return id.to_owned();
        }
        return s.to_owned();
    }
    let name = s.split('.').next().unwrap_or("");
    if let Some((_, id)) = links
        .get(&format!("{kind}/{name}"))
        .and_then(|x| x.split_once('/'))
    {
        format!("{id}{}", &s[name.len()..])
    } else {
        s.into()
    }
}
pub(super) fn normalized(k: &str, v: &Value, m: &Links) -> Value {
    let mut r = v.clone();
    if k.starts_with("part/") {
        if let Some(pins) = r["pins"].as_object_mut() {
            for x in pins.values_mut() {
                *x = json!(translate(string(x), "net", m));
            }
        }
    } else if k.starts_with("pin/") {
        r["net"] = json!(translate(string(&v["net"]), "net", m))
    } else if k.starts_with("net/") {
        r = json!(
            list(v)
                .iter()
                .map(|x| translate(string(x), "part", m))
                .collect::<Names>()
        )
    } else if k.starts_with("place/")
        && let Some(s) = v["placement"]
            .as_str()
            .and_then(|s| s.strip_prefix("near("))
        && let Some((pin, rest)) = s.split_once(',')
    {
        r["placement"] = json!(format!("near({},{rest}", translate(pin, "part", m)))
    } else if k.starts_with("bypass/") {
        r = json!(translate(string(v), "part", m))
    }
    r
}
// Identify feedback networks from pin roles and passive chains, without naming conventions.
pub(super) fn channels(p: &Project) -> Value {
    let mut instances = json!({});
    let mut groups = BTreeMap::<String, Names>::new();
    let mut shared = BTreeMap::<String, Names>::new();
    for (id, part) in parts(p) {
        let mut local = Names::new();
        let mut supply = Names::new();
        let mut outputs = Names::new();
        let mut inputs = Names::new();
        for (n, v) in obj(&part["pins"]) {
            let role = string(&p.rows[&format!("pin/{id}.{n}")]["role"]);
            let net = string(v);
            if net.is_empty() {
                continue;
            }
            match role {
                "Input" => {
                    inputs.insert(net.into());
                }
                "Output" => {
                    outputs.insert(net.into());
                }
                "PowerIn" | "GroundIn" => {
                    supply.insert(net.into());
                }
                _ => continue,
            }
        }
        if inputs.len() < 2 || outputs.len() < 2 || supply.is_empty() {
            continue;
        }
        local.extend(inputs);
        local.extend(outputs.iter().cloned());
        let mut terminals = Names::new();
        let mut members = Names::new();
        let mut signature = vec![];
        for n in &local {
            let Some(net) = p.rows.get(&format!("net/{n}")) else {
                continue;
            };
            for t in list(net) {
                let Some((k, pin)) = string(t).split_once('.') else {
                    continue;
                };
                if k == id {
                    continue;
                }
                let item = &p.rows[&format!("part/{k}")];
                if item["package"] == "TP" {
                    continue;
                }
                members.insert(k.into());
                let fan = obj(&item["pins"]).count();
                signature.push((string(&item["package"]), pin, outputs.contains(n)));
                if fan == 2 {
                    for (_, v) in obj(&item["pins"]) {
                        let next = string(v);
                        if !local.contains(next) && !supply.contains(next) {
                            let peers = p.rows.get(&format!("net/{next}")).map_or(&[][..], list);
                            if peers.iter().any(|x| {
                                p.rows
                                    .get(&format!("pin/{}", string(x)))
                                    .is_some_and(|t| t["role"] == "Output")
                            }) {
                                terminals.insert(next.to_string());
                            } else {
                                supply.insert(next.into());
                            }
                        }
                    }
                }
            }
        }
        if members.len() < 3 {
            continue;
        }
        signature.sort();
        let sig = short(&json!([part["package"], signature]));
        groups.entry(sig.clone()).or_default().insert(id.into());
        for n in &supply {
            shared.entry(n.clone()).or_default().insert(id.into());
        }
        instances[id] = json!({"signature":sig,"members":members,"inputs":terminals,"outputs":outputs,"local":local,"rails":supply});
    }
    shared.retain(|_, v| v.len() > 1);
    json!({"instances":instances,"groups":groups,"shared":shared,"scope":"dual-amplifier feedback motifs; stress evidence remains per circuit"})
}
