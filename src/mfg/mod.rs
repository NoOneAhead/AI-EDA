//! Manufacturing is opt-in. This module never contacts a vendor or instruments.
pub mod mechanical;
use crate::{engine::Snapshot, fab, model::*};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write,
    fs,
    path::Path,
};

fn ensure(ok: bool, why: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_MANUFACTURING {why}"))
    }
}
fn int(v: &Value) -> Res<i32> {
    v.as_i64()
        .filter(|n| (-1_000_000..=1_000_000).contains(n))
        .map(|n| n as i32)
        .ok_or("E_UNIT integer um out of range".into())
}
fn dim(v: &Value, k: &str) -> Res<i32> {
    let n = int(&v[k])?;
    ensure(n > 0, k)?;
    Ok(n)
}
fn num(v: &Value, k: &str, default: i32) -> Res<i32> {
    if let Some(a) = v.get(k) {
        let n = int(a)?;
        ensure(n >= 0, k)?;
        Ok(n)
    } else {
        Ok(default)
    }
}
fn flag(v: &Value, k: &str, default: bool) -> Res<bool> {
    v.get(k)
        .map_or(Ok(default), |x| x.as_bool().ok_or(format!("E_FLAG {k}")))
}
fn pt(v: &Value) -> Res<Pt> {
    ensure(v.as_array().is_some_and(|a| a.len() == 2), "point [x,y]")?;
    Ok(Pt(int(&v[0])?, int(&v[1])?))
}
fn xy(a: Pt) -> [i32; 2] {
    [a.0, a.1]
}
pub fn testpads(v: &Value) -> Res<Vec<(String, String, String)>> {
    let mut out = vec![];
    for (i, x) in array(v, "add")?.iter().enumerate() {
        let n = x.as_str().ok_or("E_PROBE net")?;
        ensure(!array(v, "no_stub")?.contains(x), "test branch forbidden")?;
        let id = format!("TPM{}", i + 1);
        out.push((n.to_owned(), id.clone(), format!("{id}.1")));
    }
    Ok(out)
}
fn array<'a>(v: &'a Value, k: &str) -> Res<&'a [Value]> {
    match v.get(k) {
        None => Ok(&[]),
        Some(a) => a
            .as_array()
            .filter(|a| a.len() <= 4096)
            .map(Vec::as_slice)
            .ok_or(format!("E_LIST {k}")),
    }
}
pub(crate) fn profile(q: &Value) -> Res<Value> {
    let v = if q["profile"].is_object() {
        q["profile"].clone()
    } else {
        let key = q["profile"].as_str().unwrap_or("economy");
        let id = crate::lang::ident(key)?;
        let path = crate::catalog::root()?
            .join("process")
            .join(format!("{id}.json"));
        serde_json::from_str(&fs::read_to_string(path).map_err(|_| format!("E_PROFILE {key}"))?)
            .map_err(|_| "E_PROFILE JSON")?
    };
    ensure(
        v["unit"] == "um"
            && v["limits"].is_object()
            && v["options"].is_object()
            && v["version"].is_string()
            && v["source"].is_object()
            && v["id"].is_string(),
        "profile fields",
    )?;
    for (k, x) in v["limits"].as_object().unwrap() {
        if !x.is_null() {
            ensure(int(x)? >= 0, k)?
        }
    }
    for k in [
        "silk_width",
        "silk_height",
        "silk_pad",
        "assembly_gap",
        "edge",
        "router_radius",
        "probe",
        "rail",
        "probe_edge",
        "probe_body",
        "probe_pitch",
        "vcut_min",
    ] {
        if v["limits"][k].is_null() {
            continue;
        }
        ensure(int(&v["limits"][k])? <= 500000, "capability out of bounds")?
    }
    if let Some(pin) = q.get("profile_sha256") {
        ensure(pin == &fab::hash(&v.to_string()), "profile digest")?
    }
    Ok(v)
}
pub fn configure(b: &mut Board, parts: &mut [(Part, crate::place::Placement)]) -> Res<()> {
    let v = &b.mech.spec;
    if v.is_null() {
        return Ok(());
    }
    let n = b.stack.count();
    for k in v.as_object().ok_or("E_MANUFACTURING object")?.keys() {
        ensure("outline cutouts holes fiducials assembly_gap faces side_keepout no_flip single_side profile propagate dnp marks no_ink assembly via_open mask paste test profile_sha256".split_whitespace().any(|s|s==k),&format!("unknown geometry key {k}"))?
    }
    for key in ["dnp", "no_flip"] {
        let mut ids = BTreeSet::new();
        for id in array(v, key)? {
            ensure(
                parts.iter().any(|(p, _)| id == &p.id) && ids.insert(id.as_str()),
                "unknown or duplicate device",
            )?
        }
    }
    if let Some(f) = v.get("faces") {
        for (id, face) in f.as_object().ok_or("E_SIDE map")? {
            let part = &mut parts
                .iter_mut()
                .find(|(p, _)| p.id == *id)
                .ok_or("E_SIDE missing part")?
                .0;
            if face == "top" {
                part.face = 1;
                continue;
            }
            ensure(
                (face == "auto" || face == "bottom")
                    && !flag(v, "single_side", false)?
                    && !array(v, "no_flip")?.iter().any(|x| x == id),
                "forbidden flip",
            )?;
            ensure(
                !part.kind.starts_with("HDR")
                    && !part.pattern.as_ref().is_some_and(|p| p.drilled()),
                "THT insertion face unsupported",
            )?;
            if face == "bottom" {
                part.face = n
            }
        }
    }
    if flag(v, "single_side", false)? {
        ensure(
            parts.iter().all(|(p, _)| p.face == 1),
            "single side requires top",
        )?
    }
    if flag(v, "propagate", false)? {
        let spec = profile(v)?;
        let a = &limits(&spec, n);
        let even = |x: i32| (x + 1) / 2 * 2;
        let w = even(a["width"].as_i64().unwrap_or(0) as i32);
        let gap = a["gap"].as_i64().unwrap_or(0) as i32;
        ensure(w <= 500 && gap <= 500, "unsupported minimum")?;
        for (i, c) in b.stack.copper.iter_mut().enumerate() {
            let weight = if c.thickness == 70 {
                if n >= 4 && spec["multilayer"]["copper70"].is_array() {
                    &spec["multilayer"]["copper70"]
                } else {
                    &spec["options"]["copper70"]
                }
            } else {
                &Value::Null
            };
            c.width = c
                .width
                .max(if i == 0 || i + 1 == n {
                    w
                } else {
                    even(a["inner_width"].as_i64().unwrap_or(0) as i32)
                })
                .max(even(
                    weight[0].as_i64().unwrap_or(0).clamp(0, 1000000) as i32
                ));
            c.gap = c
                .gap
                .max(gap)
                .max(weight[1].as_i64().unwrap_or(0).clamp(0, 1000000) as i32);
        }
        b.rules.width = b.rules.width.max(w);
        b.rules.gap = b.rules.gap.max(gap);
        b.rules.edge = b.rules.edge.max(a["edge"].as_i64().unwrap_or(0) as i32);
        b.mech.margin = b
            .mech
            .margin
            .max(a["assembly_gap"].as_i64().unwrap_or(0) as i32);
    }
    Ok(())
}

pub(crate) mod art;
use art::*;
mod checks;
use checks::*;
mod assembly;
mod package;
mod panel;
mod probe;
mod trial;
use std::rc::Rc;
#[derive(Default)]
pub struct Cache {
    entry: Option<(std::rc::Weak<Snapshot>, Value, Rc<Base>)>,
    last: BTreeSet<String>,
}
struct Base {
    art: Vec<Mark>,
    dfm: Report,
    copper: Report,
    dfa: Report,
}
struct Run {
    base: Rc<Base>,
    profile: Value,
    settings: Value,
    dfm: Report,
    test: Value,
    layout: panel::Layout,
    cost: Value,
    reused: bool,
    reused_copper: bool,
}
pub(crate) fn settings(b: &Board, q: &Value) -> Res<Value> {
    let mut v = b.mech.spec.clone();
    if v.is_null() {
        v = json!({})
    }
    for (k, x) in q.as_object().ok_or("E_MANUFACTURING object")? {
        ensure("profile profile_sha256 dnp assembly via_open mask mask_um paste paste_ppm stencil_um height_max plating_um test marks no_ink panel rates supply quantity as_of finish impedance coordinates route_trial op detail filter compare".split_whitespace().any(|a|a==k),&format!("unknown query key {k}"))?;
        if !matches!(
            k.as_str(),
            "route_trial" | "op" | "detail" | "filter" | "compare"
        ) {
            v[k] = x.clone()
        }
    }
    if let Some(test) = q.get("test")
        && test.get("add").is_some()
    {
        ensure(
            test["add"] == b.mech.spec["test"]["add"],
            "use DSL to add physical pads",
        )?;
    }
    if v.get("stencil_um").is_some() {
        dim(&v, "stencil_um")?;
    }
    for id in array(&v, "dnp")? {
        ensure(b.parts.iter().any(|p| p.id == *id), "unknown DNP")?
    }
    for k in ["mask", "paste"] {
        if let Some(z) = v.get(k) {
            for (id, setting) in z.as_object().ok_or("E_OPENINGS object")? {
                let pad = b.pad(id)?;
                ensure(
                    setting.is_object()
                        && (k != "paste"
                            || (!pad.round
                                && pad.drill == 0
                                && !dnp(&v, id.split('.').next().unwrap()))),
                    "ineligible aperture",
                )?
            }
        }
    }
    ensure(
        v.get("coordinates")
            .is_none_or(|x| x == "top" || x == "component"),
        "placement convention",
    )?;
    Ok(v)
}
fn evaluate(s: &Rc<Snapshot>, v: Value, cache: &mut Cache) -> Res<Run> {
    let p = profile(&v)?;
    let d = &s.d;
    let b = &d.board;
    let mut key = v.clone();
    for k in [
        "test",
        "panel",
        "quantity",
        "rates",
        "supply",
        "coordinates",
    ] {
        key.as_object_mut().unwrap().remove(k);
    }
    key["profile"] = p.clone();
    let hit = cache
        .entry
        .as_ref()
        .filter(|(owner, k, _)| owner.ptr_eq(&Rc::downgrade(s)) && *k == key);
    let reused = hit.is_some();
    let geometry_key = |query: &Value| {
        let mut copy = query.clone();
        for k in [
            "mask",
            "mask_um",
            "paste",
            "paste_ppm",
            "dnp",
            "marks",
            "assembly",
            "via_open",
            "stencil_um",
            "height_max",
            "no_ink",
        ] {
            copy.as_object_mut().unwrap().remove(k);
        }
        copy
    };
    let previous = cache.entry.as_ref().filter(|(owner, k, _)| {
        owner.ptr_eq(&Rc::downgrade(s)) && geometry_key(k) == geometry_key(&key)
    });
    let reused_copper = previous.is_some();
    let base = if let Some((_, _, base)) = hit {
        base.clone()
    } else {
        let mut art = art::create(d, &v, &p)?;
        let copper = if let Some((_, _, prior)) = previous {
            prior.copper.clone()
        } else {
            checks::dfm(d, &v, &p, &art)?
        };
        let dfm = checks::films(b, &v, &p, &art, copper.clone())?;
        let dfa = assembly::apply(b, &v, &p, &mut art)?;
        let obj = Rc::new(Base {
            art,
            dfm,
            dfa,
            copper,
        });
        cache.entry = Some((Rc::downgrade(s), key, obj.clone()));
        obj
    };
    let mut dfm = base.dfm.clone();
    let test = probe::plan(b, &v, &p, &base.art)?;
    let layout = panel::plan(b, &v, &p, &base.art, &mut dfm)?;
    let cost = panel::cost(b, &v, &p, &layout, &test)?;
    Ok(Run {
        base,
        profile: p,
        settings: v,
        dfm,
        test,
        layout,
        cost,
        reused,
        reused_copper,
    })
}
impl Run {
    fn errors(&self) -> usize {
        self.dfm.errors() + self.base.dfa.errors()
    }
    fn issues(&self) -> impl Iterator<Item = &Value> {
        self.dfm.issues.iter().chain(&self.base.dfa.issues)
    }
    fn short(&self) -> Value {
        let blocked = self.errors() > 0 || self.issues().any(|x| x["severity"] == "unsupported");
        let mut top = self
            .issues()
            .find(|x| x["severity"] == "error")
            .or_else(|| self.issues().next())
            .cloned()
            .unwrap_or_default();
        if top["impact"].as_str().is_some_and(|s| s.len() > 100) {
            top["impact"] = json!("see detailed report")
        }
        json!({"status":if blocked{"blocked"}else{"review_required"},"profile":self.profile["id"],"version":self.profile["version"],"dfm":self.dfm.short(),"dfa":self.base.dfa.short(),"first":top,"repairable":self.issues().filter(|x|x["auto"]==true).count(),"dft":self.test["summary"],"cost_conversion_micro_usd":self.cost["micro_usd"]["conversion_per_produced"],"panel":{"count":self.layout.units.len(),"production":self.layout.info["production"],"size":xy(self.layout.size)},"primitives":self.base.art.len(),"reuse_base":self.reused,"reuse_copper":self.reused_copper,"factory_review_required":true,"hardware_verified":false})
    }
}
fn repair(s: &Rc<Snapshot>, before: &Run) -> Res<(Run, Value)> {
    let mut mods = vec![];
    let mut choices = vec![];
    let mut v = before.settings.clone();
    let min = before.profile["limits"]["mask_expand"]
        .as_i64()
        .unwrap_or(0);
    if before
        .issues()
        .any(|x| x["rule"] == "mask_bridge" || x["rule"] == "mask_expand")
    {
        v["mask_um"] = json!(min);
        mods.push("set default mask expansion to profile minimum")
    }
    if before.issues().any(|x| {
        x["rule"] == "paste_gap" || x["rule"] == "paste_min" || x["rule"] == "paste_overhang"
    }) {
        v["paste_ppm"] = json!(900000);
        mods.push("stencil 90% nominal area, preserve per-pad overrides")
    }
    if before.issues().any(|x| x["rule"] == "route_gap") {
        v["panel"]["gap"] = before.profile["limits"]["route_gap"].clone();
        mods.push("widen routing corridor")
    }
    if before
        .issues()
        .any(|x| x["rule"] == "legend_missing" && x["severity"] == "error")
    {
        for m in v["marks"].as_array_mut().into_iter().flatten() {
            if before.issues().any(|x| x["impact"] == m["text"]) {
                let at = pt(&m["at"])?;
                m["at"] = json!(xy(at.plus(Pt(0, 2000))))
            }
        }
        mods.push("shift obstructed custom marks up 2 mm")
    }
    choices.push(v);
    let mut diagnostic = vec![];
    for candidate in choices {
        match evaluate(s, candidate, &mut Cache::default()) {
            Ok(after)
                if after.errors() < before.errors()
                    && after.test["summary"]["accessible"].as_u64()
                        >= before.test["summary"]["accessible"].as_u64()
                    && after
                        .issues()
                        .filter(|x| x["severity"] == "error" || x["severity"] == "unsupported")
                        .all(|x| {
                            before.issues().any(|y| {
                                x["rule"] == y["rule"]
                                    && x["object"] == y["object"]
                                    && x["impact"] == y["impact"]
                            })
                        }) =>
            {
                let evidence = json!({"result":"candidate","actions":mods,"before":before.short(),"after":after.short(),"settings_before":before.settings,"settings_after":after.settings,"unchanged":"source, copper, netlist, poses and stack; no modeled electrical delta","remaining":"check registration, stencil release, fixture and supplier acceptance"});
                return Ok((after, evidence));
            }
            Ok(other) => diagnostic.push(other.short()),
            Err(e) => diagnostic.push(json!(e)),
        }
    }
    let why = json!({"result":"rejected","actions":mods,"reason":"no verified reduction without new violations or lost coverage","attempts":diagnostic,"next":"review explicit apertures, regenerate with propagated limits or compare profiles"});
    Ok((
        evaluate(s, before.settings.clone(), &mut Cache::default())?,
        why,
    ))
}
pub fn request(s: &Rc<Snapshot>, q: &Value, out: Option<&Path>, cache: &mut Cache) -> Res<Value> {
    let start = std::time::Instant::now();
    let op = q["op"].as_str().unwrap_or("manufacturing_check");
    let v = settings(&s.d.board, q)?;
    let detail = flag(q, "detail", false)?;
    if op == "fab_profile" {
        return profile(&v);
    }
    if op == "manufacturing_compare" {
        let rows = array(q, "compare")?;
        ensure(!rows.is_empty() && rows.len() <= 32, "comparison budget")?;
        let mut report = vec![];
        for change in rows {
            let mut copy = q.clone();
            for (k, x) in change.as_object().ok_or("E_COMPARE")? {
                copy[k] = x.clone()
            }
            report.push(match evaluate(s,settings(&s.d.board,&copy)?,cache){Ok(run)=>json!({"settings":change,"summary":run.short(),"cost":run.cost,"panel":run.layout.info,"admitted":run.errors()==0&&!run.issues().any(|x|x["severity"]=="unsupported")}),Err(e)=>json!({"settings":change,"admitted":false,"error":e})})
        }
        return Ok(json!({"candidates":report}));
    }
    let mut r = evaluate(s, v, cache)?;
    let mut change = Value::Null;
    if op == "manufacturing_repair" {
        (r, change) = repair(s, &r)?
    }
    let mut result = r.short();
    match op {
        "manufacturing_check"
        | "dfm"
        | "dfa"
        | "manufacturing_package"
        | "manufacturing_repair" => {}
        "dft" | "testplan" | "testpoint" => {
            if detail {
                result["plan"] = r.test.clone()
            } else {
                result["uncovered"] = json!(
                    r.test["missing"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .take(12)
                        .collect::<Vec<_>>()
                )
            }
        }
        "panelize" => {
            result["panel"] = r.layout.info.clone();
            if !detail {
                result["panel"].as_object_mut().unwrap().remove("instances");
            }
        }
        "assembly" => result["parts"] = json!(parts(&s.d.board, &r.settings)),
        "stencil" => {
            result["openings"] = json!(
                r.base
                    .art
                    .iter()
                    .filter(|x| x.role == "paste")
                    .map(Mark::row)
                    .collect::<Vec<_>>()
            )
        }
        _ => return Err("E_MANUFACTURING op".into()),
    }
    let ids: BTreeSet<_> = r.issues().map(Value::to_string).collect();
    if q["filter"]["diff"] == true {
        result["introduced"] = json!(
            ids.difference(&cache.last)
                .map(|x| serde_json::from_str::<Value>(x).unwrap())
                .collect::<Vec<_>>()
        );
        result["resolved"] = json!(cache.last.difference(&ids).count())
    }
    cache.last = ids;
    if detail || q["filter"].is_object() {
        let f = &q["filter"];
        result["issues"] = json!(
            r.issues()
                .filter(|x| ["rule", "severity", "object", "net", "layer"]
                    .iter()
                    .all(|k| f[*k].is_null() || x[*k] == f[*k]))
                .collect::<Vec<_>>()
        );
        result["cost"] = r.cost.clone();
        result["limits"] = limits(&r.profile, s.d.board.stack.count());
    }
    if op == "manufacturing_repair"
        && let Some(trial) = q.get("route_trial")
    {
        ensure(trial.is_object(), "route_trial object")?;
        result["route_trial"] = trial::propose(s, &r, trial)
            .unwrap_or_else(|e| json!({"result":"rejected","reason":e}));
    }
    if !change.is_null() {
        result["repair"] = if detail {
            change.clone()
        } else {
            json!({"result":change["result"],"actions":change["actions"],"reason":change["reason"]})
        }
    }
    if let Some(dir) = out {
        let files = package::render(s, &r, &change)?;
        package::save(dir, &files)?;
        result["package"] = json!({"files":files.len(),"cam_verified":false,"status":"candidate"})
    }
    result["elapsed_us"] = json!(start.elapsed().as_micros());
    Ok(result)
}
pub use package::verify;

pub(crate) fn job(s: &Rc<Snapshot>, request: &Value, cache: &mut Cache) -> Res<Value> {
    let r = evaluate(s, settings(&s.d.board, request)?, cache)?;
    Ok(
        json!({"summary":r.short(),"dfm":r.dfm.full(&r.profile),"dfa":r.base.dfa.full(&r.profile),"plan":r.test,"cost":r.cost,"panel":r.layout.info,"profile":r.profile}),
    )
}
