//! Bounded inspection of a stored physical revision. Never compile or edit here.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    revision: String,
    receipt_sha256: String,
    select: Selection,
}

#[derive(Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
struct Selection {
    parts: Vec<String>,
    nets: Vec<String>,
    files: Vec<String>,
}

fn keys(names: &[String]) -> Res<()> {
    let mut used = Set::new();
    require(
        names.len() <= 8
            && names
                .iter()
                .all(|s| !s.is_empty() && s.len() <= 128 && used.insert(s)),
        "select up to 8 distinct names per group",
    )
}

pub(in crate::hdi::bundle) fn read(
    q: &Value,
    op: &str,
    digest: &str,
    index: &Value,
    d: &Value,
) -> V {
    let r: Request = parse(q)?;
    require(
        r.op == op && r.receipt_sha256 == digest && index["revision"] == r.revision,
        "stale project or receipt",
    )?;
    let s = r.select;
    for group in [&s.nets, &s.parts, &s.files] {
        keys(group)?;
    }
    require(
        d["key"].is_string() && index["board"] == d["key"],
        "project board mismatch",
    )?;
    let entries = index["entries"].as_object().ok_or("E_PACKAGE entries")?;
    let sketch = &d["schematic"];
    let parts = d["board"]["parts"]
        .as_array()
        .ok_or("E_PACKAGE no placed parts")?;
    let routes = d["routes"].as_array().ok_or("E_PACKAGE no routes")?;
    let held = index.get("engineering_hold").is_some();
    let mut out = json!({
        "ok":true, "status":"selection","written":false,"revision":r.revision,
        "receipt_sha256":digest, "engine":index["engine"], "board":index["board"],
        "project_status":if held {"structure_only"} else {"review_only"},
        "evidence_gaps":index["evidence_gaps"],
        "independent_review":"UNKNOWN","production":false,"qualified":false,"measured":false,
        "summary":{"parts":parts.len(),"nets":sketch["nets"].as_object().map(|m| m.len()),
            "pages":index["projection"]["pages"],"terminals":index["projection"]["terminals"],
            "open":index["projection"]["open_count"],"sheet_held":index["projection"]["held"],
            "size_um":d["board"]["size"],"copper_um":d["board"]["copper"],
            "cam_files":entries.keys().filter(|k| k.starts_with("cam/")).count()}
    });
    port_summary(d, &mut out);
    for k in ["holds", "engineering_hold"] {
        if let Some(v) = index.get(k)
            && v.as_array().is_none_or(|a| !a.is_empty())
        {
            out[k] = v.clone();
        }
    }
    for name in s.files {
        let v = entries.get(&name).ok_or("E_PACKAGE unknown file")?;
        out["files"][name] = v.clone();
    }
    for id in s.parts {
        let placed = parts
            .iter()
            .find(|p| p["id"] == id)
            .ok_or_else(||{
                let close=parts.iter().filter_map(|p|p["id"].as_str()).filter(|name|name.starts_with(&id)).take(5).collect::<Vec<_>>();
                format!("E_PACKAGE unknown component {id}. Prefix matches {close:?}. Read cam/BOM.csv for resolved references")
            })?;
        let mpn = sketch["bom"]
            .get(&id)
            .ok_or("E_PACKAGE missing BOM entry")?;
        require(
            mpn.is_string() && *mpn == placed["mpn"],
            "part and schematic disagree",
        )?;
        let pads = placed["bind"].as_object().ok_or("E_PACKAGE pad map")?;
        let bind = pads.iter().take(16).collect::<Map<_, _>>();
        let prefix = format!("{id}.");
        let nc = sketch["nc"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|x| x.as_str()?.strip_prefix(&prefix))
            .collect::<Vec<_>>();
        out["parts"][&id] = json!({"mpn":mpn,"package":placed["package"]["kind"],"at_um":placed["at"],"rot":placed["rot"],
            "bottom":placed["bottom"],"bind":bind,
            "nc":&nc[..nc.len().min(16)],"omitted":pads.len()-bind.len(),
            "nc_omitted":nc.len().saturating_sub(16)});
        if let Some(card) = placed["package"]["source"].get("component") {
            out["parts"][id]["indexed"] = json!({"revision":card["revision"],"layout":card["layout"],
              "manufacturing":card["manufacturing"]});
        }
    }
    for name in s.nets {
        let terms = sketch["nets"][&name]
            .as_array()
            .ok_or("E_PACKAGE unknown net")?;
        let pins = &terms[..terms.len().min(16)];
        let mut data = json!({"terminals":pins,"omitted":terms.len()-pins.len()});
        if let Some(run) = routes.iter().find(|r| r["net"] == name) {
            data["segments"] = json!(run["lines"].as_array().map(Vec::len));
            data["vias"] = json!(run["vias"].as_array().map(Vec::len));
        }
        out["nets"][name] = data;
    }
    require(
        out.to_string().len() <= 16384,
        "selection too large, narrow the request",
    )?;
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn inspect_actual_package_by_identity_with_bounded_terminals() {
        let index = json!({"revision":"rev","board":"key","engineering_hold":{"holds":["power"]},
            "entries":{"cam/BOM.csv":"bom"},"evidence_gaps":["levels"]});
        let digest = hash(&index.to_string());
        let mut d = json!({"key":"key","schematic":{"bom":{"J":"M"},"nets":{"N":(0..21).map(|i|format!("J.{i}")).collect::<Vec<_>>()}},
            "board":{"parts":[{"id":"J","mpn":"M","at":[250,500],"rot":90,"bottom":false,"bind":{"1":"N"}}]},
            "routes":[{"net":"N","lines":[[[5,0],[0,0],1]],"vias":[]}]});
        let q = json!({"op":"project_read","revision":"rev","receipt_sha256":digest,
            "select":{"files":["cam/BOM.csv"],"parts":["J"],"nets":["N"]}});
        let check = |r: &Value, d: &Value| read(r, "project_read", &digest, &index, d);
        let result = check(&q, &d).unwrap();
        assert_eq!(result["summary"]["cam_files"], 1);
        assert_eq!(result["project_status"], "structure_only");
        assert_eq!(result["nets"]["N"]["omitted"], 5);
        assert_eq!(result["nets"]["N"]["segments"], 1);
        assert_eq!(result["parts"]["J"]["at_um"], json!([250, 500]));
        assert_eq!(result["files"]["cam/BOM.csv"], "bom");
        let mut named = d.clone();
        named["board"]["parts"][0]["id"] = json!("J1");
        assert!(check(&q, &named).unwrap_err().contains("J1"));
        for (key, x) in [
            ("file", json!("design.json")),
            ("receipt_sha256", json!("foreign")),
            ("op", json!("review_read")),
            ("revision", json!("old")),
            ("select", json!({"files":["../cam/BOM.csv"]})),
            ("select", json!({"parts":["J","J"]})),
            ("select", json!({"nets":["absent"]})),
            ("select", json!({"parts":["absent"]})),
            ("select", json!({"out":"external"})),
        ] {
            let mut bad = q.clone();
            bad[key] = x;
            assert!(check(&bad, &d).is_err());
        }
        d["schematic"]["bom"]["J"] = json!("different");
        assert!(check(&q, &d).is_err());
    }
}
