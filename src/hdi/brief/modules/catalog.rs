//! Discover the very same definitions resolved by the hierarchy compiler.
//! Descriptions carry no example bindings, routing or preselected assembly.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    #[serde(default)]
    modules: Map<String, String>,
    #[serde(default)]
    process: Vec<Value>,
    #[serde(default)]
    guide: bool,
    #[serde(default)]
    layout: bool,
    #[serde(default)]
    parts: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Stack {
    layers: usize,
    size_mm: [f64; 2],
    copper_um: Option<CopperSchedule>,
    laminate_entry: Option<u64>,
}

// Look up the exact same unplaced mixed-project constraints as the compiler.
// Only counts eligible solver grids. There is no thermal or routing result here.
fn preflight(row: &Value) -> V {
    let r: Stack = parse(row)?;
    let [w, h] = r.size_mm;
    let size = [
        units::exact(w * 1e3, "board width um")?,
        units::exact(h * 1e3, "board height um")?,
    ];
    check_size(size, r.layers)?;
    let mut spec = json!({"layers":r.layers,"size_um":size});
    if row.get("copper_um").is_some() || row.get("laminate_entry").is_some() {
        let copper = r.copper_um.ok_or("E_MODULE_BOARD expected copper_um")?;
        require(copper.0.len() == r.layers, "copper count must match layers")?;
        spec["copper_um"] = json!(copper);
        if row.get("laminate_entry").is_some() {
            spec["laminate_entry"] = json!(
                r.laminate_entry
                    .ok_or("E_MODULE_BOARD expected laminate_entry")?
            );
        }
    }
    let m = material(&spec)?;
    let rules = process_rules(&spec, &m)?;
    let grids = carrier::thermal_repair::mixed::screen_pitches(
        Pt(size[0] as i32, size[1] as i32),
        r.layers,
        carrier::SCREEN_PITCH_UM,
    );
    Ok(
        json!({"available":true,"size_um":size,"copper_um":rules["copper"],
        "laminate_entry":m["laminate"]["entry"],"nominal_board_um":m["laminate"]["nominal_board_um"], "line_gap_um":[rules["line"],rules["gap"]],
        "min_finished_um":rules["min_finished_um"],"through_um":m["drill_design"]["through_um"],
        "additional_grids_um":grids,"grid_pair_possible":grids.len()>=2}),
    )
}

pub(in crate::hdi) fn query(q: &Value) -> V {
    let r: Request = parse(q)?;
    require(
        r.op == "module_catalog" && r.modules.len() <= 8 && r.process.len() <= 8,
        "select up to eight modules and eight process entries",
    )?;
    require(
        r.parts.len() <= 8
            && r.parts.iter().all(|n| !n.is_empty() && n.len() <= 64)
            && r.parts.iter().collect::<Set<_>>().len() == r.parts.len(),
        "select up to eight distinct part numbers",
    )?;
    if r.modules.is_empty() && r.process.is_empty() && !r.guide && !r.layout && r.parts.is_empty() {
        return Ok(json!({
            "versions":hierarchy::versions()?,
            "parts":"parts:[mpn,...] returns up to 8 physical candidates, pins and bypass requirements",
            "layout":"layout=true for edge banks, connectors, board thickness and labels",
            "guide":"guide=true for component search, electrical targets and review edits",
            "read":"module_catalog with modules:{id:version,...} (exact or ^x.y.z, up to 8)",
            "process":"optional list of {layers,size_mm,copper_um?,laminate_entry?}, up to 8. Unplaced mixed capture profiles and thermal grid eligibility only.",
            "create":{"op":"hardware_project","brief":{"op":"hardware_brief","stage":"review",
                "layers":"2, 4, 6 or 8","size_mm":"optional fixed [width,height] mm, 12..200 each. Omit for automatic rectangular search",
                "sizing":"without size_mm only. Optional {min_mm:[w,h],max_mm:[w,h],trials:1..8,compact:bool}. Unspecified limits use the search domain, default 5 trials under one budget","copper_um":"optional array per layer",
                "instances":"2..512 rows, <=16 modules. {id,module,requires,bind,params?,mux?} or {id,mpn,bind,roles?,bypass?,mux?}"},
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
        if let Some(rule) = def["params"].get("adc_choice") {
            row["options"]["adc_choice"] = analog::options(&rule["choices"])?;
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
    let mut out = json!({});
    if !r.parts.is_empty() {
        out["parts"] = physical::part_catalog(&r.parts)?;
        out["part_scope"] = json!(
            "Standalone module_assembly package screening only. Pins [pad,name,role]. On each bypass capacitor set bypass to <instance>.<power pad>. Missing pins, models, connectivity, board DRC and production unverified."
        );
    }
    if r.layout {
        out["layout"] = layout::catalog()?;
    }
    if r.guide {
        out["guide"] = json!({
            "swd":"For new designs prefer 1x4 SWD. Use spi_host@2.0.0 or the independent swd@2.0.0 module without an NRST binding. Read constraints.swd for pin order. VTREF senses the target logic rail only. Optional separate probe on NRST. Keep existing module locks.",
            "component":{
                "inspect":{"topic":"component","query":{"op":"search","brief":true,
                    "category":"resistor or capacitor","package":"optional exact package",
                    "where":[{"key":"r_ohm or nominal","unit":"Ohm or F","eq":"number or use min/max"}],
                    "limit":"1..100"}},
                "scope":"Use r_ohm with Ohm for resistors, nominal with F for capacitors. Check truncated. For revision and evidence use op=inspect, mpn, detail=true. Search does not guarantee a usable model.",
                "instance":"{id,mpn,bind:{pad_number:net}} for a discrete device. Check both pin and package data."
            },
            "electrical":{
                "scope":"Optional hardware_project.brief.electrical for module_assembly. Declare source and loads on distinct exposed nets. Verify actual source, load and board parasitics separately.",
                "signal":{"input":"net","bias_v":"number","source_ohm":">0","tolerance":"nominal | corners | interval",
                    "outputs":{"net":{"load_ohm":">0","dc_v":"[min,max]",
                      "ac":"optional [{hz,gain_db:[min,max]}] increasing positive Hz, <=16 distinct frequencies"}}},
                "rail_load_ma":"optional {regulated_net:nonnegative_number} for exposed regulator outputs"
            },
            "edit":{
                "open":"review_open with package=hardware_project request",
                "preview":{"op":"review_move","preview":true,"step":{"from":"revision","changes":"1..16 operations","keep_placement":"optional bool",
                    "release_placement":"optional 1..32 surviving refs only with keep_placement=true"}},
                "changes":["set id,param,value (mpn for a discrete part)","bind id,port,net","mux id,unit,group","add instance","remove id","constrain electrical,access,layout,layers,copper_um,laminate_entry,size_mm or sizing (changed fields only, sizing:{} frees a fixed size)"],
                "commit":"review_move with same step and expected=candidate revision. Inspect candidate.failure on rejection. review_undo with revision or review_replay with package,moves,expected."
            }
        });
    }
    if !r.modules.is_empty() {
        out["modules"] = items;
        out["bind"] = json!(
            "port -> net name, vector -> list of distinct net names. Parameters use declared defaults if omitted."
        );
    }
    if !r.process.is_empty() {
        out["process"] = json!(
            r.process
                .iter()
                .map(|item| preflight(item)
                    .unwrap_or_else(|error| json!({"available":false,"error":error})))
                .collect::<Vec<_>>()
        );
        out["scope"] = json!(
            "mixed_capture only, in request order. Stock and grid eligibility before layout. Routing, temperature and vendor acceptance UNKNOWN."
        );
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn preflight_uses_the_assembly_sources_and_marks_missing_parts() {
        let q =
            json!({"op":"module_catalog","parts":["CRCW08053K40FKEA","TLV9002IDR","MissingRef"]});
        let r = query(&q).unwrap();
        assert_eq!(r["parts"][0]["indexed"]["layout"], "conditional", "{r}");
        assert_eq!(r["parts"][0]["height_um"], 600);
        assert_eq!(r["parts"][1]["bypass"][0]["pin"], "VDD");
        assert_eq!(r["parts"][1]["pins"][7][0], 8);
        assert_eq!(r["parts"][2]["available"], false);
        assert!(query(&json!({"op":"module_catalog","parts":["A","A"]})).is_err());
    }

    #[test]
    fn guide_is_optional_and_can_be_combined_with_selected_ports() {
        let index = query(&json!({"op":"module_catalog"})).unwrap();
        assert!(index["guide"].is_string());
        let base = json!({"op":"module_catalog","modules":{"header":"1.0.0"}});
        let mut brief = base.clone();
        brief["guide"] = json!(true);
        let mut with = query(&brief).unwrap();
        let help = with.as_object_mut().unwrap().remove("guide").unwrap();
        assert_eq!(help["component"]["inspect"]["topic"], "component");
        assert_eq!(help["edit"]["preview"]["op"], "review_move");
        assert!(help["electrical"]["signal"]["outputs"].is_object());
        assert_eq!(query(&base).unwrap(), with);
        brief["guide"] = json!("false");
        assert!(query(&brief).is_err());
    }

    #[test]
    fn process_before_layout_and_choice_evidence() {
        let q = json!({"op":"module_catalog","modules":{"sar_pair":"1.1.0"},"process":[
            {"size_mm":[86,56],"layers":4},
            {"size_mm":[84,54],"layers":4,"copper_um":[35,35,35,35]},
            {"size_mm":[88,52],"layers":2,"copper_um":[70,70]},
            {"size_mm":[84,54],"layers":2,"copper_um":[35,70]},
            {"size_mm":[84,54],"layers":2,"copper_um":[35,35,35,35]},
            {"size_mm":[84,54],"layers":4,"laminate_entry":35},
            {"size_mm":[84,54],"layers":4,"copper_um":[35,35,35,35],"laminate_entry":9999},
            {"size_mm":[11,55],"layers":2}
        ]});
        let v = query(&q).unwrap();
        let rows = &v["process"];
        assert_eq!(rows[0]["grid_pair_possible"], false);
        // Preserve both reference grids and include the finer exact divisor
        // (336 x 216 x 4 = 290304 cells), which fits the existing cap.
        assert_eq!(rows[1]["additional_grids_um"], json!([300, 400, 250]));
        assert_eq!(rows[2]["line_gap_um"], json!([180, 180]));
        for i in 3..8 {
            assert_eq!(rows[i]["available"], false);
            assert!(rows[i]["error"].is_string());
        }
        let choices = &v["modules"]["sar_pair"]["options"]["adc_choice"];
        for opt in choices.as_object().unwrap().values() {
            assert!(opt["source"].is_string() && opt["pin_map"].is_object());
            assert!(opt["spi"]["valid_edges"].is_array());
        }
        assert_eq!(choices["AD7476ABRMZ"]["pads"], 8);
        assert_eq!(choices["ADS7866IDBVR"]["spi"]["cpha"], 1);
    }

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
