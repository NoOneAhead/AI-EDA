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

fn clean_path_string(p: &Path) -> String {
    let s = p.to_string_lossy();
    #[cfg(windows)]
    if let Some(stripped) = s.strip_prefix(r"\\?\")
        && !stripped.starts_with("UNC\\")
    {
        return stripped.to_string();
    }
    s.into_owned()
}

/// Validate and canonicalize a user-supplied filesystem path.
/// Rejects empty strings, NUL bytes, any `..` traversal segment, wrong file/dir type,
/// and (when `AIEDA_WORKSPACE_ROOT` is set) any path escaping the configured root.
fn validate_safe_path(
    raw: &str,
    expect_existing: bool,
    must_be_dir: bool,
) -> Res<std::path::PathBuf> {
    if raw.trim().is_empty() {
        return Err("E_HDI_SECURITY empty path is not allowed".to_string());
    }
    if raw.contains('\0') {
        return Err("E_HDI_SECURITY NUL byte in path is not allowed".to_string());
    }
    let path = Path::new(raw);
    for comp in path.components() {
        if matches!(comp, std::path::Component::ParentDir) {
            return Err(format!(
                "E_HDI_SECURITY path traversal '..' is not allowed: {raw}"
            ));
        }
    }
    let resolved = if expect_existing {
        if !path.exists() {
            return Err(format!("E_HDI_INPUT path does not exist: {raw}"));
        }
        if must_be_dir && !path.is_dir() {
            return Err(format!("E_HDI_INPUT path is not a directory: {raw}"));
        }
        if !must_be_dir && !path.is_file() {
            return Err(format!("E_HDI_INPUT path is not a file: {raw}"));
        }
        fs::canonicalize(path)
            .map_err(|e| format!("E_HDI_SECURITY failed to canonicalize path {raw}: {e}"))?
    } else {
        let abs = if path.is_absolute() {
            path.to_path_buf()
        } else {
            std::env::current_dir()
                .map_err(|e| format!("E_HDI_SECURITY cwd failed: {e}"))?
                .join(path)
        };
        let mut cur = abs.as_path();
        let mut tail: Vec<std::ffi::OsString> = Vec::new();
        while !cur.exists() {
            let Some(name) = cur.file_name() else {
                return Err(format!("E_HDI_SECURITY invalid destination path: {raw}"));
            };
            tail.push(name.to_os_string());
            cur = cur
                .parent()
                .ok_or_else(|| format!("E_HDI_SECURITY invalid destination root: {raw}"))?;
        }
        let mut base = fs::canonicalize(cur)
            .map_err(|e| format!("E_HDI_SECURITY failed to canonicalize ancestor for {raw}: {e}"))?;
        for seg in tail.into_iter().rev() {
            base.push(seg);
        }
        base
    };

    if let Ok(root_env) = std::env::var("AIEDA_WORKSPACE_ROOT") {
        let trimmed = root_env.trim();
        if !trimmed.is_empty() {
            let allowed_root = fs::canonicalize(trimmed).map_err(|e| {
                format!("E_HDI_SECURITY invalid AIEDA_WORKSPACE_ROOT ({trimmed}): {e}")
            })?;
            if !resolved.starts_with(&allowed_root) {
                return Err(format!(
                    "E_HDI_SECURITY path escapes AIEDA_WORKSPACE_ROOT: {raw}"
                ));
            }
        }
    }
    Ok(resolved)
}

fn validate_safe_identifier(raw: &str, field: &str) -> Res<()> {
    if raw.trim().is_empty() || raw.len() > 64 {
        return Err(format!("E_HDI_SECURITY invalid {field}: must be 1..=64 chars"));
    }
    if raw.contains('\0')
        || raw.contains('/')
        || raw.contains('\\')
        || raw.contains("..")
        || raw.starts_with('.')
    {
        return Err(format!(
            "E_HDI_SECURITY invalid {field} contains path separator or traversal: {raw}"
        ));
    }
    Ok(())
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
            "skip_lceda",
            "skip_silk",
            "skip_l4",
        ],
    )?;
    let pkg_str = q["package"]
        .as_str()
        .ok_or("E_HDI_INPUT commercial_export: package string required")?;
    let pkg_dir = validate_safe_path(pkg_str, true, true)?;
    if let Some(name) = q.get("name").and_then(Value::as_str) {
        validate_safe_identifier(name, "name")?;
    }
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
        "exp_dir": clean_path_string(&exp),
        "package": clean_path_string(&pkg_dir),
        "name": q.get("name").and_then(Value::as_str),
        "l4_conditions": q.get("l4_conditions").cloned().unwrap_or(Value::Null),
        "skip_fab": q["skip_fab"] == true,
        "skip_kicad": q["skip_kicad"] == true,
        "skip_lceda": q["skip_lceda"] == true,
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
# 1. Run pad-aware silkscreen & copper balance CAM first so fab_pack ingests verified Silk*.gbr into gerbers.zip
if not cfg["skip_silk"] and (Path(cfg["exp_dir"]) / "silk_copper_cam.py").is_file():
    import silk_copper_cam
    sr = silk_copper_cam.run_silk_and_copper_cam(pkg)
    out["silk_copper_cam"] = sr
if not cfg["skip_fab"]:
    import fab_pack
    fm = fab_pack.build_fab_release(pkg)
    out["fab_release"] = {
        "parts_total": fm["parts_total"],
        "lcsc_mapped_parts": fm["lcsc_mapped_parts"],
        "rotation_calibrated_parts": fm["rotation_calibrated_parts"],
        "silkscreen_source": fm.get("silkscreen_source"),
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
        "lcsc_tagged_footprints": kr.get("lcsc_tagged_footprints"),
        "atlas_parity_ok": kr["atlas_kicad_readback"].get("parity_ok"),
        "kicad_cli": kr["kicad_cli"],
    }
if not cfg["skip_lceda"] and (Path(cfg["exp_dir"]) / "export_lceda.py").is_file():
    import export_lceda
    er = export_lceda.export_lceda_package(pkg, name=cfg["name"] or pkg.name)
    out["lceda_export"] = {
        "ok": er["ok"],
        "easyeda_pro_kicad_zip": er["easyeda_pro_kicad_zip"],
        "easyeda_std_json": er["easyeda_std_json"],
        "lcsc_mapped_parts": er["lcsc_mapped_parts"],
        "parts_total": er["parts_total"],
        "std_readback_ok": er["easyeda_std_verification"]["ok"],
        "atlas_easyeda_parity_ok": er["easyeda_std_verification"]["atlas_easyeda_readback"].get("parity_ok"),
    }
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

    let mpn_str = q["mpn"]
        .as_str()
        .ok_or("E_HDI_INPUT import_local_part: mpn string required")?;
    validate_safe_identifier(mpn_str, "mpn")?;
    let ws_raw = q["workspace_dir"]
        .as_str()
        .ok_or("E_HDI_INPUT import_local_part: workspace_dir string required")?;
    let ws_dir = validate_safe_path(ws_raw, false, true)?;
    let kicad_mod_clean = match q.get("kicad_mod_path").and_then(Value::as_str) {
        Some(p) => Some(clean_path_string(&validate_safe_path(p, true, false)?)),
        None => None,
    };
    let kicad_sym_clean = match q.get("kicad_sym_path").and_then(Value::as_str) {
        Some(p) => Some(clean_path_string(&validate_safe_path(p, true, false)?)),
        None => None,
    };
    let librepcb_clean = match q.get("librepcb_pkg_path").and_then(Value::as_str) {
        Some(p) => Some(clean_path_string(&validate_safe_path(p, true, false)?)),
        None => None,
    };

    let payload = json!({
        "exp_dir": clean_path_string(&exp),
        "mpn": mpn_str,
        "manufacturer": q["manufacturer"],
        "workspace_dir": clean_path_string(&ws_dir),
        "kicad_mod_path": kicad_mod_clean,
        "kicad_sym_path": kicad_sym_clean,
        "symbol_name": q.get("symbol_name"),
        "librepcb_pkg_path": librepcb_clean,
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

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;

    static ENV_LOCK: Mutex<()> = Mutex::new(());

    #[test]
    fn path_security_rejects_traversal_and_nul() {
        let _g = ENV_LOCK.lock().unwrap();
        let err_parent = validate_safe_path("../outside", false, true).unwrap_err();
        assert!(err_parent.contains("E_HDI_SECURITY"), "{err_parent}");

        let err_nested = validate_safe_path("build/../../etc", false, true).unwrap_err();
        assert!(err_nested.contains("E_HDI_SECURITY"), "{err_nested}");

        let err_nul = validate_safe_path("build/ok\0evil", false, true).unwrap_err();
        assert!(err_nul.contains("E_HDI_SECURITY"), "{err_nul}");

        let err_mpn = validate_safe_identifier("../escape", "mpn").unwrap_err();
        assert!(err_mpn.contains("E_HDI_SECURITY"), "{err_mpn}");

        let err_slash = validate_safe_identifier("sub/part", "mpn").unwrap_err();
        assert!(err_slash.contains("E_HDI_SECURITY"), "{err_slash}");

        assert!(validate_safe_identifier("STM32G431CBU6", "mpn").is_ok());
    }

    #[test]
    fn path_security_enforces_workspace_root_when_set() {
        let _g = ENV_LOCK.lock().unwrap();
        let tmp = std::env::temp_dir().join(format!("aieda_sec_test_{}", std::process::id()));
        let allowed = tmp.join("allowed_root");
        let inside = allowed.join("proj_a");
        let outside = tmp.join("outside_dir");
        fs::create_dir_all(&inside).unwrap();
        fs::create_dir_all(&outside).unwrap();

        let prev = std::env::var("AIEDA_WORKSPACE_ROOT").ok();
        unsafe {
            std::env::set_var("AIEDA_WORKSPACE_ROOT", &allowed);
        }

        let ok_res = validate_safe_path(inside.to_str().unwrap(), true, true);
        let ok_new = validate_safe_path(allowed.join("new_sub/dir").to_str().unwrap(), false, true);
        let bad_res = validate_safe_path(outside.to_str().unwrap(), true, true);

        unsafe {
            match prev {
                Some(v) => std::env::set_var("AIEDA_WORKSPACE_ROOT", v),
                None => std::env::remove_var("AIEDA_WORKSPACE_ROOT"),
            }
        }
        let _ = fs::remove_dir_all(&tmp);

        assert!(ok_res.is_ok(), "{ok_res:?}");
        assert!(ok_new.is_ok(), "{ok_new:?}");
        let err = bad_res.unwrap_err();
        assert!(err.contains("AIEDA_WORKSPACE_ROOT"), "{err}");
    }
}
