//! Three-way merge of editable intent. Raster/film, generated routing and approvals never enter the patch.
use super::*;
fn path(p: &str, k: &str) -> String {
    format!("{p}/{}", k.replace('~', "~0").replace('/', "~1"))
}
fn conflict(rows: &mut Vec<Value>, id: &str, level: &str, what: &str, a: &Value, b: &Value) {
    rows.push(json!({"id":short(&json!([id,what])),"path":id,"kind":what,"level":level,"a":a,"b":b,"action":match level{"decision"=>"choose one branch explicitly or supply a jointly qualified replacement","insufficient"=>"rebuild the missing evidence or provide locked resource model","solver"=>"reroute or reposition in an isolated job",_=>"preserve the baseline and change the branch requirements"}}))
}
fn unionable(k: &str) -> bool {
    k.starts_with("/board/net~1")
        || k == "/board/nc"
        || k.ends_with("/required_probes")
        || k.ends_with("/protect")
        || k.ends_with("/freeze/parts")
        || k.ends_with("/freeze/nets")
        || k == "/notes"
}
struct Merge<'a> {
    joint: bool,
    conflicts: Vec<Value>,
    changes: Vec<Value>,
    choices: &'a Value,
}
impl Merge<'_> {
    fn resolve(&mut self, k: &str, x: &Value, a: &Value, b: &Value) -> Res<Value> {
        if a == x && b == x {
            return Ok(x.clone());
        }
        if k == "/input/goals" && [x, a, b].iter().all(|g| g.is_array()) {
            let keyed = |g: &Value| -> Res<Value> {
                let mut m = json!({});
                for row in list(g) {
                    let name = text(&row["metric"])?;
                    check(m.get(name).is_none(), "duplicate goal")?;
                    m[name] = row.clone()
                }
                Ok(m)
            };
            let m = self.resolve("/goals_by_metric", &keyed(x)?, &keyed(a)?, &keyed(b)?)?;
            let mut seen = Names::new();
            let order = list(x)
                .iter()
                .chain(list(a))
                .chain(list(b))
                .map(|g| string(&g["metric"]))
                .filter(|s| seen.insert((*s).into()));
            return Ok(json!(
                order.filter_map(|name| m.get(name)).collect::<Vec<_>>()
            ));
        }
        if (x.is_object() && a.is_object() && b.is_object())
            || (x.is_null()
                && (a.is_object() || b.is_object())
                && (a.is_null() || a.is_object())
                && (b.is_null() || b.is_object()))
        {
            let mut doc = json!({});
            for field in obj(x)
                .chain(obj(a))
                .chain(obj(b))
                .map(|(s, _)| s)
                .collect::<BTreeSet<_>>()
            {
                let value = self.resolve(&path(k, field), &x[field], &a[field], &b[field])?;
                if !value.is_null()
                    || a.get(field) == Some(&Value::Null) && b.get(field) == Some(&Value::Null)
                {
                    doc[field] = value;
                }
            }
            return Ok(doc);
        }
        let (owner, v) = if a == x {
            ("B", b.clone())
        } else if b == x {
            ("A", a.clone())
        } else if a == b {
            ("both", a.clone())
        } else if self.joint
            && k.starts_with("/goals_by_metric/")
            && (k.ends_with("/min") || k.ends_with("/max"))
            && a.is_number()
            && b.is_number()
        {
            let (l, r) = (
                a.as_f64().ok_or("E_CONFLICT numeric limit")?,
                b.as_f64().ok_or("E_CONFLICT numeric limit")?,
            );
            (
                "joint_hard_intersection",
                if (l > r) == k.ends_with("/min") {
                    a.clone()
                } else {
                    b.clone()
                },
            )
        } else if unionable(k) && a.is_array() && b.is_array() {
            let old = if x.is_null() { Names::new() } else { names(x)? };
            let left = names(a)?;
            let right = names(b)?;
            let combined = left
                .union(&right)
                .filter(|id| !old.contains(*id) || left.contains(*id) && right.contains(*id))
                .collect::<NamesRef>();
            ("joint", json!(combined))
        } else if matches!(self.choices[k].as_str(), Some("A" | "B"))
            && !x.is_null()
            && !a.is_null()
            && !b.is_null()
            && k.starts_with("/board/part~1")
        {
            if self.choices[k] == "A" {
                ("selected_A", a.clone())
            } else {
                ("selected_B", b.clone())
            }
        } else {
            conflict(
                &mut self.conflicts,
                k,
                "decision",
                if a.is_null() || b.is_null() {
                    "delete_modify"
                } else {
                    "divergent_values"
                },
                a,
                b,
            );
            ("unresolved", x.clone())
        };
        self.changes
            .push(json!({"path":k,"from":owner,"before":x,"after":v}));
        Ok(v)
    }
}
type NamesRef<'a> = BTreeSet<&'a String>;
pub(super) fn patch(doc: &Value, edits: &Value) -> Res<Value> {
    let mut v = doc.clone();
    let edits = edits.as_array().ok_or("E_ECO edit array")?;
    check(edits.len() <= 512, "patch size")?;
    for edit in edits {
        let k = text(&edit["path"])?;
        let (p, key) = k.rsplit_once('/').ok_or("E_ECO JSON pointer")?;
        if let Some(x) = edit.get("was") {
            check(v.pointer(k) == Some(x), "patch precondition")?
        }
        let at = v.pointer_mut(p).ok_or("E_ECO missing parent")?;
        let name = key.replace("~1", "/").replace("~0", "~");
        check(!name.is_empty() && path(p, &name) == k, "invalid pointer")?;
        if let Some(val) = edit.get("set") {
            check(!val.is_null(), "use remove instead of null")?;
            if let Some(arr) = at.as_array_mut() {
                let idx = name.parse::<usize>().map_err(|_| "E_ECO array index")?;
                *arr.get_mut(idx).ok_or("E_ECO missing array element")? = val.clone()
            } else {
                map(at)?.insert(name, val.clone());
            }
        } else {
            check(
                edit["remove"] == true && map(at)?.remove(&name).is_some(),
                "remove target",
            )?
        }
    }
    Ok(v)
}
fn branch(desc: &Value, base: &Value) -> Res<Value> {
    if let Some(edits) = desc.get("patch") {
        return patch(base, edits);
    }
    let branch = source::load(desc, &json!({}))?;
    check(
        !branch.cam && branch.routes.is_null(),
        "merge editable intent or job, never CAM",
    )?;
    Ok(branch.doc())
}
fn matches_scope(path: &str, scope: &Value) -> bool {
    list(scope).iter().any(|prefix| {
        prefix.as_str().is_some_and(|s| {
            s.starts_with('/')
                && (path == s || path.strip_prefix(s).is_some_and(|r| r.starts_with('/')))
        })
    })
}
pub(super) fn authorize(changes: &[Value], rules: &Value) -> Res<()> {
    names(&rules["allow"])?;
    if let Some(x) = rules.get("deny") {
        names(x)?;
    }
    for c in changes {
        let k = text(&c["path"])?;
        check(
            matches_scope(k, &rules["allow"])
                && !matches_scope(k, &rules["deny"])
                && !list(&rules["deny"])
                    .iter()
                    .any(|v| string(v).starts_with(&format!("{k}/"))),
            &format!("out of scope {k}"),
        )?;
    }
    Ok(())
}
pub(super) fn edits(base: &Value, proposal: &Value) -> Res<Vec<Value>> {
    let mut m = Merge {
        joint: false,
        changes: vec![],
        conflicts: vec![],
        choices: &Value::Null,
    };
    m.resolve("", base, proposal, base)?;
    Ok(m.changes)
}
fn guard(base: &Value, result: &Value, conflicts: &mut Vec<Value>) -> Res<()> {
    let a = &base["input"];
    let b = &result["input"];
    for g in list(&a["goals"]).iter().filter(|g| g["hard"] != false) {
        let other = list(&b["goals"])
            .iter()
            .find(|r| r["metric"] == g["metric"])
            .unwrap_or(&Value::Null);
        let weakened = |k: &str, d: f64| {
            g[k].as_f64()
                .is_some_and(|x| other[k].as_f64().is_none_or(|y| d * (y - x) < 0.))
        };
        if other.is_null()
            || other["hard"] == false
            || weakened("min", 1.)
            || weakened("max", -1.)
            || g["condition"] != other["condition"]
            || g["unit"] != other["unit"]
        {
            conflict(
                conflicts,
                "/input/goals",
                "block",
                "hard_gate_weakened",
                g,
                other,
            )
        }
    }
    for (k, v) in obj(a) {
        let y = &b[k];
        if v == y {
            continue;
        }
        let loss = match k.as_str() {
            "simulations" | "physical" | "protect" => list(v).iter().any(|x| !list(y).contains(x)),
            "freeze" => obj(v).any(|(c, z)| list(z).iter().any(|r| !list(&y[c]).contains(r))),
            "requirements" => obj(v).any(|(c, z)| {
                if z.is_array() {
                    list(z).iter().any(|r| !list(&y[c]).contains(r))
                } else if z.is_object() {
                    obj(z).any(|(id, r)| y[c][id] != *r)
                } else {
                    y[c] != *z
                }
            }),
            "intent" => true,
            "channels" => uint(y) < uint(v),
            "manufacturing" => obj(v).any(|(t, u)| {
                matches!(
                    t.as_str(),
                    "supply"
                        | "profile"
                        | "profile_sha256"
                        | "finish"
                        | "impedance"
                        | "test"
                        | "quantity"
                ) && *u != y[t]
            }),
            _ => false,
        };
        if loss {
            conflict(
                conflicts,
                &format!("/input/{k}"),
                "block",
                "baseline_contract",
                v,
                y,
            )
        }
    }
    for (k, v) in obj(&base["board"]) {
        let w = &result["board"][k];
        if v == w {
            continue;
        }
        if k.starts_with("constraint/hard")
            || k.starts_with("constraint/require")
            || k.starts_with("constraint/keepout")
            || k.starts_with("constraint/class")
            || k.starts_with("bypass/")
            || k == "stimulus"
        {
            conflict(conflicts, k, "block", "protected_gate", v, w)
        }
        if k == "manufacture"
            && [
                "profile",
                "profile_sha256",
                "no_flip",
                "holes",
                "test",
                "outline",
                "cutouts",
            ]
            .iter()
            .any(|t| !v[t].is_null() && v[t] != w[t])
        {
            conflict(conflicts, k, "block", "process_or_mechanical_lock", v, w)
        }
        if k == "rules" {
            for t in ["width", "gap", "edge"] {
                if v[t] != w[t]
                    && !v[t].is_null()
                    && crate::lang::dimension(text(&w[t])?)? < crate::lang::dimension(text(&v[t])?)?
                {
                    conflict(
                        conflicts,
                        &format!("{k}/{t}"),
                        "block",
                        "routing_minimum",
                        &v[t],
                        &w[t],
                    )
                }
            }
        }
    }
    Ok(())
}
fn resources(root: &Value, a: &Value, b: &Value, v: &Value, c: &mut Vec<Value>) -> Res<()> {
    let limits = &root["contract"];
    let terms = &v["contract"];
    for (k, old) in obj(limits) {
        if !matches!(
            k.as_str(),
            "loads"
                | "allocations"
                | "reservations"
                | "tests"
                | "no_stub"
                | "freeze"
                | "documentation"
        ) && terms[k] != *old
        {
            conflict(c, k, "block", "locked_contract", old, &terms[k])
        }
    }
    for (k, x) in obj(terms) {
        check(
            matches!(
                k.as_str(),
                "loads"
                    | "allocations"
                    | "reservations"
                    | "tests"
                    | "no_stub"
                    | "freeze"
                    | "documentation"
                    | "limits"
                    | "library"
                    | "impedance"
                    | "evidence"
                    | "process"
                    | "interface"
                    | "supply"
            ),
            "unsupported contract field",
        )?;
        if matches!(
            k.as_str(),
            "interface" | "process" | "supply" | "library" | "impedance" | "evidence"
        ) && x != &limits[k]
        {
            conflict(
                c,
                k,
                "insufficient",
                "unverified_external_contract",
                &limits[k],
                x,
            );
        }
    }
    for domain in ["loads", "allocations", "reservations", "limits"] {
        if let Some(x) = terms.get(domain) {
            check(x.is_object(), "resource map required")?;
        }
        for (owner, old) in obj(&limits[domain]) {
            if terms[domain][owner] != *old {
                conflict(
                    c,
                    domain,
                    "block",
                    "baseline_resource_removed",
                    old,
                    &terms[domain][owner],
                )
            }
        }
    }
    for k in ["freeze", "tests", "no_stub"] {
        if let Some(x) = terms.get(k) {
            names(x)?;
        }
    }
    let mut use_count = BTreeMap::<String, u64>::new();
    for (owner, row) in obj(&terms["loads"]) {
        check(row.is_object(), "resource loads")?;
        for (k, x) in obj(row) {
            let total = use_count.entry(k.to_owned()).or_default();
            *total = total
                .checked_add(x.as_u64().ok_or("E_REVIEW use integer resource units")?)
                .ok_or("E_REVIEW resource overflow")?;
            if terms["limits"][k].as_u64().is_none_or(|n| n < *total) {
                conflict(
                    c,
                    &format!("loads/{k}"),
                    if terms["limits"][k].is_null() {
                        "insufficient"
                    } else {
                        "block"
                    },
                    "aggregate_capacity",
                    &json!([owner, total]),
                    &terms["limits"][k],
                );
            }
        }
    }
    for domain in ["allocations", "reservations"] {
        let mut used = BTreeMap::new();
        for (owner, list) in obj(&terms[domain]) {
            for name in names(list)? {
                if let Some(other) = used.insert(name.clone(), owner) {
                    conflict(
                        c,
                        &name,
                        "block",
                        "resource_collision",
                        &json!(other),
                        &json!(owner),
                    );
                }
            }
        }
    }
    let stack_changed = |x: &Value| {
        obj(&x["board"]).chain(obj(&root["board"])).any(|(k, _)| {
            [
                "outline",
                "constraint/layer",
                "constraint/dielectric",
                "constraint/via",
            ]
            .iter()
            .any(|prefix| k.starts_with(prefix))
                && root["board"][k] != x["board"][k]
        })
    };
    for (x, y) in [(a, b), (b, a)] {
        if stack_changed(x) && !y["contract"]["impedance"].is_null() {
            conflict(
                c,
                "stack",
                "insufficient",
                "impedance_depends_on_stack",
                &x["board"]["outline"],
                &y["contract"]["impedance"],
            )
        }
        if root["data"] != x["data"] && !y["contract"]["evidence"].is_null() {
            conflict(
                c,
                "library",
                "insufficient",
                "stale_model_evidence",
                &x["data"],
                &y["contract"]["evidence"],
            )
        }
    }
    for part in list(&terms["freeze"])
        .iter()
        .chain(list(&v["input"]["freeze"]["parts"]))
    {
        for kind in ["part", "pose"] {
            let k = format!("{kind}/{}", text(part)?);
            if root["board"][&k] != v["board"][&k] {
                conflict(
                    c,
                    &k,
                    "block",
                    "frozen_change",
                    &root["board"][&k],
                    &v["board"][&k],
                );
            }
        }
    }
    let mut used = BTreeMap::new();
    for (k, pins) in obj(&v["board"]).filter(|(k, _)| k.starts_with("net/") || *k == "nc") {
        for pin in names(pins)? {
            if let Some((part, _)) = pin.split_once('.') {
                let key = format!("part/{part}");
                if !root["board"][&key].is_null() && v["board"][&key].is_null() {
                    conflict(
                        c,
                        &pin,
                        "block",
                        "deleted_part_still_connected",
                        &root["board"][&key],
                        &json!(k),
                    )
                }
            }
            if let Some(old) = used.insert(pin.clone(), k) {
                conflict(c, &pin, "block", "pin_collision", &json!(old), &json!(k))
            }
        }
    }
    for k in ["freeze", "no_stub", "tests"] {
        if list(&limits[k])
            .iter()
            .any(|x| !list(&terms[k]).contains(x))
        {
            conflict(c, k, "block", "contract_removed", &limits[k], &terms[k])
        }
    }
    for t in list(&terms["no_stub"]) {
        if list(&terms["tests"]).contains(t)
            || list(&v["board"]["manufacture"]["test"]["add"]).contains(t)
        {
            conflict(c, "no_stub", "block", "probe_branch", t, t)
        }
    }
    Ok(())
}

pub(super) fn request(d: &Value, base: &Project) -> Res<Value> {
    check(
        d.as_object().is_some_and(|o| {
            o.keys().all(|k| {
                matches!(
                    k.as_str(),
                    "board" | "input" | "contract" | "data" | "notes"
                )
            })
        }) && d["board"].is_object()
            && (d["contract"].is_null() || d["contract"].is_object()),
        "invalid project document",
    )?;
    let mut req = d["input"].clone();
    check(req.is_object(), "input")?;
    check(
        req.get("source_file").is_none()
            && req.get("intent_file").is_none()
            && req.get("source").is_none(),
        "nested source",
    )?;
    if obj(&d["board"]).next().is_some() {
        req["source"] = if d["board"] == base.fields && d["notes"] == base.notes {
            base.input["source"].clone()
        } else {
            json!(source::render(&d["board"], &base.order, &d["notes"])?)
        };
        let compiled = source::load(&json!({"input":req}), &json!({}))?;
        check(
            compiled.fields == d["board"],
            "rendered declarations diverge",
        )?;
    }
    for (from, to) in [
        ("tests", "required_probes"),
        ("no_stub", "protect"),
        ("freeze", "parts"),
    ] {
        if let Some(arr) = d["contract"].get(from) {
            check(
                req.get("requirements").is_none_or(Value::is_object)
                    && req.get("freeze").is_none_or(Value::is_object),
                "configuration",
            )?;
            let mut items = names(arr)?;
            let p = match from {
                "tests" => &mut req["requirements"][to],
                "freeze" => &mut req["freeze"][to],
                _ => &mut req[to],
            };
            items.extend(list(p).iter().map(|x| string(x).to_owned()));
            if !items.is_empty() {
                *p = json!(items)
            }
        }
    }
    validate(&req)?;
    Ok(req)
}
fn ranges(doc: &Value, eco: &Value) -> Res<()> {
    for (k, range) in obj(&eco["ranges"]) {
        let v = doc.pointer(k).ok_or("E_ECO missing range target")?;
        let x = v
            .as_f64()
            .or_else(|| crate::lang::dimension(string(v)).ok().map(f64::from))
            .ok_or("E_ECO nonnumeric range")?;
        check(
            range[0].as_f64().is_some_and(|n| x >= n) && range[1].as_f64().is_some_and(|n| x <= n),
            "parameter outside authorized range",
        )?;
    }
    Ok(())
}
fn authorized(q: &Value, actual: &[Value], doc: &Value) -> Res<()> {
    if q["op"] == "eco" {
        authorize(actual, &q["eco"])?;
        ranges(doc, &q["eco"])?;
        if let Some(x) = q["eco"].get("expected") {
            check(x.is_object(), "expected changes must be a map")?;
            for (k, v) in obj(x) {
                check(doc.pointer(k) == Some(v), "unexpected ECO result")?;
            }
        }
    }
    Ok(())
}
fn validate_result(
    base: &Project,
    d: &Value,
    q: &Value,
    dir: &Path,
    result: &mut Value,
    stamp: &str,
) -> Res<()> {
    let mut req = request(d, base)?;
    if q["op"] == "eco" {
        for g in list(&q["eco"]["acceptance"]) {
            check(
                g["hard"] != false && g["metric"].is_string(),
                "ECO acceptance must be a hard metric",
            )?;
            if req["goals"].is_null() {
                req["goals"] = json!([])
            }
            check(req["goals"].is_array(), "goals")?;
            push(&mut req["goals"], g.clone())
        }
    }
    check(req.get("goals").is_none_or(Value::is_array), "goals")?;
    let job = dir.join("job");
    let steps = q["steps"]
        .as_u64()
        .unwrap_or(if q["op"] == "resolve" { 8 } else { 1 });
    check((1..=64).contains(&steps), "steps 1..64")?;
    let start = Instant::now();
    let summary = crate::job::api(
        &job,
        &json!({"op":"create","run":true,"input":req,"first":true,"steps":steps}),
    )?;
    result["solve_ms"] = json!(start.elapsed().as_secs_f64() * 1000.);
    result["solver"] = summary.clone();
    if summary["candidate"].is_null() {
        result["diagnostics"] =
            crate::job::api(&job, &json!({"op":"diagnose"})).unwrap_or(Value::Null);
        return Err("E_REVIEW no eligible state".into());
    }
    let state = &summary["candidate"];
    let actual = source::load(&json!({"job":job,"state":state}), &json!({}))?;
    let mut actual_doc = actual.doc();
    actual_doc["contract"] = d["contract"].clone();
    actual_doc["data"] = d["data"].clone();
    let intended = edits(&base.doc(), d)?;
    let executed = edits(&base.doc(), &actual_doc)?;
    let mut auto = edits(d, &actual_doc)?;
    // Separate derived package height metadata and additional verification gates from the board edits.
    auto.retain(|x| !string(&x["path"]).starts_with("/input/manufacturing/assembly/"));
    let mut delta = diff::compare(base, &actual, &json!({}))?;
    result["actual_diff"] = delta["changes"].take();
    result["executed"] = json!(executed);
    result["regenerated"] = json!(auto);
    if base.is_board() {
        for c in &intended {
            let key = text(&c["path"])?;
            if key.starts_with("/board/") {
                check(
                    actual_doc.pointer(key) == d.pointer(key),
                    &format!("branch intent lost: {key}"),
                )?
            }
        }
        let mut deviations = vec![];
        guard(&base.doc(), &actual_doc, &mut deviations)?;
        check(deviations.is_empty(), "solver changed protected conditions")?;
    }
    if q["op"] == "eco" {
        let relevant = executed
            .iter()
            .filter(|x| {
                let k = string(&x["path"]);
                !k.starts_with("/input/manufacturing/assembly/")
                    && !(k == "/input/goals" && q["eco"]["acceptance"].is_array())
                    && !(k.starts_with("/board/") && !base.is_board())
            })
            .cloned()
            .collect::<Vec<_>>();
        authorized(q, &relevant, &actual_doc)?;
        for id in list(&q["eco"]["verify"]) {
            check(
                list(&actual.evidence["constraints"])
                    .iter()
                    .any(|v| v["id"] == *id && v["status"] == "pass"),
                &format!("missing requested test {id}"),
            )?;
        }
    }
    if !list(&req["protect"]).is_empty() {
        let old = base.fields["manufacture"]["test"]["add"].clone();
        for n in list(&actual.fields["manufacture"]["test"]["add"]) {
            check(
                !list(&req["protect"]).contains(n) || list(&old).contains(n),
                "protected test branch",
            )?;
        }
    }
    let mut freeze = req["freeze"].clone();
    if let Some(keep) = q["eco"].get("keep_parts") {
        let mut names = names(keep)?;
        names.extend(list(&freeze["parts"]).iter().map(|x| string(x).to_owned()));
        freeze["parts"] = json!(names);
    }
    if freeze.is_object() {
        check(base.is_board(), "frozen baseline needs an existing board")?;
        design::frozen(
            &Snapshot::build(base.source().to_string(), None)?,
            &Snapshot::build(actual.source().to_string(), None)?,
            &freeze,
        )?;
    }
    let started = Instant::now();
    let cam = dir.join("cam");
    result["cold"] = crate::job::api(&job, &json!({"op":"export","state":state,"out":cam}))?;
    result["replay"] = mfg::verify(&cam)?;
    result["cold_ms"] = json!(started.elapsed().as_secs_f64() * 1000.);
    check(
        stamp == store::stamp()? && actual.version["library"] == stamp,
        "library changed during review",
    )?;
    result["record"] =
        archive::receipt(&actual, &req, &actual.evidence, &d["contract"], stamp, dir)?;
    result["assurance"] = json!({"scope":"declared job hard checks, nominal CAM replay","unknown":actual.evidence["missing_inputs"],"external_approval":false});
    Ok(())
}
pub(super) fn api(q: &Value) -> Res<Value> {
    let op = string(&q["op"]);
    let base = source::load(&q["base"], &json!({}))?;
    let key = base.key();
    check(
        !base.cam && base.routes.is_null(),
        "use editable input or job as baseline",
    )?;
    if let Some(id) = q.get("revision") {
        check(*id == key, "stale baseline")?
    }
    let x = base.doc();
    let eco = &q["eco"];
    if op == "eco" {
        check(
            eco.is_object()
                && eco.get("preconditions").is_none_or(Value::is_object)
                && eco.get("ranges").is_none_or(Value::is_object)
                && eco.get("acceptance").is_none_or(Value::is_array)
                && eco.get("verify").is_none_or(Value::is_array),
            "malformed ECO",
        )?;
        for (k, _) in obj(eco) {
            check("base id reason goal edits allow deny preconditions ranges expected keep_parts verify acceptance".split_whitespace().any(|x|x==k),"unknown ECO field")?
        }
    }
    let (a, b) = match op {
        "revalidate" => (x.clone(), x.clone()),
        "eco" => {
            check(
                eco["base"] == key
                    && !string(&eco["id"]).is_empty()
                    && !string(&eco["reason"]).is_empty()
                    && !string(&eco["goal"]).is_empty(),
                "ECO id, reason, goal and matching baseline required",
            )?;
            for (k, v) in obj(&eco["preconditions"]) {
                check(x.pointer(k) == Some(v), "precondition failed")?;
            }
            (
                if let Some(ed) = eco.get("edits") {
                    patch(&x, ed)?
                } else {
                    branch(&q["candidate"], &x)?
                },
                x.clone(),
            )
        }
        _ => (branch(&q["a"], &x)?, branch(&q["b"], &x)?),
    };
    let mut m = Merge {
        joint: op == "resolve",
        conflicts: vec![],
        changes: vec![],
        choices: &q["choices"],
    };
    let merged = m.resolve("", &x, &a, &b)?;
    authorized(q, &m.changes, &merged)?;
    for branch in [&a, &b, &merged] {
        guard(&x, branch, &mut m.conflicts)?;
    }
    resources(&x, &a, &b, &merged, &mut m.conflicts)?;
    if merged["data"] != x["data"] || !x["data"].is_null() {
        conflict(
            &mut m.conflicts,
            "data",
            "insufficient",
            "model_or_supply_requires_rebinding",
            &x["data"],
            &merged["data"],
        )
    }
    let mut ids = Names::new();
    m.conflicts.retain(|r| ids.insert(string(&r["id"]).into()));
    if x["contract"].is_object() && !merged["contract"].is_object() {
        return Err("E_REVIEW missing contract".into());
    }
    let mut result = json!({"schema":1,"op":op,"base":key,"branches":[digest(&a),digest(&b)],"order":eco,"changes":m.changes,"conflicts":m.conflicts,"candidate":merged,"accepted":false,"status":"needs_revalidation","rollback":key,"scope":"isolated engineering candidate"});
    result["rollback_source"] = q["base"].clone();
    result["provenance"] =
        json!({"a":edits(&x,&a)?,"b":edits(&x,&b)?,"choices":q["choices"],"joint":op=="resolve"});
    if !m.conflicts.is_empty() {
        result["status"] = json!("conflict");
    } else if q.get("out").is_none() {
        if base.is_board() || merged["input"]["intent"].is_object() {
            match request(&merged, &base) {
                Ok(v) => {
                    result["source"] = v["source"].clone();
                }
                Err(e) => {
                    result["status"] = json!("conflict");
                    result["conflicts"] =
                        json!([{"level":"block","kind":"invalid_combination","detail":e}]);
                }
            }
        } else {
            result["status"] = json!("insufficient")
        }
    }
    if let Some(dest) = q.get("out") {
        let dest = Path::new(text(dest)?);
        check(
            !dest.exists() && (q["revision"] == key || op == "eco"),
            "new output path and expected baseline revision required",
        )?;
        if op == "resolve" {
            check(
                q.get("choices").is_none_or(Value::is_object),
                "resolution map",
            )?
        }
        let dir = archive::stage(dest)?;
        if m.conflicts.is_empty() {
            let lock = store::stamp()?;
            let verified = validate_result(&base, &merged, q, &dir, &mut result, &lock);
            match verified {
                Ok(()) => {
                    check(
                        source::load(&q["base"], &json!({}))?.key() == key,
                        "baseline changed during execution",
                    )?;
                    for (k, refdoc) in [("a", &a), ("b", &b)] {
                        if op == "merge" || op == "resolve" {
                            check(
                                branch(&q[k], &x)? == *refdoc,
                                "branch changed during execution",
                            )?
                        }
                    }
                    if op == "eco" && eco.get("edits").is_none() {
                        check(
                            branch(&q["candidate"], &x)? == a,
                            "proposal changed during execution",
                        )?;
                    }
                    result["status"] = json!("verified_candidate");
                    result["accepted"] = json!(true);
                }
                Err(e) => {
                    result["error"] = json!(e);
                    result["status"] = json!("rejected");
                    result["conflicts"] = json!([{"kind":"combined_verification","level":"solver","detail":e,"reason":result["solver"]["reason"],"action":"preserve both branches, adjust permitted actions and retry"}]);
                }
            }
        }
        result["out"] = dest.to_str().map_or(Value::Null, |s| json!(s));
        store::publish(&dir.join("merge.svg"), &report::decision(&result))?;
        archive::finish(&dir, dest, "decision.json", &result)?;
    }
    if q["view"] == "full" {
        return Ok(result);
    }
    Ok(
        json!({"base":key,"status":result["status"],"accepted":result["accepted"],"changes":m.changes.len(),"conflicts":list(&result["conflicts"]).len(),"first":list(&result["conflicts"]).first(),"candidate_digest":digest(&merged),"state":result["solver"]["candidate"],"out":result["out"],"error":result["error"],"record":result["record"]["digest"]}),
    )
}

pub(super) fn assembly_merge(base: &Value, left: &Value, right: &Value) -> Res<Value> {
    let mut m = Merge {
        joint: false,
        conflicts: vec![],
        changes: vec![],
        choices: &Value::Null,
    };
    let result = m.resolve("", base, left, right)?;
    Ok(json!({"design":result,"conflicts":m.conflicts,"changes":m.changes}))
}
