//! One verified immutable board per session. Geometry edits require a new open.
//! Store a solver cache, never cache answers to an operating-point query.
use super::*;
#[derive(Default)]
pub(crate) struct Live {
    current: Option<(Snapshot, Cache, Value)>,
}
impl Live {
    pub(crate) fn request(&mut self, q: &Value) -> V {
        if q["op"] == "power_open" {
            let mut x = q.clone();
            x["op"] = json!("power_board");
            let mut snapshot = assemble(&x)?;
            let mut cache = Cache::default();
            let v = evaluate(&mut snapshot, &x, None, &mut cache)?;
            if v["ok"] == true {
                self.current = Some((snapshot, cache, v["revision"].clone()))
            }
            return Ok(v);
        }
        let (snap, cache, key) = self.current.as_mut().ok_or("E_SNAPSHOT open first")?;
        if &q["revision"] != key {
            return Err("E_CONFLICT stale copper".into());
        }
        if q.as_object().ok_or("E_REQUEST")?.keys().any(|k| {
            !matches!(
                k.as_str(),
                "op" | "revision"
                    | "detail"
                    | "loops"
                    | "conditions"
                    | "cases"
                    | "view"
                    | "net"
                    | "offset"
                    | "limit"
            )
        }) {
            return Err(invalid("operating point, reopen geometry"));
        }
        let Some(view) = q.get("view") else {
            return evaluate(snap, q, None, cache);
        };
        if q.get("cases").is_some() {
            return Err(invalid("one point per view"));
        }
        let name = view.as_str().ok_or("E_VIEW")?;
        let mut x = q.clone();
        x["detail"] = json!(true);
        match name {
            "field" | "flux" if x["conditions"].is_object() => x["conditions"][name] = json!(true),
            "barrels" | "sharing" | "paths" | "switches" | "loss_w" | "loops" | "tracks" => (),
            _ => return Err(invalid("view")),
        }
        if name == "flux" && q.get("net").is_some() {
            x["conditions"]["flux_net"] = q["net"].clone()
        }
        let a = evaluate(snap, &x, None, cache)?;
        let raw = match name {
            "loops" => &a["loops"],
            "tracks" => &a["ir"]["tracks"],
            _ => &a["results"][0][name],
        };
        if raw.is_null() {
            return Err(invalid("missing field"));
        }
        let mut out = json!({"ok":a["ok"],"qualified":false,"revision":key,"metrics":a["results"][0]["metrics"],"numeric":a["results"][0]["numeric"],"compute_us":a["compute_us"],"view":view});
        if q.get("net").is_some()
            && (!matches!(name, "barrels" | "flux" | "tracks")
                || !snap.d.board.nets.contains_key(string(q, "net")?))
        {
            return Err(invalid("net filter"));
        }
        if let Some(items) = raw.as_array() {
            let offset = q
                .get("offset")
                .map_or(Some(0), Value::as_u64)
                .ok_or("E_OFFSET")? as usize;
            let limit = count(q, "limit", 16, 512)?;
            let it = items
                .iter()
                .filter(|r| q.get("net").is_none_or(|v| v == &r[0]));
            out["available"] = json!(it.clone().count());
            out["items"] = json!(it.skip(offset).take(limit).collect::<Vec<_>>());
        } else {
            out["items"] = raw.clone()
        }
        Ok(out)
    }
}
