//! Machine-readable schema self-discovery and multi-field input diagnostics for AI callers.
//! Read-only metadata only; never relaxes electrical, thermal, DRC, or seal checks.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    #[serde(default)]
    target: Option<String>,
}

/// Validate required and allowed top-level object keys in one pass, returning every
/// missing and unexpected field together instead of stopping at the first serde error.
pub(in crate::hdi) fn check_fields(
    q: &Value,
    target: &str,
    required: &[&str],
    allowed: &[&str],
) -> Res<()> {
    let obj = q
        .as_object()
        .ok_or_else(|| format!("E_HDI_INPUT {target}: expected JSON object"))?;
    let missing: Vec<&str> = required
        .iter()
        .copied()
        .filter(|k| obj.get(*k).is_none_or(Value::is_null))
        .collect();
    let unknown: Vec<&str> = obj
        .keys()
        .map(String::as_str)
        .filter(|k| !allowed.contains(k))
        .collect();
    if missing.is_empty() && unknown.is_empty() {
        return Ok(());
    }
    let mut parts = vec![];
    if !missing.is_empty() {
        parts.push(format!("missing required fields [{}]", missing.join(", ")));
    }
    if !unknown.is_empty() {
        parts.push(format!("unknown fields [{}]", unknown.join(", ")));
    }
    Err(format!(
        "E_HDI_INPUT {target}: {}; inspect contract with {{\"op\":\"schema\",\"target\":\"{target}\"}}",
        parts.join("; ")
    ))
}

const TARGETS: &[(&str, &str)] = &[
    (
        "hardware_project",
        "One-shot autonomous placement, routing, schematic, assembly SVG, and CAM package",
    ),
    (
        "hardware_brief",
        "Declarative hardware intent (instances, layers, size_mm/sizing, layout, electrical, access)",
    ),
    (
        "module_catalog",
        "Discover sealed module versions, discrete parts, layout banks, and mixed_capture stock grids",
    ),
    (
        "phase_bridge",
        "Offline 6-layer 3-phase inverter reference screen (15..32V, <=6A RMS, 6x 3.3V PWM)",
    ),
    (
        "certified_catalog",
        "List and .sha256-verify commercial parts in library/certified/devices and library/third_party_kicad/devices",
    ),
    (
        "commercial_export",
        "Run fab_release (Gerber+BOM+CPL), lossless KiCad 8 export (+ live kicad-cli DRC), silk/copper CAM, and L4 electrical audit",
    ),
    (
        "import_local_part",
        "Validate and seal a single user-supplied .kicad_mod/.kicad_sym or LibrePCB .lp part into a workspace provisional overlay",
    ),
    (
        "certified_device",
        "Datasheet-verified commercial device card tier (library/certified/devices + .sha256, zero provisional taint)",
    ),
    (
        "third_party_kicad",
        "License-isolated KiCad official library conversion tier (library/third_party_kicad/devices, CC-BY-SA-4.0 + KiCad Library Exception)",
    ),
    (
        "provisional_device",
        "Workspace-scoped external device card overlay (AIEDA_PROVISIONAL_DIR + .sha256, taints receipt)",
    ),
    (
        "review_open",
        "Open an existing hardware_project package into an interactive review session",
    ),
    (
        "review_move",
        "Apply preview/commit atomic changes to an opened review package",
    ),
    (
        "project_read",
        "Read selected parts, nets, or artifact summaries from the latest in-memory hardware_project",
    ),
    (
        "layout",
        "Board-edge connector banks, mating hardware, labels, and alignment weights for hardware_brief.layout",
    ),
];

fn detail(target: &str) -> Option<Value> {
    let body = match target {
        "hardware_project" => json!({
            "op": "hardware_project",
            "required_fields": {
                "op": "\"hardware_project\"",
                "brief": "object (hardware_brief with stage=\"review\")",
                "common": {
                    "ambient_c": "[min_c, max_c]",
                    "outline": "\"rect\"",
                    "solder_mask": "\"both\"",
                    "finish": "\"ENIG\"",
                    "max_temperature_rise_c": "number > 0",
                    "minimum_trace_gap_mm": "[line_mm, gap_mm]",
                    "min_finished_via_mm": "number > 0",
                    "dc_path_drop_fraction_max": "number in (0, 1)",
                    "interface": "nonempty string",
                    "manufacture": "nonempty string",
                    "budget": {"time_s": ">0", "rss_mib": ">0", "logical_cpus": ">0", "manual_edits": 0}
                }
            },
            "optional_fields": {
                "books": "string[] (<=16)",
                "detail": "bool (default false; keep false for concise receipts)",
                "diagnostic": "object (compact failure diagnostic view)"
            },
            "capability_envelope": {
                "layers": [2, 4, 6, 8],
                "size_mm": [12, 200],
                "instances": "2..512 total, <=16 modules",
                "engines": ["module_assembly", "mixed_capture", "analog_capture", "mcu_brief", "can485_design", "usb_uart", "buck_layout", "bga_controller", "ddr_controller", "phase_bridge", "ether_controller"],
                "outputs": ["receipt.json", "design.json", "source.json", "review.json", "schematic.json", "assembly.svg", "cam/BOM.csv", "cam/placement.csv", "cam/Silk1.gbr", "cam/*.gbr", "cam/manifest.json"]
            },
            "minimal_example": {
                "op": "hardware_project",
                "brief": {
                    "op": "hardware_brief",
                    "stage": "review",
                    "layers": 2,
                    "sizing": {"min_mm": [30, 20], "max_mm": [60, 40], "trials": 3},
                    "instances": [
                        {"id": "j1", "mpn": "TSW-104-07-G-S", "bind": {"1": "VCC", "2": "GND", "3": "SIG_A", "4": "SIG_B"}, "roles": {"1": "source(3.3V)", "2": "ground"}},
                        {"id": "r1", "mpn": "CRCW08053K40FKEA", "bind": {"1": "SIG_A", "2": "SIG_B"}}
                    ]
                },
                "common": {
                    "ambient_c": [0, 45],
                    "outline": "rect",
                    "solder_mask": "both",
                    "finish": "ENIG",
                    "max_temperature_rise_c": 30,
                    "minimum_trace_gap_mm": [0.15, 0.15],
                    "min_finished_via_mm": 0.25,
                    "dc_path_drop_fraction_max": 0.05,
                    "interface": "header",
                    "manufacture": "standard-2L",
                    "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
                }
            }
        }),
        "hardware_brief" => json!({
            "op": "hardware_brief",
            "required_fields": {
                "op": "\"hardware_brief\"",
                "stage": "\"compile\" | \"review\"",
                "layers": "2 | 4 | 6 | 8",
                "instances": "array of {id,module,requires,bind,params?,mux?} or {id,mpn,bind,roles?,bypass?,mux?}"
            },
            "optional_fields": {
                "size_mm": "[width_mm, height_mm] in 12..=200 (omit to enable automatic sizing)",
                "sizing": "{\"min_mm\"?:[w,h],\"max_mm\"?:[w,h],\"trials\"?:1..8,\"compact\"?:bool} (only when size_mm omitted; compact=true shrinks board density target from 9mm2/pin to 2.5mm2/pin)",
                "copper_um": "number[] matching layers (e.g. [70, 70, 70, 70] for 4L 2oz)",
                "laminate_entry": "integer catalog laminate entry (use 4160 for standard 1.60 mm 4-layer 3313 controlled-impedance stackup, or 8160 for 1.60 mm 8-layer PCI-SIG CEM stackup)",
                "layout": "object (see target=\"layout\" or module_catalog layout:true)",
                "electrical": "object (signal/rail_load_ma screens for module_assembly)",
                "access": "object (test-probe / fixture access requirements)",
                "coupled": "array (coupled differential pairs)"
            },
            "capability_envelope": {
                "layers": [2, 4, 6, 8],
                "size_mm": [12, 200],
                "leaf_parts": "Accepts both sealed catalog parts and verified workspace provisional cards via AIEDA_PROVISIONAL_DIR (up to 512 instances)"
            }
        }),
        "module_catalog" => json!({
            "op": "module_catalog",
            "required_fields": {"op": "\"module_catalog\""},
            "optional_fields": {
                "modules": "map<module_id, semver_req> (<=8)",
                "parts": "string[] of MPNs (<=8, includes provisional cards when AIEDA_PROVISIONAL_DIR is set)",
                "process": "array of {layers,size_mm,copper_um?,laminate_entry?} (<=8)",
                "layout": "bool",
                "guide": "bool"
            },
            "minimal_example": {"op": "module_catalog", "parts": ["CRCW08053K40FKEA"], "layout": true}
        }),
        "phase_bridge" => json!({
            "op": "phase_bridge",
            "required_fields": {
                "op": "\"phase_bridge\"",
                "stage": "\"netlist\" | \"place\" | \"route\"",
                "size_mm": "[width_mm, height_mm] in 40..=200",
                "layers": "6 (fixed)",
                "vin_v": "[min_v, max_v] within 15..=32 V",
                "phase_rms_a": "number in (0, 6] A",
                "pwm_hz": "integer in 5000..=50000 Hz",
                "pwm_v": "3.3 V (fixed)",
                "pwm_inputs": "6 (fixed)",
                "range_a": "number >= phase_rms_a * sqrt(2) and < trip_a",
                "error_a": "number in (0, range_a)",
                "trip_a": "number in (range_a, 15]",
                "shutdown_us": "number in (0, 10]",
                "ambient_c": "[min_c, max_c] with min_c >= -30 and max_c + max_rise_k <= 85",
                "max_rise_k": "number > 0"
            },
            "optional_fields": {
                "policy": "\"initial\" | \"search\"",
                "external_dead_ns": "number in 0..=5000 (default 1000)",
                "duty_max": "number in 0.05..=0.99 (default 0.90)",
                "delay_logic": "bool (default false)",
                "detail": "bool (default false)"
            },
            "capability_envelope": {
                "layers": 6,
                "vin_v": [15.0, 32.0],
                "phase_rms_a_max": 6.0,
                "trip_a_max": 15.0,
                "pwm_inputs": 6,
                "pwm_v": 3.3,
                "note": "For >32V or >6A RMS (e.g. 48V 10A discrete half-bridge), use hardware_project (module_assembly) with verified provisional or catalog parts instead of phase_bridge."
            },
            "minimal_example": {
                "op": "phase_bridge",
                "stage": "netlist",
                "size_mm": [80, 60],
                "layers": 6,
                "vin_v": [18, 28],
                "phase_rms_a": 5.0,
                "pwm_hz": 20000,
                "pwm_v": 3.3,
                "pwm_inputs": 6,
                "range_a": 8.0,
                "error_a": 0.25,
                "trip_a": 12.0,
                "shutdown_us": 2.0,
                "ambient_c": [0, 50],
                "max_rise_k": 30.0
            }
        }),
        "certified_catalog" => json!({
            "op": "certified_catalog",
            "required_fields": {"op": "\"certified_catalog\""},
            "optional_fields": {
                "filter": "substring filter across MPN, manufacturer, and package",
                "package": "substring filter on package name",
                "tier": "\"verified\" | \"third_party_kicad\"",
                "limit": "integer 1..=512 (default 200)"
            },
            "minimal_example": {"op": "certified_catalog", "filter": "STM32"}
        }),
        "commercial_export" => json!({
            "op": "commercial_export",
            "required_fields": {"op": "\"commercial_export\"", "package": "path to hardware_project directory containing design.json"},
            "optional_fields": {
                "name": "output project stem",
                "l4_conditions": "object with ambient_max_c, rail_voltages_v, rail_currents_ma",
                "skip_fab": "bool",
                "skip_kicad": "bool",
                "skip_lceda": "bool",
                "skip_silk": "bool",
                "skip_l4": "bool"
            },
            "minimal_example": {"op": "commercial_export", "package": "build/stm32-industrial-can-rs485-usbc-4L"}
        }),
        "import_local_part" => json!({
            "op": "import_local_part",
            "required_fields": {
                "op": "\"import_local_part\"",
                "mpn": "part MPN",
                "manufacturer": "manufacturer name",
                "workspace_dir": "destination AIEDA_PROVISIONAL_DIR folder"
            },
            "optional_fields": {
                "kicad_mod_path": "path to .kicad_mod footprint file",
                "kicad_sym_path": "optional path to .kicad_sym symbol file",
                "symbol_name": "optional symbol name inside .kicad_sym",
                "librepcb_pkg_path": "alternative path to LibrePCB package.lp (mutually exclusive with kicad_mod_path)"
            },
            "minimal_example": {"op": "import_local_part", "mpn": "MY-PART", "manufacturer": "Vendor", "workspace_dir": "build/prov", "kicad_mod_path": "part.kicad_mod"}
        }),
        "certified_device" => json!({
            "schema": "CertifiedDevice/1",
            "location": "library/certified/devices/<MPN>.json + <MPN>.sha256",
            "integrity": "Requires library_tier=\"verified\", non-provisional, body_um/height_um, verification.{datasheet_url(https://),package_source,pinout_verified:true,dimensions_verified:true,verified_pin_count==pins.len(),license(non-CC-BY-SA)}, and matching .sha256 sidecar.",
            "receipt_behavior": "Zero provisional taint; records library_tier=\"verified\" and verified_parts metadata in design.json and receipt.json."
        }),
        "third_party_kicad" => json!({
            "schema": "ThirdPartyKiCadDevice/1",
            "location": "library/third_party_kicad/devices/<MPN>.json + <MPN>.sha256",
            "license_isolation": "Strictly isolated from core/certified library; requires library_tier=\"third_party_kicad\", license containing CC-BY-SA-4.0 and KiCad Library Exception, non-empty attribution, and matching .sha256 sidecar."
        }),
        "provisional_device" => json!({
            "schema": "ProvisionalDevice/1",
            "activation": {
                "env": "AIEDA_PROVISIONAL_DIR=<path to workspace folder containing <MPN>.json and <MPN>.sha256>",
                "precedence": "Sealed core library always takes precedence; provisional cards can NEVER shadow or override core parts.",
                "integrity": "Each <MPN>.json MUST have a matching <MPN>.sha256 file and \"provisional\": true.",
                "receipt_tainting": "Any design using >=1 provisional card sets library_tier=\"provisional\", records provisional_parts digests/sources in design.json and receipt.json, appends \"provisional_device_unqualified\" to evidence_gaps, and enforces qualified=false, production=false."
            },
            "required_fields": {
                "format": "1",
                "provisional": "true",
                "mpn": "string (matches filename <MPN>.json, <=40 ASCII chars)",
                "manufacturer": "nonempty string",
                "revision": "nonempty string",
                "package": "identifier (e.g. PG_TDSON_8, WSON10, SOIC8, C1206)",
                "geometry": "Pattern::parse string: dual(...), soic(...), qfn(...), sot(...), chip(...), header(...), or lands(x y w h, ...)",
                "body_um": "[width_um, height_um] integers in 200..=100000",
                "height_um": "integer in 100..=50000",
                "pins": "[{\"number\":1..N,\"name\":ident,\"role\":\"power_in|ground_in|input|output|io|passive|gpio|nc|cap_out|source(3.3V)\"}]",
                "constraints": "{\"bypass\":[{\"pin\":\"VDD\",\"return\":\"GND\",\"value\":\"100nF\",\"center_um\":8000,\"trace_um\":15000}],\"tie\":[]}",
                "sources": "nonempty string[] (datasheet URL / OpenHardwareAtlas URI)"
            },
            "optional_fields": {
                "supply_mv": "[min_mv, max_mv] (REQUIRED if any pin has role=\"power_in\"; max 60000 mV)",
                "parameters": "object (e.g. {\"value\":\"10mR\"} or {\"type\":\"connector\",\"style\":\"smd_jst|power_pad|tag_connect|edge_finger|shielded_io\"} for SMD/pad/edge external ports)",
                "functions": "map<pin_name, description>"
            },
            "minimal_example": {
                "format": 1,
                "provisional": true,
                "mpn": "DEMO-FET-100V",
                "manufacturer": "ExampleSemi",
                "revision": "provisional-1",
                "package": "TDSON8",
                "geometry": "lands(-2000 1900 1000 700, -2000 630 1000 700, -2000 -630 1000 700, -2000 -1900 1000 700, 1200 0 3200 4200)",
                "body_um": [5150, 6150],
                "height_um": 1100,
                "pins": [
                    {"number": 1, "name": "S1", "role": "passive"},
                    {"number": 2, "name": "S2", "role": "passive"},
                    {"number": 3, "name": "S3", "role": "passive"},
                    {"number": 4, "name": "G", "role": "passive"},
                    {"number": 5, "name": "D", "role": "passive"}
                ],
                "parameters": {"vds_max_v": 100, "rds_on_mohm": 6.0},
                "constraints": {"bypass": [], "tie": []},
                "sources": ["https://example.invalid/datasheet/DEMO-FET-100V.pdf"]
            }
        }),
        "review_open" => json!({
            "op": "review_open",
            "required_fields": {"op": "\"review_open\"", "package": "hardware_project request object"},
            "optional_fields": {"detail": "bool"}
        }),
        "review_move" => json!({
            "op": "review_move",
            "required_fields": {
                "op": "\"review_move\"",
                "step": {"from": "current revision sha256", "changes": "1..16 atomic operations"}
            },
            "optional_fields": {
                "preview": "bool (true before committing)",
                "expected": "candidate revision sha256 (required when preview=false)",
                "step.keep_placement": "bool",
                "step.release_placement": "string[] (1..32 surviving refs, only with keep_placement=true)"
            }
        }),
        "project_read" => json!({
            "op": "project_read",
            "required_fields": {"op": "\"project_read\"", "revision": "string", "receipt_sha256": "string"},
            "optional_fields": {
                "file": "artifact filename (e.g. receipt.json, design.json, cam/BOM.csv)",
                "select": "{\"parts\"?:string[],\"nets\"?:string[],\"files\"?:string[]} (<=8 each)"
            }
        }),
        "layout" => json!({
            "op": "hardware_brief.layout",
            "notes": "Soft geometric & aesthetic constraints consumed by module_assembly; never relaxes DRC, clearance, or electrical checks.",
            "fields": {
                "banks": "[{\"side\":\"north|south|east|west\",\"signals\":[\"NET_A\",...],\"gap_um\"?:int,\"inset_um\"?:int,\"reverse\"?:bool,\"compact\"?:bool,\"bottom\"?:bool}]",
                "connectors": "map<signal_net, connector_mpn> (paired with connector_sha256)",
                "near_um": "map<signal_net, max_distance_um> (for nets with 2..=8 pins)",
                "row_weight": "integer >=0 (collinear passive/row alignment weight, e.g. 32..64)",
                "repeat_weight": "integer >=0 (repeated channel alignment weight, e.g. 48..80)",
                "labels": "map<signal_net, string> silkscreen legend overrides",
                "pinout": "array of string[] signal-net groups for top silkscreen pinout tables",
                "mounting_holes": "{\"diameter_um\":1000..=8000 (even),\"inset_um\"?:1500..=25000,\"positions_um\"?:[[x,y],...]} (auto 4 corners when positions_um omitted)",
                "auto_bottom": "bool (auto-place eligible <=3.5mm 2-pin SMD passives on bottom layer)",
                "bottom_parts": "string[] explicit non-connector SMD instance IDs to place on bottom layer",
                "planes": "map<inner_layer, net> explicit full inner plane overrides (e.g. {\"2\":\"GND\",\"5\":\"GND\",\"7\":\"V33\"})",
                "power_zones": "[{\"layer\":2..7,\"net\":\"V33\",\"rect_mm\":[x0,y0,x1,y1]}] split copper power islands on non-plane inner layers",
                "rail_widths_um": "map<net, even_um_150_to_3000> custom trace widths for high-current rails",
                "zones": "[{\"rect_mm\":[x0,y0,x1,y1],\"parts\":[\"U1\",...],\"rotations\"?:[0|90|180|270]}] functional placement windows & uniform orientations",
                "cutouts_mm": "[[x0,y0,x1,y1],...] milled board cutouts enforced as dual-face no_body, non-plane copper exclusions, and inner-plane %LPC*% clearances",
                "outline_mm": "[[x,y],...] closed stepped board outline polygon (4..=64 vertices) plotted to Outline.gbr and assembly SVGs",
                "diff_pairs": "[{\"nets\":[\"P\",\"N\"],\"target_ohm\":85|90|100,\"width_um\"?:even,\"gap_um\"?:even,\"max_skew_um\"?:int,\"group\"?:str,\"group_skew_um\"?:int}] coupled differential-pair routing, DRC-checked orthogonal meander length matching, and 2D Laplace impedance audit"
            },
            "live_catalog_query": {"op": "module_catalog", "layout": true}
        }),
        _ => return None,
    };
    Some(json!({
        "schema": "SchemaDetail/1",
        "target": target,
        "contract": body
    }))
}

pub(in crate::hdi) fn query(q: &Value) -> V {
    let req: Request = parse(q)?;
    require(req.op == "schema", "expected op=schema")?;
    let target = req.target.as_deref().map(str::trim).unwrap_or("");
    if target.is_empty() {
        return Ok(json!({
            "schema": "SchemaIndex/1",
            "usage": "Query {\"op\":\"schema\",\"target\":\"<name>\"} for required/optional fields, capability limits, and a minimal JSON example.",
            "targets": TARGETS.iter().map(|(k, d)| json!({"target": k, "summary": d})).collect::<Vec<_>>()
        }));
    }
    detail(target).ok_or_else(|| {
        let names = TARGETS
            .iter()
            .map(|(k, _)| *k)
            .collect::<Vec<_>>()
            .join(", ");
        format!("E_HDI_INPUT unknown schema target '{target}'; available: {names}")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn schema_index_and_targets_are_complete() {
        let index = query(&json!({"op": "schema"})).unwrap();
        assert_eq!(index["schema"], "SchemaIndex/1");
        let rows = index["targets"].as_array().unwrap();
        assert!(rows.len() >= 8);
        for row in rows {
            let name = row["target"].as_str().unwrap();
            let one = query(&json!({"op": "schema", "target": name})).unwrap();
            assert_eq!(one["schema"], "SchemaDetail/1");
            assert_eq!(one["target"], name);
        }
        let err = query(&json!({"op": "schema", "target": "nonexistent"})).unwrap_err();
        assert!(err.starts_with("E_HDI_INPUT"), "{err}");
        assert!(err.contains("phase_bridge"), "{err}");
    }

    #[test]
    fn check_fields_reports_all_missing_and_unknown_in_one_turn() {
        let err = check_fields(
            &json!({"op": "phase_bridge", "bogus_a": 1, "bogus_b": 2}),
            "phase_bridge",
            &["op", "stage", "vin_v", "phase_rms_a"],
            &["op", "stage", "vin_v", "phase_rms_a", "detail"],
        )
        .unwrap_err();
        assert!(err.starts_with("E_HDI_INPUT"), "{err}");
        assert!(err.contains("stage"), "{err}");
        assert!(err.contains("vin_v"), "{err}");
        assert!(err.contains("phase_rms_a"), "{err}");
        assert!(err.contains("bogus_a"), "{err}");
        assert!(err.contains("bogus_b"), "{err}");
        assert!(err.contains("\"op\":\"schema\""), "{err}");
    }

    #[test]
    fn phase_bridge_reports_all_missing_fields_and_all_envelope_violations() {
        let missing = query_hdi(&json!({"op": "phase_bridge", "stage": "netlist"})).unwrap_err();
        assert!(missing.starts_with("E_HDI_INPUT"), "{missing}");
        assert!(missing.contains("vin_v"), "{missing}");
        assert!(missing.contains("phase_rms_a"), "{missing}");
        assert!(missing.contains("pwm_hz"), "{missing}");

        let envelope = query_hdi(&json!({
            "op": "phase_bridge",
            "stage": "netlist",
            "size_mm": [80, 60],
            "layers": 4,
            "vin_v": [36.0, 60.0],
            "phase_rms_a": 10.0,
            "pwm_hz": 20000,
            "pwm_v": 3.3,
            "pwm_inputs": 6,
            "range_a": 20.0,
            "error_a": 0.5,
            "trip_a": 25.0,
            "shutdown_us": 2.0,
            "ambient_c": [0, 45],
            "max_rise_k": 30.0
        }))
        .unwrap_err();
        assert!(envelope.contains("layers=4"), "{envelope}");
        assert!(envelope.contains("DC envelope"), "{envelope}");
        assert!(envelope.contains("rating or sense target"), "{envelope}");
    }

    #[test]
    fn provisional_device_overlay_enforces_precedence_digests_and_receipt_tainting() {
        struct EnvGuard {
            prev: Option<std::ffi::OsString>,
            dir: std::path::PathBuf,
        }
        impl Drop for EnvGuard {
            fn drop(&mut self) {
                unsafe {
                    match &self.prev {
                        Some(v) => std::env::set_var("AIEDA_PROVISIONAL_DIR", v),
                        None => std::env::remove_var("AIEDA_PROVISIONAL_DIR"),
                    }
                }
                let _ = fs::remove_dir_all(&self.dir);
            }
        }
        let dir = std::env::temp_dir().join(format!(
            "aieda-provisional-test-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let prev = std::env::var_os("AIEDA_PROVISIONAL_DIR");
        let _guard = EnvGuard {
            prev,
            dir: dir.clone(),
        };
        unsafe {
            std::env::set_var("AIEDA_PROVISIONAL_DIR", &dir);
        }

        // 1. Sealed core library always wins — provisional dir can never shadow a core part.
        let fake_core = json!({"format": 1, "provisional": true, "mpn": "CRCW08053K40FKEA"}).to_string();
        fs::write(dir.join("CRCW08053K40FKEA.json"), &fake_core).unwrap();
        fs::write(dir.join("CRCW08053K40FKEA.sha256"), format!("{}\n", hash(&fake_core))).unwrap();
        let core = crate::catalog::load("CRCW08053K40FKEA", false).unwrap();
        assert!(!core.provisional);

        // 2. Provisional card missing .sha256 or wrong digest is rejected.
        let mpn = "PROV-FET-100V";
        let card = json!({
            "format": 1,
            "provisional": true,
            "mpn": mpn,
            "manufacturer": "TestSemi",
            "revision": "provisional-1",
            "package": "TDSON8",
            "geometry": "lands(-2000 1800 900 600, -2000 600 900 600, -2000 -600 900 600, -2000 -1800 900 600, 1200 0 2800 3800)",
            "body_um": [5150, 6150],
            "height_um": 1100,
            "pins": [
                {"number": 1, "name": "S1", "role": "passive"},
                {"number": 2, "name": "S2", "role": "passive"},
                {"number": 3, "name": "S3", "role": "passive"},
                {"number": 4, "name": "G", "role": "passive"},
                {"number": 5, "name": "D", "role": "passive"}
            ],
            "parameters": {"vds_max_v": 100, "rds_on_mohm": 6.0},
            "constraints": {"bypass": [], "tie": []},
            "sources": ["openhardwareatlas://test/halfbridge#Q1"]
        })
        .to_string();
        fs::write(dir.join(format!("{mpn}.json")), &card).unwrap();
        let no_sum = crate::catalog::load(mpn, false).unwrap_err();
        assert!(no_sum.starts_with("E_DIGEST"), "{no_sum}");

        fs::write(dir.join(format!("{mpn}.sha256")), "0".repeat(64)).unwrap();
        let bad_sum = crate::catalog::load(mpn, false).unwrap_err();
        assert!(bad_sum.starts_with("E_DIGEST"), "{bad_sum}");

        // 3. Sealed sidecar enables module_catalog preflight & full hardware_project with receipt tainting.
        fs::write(dir.join(format!("{mpn}.sha256")), format!("{}\n", hash(&card))).unwrap();
        let cat = query_hdi(&json!({"op": "module_catalog", "parts": [mpn]})).unwrap();
        assert_eq!(cat["parts"][0]["available"], true, "{cat}");
        assert_eq!(cat["parts"][0]["provisional"], true, "{cat}");
        assert_eq!(cat["parts"][0]["library_tier"], "provisional", "{cat}");

        let project = query_hdi(&json!({
            "op": "hardware_project",
            "detail": true,
            "brief": {
                "op": "hardware_brief",
                "stage": "review",
                "layers": 2,
                "size_mm": [36, 26],
                "instances": [
                    {
                        "id": "j1",
                        "mpn": "TSW-104-07-G-S",
                        "bind": {"1": "BUS48", "2": "GND", "3": "GATE_H", "4": "GATE_L"},
                        "roles": {"1": "source(48V)", "2": "ground"}
                    },
                    {
                        "id": "qh",
                        "mpn": mpn,
                        "bind": {"S1": "PHASE_U", "S2": "PHASE_U", "S3": "PHASE_U", "G": "GATE_H", "D": "BUS48"}
                    },
                    {
                        "id": "ql",
                        "mpn": mpn,
                        "bind": {"S1": "GND", "S2": "GND", "S3": "GND", "G": "GATE_L", "D": "PHASE_U"}
                    },
                    {
                        "id": "rh",
                        "mpn": "CRCW080510K0FKEA",
                        "bind": {"1": "GATE_H", "2": "PHASE_U"}
                    },
                    {
                        "id": "rl",
                        "mpn": "CRCW080510K0FKEA",
                        "bind": {"1": "GATE_L", "2": "GND"}
                    }
                ]
            },
            "common": {
                "ambient_c": [0, 45],
                "outline": "rect",
                "solder_mask": "both",
                "finish": "ENIG",
                "max_temperature_rise_c": 30,
                "minimum_trace_gap_mm": [0.15, 0.15],
                "min_finished_via_mm": 0.25,
                "dc_path_drop_fraction_max": 0.05,
                "interface": "half_bridge_test",
                "manufacture": "2L-provisional",
                "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
            }
        }))
        .unwrap();
        assert_eq!(project["ok"], true, "{project}");
        assert_eq!(project["library_tier"], "provisional", "{project}");
        assert_eq!(project["provisional_parts"], json!([mpn]), "{project}");
        assert_eq!(project["qualified"], false);
        assert_eq!(project["production"], false);
        assert!(project["evidence_gaps"]
            .as_array()
            .unwrap()
            .contains(&json!("provisional_device_unqualified")));
        assert_eq!(project["receipt"]["library_tier"], "provisional");
        assert!(project["receipt"]["provisional_parts"][mpn]["sha256"].is_string());

        // 4. SMD commercial connectors (JST-GH 1.25mm + high-current solder pads) work without
        //    through-hole pin headers, participate in layout.banks, and shrink via sizing.compact.
        let pwr_pad = "SMD-PWR-LUG3";
        let pwr_doc = json!({
            "format": 1,
            "provisional": true,
            "mpn": pwr_pad,
            "manufacturer": "CommercialLug",
            "revision": "provisional-1",
            "package": "PWR_PAD_3",
            "geometry": "lands(-4500 0 3200 3200, 0 0 3200 3200, 4500 0 3200 3200)",
            "body_um": [12600, 3600],
            "height_um": 300,
            "pins": [
                {"number": 1, "name": "P1", "role": "passive"},
                {"number": 2, "name": "P2", "role": "passive"},
                {"number": 3, "name": "P3", "role": "passive"}
            ],
            "parameters": {"type": "connector", "style": "power_pad"},
            "constraints": {"bypass": [], "tie": []},
            "sources": ["https://example.invalid/power-lug-3p"]
        })
        .to_string();
        fs::write(dir.join(format!("{pwr_pad}.json")), &pwr_doc).unwrap();
        fs::write(dir.join(format!("{pwr_pad}.sha256")), format!("{}\n", hash(&pwr_doc))).unwrap();

        let jst_gh = "SM04B-GHS-TB";
        let jst_doc = json!({
            "format": 1,
            "provisional": true,
            "mpn": jst_gh,
            "manufacturer": "JST",
            "revision": "provisional-1",
            "package": "JST_GH_4",
            "geometry": "lands(-1875 1600 600 1800, -625 1600 600 1800, 625 1600 600 1800, 1875 1600 600 1800)",
            "body_um": [6250, 4250],
            "height_um": 4050,
            "pins": [
                {"number": 1, "name": "P1", "role": "passive"},
                {"number": 2, "name": "P2", "role": "passive"},
                {"number": 3, "name": "P3", "role": "passive"},
                {"number": 4, "name": "P4", "role": "passive"}
            ],
            "parameters": {"type": "connector", "style": "smd_jst", "pitch_um": 1250},
            "constraints": {"bypass": [], "tie": []},
            "sources": ["https://www.jst.com/products/crimp-style-connectors-wire-to-board-type/gh-connector/"]
        })
        .to_string();
        fs::write(dir.join(format!("{jst_gh}.json")), &jst_doc).unwrap();
        fs::write(dir.join(format!("{jst_gh}.sha256")), format!("{}\n", hash(&jst_doc))).unwrap();

        let compact = query_hdi(&json!({
            "op": "hardware_project",
            "detail": true,
            "brief": {
                "op": "hardware_brief",
                "stage": "review",
                "layers": 2,
                "sizing": {"compact": true, "trials": 4},
                "instances": [
                    {
                        "id": "JPWR",
                        "mpn": pwr_pad,
                        "bind": {"1": "BUS48", "2": "GND", "3": "PHASE_U"},
                        "roles": {"1": "source(48V)", "2": "ground"}
                    },
                    {
                        "id": "JCTRL",
                        "mpn": jst_gh,
                        "bind": {"1": "GATE_H", "2": "GATE_L", "3": "PHASE_U", "4": "GND"}
                    },
                    {
                        "id": "qh",
                        "mpn": mpn,
                        "bind": {"S1": "PHASE_U", "S2": "PHASE_U", "S3": "PHASE_U", "G": "GATE_H", "D": "BUS48"}
                    },
                    {
                        "id": "ql",
                        "mpn": mpn,
                        "bind": {"S1": "GND", "S2": "GND", "S3": "GND", "G": "GATE_L", "D": "PHASE_U"}
                    },
                    {
                        "id": "rh",
                        "mpn": "CRCW080510K0FKEA",
                        "bind": {"1": "GATE_H", "2": "PHASE_U"}
                    },
                    {
                        "id": "rl",
                        "mpn": "CRCW080510K0FKEA",
                        "bind": {"1": "GATE_L", "2": "GND"}
                    }
                ],
                "layout": {
                    "banks": [
                        {"side": "west", "signals": ["BUS48"], "inset_um": 1850},
                        {"side": "east", "signals": ["GATE_H"], "inset_um": 1850}
                    ],
                    "labels": {"BUS48": "48V", "GATE_H": "CTRL"}
                }
            },
            "common": {
                "ambient_c": [0, 45],
                "outline": "rect",
                "solder_mask": "both",
                "finish": "ENIG",
                "max_temperature_rise_c": 30,
                "minimum_trace_gap_mm": [0.15, 0.15],
                "min_finished_via_mm": 0.25,
                "dc_path_drop_fraction_max": 0.05,
                "interface": "smd_jst_gh_and_power_pads",
                "manufacture": "2L-compact-smd",
                "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
            }
        }))
        .unwrap();
        assert_eq!(compact["ok"], true, "{compact}");
        assert_eq!(compact["library_tier"], "provisional");
        assert_eq!(compact["sizing"]["compact"], true, "{compact}");
        let sz = compact["receipt"]["design_spec"]["size_um"]
            .as_array()
            .unwrap();
        let area_mm2 = (sz[0].as_i64().unwrap() * sz[1].as_i64().unwrap()) / 1_000_000;
        assert!(
            area_mm2 <= 500,
            "compact sizing should eliminate bloated board area, got {sz:?} ({area_mm2} mm2)"
        );

        // 5. 6-layer board with 4x M2.5 corner mounting holes + dual-side auto_bottom passives!
        let six_layer = query_hdi(&json!({
            "op": "hardware_project",
            "detail": true,
            "brief": {
                "op": "hardware_brief",
                "stage": "review",
                "layers": 6,
                "size_mm": [32, 28],
                "instances": [
                    {
                        "id": "JPWR",
                        "mpn": pwr_pad,
                        "bind": {"1": "BUS48", "2": "GND", "3": "PHASE_U"},
                        "roles": {"1": "source(48V)", "2": "ground"}
                    },
                    {
                        "id": "JCTRL",
                        "mpn": jst_gh,
                        "bind": {"1": "GATE_H", "2": "GATE_L", "3": "PHASE_U", "4": "GND"}
                    },
                    {
                        "id": "qh",
                        "mpn": mpn,
                        "bind": {"S1": "PHASE_U", "S2": "PHASE_U", "S3": "PHASE_U", "G": "GATE_H", "D": "BUS48"}
                    },
                    {
                        "id": "ql",
                        "mpn": mpn,
                        "bind": {"S1": "GND", "S2": "GND", "S3": "GND", "G": "GATE_L", "D": "PHASE_U"}
                    },
                    {
                        "id": "rh",
                        "mpn": "CRCW080510K0FKEA",
                        "bind": {"1": "GATE_H", "2": "PHASE_U"}
                    },
                    {
                        "id": "rl",
                        "mpn": "CRCW080510K0FKEA",
                        "bind": {"1": "GATE_L", "2": "GND"}
                    }
                ],
                "layout": {
                    "mounting_holes": {"diameter_um": 2700, "inset_um": 3000},
                    "auto_bottom": true,
                    "rail_widths_um": {"BUS48": 600, "PHASE_U": 600},
                    "banks": [
                        {"side": "west", "signals": ["BUS48"], "inset_um": 2100},
                        {"side": "east", "signals": ["GATE_H"], "inset_um": 1850}
                    ],
                    "labels": {"BUS48": "48V", "GATE_H": "CTRL"}
                }
            },
            "common": {
                "ambient_c": [0, 45],
                "outline": "rect",
                "solder_mask": "both",
                "finish": "ENIG",
                "max_temperature_rise_c": 30,
                "minimum_trace_gap_mm": [0.15, 0.15],
                "min_finished_via_mm": 0.25,
                "dc_path_drop_fraction_max": 0.05,
                "interface": "6L-m25-dual-side",
                "manufacture": "6L-2oz-provisional",
                "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
            }
        }))
        .unwrap();
        assert_eq!(six_layer["ok"], true, "{six_layer}");
        assert_eq!(six_layer["receipt"]["design_spec"]["layers"], 6);

        // 6. 8-layer board with dual-face south edge fingers (Top L1 + Bottom L8),
        //    two distinct split power zones on Layer 4 + negative overlap control!
        let eight_req = |overlap: bool| {
            json!({
                "op": "hardware_project",
                "detail": true,
                "brief": {
                    "op": "hardware_brief",
                    "stage": "review",
                    "layers": 8,
                    "size_mm": [36, 30],
                    "instances": [
                        {
                            "id": "J1",
                            "mpn": jst_gh,
                            "bind": {"1": "V33", "2": "GND", "3": "VDD_1V8", "4": "SIG"},
                            "roles": {"1": "source(3.3V)", "2": "ground", "3": "source(1.8V)"}
                        },
                        {
                            "id": "J1_BOT",
                            "mpn": jst_gh,
                            "bind": {"1": "V33", "2": "GND", "3": "VDD_1V8", "4": "SIG_B"}
                        },
                        {
                            "id": "r1",
                            "mpn": "CRCW080510K0FKEA",
                            "bind": {"1": "V33", "2": "SIG"}
                        },
                        {
                            "id": "r2",
                            "mpn": "CRCW080510K0FKEA",
                            "bind": {"1": "VDD_1V8", "2": "SIG_B"}
                        },
                        {
                            "id": "c1",
                            "mpn": "C2012X7R2A104K125AA",
                            "bind": {"1": "V33", "2": "GND"}
                        },
                        {
                            "id": "c2",
                            "mpn": "C2012X7R2A104K125AA",
                            "bind": {"1": "VDD_1V8", "2": "GND"}
                        }
                    ],
                    "layout": {
                        "mounting_holes": {
                            "diameter_um": 2200,
                            "positions_um": [[3000, 9000], [33000, 9000], [3000, 27000], [33000, 27000]]
                        },
                        "auto_bottom": true,
                        "planes": {"2": "GND", "5": "GND", "7": "GND"},
                        "power_zones": [
                            {"layer": 4, "net": "V33", "rect_mm": [4.0, 8.0, 16.0, 26.0]},
                            {"layer": 4, "net": "VDD_1V8", "rect_mm": [if overlap { 15.0 } else { 18.0 }, 8.0, 32.0, 26.0]}
                        ],
                        "zones": [
                            {"rect_mm": [10.0, 0.0, 26.0, 10.0], "parts": ["J1", "J1_BOT"]},
                            {"rect_mm": [6.0, 12.0, 30.0, 26.0], "parts": ["r1", "r2"], "rotations": [0]}
                        ],
                        "cutouts_mm": [
                            [0.0, 0.0, 8.0, 6.0],
                            [28.0, 0.0, 36.0, 6.0]
                        ],
                        "outline_mm": [
                            [0.0, 6.0], [8.0, 6.0], [8.0, 0.0], [28.0, 0.0],
                            [28.0, 6.0], [36.0, 6.0], [36.0, 30.0], [0.0, 30.0]
                        ],
                        "banks": [
                            {"side": "south", "signals": ["SIG"], "inset_um": 800, "compact": true},
                            {"side": "south", "signals": ["SIG_B"], "inset_um": 800, "compact": true, "bottom": true}
                        ]
                    }
                },
                "common": {
                    "ambient_c": [0, 45],
                    "outline": "rect",
                    "solder_mask": "both",
                    "finish": "ENIG",
                    "max_temperature_rise_c": 30,
                    "minimum_trace_gap_mm": [0.15, 0.15],
                    "min_finished_via_mm": 0.25,
                    "dc_path_drop_fraction_max": 0.05,
                    "interface": "8L-split-zones-dual-face-edge",
                    "manufacture": "8L-nextpcb-provisional",
                    "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
                }
            })
        };
        let eight_out = dir.join("eight-out");
        let eight_ok = crate::hdi::query(&eight_req(false), Some(&eight_out)).unwrap();
        assert_eq!(eight_ok["ok"], true, "{eight_ok}");
        assert_eq!(eight_ok["receipt"]["design_spec"]["layers"], 8);
        assert!(eight_ok["receipt"]["entries"]["cam/L8.gbr"].is_string());
        assert!(eight_ok["receipt"]["entries"]["assembly-bottom.svg"].is_string());
        let design: Value =
            serde_json::from_str(&fs::read_to_string(eight_out.join("design.json")).unwrap())
                .unwrap();
        let parts = design["board"]["parts"].as_array().unwrap();
        let jtop = parts.iter().find(|p| p["id"] == "J1").unwrap();
        let jbot = parts.iter().find(|p| p["id"] == "J1_BOT").unwrap();
        assert_eq!(jtop["bottom"], false);
        assert_eq!(jbot["bottom"], true);
        assert_eq!(jtop["at"], jbot["at"], "dual-face south edge connectors must align");
        let r1 = parts.iter().find(|p| p["id"] == "r1").unwrap();
        let r2 = parts.iter().find(|p| p["id"] == "r2").unwrap();
        assert_eq!(r1["rot"], 0);
        assert_eq!(r2["rot"], 0);
        assert!(r1["at"][1].as_i64().unwrap() >= 12000 && r2["at"][1].as_i64().unwrap() >= 12000);
        assert_eq!(design["board"]["outline"].as_array().unwrap().len(), 8);
        assert_eq!(design["board"]["cutouts"].as_array().unwrap().len(), 2);
        let outline_gbr = fs::read_to_string(eight_out.join("cam/Outline.gbr")).unwrap();
        assert!(outline_gbr.contains("X8000000Y6000000D01*"), "{outline_gbr}");
        assert!(outline_gbr.contains("X28000000Y0D01*"), "{outline_gbr}");
        let l2_gbr = fs::read_to_string(eight_out.join("cam/L2.gbr")).unwrap();
        assert!(l2_gbr.contains("%LPC*%"), "L2 plane must clear cutouts via %LPC*%");
        let svg = fs::read_to_string(eight_out.join("assembly.svg")).unwrap();
        assert!(svg.contains("<polygon "), "assembly.svg must render stepped polygon");

        let eight_bad = query_hdi(&eight_req(true)).unwrap_err();
        assert!(eight_bad.contains("overlapping split power zones"), "{eight_bad}");
    }

    fn query_hdi(v: &Value) -> V {
        crate::hdi::query(v, None)
    }
}
