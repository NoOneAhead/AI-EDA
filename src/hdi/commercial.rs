//! First-class commercial pipeline operations for both CLI (`aieda hdi -`) and MCP (`inspect topic="hdi"`):
//! - `certified_catalog`: pure-Rust verified/isolated device catalog listing with live `.sha256` verification.
//! - `commercial_export`: invokes verified board-house fab pack, lossless KiCad 8 export (+ live `kicad-cli` DRC),
//!   pad-aware silkscreen/copper CAM readback, and offline L4 electrical/thermal/derating audit.
//! - `import_local_part`: validates and seals a user-supplied local `.kicad_mod`/`.kicad_sym`/LibrePCB `.lp` part
//!   into a workspace `AIEDA_PROVISIONAL_DIR` overlay without touching the core catalog.
use super::*;
use std::process::Command;

fn repo_root() -> std::path::PathBuf {
    let cwd = std::env::current_dir().unwrap_or_else(|_| std::path::PathBuf::from("."));
    if cwd.join("library").is_dir() && cwd.join("experiments").is_dir() {
        return cwd;
    }
    if let Ok(exe) = std::env::current_exe() {
        for anc in exe.ancestors() {
            if anc.join("library").is_dir() && anc.join("experiments").is_dir() {
                return anc.to_path_buf();
            }
        }
    }
    cwd
}

fn find_python() -> String {
    for cand in ["python", "python3"] {
        if Command::new(cand)
            .arg("--version")
            .output()
            .is_ok_and(|o| o.status.success())
        {
            return cand.to_string();
        }
    }
    "python".to_string()
}

/// Pure-Rust listing and live `.sha256` integrity check of `library/certified/devices`
/// and `library/third_party_kicad/devices`.
pub(in crate::hdi) fn certified_catalog(q: &Value) -> V {
    schema::check_fields(
        q,
        "certified_catalog",
        &["op"],
        &["op", "filter", "tier", "package", "limit"],
    )?;
    let filter = q
        .get("filter")
        .and_then(Value::as_str)
        .map(|s| s.to_ascii_lowercase());
    let pkg_filter = q
        .get("package")
        .and_then(Value::as_str)
        .map(|s| s.to_ascii_lowercase());
    let tier_filter = q.get("tier").and_then(Value::as_str);
    let limit = q
        .get("limit")
        .and_then(Value::as_u64)
        .map(|v| v.clamp(1, 512) as usize)
        .unwrap_or(200);

    let root = repo_root();
    let dirs = [
        ("verified", root.join("library/certified/devices")),
        ("third_party_kicad", root.join("library/third_party_kicad/devices")),
    ];

    let mut entries = Vec::new();
    let mut invalid = Vec::new();
    let mut total_scanned = 0usize;

    for (tier_name, dir) in dirs {
        if let Some(tf) = tier_filter
            && tf != tier_name
        {
            continue;
        }
        let Ok(rd) = fs::read_dir(&dir) else {
            continue;
        };
        let mut paths: Vec<_> = rd
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|e| e == "json"))
            .collect();
        paths.sort();

        for path in paths {
            let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            total_scanned += 1;
            match crate::catalog::load(stem, false) {
                Ok(dev) => {
                    let card = &dev.raw;
                    let pkg = card["package"].as_str().unwrap_or("");
                    let mfg = card["manufacturer"].as_str().unwrap_or("");
                    if let Some(ref f) = filter
                        && !stem.to_ascii_lowercase().contains(f)
                        && !pkg.to_ascii_lowercase().contains(f)
                        && !mfg.to_ascii_lowercase().contains(f)
                    {
                        continue;
                    }
                    if let Some(ref pf) = pkg_filter
                        && !pkg.to_ascii_lowercase().contains(pf)
                    {
                        continue;
                    }
                    let pin_count = card["pins"].as_array().map_or(0, Vec::len);
                    entries.push(json!({
                        "mpn": stem,
                        "manufacturer": mfg,
                        "package": pkg,
                        "pins": pin_count,
                        "library_tier": dev.tier.as_str(),
                        "sha256": dev.digest,
                        "datasheet_url": card["verification"]["datasheet_url"],
                        "license": card["verification"]["license"].as_str().or_else(|| card["license"].as_str())
                    }));
                }
                Err(err) => {
                    invalid.push(json!({"mpn": stem, "tier": tier_name, "error": err}));
                }
            }
        }
    }

    let matched = entries.len();
    entries.truncate(limit);
    Ok(json!({
        "schema": "CertifiedCatalogIndex/1",
        "ok": invalid.is_empty(),
        "total_scanned": total_scanned,
        "matched": matched,
        "returned": entries.len(),
        "invalid_count": invalid.len(),
        "invalid": invalid,
        "parts": entries
    }))
}

/// First-class commercial release export + verification runner on an existing `hardware_project` directory.
pub(in crate::hdi) fn commercial_export(q: &Value) -> V {
    schema::check_fields(
        q,
        "commercial_export",
        &["op", "package"],
        &[
            "op",
            "package",
            "name",
            "l4_conditions",
            "skip_fab",
            "skip_kicad",
            "skip_silk",
            "skip_l4",
        ],
    )?;
    let pkg_str = q["package"]
        .as_str()
        .ok_or("E_HDI_INPUT commercial_export: package string required")?;
    let pkg_dir = Path::new(pkg_str);
    require(
        pkg_dir.join("design.json").is_file(),
        "commercial_export package must contain design.json",
    )?;
    let root = repo_root();
    let exp = root.join("experiments");
    require(
        exp.join("fab_pack.py").is_file() && exp.join("export_kicad.py").is_file(),
        "commercial_export experiments scripts missing",
    )?;

    let payload = json!({
        "exp_dir": exp.to_string_lossy(),
        "package": pkg_dir.to_string_lossy(),
        "name": q.get("name").and_then(Value::as_str),
        "l4_conditions": q.get("l4_conditions").cloned().unwrap_or(Value::Null),
        "skip_fab": q["skip_fab"] == true,
        "skip_kicad": q["skip_kicad"] == true,
        "skip_silk": q["skip_silk"] == true,
        "skip_l4": q["skip_l4"] == true,
    });

    let script = r#"
import json, sys
from pathlib import Path
cfg = json.loads(sys.stdin.read())
sys.path.insert(0, cfg["exp_dir"])
pkg = Path(cfg["package"])
out = {"schema": "CommercialExportReport/1", "ok": True, "package": str(pkg)}
if not cfg["skip_fab"]:
    import fab_pack
    fm = fab_pack.build_fab_release(pkg)
    out["fab_release"] = {
        "parts_total": fm["parts_total"],
        "lcsc_mapped_parts": fm["lcsc_mapped_parts"],
        "rotation_calibrated_parts": fm["rotation_calibrated_parts"],
        "readback_checks": fm["readback_checks"],
        "gerbers_count": len(fm["files"]["gerbers.zip"]["members"]),
    }
if not cfg["skip_kicad"]:
    import export_kicad
    kr = export_kicad.export_kicad_project(pkg, name=cfg["name"] or pkg.name)
    out["kicad_export"] = {
        "ok": kr["ok"],
        "layers": kr["layers"],
        "footprints": kr["footprints"],
        "segments": kr["segments"],
        "vias": kr["vias"],
        "zones": kr["zones"],
        "atlas_parity_ok": kr["atlas_kicad_readback"].get("parity_ok"),
        "kicad_cli": kr["kicad_cli"],
    }
if not cfg["skip_silk"] and (Path(cfg["exp_dir"]) / "silk_copper_cam.py").is_file():
    import silk_copper_cam
    sr = silk_copper_cam.run_silk_and_copper_cam(pkg)
    out["silk_copper_cam"] = sr
if not cfg["skip_l4"] and (Path(cfg["exp_dir"]) / "l4_electrical_audit.py").is_file():
    import l4_electrical_audit
    lr = l4_electrical_audit.audit_project(pkg, operating_conditions=cfg["l4_conditions"])
    out["l4_electrical_audit"] = lr.get("summary") or lr
print(json.dumps(out))
"#;

    let python = find_python();
    let mut child = Command::new(&python)
        .args(["-B", "-c", script])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| format!("E_HDI commercial_export spawn failed: {e}"))?;
    if let Some(mut stdin) = child.stdin.take() {
        use std::io::Write;
        stdin
            .write_all(payload.to_string().as_bytes())
            .map_err(|e| format!("E_HDI commercial_export stdin failed: {e}"))?;
    }
    let output = child
        .wait_with_output()
        .map_err(|e| format!("E_HDI commercial_export wait failed: {e}"))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        return Err(format!(
            "E_HDI commercial_export failed: {} {}",
            stderr.trim(),
            stdout.trim()
        ));
    }
    let text = String::from_utf8(output.stdout)
        .map_err(|e| format!("E_HDI commercial_export utf8: {e}"))?;
    serde_json::from_str(&text).map_err(|e| format!("E_HDI commercial_export json: {e}"))
}

/// First-class on-demand single-part local import into a workspace `AIEDA_PROVISIONAL_DIR`.
pub(in crate::hdi) fn import_local_part(q: &Value) -> V {
    schema::check_fields(
        q,
        "import_local_part",
        &["op", "mpn", "manufacturer", "workspace_dir"],
        &[
            "op",
            "mpn",
            "manufacturer",
            "workspace_dir",
            "kicad_mod_path",
            "kicad_sym_path",
            "symbol_name",
            "librepcb_pkg_path",
        ],
    )?;
    let root = repo_root();
    let exp = root.join("experiments");
    require(
        exp.join("kicad_lib_import.py").is_file(),
        "import_local_part kicad_lib_import.py missing",
    )?;
    let has_kicad = q.get("kicad_mod_path").and_then(Value::as_str).is_some();
    let has_libre = q.get("librepcb_pkg_path").and_then(Value::as_str).is_some();
    require(
        has_kicad ^ has_libre,
        "import_local_part requires exactly one of kicad_mod_path or librepcb_pkg_path",
    )?;

    let payload = json!({
        "exp_dir": exp.to_string_lossy(),
        "mpn": q["mpn"],
        "manufacturer": q["manufacturer"],
        "workspace_dir": q["workspace_dir"],
        "kicad_mod_path": q.get("kicad_mod_path"),
        "kicad_sym_path": q.get("kicad_sym_path"),
        "symbol_name": q.get("symbol_name"),
        "librepcb_pkg_path": q.get("librepcb_pkg_path"),
    });

    let script = r#"
import json, sys
from pathlib import Path
cfg = json.loads(sys.stdin.read())
sys.path.insert(0, cfg["exp_dir"])
if cfg.get("kicad_mod_path"):
    import kicad_lib_import
    res = kicad_lib_import.import_local_single_part(
        mpn=cfg["mpn"],
        manufacturer=cfg["manufacturer"],
        workspace_dir=Path(cfg["workspace_dir"]),
        kicad_mod_path=Path(cfg["kicad_mod_path"]),
        kicad_sym_path=Path(cfg["kicad_sym_path"]) if cfg.get("kicad_sym_path") else None,
        symbol_name=cfg.get("symbol_name"),
    )
else:
    import device_library
    pkg_lp = Path(cfg["librepcb_pkg_path"]).read_text(encoding="utf-8")
    card = device_library.import_librepcb_device(
        mpn=cfg["mpn"],
        manufacturer=cfg["manufacturer"],
        package_lp=pkg_lp,
        verified=False,
    )
    out_dir = Path(cfg["workspace_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    path, digest = device_library.seal_device_card(card, out_dir / f"{cfg['mpn']}.json")
    res = {
        "ok": True,
        "mpn": cfg["mpn"],
        "library_tier": "provisional",
        "pin_count": len(card["pins"]),
        "card_path": str(path),
        "sha256": digest,
    }
print(json.dumps(res))
"#;

    let python = find_python();
    let mut child = Command::new(&python)
        .args(["-B", "-c", script])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped())
        .spawn()
        .map_err(|e| format!("E_HDI import_local_part spawn failed: {e}"))?;
    if let Some(mut stdin) = child.stdin.take() {
        use std::io::Write;
        stdin
            .write_all(payload.to_string().as_bytes())
            .map_err(|e| format!("E_HDI import_local_part stdin failed: {e}"))?;
    }
    let output = child
        .wait_with_output()
        .map_err(|e| format!("E_HDI import_local_part wait failed: {e}"))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        return Err(format!(
            "E_HDI import_local_part failed: {} {}",
            stderr.trim(),
            stdout.trim()
        ));
    }
    let text = String::from_utf8(output.stdout)
        .map_err(|e| format!("E_HDI import_local_part utf8: {e}"))?;
    serde_json::from_str(&text).map_err(|e| format!("E_HDI import_local_part json: {e}"))
}
