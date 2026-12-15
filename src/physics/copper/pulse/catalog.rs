//! Evidence-linked candidate branches. Reparse before returning edits, never overwrite input.
use super::*;
use stock::{Sku, Store};
mod stock;
#[cfg(test)]
mod tests;
mod topology;

#[derive(Default, serde::Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Limits {
    min_voltage_v: f64,
    min_power_w: f64,
    max_tolerance_pct: Option<f64>,
    continuous_v: Option<f64>,
    dielectric: Option<String>,
}
impl Limits {
    fn validate(&self) -> Res<()> {
        if self.min_voltage_v < 0.
            || self.min_power_w < 0.
            || self
                .max_tolerance_pct
                .is_some_and(|v| !(0.0..100.).contains(&v))
            || self.continuous_v.is_some_and(|v| v < 0.)
        {
            return Err(invalid("passive limits"));
        }
        Ok(())
    }
    fn check(&self, s: &Sku, voltage: f64) -> Option<&'static str> {
        let v = self.continuous_v.unwrap_or(0.);
        if s.rated_v < self.min_voltage_v.max(voltage).max(v) {
            return Some("rated_v");
        }
        if self.max_tolerance_pct.is_some_and(|t| s.tolerance_pct > t) {
            return Some("tolerance_pct");
        }
        if self
            .dielectric
            .as_ref()
            .is_some_and(|d| Some(d) != s.dielectric.as_ref())
        {
            return Some("dielectric");
        }
        if let Some(p) = s.rated_w {
            if p < self.min_power_w.max(v * v / s.lower()) {
                return Some("rated_w");
            }
        } else if self.min_power_w > 0. {
            return Some("missing_power_rating");
        }
        None
    }
}
fn bindings(board: &Board) -> Value {
    Value::Object(
        board
            .pads
            .iter()
            .map(|p| (p.id.clone(), json!(p.net)))
            .collect(),
    )
}
fn bom(board: &Board) -> Value {
    Value::Object(
        board
            .parts
            .iter()
            .map(|p| {
                (
                    p.id.clone(),
                    json!(board.electrical.devices.get(&p.id).unwrap_or(&p.value)),
                )
            })
            .collect(),
    )
}
fn rewrite(text: &str, edits: &BTreeMap<String, (String, &Sku)>, db: &Store) -> Res<String> {
    let mut out = String::new();
    let mut patterns = BTreeSet::new();
    let mut updated = 0;
    for line in text.lines() {
        let (stmt, comment) = line
            .split_once('#')
            .map_or((line, ""), |(s, _)| (s, &line[s.len()..]));
        if let Some((lhs, rhs)) = stmt.split_once('=')
            && let Some((kind, s)) = edits.get(lhs.trim())
        {
            if kind != &db.profiles[&s.profile].package && patterns.insert(kind) {
                out.push_str(&format!(
                    "footprint {kind} = {}\n",
                    db.profiles[&s.profile].geometry
                ))
            }
            let (_, ops) = rhs
                .split_once('|')
                .filter(|(p, _)| p.trim().starts_with("part("))
                .ok_or("E_UNSUPPORTED expand modules before BOM revision")?;
            out.push_str(&format!(
                "{} = part(\"{kind}\", \"{}\") |{ops}{comment}\n",
                lhs.trim(),
                s.mpn
            ));
            updated += 1;
        } else {
            out.push_str(line);
            out.push('\n')
        }
    }
    if updated != edits.len() {
        return Err("E_UNSUPPORTED expand modules before BOM revision".into());
    }
    Ok(out)
}

pub(super) fn execute(q: &Value) -> V {
    if q["op"] == "passive_synthesize" {
        return topology::run(q);
    }
    if q["op"] != "resolve_bom" {
        return Err("E_UNSUPPORTED selection operation".into());
    }
    let mut db = Store::open()?;
    let mut rows = vec![];
    let mut retained = 0;
    let mut unresolved = 0;
    let mut blocked = 0;
    let mut changed_lands = 0;
    let mut devices = BTreeMap::new();
    let mut branches = vec![];
    let mut seen = BTreeSet::new();
    let update = q
        .get("update_lands")
        .map_or(Some(false), Value::as_bool)
        .ok_or("E_FIELD update_lands")?;
    for b in list(q, "boards", 16)? {
        let id = string(b, "id")?;
        if !seen.insert(id) {
            return Err(invalid("duplicate board id"));
        }
        let text = string(b, "text")?;
        let board = crate::lang::compile(text, true)?;
        let expected = bindings(&board);
        if b.get("expected").is_some_and(|e| *e != expected)
            || b.get("bom").is_some_and(|a| *a != bom(&board))
        {
            return Err(format!("E_CONFLICT source, pins or BOM {id}"));
        }
        let mut limits: BTreeMap<String, Limits> = b
            .get("limits")
            .map(|z| serde_json::from_value(z.clone()))
            .transpose()
            .map_err(|e| format!("E_FIELD limits {e}"))?
            .unwrap_or_default();
        let mut selected = BTreeMap::new();
        for p in &board.parts {
            let x = p.value.trim();
            let key = &p.id;
            let package = &p.kind;
            let numeric = x.starts_with(|v: char| v.is_ascii_digit());
            let generic = matches!(
                x.to_ascii_uppercase().as_str(),
                "TBD" | "TBC" | "UNKNOWN" | "DNP" | "RES" | "CAP" | "R" | "C" | "GENERIC" | "NTC"
            ) || x
                .strip_prefix("HDR")
                .is_some_and(|s| s.bytes().all(|b| b.is_ascii_digit()))
                || x.is_empty() && package != "TP";
            if board.electrical.devices.contains_key(key) || (!numeric && !generic) {
                retained += 1;
                continue;
            }
            let lim = limits.remove(key).unwrap_or_default();
            lim.validate()?;
            let mut row = json!({"board":id,"ref":key,"package":package,"requested":x});
            let mut reject = vec![];
            let problem = if let Some(k) = db.kind(package) {
                let pin = [format!("{key}.1"), format!("{key}.2")];
                let a = board.pad(&pin[0])?;
                let z = board.pad(&pin[1])?;
                row["terminals"] = json!([a.net, z.net]);
                if a.net == z.net
                    || a.net.starts_with('~')
                    || z.net.starts_with('~')
                    || !crate::footprint::geometry(p).0.iter().all(|p| p.drill == 0)
                    || crate::footprint::geometry(p).0.len() != 2
                {
                    Some("two distinct connected SMT pins required")
                } else if let Ok((v, min_v)) = stock::parse(x, k) {
                    let mut found = None;
                    for s in db.candidates(package, v)? {
                        if let Some(why) = lim.check(&s, min_v) {
                            reject.push(json!([s.mpn, why]));
                        } else {
                            found = Some(s);
                            break;
                        }
                    }
                    if let Some(s) = found {
                        let profile = &db.profiles[&s.profile];
                        let differs = p.pattern.as_ref()
                            != Some(&crate::footprint::Pattern::parse(&profile.geometry)?);
                        let name = if differs && update {
                            format!("Sel_{}", s.profile)
                        } else {
                            package.clone()
                        };
                        row["mpn"] = json!(s.mpn);
                        row["legacy_projection_blocked"] = json!(s.blocked_projection());
                        blocked += usize::from(s.blocked_projection());
                        row["land"] = json!(if !differs {
                            "same"
                        } else if update {
                            "changed"
                        } else {
                            "review_required"
                        });
                        row["working_voltage_declared"] = json!(lim.continuous_v.is_some());
                        changed_lands += usize::from(differs);
                        devices.insert(s.mpn.clone(), s.clone());
                        selected.insert(key.clone(), (name, s));
                        None
                    } else {
                        Some("no matching rated part")
                    }
                } else {
                    Some("invalid value, units or suffix")
                }
            } else {
                Some("unsupported passive or missing package")
            };
            if let Some(why) = problem {
                unresolved += 1;
                row["reason"] = json!(why);
                row["rejected"] = json!(reject);
            }
            rows.push(row);
        }
        if !limits.is_empty() {
            return Err(invalid("limits for absent or retained part"));
        }
        let edits = selected
            .iter()
            .map(|(id, (k, s))| (id.clone(), (k.clone(), s)))
            .collect();
        let revised = rewrite(text, &edits, &db)?;
        let revised_board = crate::lang::compile(&revised, true)?;
        revised_board.electrical.enforce()?;
        let next = bom(&revised_board);
        if bindings(&revised_board) != expected
            || revised_board.parts.len() != board.parts.len()
            || selected.iter().any(|(id, (_, s))| next[id] != s.mpn)
        {
            return Err(format!("E_CONFLICT candidate verification {id}"));
        }
        if q["detail"] == true {
            branches.push(json!({"id":id,"source_sha256":hash(text),"text":revised,"bom":next,"pins":expected.as_object().unwrap().len(),"erc":revised_board.electrical.status()}))
        }
    }
    let summary = json!({"total":rows.len()+retained,"requested":rows.len(),"selected":rows.len()-unresolved,"unresolved":unresolved,"retained_unqualified":retained,
        "distinct_selected":devices.len(),"land_differences":changed_lands,"legacy_projection_blocked":blocked,"update_lands":update,"selection_sha256":db.digest,
        "scope":"Nominal candidate, two-pad mapping and declared limits. Verify retained parts, land patterns, DC bias, pulse, derating, layout and CAM separately.",
        "qualified":false});
    let mut v = json!({"ok":unresolved==0,"summary":summary});
    if q["detail"] == true {
        v["rows"] = json!(rows);
        v["devices"] = json!(devices);
        v["profiles"] = json!(db.profiles);
        v["boards"] = json!(branches)
    }
    Ok(v)
}
