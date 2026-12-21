//! Discover the very same definitions resolved by the hierarchy compiler.
//! Descriptions carry no example bindings, routing or preselected assembly.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    #[serde(default)]
    modules: Map<String, String>,
}

pub(in crate::hdi) fn query(q: &Value) -> V {
    let r: Request = parse(q)?;
    require(
        r.op == "module_catalog" && r.modules.len() <= 8,
        "select up to eight module versions",
    )?;
    if r.modules.is_empty() {
        return Ok(json!({
            "versions":hierarchy::versions()?,
            "read":"module_catalog with modules:{id:version,...} (exact or ^x.y.z, up to 8)",
            "create":{"op":"hardware_project","brief":{"op":"hardware_brief","stage":"review",
                "layers":"2 or 4","size_mm":"[width,height], 12..200 each","copper_um":"optional array per layer",
                "instances":"2..128 rows, <=16 modules. {id,module,requires,bind,params?,mux?} or {id,mpn,bind,roles?,bypass?,mux?}"},
                "common":{"ambient_c":"[min,max]","outline":"rect","solder_mask":"both","finish":"ENIG",
                    "max_temperature_rise_c":">0","minimum_trace_gap_mm":"[line,gap]","min_finished_via_mm":">0",
                    "dc_path_drop_fraction_max":"0..1 exclusive","interface":"nonempty","manufacture":"nonempty",
                    "budget":{"time_s":">0","rss_mib":">0","logical_cpus":">0","manual_edits":0}}},
            "scope":"Local declarations only. Check provider, rail, vector and host constraints before project review."
        }));
    }
    let mut items = json!({});
    for (id, req) in &r.modules {
        let def = hierarchy::library(id, req)?;
        let mut row = json!({"requires":def["version"],"ports":def["ports"]});
        for key in ["params", "constraints", "scope"] {
            if let Some(x) = def.get(key) {
                row[key] = x.clone();
            }
        }
        for (key, field) in [("parts", "mpn"), ("instances", "module")] {
            let values = def[key]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|p| p[field].as_str())
                .collect::<Set<_>>();
            if !values.is_empty() {
                row[key] = json!(values);
            }
        }
        if def["parts"]
            .as_array()
            .is_some_and(|parts| parts.iter().any(|p| p["mux"] == true))
        {
            row["mux"] = json!("required");
        }
        items[id] = row;
    }
    Ok(
        json!({"modules":items,"bind":"port -> net name, vector -> list of distinct net names. Parameters use declared defaults if omitted."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn discover_versions_and_resolve_ports_without_a_deck() {
        let mut session = Session::default();
        let index = session.request(&json!({"op":"module_catalog"})).unwrap();
        let versions = index["versions"].as_object().unwrap();
        for (id, list) in versions {
            for v in list.as_array().unwrap() {
                let item = session
                    .request(&json!({"op":"module_catalog","modules":{(id):v}}))
                    .unwrap();
                let def = hierarchy::library(id, v.as_str().unwrap()).unwrap();
                let row = &item["modules"][id];
                assert_eq!(row["ports"], def["ports"]);
                assert_eq!(row["requires"], *v);
                assert_eq!(row["params"], def["params"]);
                assert_eq!(row["constraints"], def["constraints"]);
            }
        }
        assert!(versions.contains_key("spi_host"));
        let q = json!({"op":"module_catalog","modules":{"spi_host":"^1.0.0"}});
        assert_eq!(
            query(&q).unwrap()["modules"]["spi_host"]["requires"],
            hierarchy::library("spi_host", "^1.0.0").unwrap()["version"]
        );
        for bad in [
            json!({"op":"module_catalog","modules":{"../bad":"1.0.0"}}),
            json!({"op":"module_catalog","modules":{"mcu":"9.0.0"}}),
            json!({"op":"module_catalog","out":"path"}),
            json!({"op":"module_catalog","modules":(0..9).map(|n|(format!("row{n}"),"1.0.0")).collect::<Map<_,_>>()}),
        ] {
            assert!(session.request(&bad).is_err());
        }
        assert!(crate::hdi::query(&q, Some(Path::new("ignored"))).is_err());
    }
}
