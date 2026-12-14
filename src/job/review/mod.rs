//! Offline engineering review. A projection is never authorization to accept a candidate.
use super::*;
use serde_json::Map;
mod archive;
mod diff;
mod geometry;
mod identity;
mod merge;
mod report;
mod source;
type Rows = BTreeMap<String, Value>;
type Names = BTreeSet<String>;
fn check(ok: bool, msg: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_REVIEW {msg}"))
    }
}
fn string(v: &Value) -> &str {
    v.as_str().unwrap_or("")
}
fn parse(s: &str) -> Res<Value> {
    serde_json::from_str(s).map_err(|e| format!("E_REVIEW JSON {e}"))
}
fn obj(v: &Value) -> impl Iterator<Item = (&String, &Value)> {
    v.as_object().into_iter().flatten()
}
fn map(v: &mut Value) -> Res<&mut Map<String, Value>> {
    v.as_object_mut()
        .ok_or_else(|| "E_REVIEW object required".to_owned())
}
fn names(v: &Value) -> Res<Names> {
    v.as_array()
        .ok_or("E_REVIEW list")?
        .iter()
        .map(|x| Ok(text(x)?.to_string()))
        .collect()
}
fn stamp() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
const VERSION: &str = env!("CARGO_PKG_VERSION");
fn short(v: &Value) -> String {
    digest(v)[..24].into()
}
#[derive(Default)]
struct Project {
    raw: String,
    version: Value,
    input: Value,
    spec: Value,
    evidence: Value,
    contract: Value,
    data: Value,
    notes: Value,
    routes: Value,
    settings: Value,
    marks: Vec<geometry::Mark>,
    cam: bool,
    rows: Rows,
    graph: Value,
    ids: BTreeMap<String, String>,
    fields: Value,
    warnings: Vec<String>,
    order: Vec<String>,
}
impl Project {
    fn row(&mut self, k: impl Into<String>, v: Value) {
        self.rows.insert(k.into(), v);
    }
    fn source(&self) -> &str {
        string(&self.input["source"])
    }
    fn key(&self) -> String {
        digest(&json!([
            self.raw,
            self.version,
            self.input,
            self.contract,
            self.data,
            self.routes,
            self.settings,
            self.rows,
            self.ids
        ]))
    }
    fn id(&self, key: &str) -> String {
        self.ids
            .get(key)
            .cloned()
            .unwrap_or_else(|| short(&json!(["object", self.version["namespace"], key])))
    }
    fn is_board(&self) -> bool {
        !self.source().is_empty()
    }
    fn doc(&self) -> Value {
        let mut i = self.input.clone();
        if let Some(m) = i.as_object_mut() {
            for k in [
                "source",
                "source_file",
                "intent_file",
                "source_hash",
                "intent_hash",
            ] {
                m.remove(k);
            }
        }
        json!({"board":self.fields,"input":i,"contract":self.contract,"data":self.data,"notes":self.notes})
    }
    fn index(&self) -> Value {
        let mut ids = json!({});
        for k in self.rows.keys() {
            ids[k] = json!(self.id(k));
        }
        json!({"revision":self.key(),"provenance":self.version,"objects":self.rows.len(),"identities":ids,"warnings":self.warnings})
    }
}
pub(crate) fn api(q: &Value) -> Res<Value> {
    check(q.is_object(), "request")?;
    let op = q["op"].as_str().unwrap_or("review");
    match op {
        "record" | "workspace" | "review_status" | "evidence" => return archive::api(q),
        "merge" | "resolve" | "eco" | "revalidate" => return merge::api(q),
        "snapshot" => {
            let p = source::load(&q["base"], q)?;
            return Ok(match string(&q["view"]) {
                "document" => p.doc(),
                "objects" => json!(p.rows),
                "graph" => p.graph,
                "channels" => identity::channels(&p),
                _ => p.index(),
            });
        }
        "semantic_diff" | "geometry_diff" | "equivalence" | "impact" | "review_report"
        | "review" | "explain_change" => {}
        _ => return Err("E_REVIEW unsupported operation".to_owned()),
    }
    let a = source::load(&q["base"], q)?;
    let b = source::load(&q["candidate"], q)?;
    let mut review = diff::compare(&a, &b, q)?;
    if op == "review_report" {
        report::export(&a, &b, &review, q)?;
        review["out"] = q["out"].clone()
    }
    diff::select(review, q)
}

/// Verify job locks and all CAM hashes before binding laboratory channels.
pub(crate) fn laboratory(base: &Value) -> Res<Value> {
    let p = source::load(base, &json!({}))?;
    Ok(
        json!({"revision":p.key(),"version":p.version,"input":p.input,"trace":p.spec["trace"],"stress":p.evidence["analysis"]["intent"]["stress"],"metrics":p.evidence["metrics"],"board":p.fields}),
    )
}
pub(crate) fn stage3(out: &Path) -> Res<PathBuf> {
    archive::stage(out)
}
pub(crate) fn finish3(tmp: &Path, dest: &Path, name: &str, v: &Value) -> Res<()> {
    archive::finish(tmp, dest, name, v)
}

pub(crate) fn assembly_patch(base: &Value, patch: &Value) -> Res<Value> {
    merge::patch(base, patch)
}
pub(crate) fn assembly_authorize(base: &Value, candidate: &Value, q: &Value) -> Res<Vec<Value>> {
    let edits = merge::edits(base, candidate)?;
    merge::authorize(&edits, q)?;
    Ok(edits)
}
pub(crate) fn assembly_merge(base: &Value, a: &Value, b: &Value) -> Res<Value> {
    merge::assembly_merge(base, a, b)
}
