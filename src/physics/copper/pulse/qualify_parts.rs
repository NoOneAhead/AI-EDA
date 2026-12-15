//! Independent document screens. Do not promote prior layout/synthesis permissions.
use super::*;
use serde::{Deserialize, Serialize};
mod coverage;
mod land;
#[cfg(test)]
mod tests;
use State::*;

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize)]
#[serde(rename_all = "UPPERCASE")]
enum State {
    Pass,
    Unknown,
    Unsupported,
    Fail,
}
#[derive(Deserialize, Serialize)]
struct Radial {
    body_max_um: i32,
    lead_nominal_um: i32,
    pitch_tolerance_um: i32,
    url: String,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Evidence {
    maker: String,
    package: String,
    url: String,
    locator: String,
    count: usize,
    mount: String,
    pins: Vec<String>,
    sha256: Option<String>,
    scope: Option<String>,
    pitch_um: Option<i32>,
    land_um: Option<[[Option<i32>; 2]; 3]>,
    body_max_um: Option<[i32; 2]>,
    radial: Option<Radial>,
    #[serde(default)]
    identity_unknown: bool,
    #[serde(default)]
    passive: bool,
    #[serde(default)]
    line: bool,
    #[serde(default)]
    ties: Vec<Vec<usize>>,
    #[serde(default)]
    parameters: BTreeMap<String, f64>,
    #[serde(default)]
    stress: BTreeMap<String, [f64; 2]>,
}
#[derive(Deserialize)]
struct Book {
    format: u8,
    review: String,
    parts: BTreeMap<String, Evidence>,
}
impl Book {
    fn open() -> Res<(Self, String)> {
        let path = crate::catalog::root()?.join("qualification/parts.json");
        let fail = |e| format!("E_LIBRARY qualification {e}");
        if std::fs::metadata(&path).map_err(fail)?.len() > 2_097_152 {
            return Err("E_LIMIT qualification".into());
        }
        let text = std::fs::read_to_string(&path).map_err(fail)?;
        let digest = hash(&text);
        if std::fs::read_to_string(path.with_extension("sha256"))
            .map_err(fail)?
            .trim()
            != digest
        {
            return Err("E_DIGEST qualification".into());
        }
        let book: Self =
            serde_json::from_str(&text).map_err(|e| format!("E_LIBRARY qualification {e}"))?;
        if book.format != 1 || book.review.is_empty() || book.parts.is_empty() {
            return Err(invalid("qualification book"));
        }
        for (mpn, s) in &book.parts {
            if mpn.trim().is_empty()
                || s.maker.is_empty()
                || s.package.is_empty()
                || s.locator.is_empty()
                || !s.url.starts_with("https://")
                || s.sha256
                    .as_ref()
                    .is_some_and(|v| v.len() != 64 || !v.bytes().all(|c| c.is_ascii_hexdigit()))
                || !matches!(s.mount.as_str(), "tht" | "smt")
                || !(2..=512).contains(&s.count)
                || !s.pins.is_empty() && s.pins.len() != s.count
                || s.passive && (s.count != 2 || s.pins.len() != 2)
                || s.ties
                    .iter()
                    .any(|t| t.len() < 2 || t.iter().any(|&n| n == 0 || n > s.count))
                || s.stress.values().any(|[lo, hi]| lo > hi)
                || s.pitch_um.is_some_and(|n| !(100..=50000).contains(&n))
                || s.land_um.is_some_and(|v| {
                    s.count != 2
                        || v.iter()
                            .any(|[a, b]| !matches!((a,b),(Some(x),Some(y)) if x<=y && *x>=0))
                })
                || s.body_max_um
                    .is_some_and(|v| v.iter().any(|u| !(100..=50000).contains(u)))
                || s.radial.as_ref().is_some_and(|d| {
                    s.count != 2
                        || s.pitch_um.is_none()
                        || s.mount != "tht"
                        || !(100..=50000).contains(&d.body_max_um)
                        || d.lead_nominal_um <= 0
                        || d.pitch_tolerance_um < 0
                        || !d.url.starts_with("https://")
                })
            {
                return Err(format!("E_SCHEMA qualification {mpn}"));
            }
        }
        Ok((book, digest))
    }
}
#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
struct Contract {
    parameters: BTreeMap<String, f64>,
    stress: BTreeMap<String, f64>,
    pin_functions: BTreeMap<String, String>,
}
fn scalar(s: &Evidence, a: &Contract, issues: &mut Vec<Value>) -> (State, State) {
    let mut parameters = if a.parameters.is_empty() {
        Unknown
    } else {
        Pass
    };
    for (key, &required) in &a.parameters {
        let actual = s.parameters.get(key);
        if actual.is_none_or(|v| (v - required).abs() > 1e-10 * v.abs()) {
            parameters = parameters.max(if actual.is_some() { Fail } else { Unknown });
            issues.push(
                json!({"check":"parameter","field":key,"specified":required,"document":actual}),
            );
        }
    }
    let mut stress = if s.stress.is_empty() || a.stress.is_empty() {
        Unknown
    } else {
        Pass
    };
    for (key, &observed) in &a.stress {
        let range = s.stress.get(key);
        if range.is_none_or(|[lo, hi]| !(*lo..=*hi).contains(&observed)) {
            stress = stress.max(if range.is_some() { Fail } else { Unknown });
            issues.push(json!({"check":"rating","field":key,"actual":observed,"range":range}))
        }
    }
    if let (Some(v), Some(r), Some(t), Some([_, w])) = (
        a.stress.get("voltage_v"),
        s.parameters.get("r_ohm"),
        s.parameters.get("tolerance_pct"),
        s.stress.get("power_w"),
    ) {
        let bound = v * v / (r * (1. - t / 100.));
        if bound > *w {
            stress = Fail;
            issues.push(json!({"check":"continuous_power_w","upper":bound,"rated":w}))
        }
    }
    if s.stress.keys().any(|k| !a.stress.contains_key(k)) {
        stress = stress.max(Unknown)
    }
    (parameters, stress)
}
fn pins(s: &Evidence, a: &Contract, nets: Option<&[String]>, issues: &mut Vec<Value>) -> State {
    let mut state = if s.pins.is_empty() || !s.passive && a.pin_functions.len() != s.count {
        Unknown
    } else {
        Pass
    };
    for (key, name) in &a.pin_functions {
        let number = key.parse::<usize>().unwrap_or(0);
        let expected = number.checked_sub(1).and_then(|i| s.pins.get(i));
        if number == 0
            || number > s.count
            || number.to_string() != *key
            || expected.is_some_and(|v| v != name)
        {
            issues.push(
                json!({"check":"pin_function","pin":key,"required":name,"document":expected}),
            );
            state = Fail;
        }
    }
    if let Some(nets) = nets {
        if nets.len() != s.count {
            return Fail;
        }
        for tie in &s.ties {
            if tie
                .iter()
                .any(|&i| nets[i - 1] != nets[tie[0] - 1] || nets[i - 1].starts_with('~'))
            {
                state = Fail;
                issues.push(json!({"check":"internal_tie","pins":tie}))
            }
        }
        if s.passive && (nets[0] == nets[1] || nets.iter().any(|n| n.starts_with('~'))) {
            state = Fail;
            issues.push(json!({"check":"passive_two_nets"}))
        }
    } else if !s.ties.is_empty() {
        state = state.max(Unknown)
    }
    state
}
fn legacy(mpn: &str) -> V {
    let req = json!({"op":"qualify","mpn":mpn});
    match crate::components::query(&req).ok_or("E_COMPONENT")? {
        Ok(v) => Ok(json!({"layout":v["layout"],"synthesis":v["synthesis"]})),
        Err(e) if e.starts_with("E_MISSING ") => Ok(Value::Null),
        Err(e) => Err(e),
    }
}
struct Audit<'a> {
    book: &'a Book,
    legacy: BTreeMap<String, Value>,
    tracked: BTreeSet<String>,
    counts: BTreeMap<&'static str, BTreeMap<State, usize>>,
    failures: BTreeMap<String, usize>,
    blocked: usize,
    rows: Vec<Value>,
}
impl Audit<'_> {
    fn review(
        &mut self,
        id: &str,
        reference: &str,
        mpn: &str,
        contract: &Contract,
        part: Option<&Part>,
        nets: Option<&[String]>,
    ) -> Res<Option<String>> {
        let mut issues = vec![];
        let mut repair = None;
        let axes = if let Some(s) = self.book.parts.get(mpn) {
            self.tracked.insert(mpn.to_owned());
            let (geometry, proposal) = land::check(s, part, &mut issues)?;
            let mapping = pins(s, contract, nets, &mut issues);
            let (params, ratings) = scalar(s, contract, &mut issues);
            if !s.identity_unknown {
                repair = proposal
            }
            [
                if s.identity_unknown { Unknown } else { Pass },
                params,
                ratings,
                mapping,
                geometry,
            ]
        } else {
            issues.push(json!({"check":"no_document"}));
            [Unsupported; 5]
        };
        if !self.legacy.contains_key(mpn) {
            self.legacy.insert(
                mpn.to_owned(),
                if self.tracked.contains(mpn) {
                    legacy(mpn)?
                } else {
                    Value::Null
                },
            );
        }
        let old = &self.legacy[mpn];
        let blocked =
            old["layout"]["status"] == "blocked" || old["synthesis"]["status"] == "blocked";
        self.blocked += usize::from(blocked);
        let overall = *axes.iter().max().unwrap();
        let mut row = json!({"board":id,"ref":reference,"mpn":mpn,"status":overall,"issues":issues,"legacy_blocked":blocked});
        if let Some(spec) = &repair {
            row["proposal"] = json!(spec)
        }
        for (k, status) in [
            "identity",
            "parameters",
            "ratings",
            "mapping",
            "geometry",
            "status",
        ]
        .into_iter()
        .zip(axes.into_iter().chain([overall]))
        {
            *self.counts.entry(k).or_default().entry(status).or_default() += 1;
            row[k] = json!(status);
        }
        for issue in &issues {
            *self
                .failures
                .entry(string(issue, "check")?.to_owned())
                .or_default() += 1;
        }
        self.rows.push(row);
        Ok(repair)
    }
}
fn review_contract(v: &Value) -> Res<Contract> {
    serde_json::from_value(v.clone()).map_err(|e| format!("E_FIELD part review {e}"))
}
pub(super) fn execute(q: &Value) -> V {
    if q["op"] != "qualify_parts" || q.get("boards").is_some() == q.get("items").is_some() {
        return Err(invalid("provide boards or items"));
    }
    let (mut book, digest) = Book::open()?;
    let overlay = if q
        .get("coverage")
        .map_or(Some(false), Value::as_bool)
        .ok_or("E_FIELD coverage")?
    {
        Some(coverage::extend(&mut book, &digest)?)
    } else {
        None
    };
    let mut audit = Audit {
        book: &book,
        legacy: BTreeMap::new(),
        tracked: BTreeSet::new(),
        counts: BTreeMap::new(),
        blocked: 0,
        failures: BTreeMap::new(),
        rows: vec![],
    };
    let mut branches = vec![];
    let revise = q
        .get("repair_pitch")
        .map_or(Some(false), Value::as_bool)
        .ok_or("E_FIELD repair_pitch")?;
    let reflow = q
        .get("repair_lands")
        .map_or(Some(false), Value::as_bool)
        .ok_or("E_FIELD repair_lands")?;
    let mut seen = BTreeSet::new();
    let mut proposed = 0;
    if q.get("boards").is_some() {
        for b in list(q, "boards", 16)? {
            let id = string(b, "id")?;
            if !seen.insert(id) {
                return Err(invalid("duplicate board"));
            }
            let text = string(b, "text")?;
            let board = crate::lang::compile(text, true)?;
            let mut changes = BTreeMap::new();
            let mut raw: BTreeMap<String, Value> =
                serde_json::from_value(b.get("audit").cloned().unwrap_or(json!({})))
                    .map_err(|_| invalid("audit"))?;
            if b.get("bom")
                .is_some_and(|x| x.as_object().is_none_or(|v| v.len() != board.parts.len()))
                || b.get("expected").is_some_and(|x| {
                    x.as_object().is_none_or(|v| v.len() != board.pads.len())
                        || board.pads.iter().any(|p| x[&p.id] != p.net)
                })
            {
                return Err(format!("E_CONFLICT board {id}"));
            }
            let mut map: BTreeMap<&str, Vec<String>> = BTreeMap::new();
            for pad in &board.pads {
                let (key, i) = pad.id.split_once('.').ok_or("E_PIN reference")?;
                let row = map.entry(key).or_default();
                if i.parse::<usize>().ok() != Some(row.len() + 1) {
                    return Err(invalid("pad order"));
                }
                row.push(pad.net.clone());
            }
            for p in &board.parts {
                let mpn = board.electrical.devices.get(&p.id).unwrap_or(&p.value);
                if b.get("bom").is_some_and(|v| v[&p.id] != *mpn) {
                    return Err(format!("E_CONFLICT BOM {id}/{}", p.id));
                }
                let contract = raw
                    .remove(&p.id)
                    .as_ref()
                    .map(review_contract)
                    .transpose()?
                    .unwrap_or_default();
                let nets = map.get(p.id.as_str()).ok_or("E_PIN no pads")?;
                if let Some(f) = audit.review(id, &p.id, mpn, &contract, Some(p), Some(nets))?
                    && !board.electrical.devices.contains_key(&p.id)
                {
                    proposed += 1;
                    if (revise && f.starts_with("header(")) || (reflow && f.starts_with("chip(")) {
                        changes.insert(p.id.clone(), f);
                    }
                }
            }
            if !raw.is_empty() {
                return Err(invalid("unknown review reference"));
            }
            if !changes.is_empty() {
                let code = land::revised(text, &changes, &board)?;
                branches.push(json!({"id":id,"before_sha256":hash(text),"after_sha256":hash(&code),"changed":changes,"text":code}));
            }
        }
    } else {
        if revise || reflow {
            return Err(invalid("revision requires boards"));
        }
        for i in list(q, "items", 4096)? {
            let id = string(i, "id")?;
            if !seen.insert(id) {
                return Err(invalid("duplicate item"));
            }
            let spec = i
                .get("geometry")
                .map(|_| land::explicit(string(i, "geometry")?))
                .transpose()?;
            let mut obj = i.as_object().ok_or("E_FIELD item")?.clone();
            for key in ["id", "mpn", "geometry"] {
                obj.remove(key);
            }
            let contract = review_contract(&Value::Object(obj))?;
            if audit
                .review("", id, string(i, "mpn")?, &contract, spec.as_ref(), None)?
                .is_some()
            {
                proposed += 1
            }
        }
    }
    let total = audit.rows.len();
    let all = audit
        .counts
        .get("status")
        .and_then(|v| v.get(&Pass))
        .copied()
        .unwrap_or_default();
    let summary = json!({"total":total,"counts":audit.counts,"issues":audit.failures,"legacy_blocked":audit.blocked,
        "repairable":proposed,"revisions":branches.len(),"qualification_sha256":digest,"qualified":false,
        "scope":"Source screens before edits. Declared parameters, stress and pin contracts only. Pitch or land checks exclude mating, fab and assembly approval. Re-route and audit revisions independently."});
    let mut v = json!({"ok":total>0&&total==all,"summary":summary});
    if let Some(info) = overlay {
        v["summary"]["coverage"] = info;
    }
    if q["detail"] == true {
        v["rows"] = json!(audit.rows);
        v["branches"] = json!(branches);
        v["legacy"] = json!(audit.legacy);
        v["evidence"] = json!(
            audit
                .tracked
                .iter()
                .map(|m| (m, &book.parts[m]))
                .collect::<BTreeMap<_, _>>()
        )
    }
    Ok(v)
}
