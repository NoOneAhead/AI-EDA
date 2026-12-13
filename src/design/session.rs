use super::*;
use crate::catalog;
pub fn stamp() -> Res<String> {
    let mut files = BTreeMap::new();
    for sub in ["", "topologies", "electrical", "materials", "mux", "roles"] {
        let path = catalog::root()?.join(sub);
        if sub == "mux" && !path.exists() {
            continue;
        }
        for entry in fs::read_dir(path).map_err(io)? {
            let file = entry.map_err(io)?.path();
            if file
                .extension()
                .is_some_and(|x| x == "json" || x == "sha256")
            {
                if fs::metadata(&file).map_err(io)?.len() > 131072 {
                    return Err("E_LIMIT library record".into());
                }
                let data = fs::read_to_string(&file).map_err(io)?;
                files.insert(
                    format!("{sub}/{}", file.file_name().unwrap().to_string_lossy()),
                    hash(&data),
                );
            }
        }
    }
    Ok(hash(&json!(files).to_string()))
}
fn lock(parts: &Value) -> Res<String> {
    let mut base = stamp()?;
    if let Some(id) = parts["reference"].as_str() {
        let dev = catalog::load(id, false)?;
        let model = electric::board::model(id)?.ok_or("E_MISSING reference")?;
        base = hash(&json!([base, dev.digest, model["sha256"]]).to_string());
    }
    if parts["catalog"] != "qualified" {
        return Ok(base);
    }
    Ok(hash(&format!("{}:{}", base, crate::knowledge::stamp()?)))
}
fn merge(x: &mut Value, v: &Value) {
    if let Some(map) = v.as_object() {
        if !x.is_object() {
            *x = json!({})
        }
        for (k, z) in map {
            merge(&mut x[k], z)
        }
    } else {
        *x = v.clone()
    }
}
fn row<'a>(r: &'a Value, id: &Value) -> Res<&'a Value> {
    let list = r["candidates"].as_array().ok_or("E_EMPTY design search")?;
    list.iter()
        .find(|v| id.is_null() || *id == v["id"])
        .ok_or_else(|| "E_MISSING candidate ID".into())
}
pub fn frozen(old: &Snapshot, s: &Snapshot, q: &Value) -> Res<()> {
    keys(q, "parts nets regions", "freeze")?;
    let (a, b) = (&old.d.board, &s.d.board);
    let mut parts = strings(&q["parts"])?;
    let mut nets = strings(&q["nets"])?;
    if let Some(z) = q.get("regions") {
        // Protection includes tracks and vias traversing a rectangle, even if both endpoints lie outside.
        for region in z.as_array().ok_or("E_FREEZE regions")? {
            let mut r = [0i32; 4];
            for (i, t) in r.iter_mut().enumerate() {
                *t = count(&region[i], usize::MAX, 200000)?
                    .try_into()
                    .map_err(|_| "E_FREEZE region")?
            }
            let [x, y, u, v] = r;
            if x >= u || y >= v {
                return Err("E_FREEZE rectangle".into());
            }
            let hit = |p: crate::model::Pt, t: crate::model::Pt| {
                p.0.min(t.0) <= u + 1000
                    && p.0.max(t.0) >= x - 1000
                    && p.1.min(t.1) <= v + 1000
                    && p.1.max(t.1) >= y - 1000
            };
            if a.size != b.size
                || a.stack != b.stack
                || old.d.regions != s.d.regions
                || old.d.fill.iter().filter(|(p, t)| hit(*p, *t)).ne(s
                    .d
                    .fill
                    .iter()
                    .filter(|(p, t)| hit(*p, *t)))
            {
                return Err("E_FREEZE plane or region".into());
            }
            for snap in [old, s] {
                for p in &snap.d.board.parts {
                    let box_ = crate::footprint::geometry(p).1;
                    if hit(box_.lo, box_.hi) {
                        parts.push(p.id.clone())
                    }
                }
                for (k, d) in &snap.d.routes {
                    if d.lines.iter().any(|(p, t, _)| hit(*p, *t))
                        || d.vias.iter().any(|p| hit(*p, *p))
                    {
                        nets.push(k.clone())
                    }
                }
            }
        }
    }
    for part in parts {
        if !a.parts.iter().any(|p| p.id == part)
            || old.inspect(Some(&part)).is_err()
            || old.inspect(Some(&part))? != s.inspect(Some(&part))?
            || a.electrical.devices.get(&part) != b.electrical.devices.get(&part)
        {
            return Err(format!("E_FREEZE part {part}"));
        }
    }
    for net in nets {
        if !a.nets.contains_key(&net)
            || old.d.routes.get(&net) != s.d.routes.get(&net)
            || old.inspect(Some(&net))? != s.inspect(Some(&net))?
        {
            return Err(format!("E_FREEZE net {net}"));
        }
    }
    Ok(())
}
fn view(r: &Value, q: &Value) -> Res<Value> {
    if q["detail"] == true || r.get("summary").is_none() {
        return Ok(r.clone());
    }
    let op = q["op"].as_str().unwrap_or("synthesize");
    match op {
        "diagnose" => {
            Ok(json!({"summary":r["summary"],"search":r["search"],"attempts":r["attempts"]}))
        }
        "rank" | "compare" => Ok(
            json!({"pareto":r["pareto"],"ordered":r["candidates"].as_array().unwrap().iter().map(|v|json!([v["id"],v["topology"],v["status"],v["metrics"]])).collect::<Vec<_>>()}),
        ),
        "generate_board" => Ok(json!({"source":row(r,&q["id"])?["source"]})),
        "solve_parameters" => Ok(json!({"parameters":row(r,&q["id"])?["trace"]["signal"]})),
        "explain" => {
            let v = row(r, &q["id"])?;
            if let Some(id) = q["target"].as_str() {
                let mut links = json!({});
                for k in ["parts", "nets", "headers", "placement"] {
                    if let Some(item) = v["trace"][k].get(id) {
                        links[k] = item.clone()
                    }
                }
                if links == json!({}) {
                    return Err("E_MISSING target".into());
                }
                Ok(links)
            } else {
                Ok(v["trace"].clone())
            }
        }
        "evidence" => Ok(row(r, &q["id"])?.clone()),
        "synthesize" | "refine" => Ok(r["summary"].clone()),
        _ => Err(format!("E_UNSUPPORTED design op {op}")),
    }
}
#[derive(Default)]
pub struct Engine {
    last: Value,
    library: String,
}
impl Engine {
    pub fn request(&mut self, q: &Value, current: Option<&Snapshot>) -> Res<Value> {
        keys(
            q,
            "op intent level budget seed detail dedup prune id target change freeze role filter catalog corners reference sourcing",
            "query",
        )?;
        let op = q["op"].as_str().unwrap_or("synthesize");
        if q.get("op").is_some() && !q["op"].is_string()
            || q.get("seed").is_some() && !q["seed"].is_u64()
            || ["prune", "dedup", "detail"]
                .iter()
                .any(|k| q.get(*k).is_some() && !q[*k].is_boolean())
        {
            return Err("E_ARGUMENT malformed design controls".into());
        }
        if q.get("change").is_some() && op != "refine" {
            return Err("E_QUERY change requires refine".into());
        }
        if op == "select_parts" {
            let filter = &q["filter"];
            if !filter.is_null() {
                keys(
                    filter,
                    "prefer used forbid allow packages lifecycle require exclude catalog",
                    "filter",
                )?;
            }
            let pool = Stock::load(filter)?;
            return Ok(
                json!({"status":"catalog","items":pool.all.iter().filter(|p|q["role"].is_null()||q["role"]==p.role).map(|p|json!([p.id(),p.role,p.dev.package,p.dev.range_mv,p.dev.raw["parameters"],p.model["parameters"],p.model["screen"]])).collect::<Vec<_>>(),"excluded":pool.rejects}),
            );
        }
        if op == "library" {
            return audit();
        }
        let mut query = q.clone();
        if q.get("intent").is_none() {
            if self.last.is_null() {
                return Err("E_MISSING intent".into());
            }
            if op != "refine" {
                return view(&self.last, q);
            }
            query["intent"] = self.last["intent"].clone();
        }
        if op == "refine" {
            if !q["change"].is_object() {
                return Err("E_ARGUMENT refine change".into());
            }
            merge(&mut query["intent"], &q["change"]);
        }
        if query.get("freeze").is_some() && current.is_none() {
            return Err("E_FREEZE current MCP board required".into());
        }
        let mut b = Budget::new(&query)?;
        let t = Instant::now();
        if let Some(s) = query.get_mut("sourcing") {
            crate::supply::resolve(s)?
        }
        let mut effective = query["intent"].clone();
        if let Some(v) = query.get("catalog") {
            if v != "qualified"
                || !effective.is_object()
                || effective.get("parts").is_some_and(|p| !p.is_object())
                || effective["parts"]
                    .get("catalog")
                    .is_some_and(|other| other != v)
            {
                return Err("E_ARGUMENT catalog must be qualified".into());
            }
            effective["parts"]["catalog"] = v.clone();
        }
        if let Some(v) = query.get("sourcing") {
            if !effective.is_object()
                || !v.is_object()
                || effective.get("sourcing").is_some_and(|old| old != v)
            {
                return Err("E_CONFLICT sourcing".into());
            }
            effective["sourcing"] = v.clone();
        }
        if let Some(reference) = query.get("reference") {
            if !effective.is_object()
                || effective.get("parts").is_some_and(|a| !a.is_object())
                || effective["parts"]
                    .get("reference")
                    .is_some_and(|v| v != reference)
            {
                return Err("E_CONFLICT reference".into());
            }
            effective["parts"]["reference"] = reference.clone();
        }
        if let Some(strict) = query.get("corners") {
            if strict != true
                || !effective.is_object()
                || effective
                    .get("tolerance")
                    .is_some_and(|v| v != "nominal" && v != "corners")
            {
                return Err("E_ARGUMENT corners may only strengthen tolerance".into());
            }
            effective["tolerance"] = json!("corners");
        }
        if let Some(source) = effective.get_mut("sourcing") {
            crate::supply::resolve(source)?;
        }
        let x = Intent::parse(&effective)?;
        let parse = t.elapsed().as_micros();
        if op == "intent" {
            return Ok(json!({"status":"valid","parse_us":parse,"assumptions":x.assumptions}));
        }
        if b.level == "A" || op == "decompose" {
            return run(&x, &query, &mut b, None, current);
        }
        let lib = lock(&x.raw["parts"])?;
        let prior = (lib == self.library).then_some(&self.last);
        let mut r = run(&x, &query, &mut b, prior, current)?;
        if r.get("summary").is_none() {
            return Ok(r);
        }
        r["cost"]["parse_us"] = json!(parse);
        r["stamp"] = json!(lib);
        let result = view(&r, q)?;
        if r["summary"]["retained"].as_u64().unwrap_or(0) > 0 {
            self.last = r;
            self.library = lib;
        }
        Ok(result)
    }
    pub fn pick(&self, id: &Value, current: Option<&Snapshot>) -> Res<String> {
        let selected = row(&self.last, id)?;
        if id.is_null()
            || selected["status"] != "feasible"
            || self.last["summary"]["status"] != "feasible"
            || lock(&self.last["intent"]["parts"])? != self.library
        {
            return Err("E_STALE require a verified design ID and unchanged library".into());
        }
        let code = selected["source"].as_str().ok_or("E_MISSING source")?;
        let snap = Snapshot::build(code.to_owned(), None)?;
        let cam = fab::render(&snap.d, code, false)?;
        if selected["cam"]["manifest"] != hash(&cam["manifest.json"]) {
            return Err("E_DIGEST different PCB".into());
        }
        if let Some(spec) = self.last["query"].get("freeze") {
            frozen(current.ok_or("E_FREEZE board")?, &snap, spec)?
        }
        Ok(code.to_owned())
    }
}
pub fn cli(input: &str, arg: &str) -> Res<Value> {
    let mut q: Value = serde_json::from_str(arg).map_err(|e| e.to_string())?;
    if !q.is_object() {
        return Err("E_QUERY object".into());
    }
    q["intent"] = serde_json::from_str(input).map_err(|e| e.to_string())?;
    Ok(Engine::default()
        .request(&q, None)
        .unwrap_or_else(|e| failure(&e)))
}
