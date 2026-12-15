use super::*;
use crate::{lang, modules};

fn file(desc: &Value, path: &str) -> Res<String> {
    let Some(rev) = desc.get("git") else {
        return store::data(Path::new(path));
    };
    let rev = text(rev)?;
    check(
        !rev.starts_with('-')
            && !rev.is_empty()
            && rev
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._/-~^".contains(&b))
            && !path.contains([':', '\\'])
            && !path.starts_with('/')
            && !path.split('/').any(|s| s == ".."),
        "git revision or path",
    )?;
    let output = std::process::Command::new("git")
        .args(["cat-file", "blob", &format!("{rev}:{path}")])
        .output()
        .map_err(store::io)?;
    check(
        output.status.success() && output.stdout.len() <= 64 << 20,
        "git blob unavailable",
    )?;
    String::from_utf8(output.stdout).map_err(|_| "E_REVIEW not UTF8".into())
}
fn canonical(s: &str) -> String {
    let mut quote = false;
    s.chars()
        .filter(|c| {
            if *c == '"' {
                quote = !quote
            }
            quote || !c.is_whitespace()
        })
        .collect()
}
// Editable declarations are distinct from generated poses, routes and CAM.
fn fields(p: &mut Project) -> Res<()> {
    let source = p.source().to_owned();
    let expanded = modules::expand(&source)?;
    let mut f = json!({});
    let mut comments = Vec::new();
    for line in source.lines() {
        if let Some((_, x)) = line.split_once('#') {
            if let Some(extra) = x.strip_prefix('@') {
                check(f.get("stimulus").is_none(), "duplicate stimulus")?;
                f["stimulus"] = parse(extra.trim())?;
            } else if !x.trim().is_empty() {
                comments.push(x.trim().to_owned())
            }
        }
        if let Some((id, sig)) = line
            .trim()
            .strip_prefix("use ")
            .and_then(|s| s.split_once('='))
        {
            p.row(format!("module/{}", id.trim()), json!(canonical(sig)));
        }
    }
    p.notes = json!(comments);
    for line in expanded.lines() {
        let s = line.split('#').next().unwrap_or("").trim();
        if s.is_empty() {
            continue;
        }
        let (lhs, rhs) = s
            .split_once('=')
            .map_or((s, ""), |(a, b)| (a.trim(), b.trim()));
        let first = s.split_whitespace().next().unwrap_or("");
        let (key, x) = if first == "board" {
            (
                "outline".into(),
                json!(s.split_whitespace().collect::<Vec<_>>().join(" ")),
            )
        } else if first == "manufacture" {
            (
                "manufacture".into(),
                parse(s["manufacture".len()..].trim())?,
            )
        } else if first == "rules" {
            let mut rules = json!({});
            for token in s.split_whitespace().skip(1) {
                let (k, v) = token.split_once('=').ok_or("E_REVIEW rule syntax")?;
                rules[k] = json!(v);
            }
            ("rules".into(), rules)
        } else if matches!(first, "net" | "nc") {
            let key = if first == "nc" {
                "nc".to_owned()
            } else {
                format!("net/{}", lhs[3..].trim())
            };
            let pins: Names = rhs
                .trim_start_matches('[')
                .trim_end_matches(']')
                .split(',')
                .map(|x| x.trim().to_string())
                .filter(|x| !x.is_empty())
                .collect();
            (key, json!(pins))
        } else if rhs.starts_with("device(") || rhs.starts_with("part(") {
            let mut it = rhs.split('|').map(canonical);
            let mut v = json!({"device":it.next()});
            for op in it {
                let key = if op.starts_with("rotate(") {
                    "rotation"
                } else {
                    "placement"
                };
                v[key] = json!(op);
            }
            (format!("part/{lhs}"), v)
        } else if matches!(first, "pose" | "pin" | "bypass" | "pour" | "variant") {
            (lhs.replacen(' ', "/", 1), json!(canonical(rhs)))
        } else {
            let line = s.split_whitespace().collect::<Vec<_>>().join(" ");
            let n = match first {
                "class" | "layer" | "dielectric" | "path" | "via" | "footprint" => 2,
                "hard" => 3,
                _ => usize::MAX,
            };
            let label = line
                .split_whitespace()
                .take(n)
                .collect::<Vec<_>>()
                .join(" ");
            (format!("constraint/{label}"), json!(line))
        };
        let mut k = key.clone();
        let mut i = 1;
        while f.get(&k).is_some() {
            k = format!("{key}#{i}");
            i += 1
        }
        p.order.push(k.clone());
        f[k] = x;
    }
    p.fields = f;
    Ok(())
}
pub(super) fn render(f: &Value, order: &[String], notes: &Value) -> Res<String> {
    let mut lines = Vec::new();
    let mut seen = Names::new();
    for c in list(notes) {
        let s = text(c)?;
        check(!s.contains(['\r', '\n']), "comment")?;
        lines.push(format!("# {s}"))
    }
    let mut keys = order
        .iter()
        .chain(obj(f).map(|(k, _)| k))
        .filter(|k| seen.insert((*k).clone()) && f.get(k).is_some())
        .collect::<Vec<_>>();
    keys.sort_by_key(|k| {
        if *k == "outline" {
            0
        } else if *k == "manufacture" || *k == "rules" {
            1
        } else if k.starts_with("part/") {
            3
        } else if k.starts_with("constraint/") {
            2
        } else {
            4
        }
    });
    for k in keys {
        let v = &f[k];
        let (kind, id) = k.split_once('/').unwrap_or((k, ""));
        let line = match kind {
            "outline" | "constraint" => text(v)?.to_owned(),
            "manufacture" => format!("manufacture {v}"),
            "stimulus" => format!("#@ {v}"),
            "rules" => format!(
                "rules {}",
                obj(v)
                    .map(|(k, x)| format!("{k}={}", string(x)))
                    .collect::<Vec<_>>()
                    .join(" ")
            ),
            "net" | "nc" => format!(
                "{} = [{}]",
                k.replace('/', " "),
                names(v)?.into_iter().collect::<Vec<_>>().join(",")
            ),
            "part" => format!(
                "{id} = {}",
                ["device", "placement", "rotation"]
                    .iter()
                    .filter_map(|key| v.get(*key).and_then(Value::as_str))
                    .collect::<Vec<_>>()
                    .join(" | ")
            ),
            "pin" | "pose" | "pour" | "bypass" | "variant" => {
                format!("{} = {}", k.replace('/', " "), text(v)?)
            }
            _ => return Err(format!("E_REVIEW declaration {k}")),
        };
        check(!line.contains(['\r', '\n']), "multiline declaration")?;
        lines.push(line);
    }
    if let Some(v) = f.get("stimulus")
        && !seen.contains("stimulus")
    {
        lines.push(format!("#@ {v}"))
    }
    Ok(lines.join("\n") + "\n")
}
fn locked_job(root: &Path, desc: &Value, p: &mut Project) -> Res<()> {
    let (mut input, h) = store::historical(root, true, true)?;
    let s = selected(&h, desc)?;
    let key = store::read(&root.join("job.json"))?;
    let spec = get(root, &s["spec"])?;
    let e = get(root, &s["evidence"])?;
    for k in [
        "source_file",
        "intent_file",
        "source_hash",
        "intent_hash",
        "mechanical",
    ] {
        map(&mut input)?.remove(k);
    }
    if spec["source"].is_string() {
        input["source"] = spec["source"].clone()
    }
    if spec["process"].is_object() {
        input["manufacturing"] = spec["process"].clone()
    }
    if spec["intent"].is_object() {
        if spec["intent"] != input["intent"] {
            p.row("requirement/requested_intent", input["intent"].clone());
        }
        input["intent"] = spec["intent"].clone()
    } else if spec["seed"].is_object() {
        input["intent"] = spec["seed"].clone()
    }
    p.input = input;
    p.version = json!({"engine":key["version"],"job":h["job"],"state":s["id"],"evidence":s["evidence"],"library":h["library"],"action":get(root,&s["action"])?,"origin":"job"});
    p.graph = e["graph"].clone();
    p.spec = spec;
    p.evidence = e;
    Ok(())
}
fn package(dir: &Path, p: &mut Project) -> Res<()> {
    let manifest = store::read(&dir.join("manifest.json"))?;
    let mut files = BTreeMap::new();
    for (k, h) in obj(&manifest["sha256"]) {
        check(
            !k.contains(['/', '\\', ':']) && k != ".." && files.len() < 256,
            "manifest path",
        )?;
        let raw = store::data(&dir.join(k))?;
        check(fab::hash(&raw) == *h, &format!("digest mismatch {k}"))?;
        files.insert(k.clone(), raw);
    }
    let data = |k: &str| {
        parse(
            files
                .get(k)
                .ok_or_else(|| format!("E_REVIEW manifest missing {k}"))?,
        )
    };
    let src = files.get("source.board").ok_or("E_REVIEW missing board")?;
    if p.is_board() {
        check(p.source() == src, "job and CAM source diverge")?
    }
    p.input["source"] = json!(src);
    p.raw = digest(&manifest);
    p.version["cam"] =
        json!({"engine":manifest["engine"],"models":manifest["models"],"digest":p.raw});
    p.settings = data("settings.json")?;
    p.routes = data("routes.json")?;
    let ir = data("ir.json")?;
    p.cam = true;
    p.marks = geometry::artwork(&files, &ir, &mut p.warnings)?;
    for r in list(&ir["parts"]) {
        p.row(
            format!("position/{}", text(&r["id"])?),
            json!({"at":r["at"],"rotation":r["rotation"],"face":r["face"],"dnp":r["dnp"]}),
        );
    }
    for k in [
        "profile", "panel", "cost", "testplan", "stack", "gates", "dfm", "dfa", "dft",
    ] {
        let v = data(&format!("{k}.json"))?;
        if k == "dfm" || k == "dfa" {
            p.row(format!("margin/{k}"), v["min_margin"].clone());
        }
        if k == "dft" {
            for pt in list(&v["points"]) {
                p.row(
                    format!("test/{}/{}", string(&pt["net"]), string(&pt["pin"])),
                    pt.clone(),
                );
            }
        }
        if k == "testplan" {
            p.row("process/testplan", v);
        } else if k == "cost" {
            p.row("cost/CAM", v);
        } else if k == "stack" {
            p.row("stack/cam", v);
        } else if k == "panel" || k == "profile" {
            p.row(format!("process/{k}"), v);
        } else if k == "gates" {
            for (id, g) in obj(&v) {
                p.row(
                    format!("validation/{id}"),
                    json!({"status":g["status"],"scope":g["scope"],"counts":g["counts"]}),
                );
            }
        } else {
            p.row(format!("process/{k}"), v["summary"].clone());
        }
    }
    for k in ["assembly", "engineering", "fixture", "purchase"] {
        let s = files
            .get(&format!("{k}.csv"))
            .ok_or("E_REVIEW missing CSV")?;
        let mut rows = s.lines().skip(1).collect::<Vec<_>>();
        rows.sort_unstable();
        p.row(format!("table/{k}"), json!(rows));
    }
    for (id, m) in obj(&manifest["models"]) {
        p.row(format!("binding/{id}"), m.clone())
    }
    Ok(())
}

fn board(p: &mut Project, solve: bool) -> Res<()> {
    fields(p)?;
    let src = p.source().to_string();
    let routed = if solve && !p.cam {
        Some(Snapshot::build(src.clone(), None)?)
    } else {
        None
    };
    let logic;
    let b = if let Some(s) = &routed {
        p.routes = parse(&fab::routes(&s.d))?;
        p.graph = graph::build(s, &p.spec["trace"]);
        let opts = p.input.get("manufacturing").cloned().unwrap_or(json!({}));
        let v = mfg::settings(&s.d.board, &opts)?;
        let profile = mfg::profile(&v)?;
        let marks = mfg::art::create(&s.d, &v, &profile)?;
        p.marks = marks
            .iter()
            .map(|x| geometry::mark(&x.file, &x.row()))
            .collect::<Res<_>>()?;
        for part in &s.d.board.parts {
            p.row(format!("position/{}",part.id),json!({"at":[part.center.0,part.center.1],"rotation":part.rot,"face":part.face,"dnp":mfg::art::dnp(&v,&part.id)}));
        }
        p.settings = v;
        &s.d.board
    } else {
        logic = lang::compile(&src, true)?;
        &logic
    };
    let r = &b.rules;
    p.row(
        "outline/board",
        json!({"size":[b.size.0,b.size.1],"name":b.name}),
    );
    p.row("stack/board", b.stack.report());
    // The original review schema serialized Debug into revision keys. Freeze
    // its representation explicitly. Opt-in placement is a separate field so
    // adding a strategy cannot invalidate unrelated, sealed project revisions.
    let configuration = format!(
        "Rules {{ grid: {}, width: {}, gap: {}, edge: {}, via: {}, drill: {}, vias: {}, diagonal: {}, optimize: {}, clustered: {}, nodes: {:?}, time_ms: {:?}, mode: {}, via_cost: {}, heuristic: {} }}",
        r.grid,
        r.width,
        r.gap,
        r.edge,
        r.via,
        r.drill,
        r.vias,
        r.diagonal,
        r.optimize,
        r.clustered,
        r.nodes,
        r.time_ms,
        r.mode,
        r.via_cost,
        r.heuristic
    );
    let mut rule = json!({"width":r.width,"grid":r.grid,"gap":r.gap,"edge":r.edge,"via":r.via,"drill":r.drill,"configuration":configuration,"variant":b.variant});
    if r.escape {
        rule["placement"] = json!("escape");
    } else if r.graph {
        rule["placement"] = json!("graph");
    }
    p.row("rule/routing", rule);
    for (k, x) in obj(&p.fields) {
        if k.starts_with("constraint/")
            || k.starts_with("bypass/")
            || k.starts_with("pour/")
            || k == "stimulus"
        {
            p.rows.insert(k.clone(), x.clone());
        }
    }
    let mut bom = BTreeMap::<String, usize>::new();
    let mut pins = BTreeMap::<String, Value>::new();
    let mut nets = BTreeMap::<String, Names>::new();
    for pad in &b.pads {
        let (id, n) = pad.id.split_once('.').ok_or("E_REVIEW terminal")?;
        let role = b.electrical.roles.get(&pad.id).map(|x| format!("{x:?}"));
        let label = b.electrical.labels.get(&pad.id);
        p.row(
            format!("pin/{}", pad.id),
            json!({"label":label,"role":role,"net":pad.net}),
        );
        let pin = pins.entry(id.to_owned()).or_insert_with(|| json!({}));
        pin[n] = json!(pad.net);
        if !pad.net.is_empty() {
            nets.entry(pad.net.clone())
                .or_default()
                .insert(pad.id.clone());
        }
    }
    let mut bindings = json!({});
    let mut edges = BTreeSet::new();
    for part in &b.parts {
        let id = &part.id;
        let mpn = b.electrical.devices.get(id);
        let pkg = &part.kind;
        let key = mpn
            .cloned()
            .unwrap_or_else(|| format!("{}:{}", pkg, part.value));
        if part.kind != "TP" && !mfg::art::dnp(&p.settings, id) {
            *bom.entry(key).or_default() += 1
        }
        let v = json!({"mpn":mpn,"package":pkg,"value":part.value,"pins":pins.get(id)});
        p.row(format!("part/{id}"), v);
        let mut local = part.clone();
        local.center = Pt(0, 0);
        local.rot = 0;
        local.face = 1;
        for pad in crate::footprint::geometry(&local).0 {
            p.row(format!("pad/{}",pad.id),json!({"offset":[pad.at.0,pad.at.1],"size":[pad.size.0,pad.size.1],"round":pad.round,"bore":pad.drill}));
        }
        p.row(format!("package/{id}"), json!(pkg));
        let declared = &p.fields[format!("part/{id}")];
        let pose = &p.fields[format!("pose/{id}")];
        let role = &p.spec["trace"]["parts"][id]["why"];
        bindings[id] = json!({"mpn":mpn,"role":role});
        if !role.is_null() {
            p.rows.insert(format!("function/{id}"), role.clone());
        }
        p.row(format!("place/{id}"),json!({"placement":declared["placement"],"rotation":declared["rotation"],"pose":pose,"face":part.face}));
        for d in ["placement", "electrical", "bom", "assembly"] {
            edges.insert((format!("part/{id}"), d.to_string()));
        }
    }
    for (n, connections) in nets {
        for pin in &connections {
            let id = pin.split('.').next().unwrap_or("");
            edges.insert((format!("part/{id}"), format!("pin/{pin}")));
            edges.insert((format!("pin/{pin}"), format!("net/{n}")));
        }
        for d in ["geometry", "electrical", "test"] {
            edges.insert((format!("net/{n}"), d.into()));
        }
        p.row(format!("net/{n}"), json!(connections));
    }
    if !p.graph.is_object() {
        edges.extend(graph::domains());
        p.graph = json!({"edges":edges,"bindings":bindings});
    }
    for (mpn, v) in obj(&fab::models(b)) {
        let mut provenance = v.clone();
        match crate::electric::board::model(mpn) {
            Ok(model) => {
                provenance["electrical"] = json!(model);
            }
            Err(e) => {
                provenance["electrical"] = json!({"status":"unknown","error":e});
                p.warnings.push(format!("model {mpn}: {e}"));
            }
        }
        p.row(format!("model/{mpn}"), provenance);
        if let Some(d) = b.electrical.models.get(mpn) {
            p.row(format!("mpn/{mpn}"), d.raw.clone());
        }
    }
    for (k, v) in bom {
        p.row(format!("bom/{k}"), json!(v));
    }
    Ok(())
}
fn polygon(v: &Value) -> Value {
    let mut pts = list(v).to_vec();
    if pts.len() > 1 && pts.first() == pts.last() {
        pts.pop();
    }
    if pts.len() < 3 || pts.len() > 4096 {
        return v.clone();
    }
    let mut choices = vec![];
    for _ in 0..2 {
        let i = pts
            .iter()
            .enumerate()
            .min_by_key(|(_, x)| x.to_string())
            .map_or(0, |(i, _)| i);
        pts.rotate_left(i);
        choices.push(json!(pts));
        pts.reverse();
    }
    choices.into_iter().min_by_key(Value::to_string).unwrap()
}
fn nested(p: &mut Project) {
    for (k, x) in obj(&p.input) {
        if !matches!(
            k.as_str(),
            "source" | "title" | "source_file" | "intent_file" | "source_hash" | "intent_hash"
        ) {
            let group = if k == "manufacturing" {
                "process"
            } else {
                "requirement"
            };
            p.rows.insert(format!("{group}/{k}"), x.clone());
        }
    }
    for (k, x) in obj(&p.contract) {
        p.rows.insert(format!("contract/{k}"), x.clone());
    }
    for (k, x) in obj(&p.data) {
        p.rows.insert(format!("data/{k}"), x.clone());
    }
    for (k, x) in obj(&p.evidence["metrics"]) {
        p.rows.insert(format!("metric/{k}"), x.clone());
    }
    for x in list(&p.evidence["constraints"]) {
        p.rows
            .insert(format!("check/{}", string(&x["id"])), x.clone());
    }
    for (k, x) in obj(&p.evidence["analysis"]) {
        p.rows.insert(format!("analysis/{k}"), x.clone());
    }
    for (k, x) in obj(&p.evidence["manufacturing"]) {
        if matches!(k.as_str(), "cost" | "plan" | "panel") {
            p.rows.insert(format!("process/{k}"), x.clone());
        }
    }
    for (k, x) in obj(&p.settings) {
        match k.as_str() {
            "holes" => {
                for h in list(x) {
                    p.rows
                        .insert(format!("hole/{}", string(&h["id"])), h.clone());
                }
            }
            "outline" => {
                p.rows.insert("outline/mechanical".into(), polygon(x));
            }
            "cutouts" => {
                p.rows.insert(
                    "outline/cutouts".into(),
                    json!(list(x).iter().map(polygon).collect::<Vec<_>>()),
                );
            }
            _ => {
                p.rows.insert(format!("setting/{k}"), x.clone());
            }
        }
    }
}
pub(super) fn load(desc: &Value, q: &Value) -> Res<Project> {
    let mut p = Project {
        version: json!({}),
        input: json!({}),
        fields: json!({}),
        ..Default::default()
    };
    let name = desc
        .as_str()
        .or_else(|| desc["path"].as_str())
        .unwrap_or("");
    let path = Path::new(name);
    if let Some(d) = desc["job"].as_str().map(Path::new).or_else(|| {
        (!name.is_empty() && desc.get("git").is_none() && path.join("job.json").exists())
            .then_some(path)
    }) {
        locked_job(d, desc, &mut p)?;
    } else if !name.is_empty() && (desc.get("git").is_some() || !path.is_dir()) {
        let raw = file(desc, name)?;
        p.raw = fab::hash(&raw);
        if name.ends_with(".board") {
            p.input["source"] = json!(raw)
        } else {
            let v = parse(&raw)?;
            if name.ends_with(".intent") {
                p.input["intent"] = v
            } else if let Some(input) = v.get("input").filter(|_| v["op"] == "create") {
                p.input = input.clone()
            } else if v["routes"].is_object() {
                p.routes = v
            } else {
                p.data = v
            }
        }
    } else if path.is_dir() && !name.is_empty() {
        package(path, &mut p)?;
    } else if let Some(x) = desc.get("input") {
        p.input = x.clone()
    } else if let Some(x) = desc.get("source") {
        p.input["source"] = x.clone()
    } else if let Some(x) = desc.get("data") {
        p.data = x.clone()
    } else if desc.get("routes").is_none() && desc.get("cam").is_none() {
        return Err("E_REVIEW expected path, job, source, input, routes or data".into());
    }
    if let Some(x) = desc.get("cam") {
        package(Path::new(text(x)?), &mut p)?
    }
    if let Some(x) = desc.get("routes") {
        check(!p.cam, "cannot override CAM routes")?;
        p.routes = x.clone()
    }
    if let Some(x) = desc.get("contract") {
        check(x.is_object(), "contract")?;
        p.contract = x.clone()
    }
    if let Some(x) = desc.get("config") {
        for (k, v) in obj(x) {
            check(
                !k.starts_with("source") && !p.cam,
                "cannot override source/CAM",
            )?;
            p.input[k] = v.clone()
        }
    }
    check(
        p.input.is_object() && (p.data.is_null() || p.data.is_object()),
        "object document",
    )?;
    for (k, raw) in [("source", "source_file"), ("intent", "intent_file")] {
        if let Some(path) = p.input[raw].as_str() {
            check(p.input.get(k).is_none(), "duplicate source")?;
            let s = file(desc, path)?;
            p.input[k] = if k == "source" { json!(s) } else { parse(&s)? };
            map(&mut p.input)?.remove(raw);
        }
    }
    if p.raw.is_empty() {
        p.raw = digest(&json!([p.input, p.data, p.routes, p.contract]));
    }
    let solve = q["solve"] == true || (q["op"] == "geometry_diff" && p.routes.is_null());
    if p.is_board() {
        board(&mut p, solve)?;
    }
    if let Some(v) = desc.get("namespace") {
        check(!text(v)?.is_empty(), "empty namespace")?;
        p.version["namespace"] = v.clone()
    }
    if p.settings.is_null() {
        p.settings = p.fields["manufacture"].clone()
    }
    nested(&mut p);
    geometry::routes(&mut p)?;
    for (id, c) in obj(&identity::channels(&p)["instances"]) {
        p.row(format!("channel/{id}"), c.clone());
    }
    if let Some(v) = desc.get("identities") {
        let mut used = Names::new();
        for (k, id) in obj(v) {
            let id = text(id)?;
            check(
                p.rows.contains_key(k)
                    && !id.is_empty()
                    && id.len() <= 128
                    && used.insert(id.into()),
                "invalid identity manifest",
            )?;
            p.ids.insert(k.clone(), id.into());
        }
    }
    if !p.ids.is_empty() {
        let mut effective = Names::new();
        check(
            p.rows.keys().all(|k| effective.insert(p.id(k))),
            "duplicate effective identity",
        )?;
    }
    if let Some(lock) = desc.get("revision") {
        check(*lock == p.key(), "stale revision")?
    }
    Ok(p)
}
