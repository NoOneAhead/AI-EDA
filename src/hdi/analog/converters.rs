//! Cross-package converter choice. Rebuild terminals, power returns, timing,
//! placement and copper for each device before comparing the results.
use super::*;
#[cfg(test)]
mod tests;

pub(super) fn timing(r: &Request, spec: &Value, adc: &assembly::Record, clock: f64) -> V {
    // SLAS465 Fig 1 and Table 1. A high-idle SCLK falling at T/2 gives
    // 2.5 periods of acquisition. The first zero precedes SCLK fall #1.
    let t = 1e9 / clock;
    let slot = 1e9 / (r.channels as f64 * r.rate_hz);
    let frames = number(spec, "frame_clocks")?;
    let sample = 2.5 * t;
    let conversion = 13. * t;
    let release = number(spec, "release_max_ns")?;
    let quiet = number(spec, "quiet_min_ns")?;
    let eoc = sample + conversion;
    let gap = slot - frames * t;
    let first = t * 0.5 - number(spec, "setup_min_ns")?.max(number(spec, "enable_max_ns")?);
    let data = t * 0.5 - number(spec, "access_max_ns")?;
    let acq = sample - number(spec, "acquisition_min_ns")?;
    let conv = conversion - number(spec, "conversion_min_ns")?;
    let [lo, hi] = parse::<[f64; 2]>(&adc.limits["duty_pct"])?;
    let budget = number(spec, "sdata_load_pf_test")?
        - number(&adc.limits, "sdata_off_cap_pf")? * (r.channels as f64 - 1.);
    require(
        lo <= 50.
            && hi >= 50.
            && frames == 16.
            && adc.parameters["leading_zeros"] == 4
            && t <= number(spec, "t_cycle_max_ns")?
            && first >= 0.
            && acq >= 0.
            && conv >= 0.
            && data > 0.
            && gap >= number(spec, "cs_high_min_ns")?
            && gap >= release + quiet
            && budget > 0.,
        "shared ADC sample, conversion, access or release margin",
    )?;
    Ok(
        json!({"host_required":true,"clock_idle":"high","capture_edge":"rising","valid_rising_edges":[4,15],"ignore_rising_edges":[1,2,3,16],"shift":"MSB changes at fall 4, LSB at fall 15, high impedance after fall 16. Discard final floating cycle.",
        "sclk_hz":clock,"bits_per_frame":frames,"slot_ns":slot,"sample_on":"third SCLK falling","first_fall_ns":t*0.5,
        "last_fall_ns":eoc,"cs_low_ns":frames*t,"release_max_ns":release,"quiet_min_ns":quiet,"idle_margin_ns":gap-release-quiet,
        "release_margin_ns":slot-eoc-release,"quiet_margin_ns":slot-eoc-release-quiet,"first_margin_ns":first,"next_bit_setup_available_ns":data,
        "hold_available_ns":t*0.5+number(spec,"hold_min_ns")?.min(number(spec,"hold_eoc_min_ns")?),
        "acquisition_ns":sample,"conversion_ns":conversion,"acquisition_margin_ns":acq,"conversion_margin_ns":conv,
        "schedule":(1..=r.channels).map(|i|format!("CS{i}")).collect::<Vec<_>>(),"startup":"After VDD stabilizes initialize CS low then high on each ADC separately. Discard initial conversions. Shared data contention before both devices reach high impedance is unverified.",
        "test_edge_ns":spec["edge_ns_test"],"sdata_load_test_pf":spec["sdata_load_pf_test"],"nominal_sdata_pf_after_inactive_output":budget,
        "scope":spec["scope"],"assumptions":"CPOL=1 CPHA=1. 50% duty. No host, switched load, timing tolerance, startup contention or route SI closure. RC before the buffer does not isolate ADC kickback."}),
    )
}

fn substitute(b: &mut Book, mut ext: Book) -> Res<()> {
    let spec = ext.interfaces["adc"].take();
    let mpn = text(&spec, "mpn")?;
    let record = ext.parts.remove(mpn).ok_or("E_BOOK ADC not found")?;
    let bypass = &b.get(text(&spec, "bypass_mpn")?)?.parameters;
    require(
        record.parameters["serial"] == "tristate_output"
            && (number(&record.parameters, "bypass_nf")? - number(bypass, "c_f")? * 1e9).abs()
                < 1e-8,
        "ADC bypass or tri-state mismatch",
    )?;
    require(
        b.parts.insert(mpn.into(), record).is_none(),
        "duplicate converter",
    )?;
    b.interfaces["adc"] = spec;
    Ok(())
}

fn score(v: &Value, amps: f64) -> (bool, bool, std::cmp::Reverse<u64>, std::cmp::Reverse<u64>) {
    let ph = &v["physical"];
    let worst = ph["spread_rise_k"]
        .as_f64()
        .unwrap_or(f64::MAX)
        .max(ph["single_pin_rise_k"].as_f64().unwrap_or(f64::MAX));
    (
        v["ok"] == true,
        v["geometry_ok"] == true,
        std::cmp::Reverse(worst.to_bits()),
        std::cmp::Reverse(amps.to_bits()),
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Registry {
    schema: String,
    version: u64,
    alternatives: Vec<Source>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Source {
    book: String,
    schema: String,
    mpn: String,
    package: String,
    version: u64,
}

fn registry() -> Res<(Registry, String)> {
    let dir = crate::catalog::root()?.join("analog");
    let raw = fs::read_to_string(dir.join("converters.json"))
        .map_err(|e| format!("E_BOOK ADC index {e}"))?;
    let digest = hash(&raw);
    require(
        fs::read_to_string(dir.join("converters.sha256"))
            .unwrap_or_default()
            .trim()
            == digest,
        "ADC index digest",
    )?;
    let data: Registry = serde_json::from_str(&raw).map_err(|e| format!("E_BOOK ADC index {e}"))?;
    require(
        data.schema == "ConverterSources/1" && data.version > 0 && data.alternatives.len() <= 16,
        "ADC index version or size",
    )?;
    Ok((data, digest))
}

pub(in crate::hdi) fn check_knowledge(v: &Value) -> Res<()> {
    let (data, index) = registry()?;
    let (_, bytes) = Book::document("analog", "AnalogParts/1")?;
    require(
        v["base_sha256"] == hash(&bytes)
            && v["version"] == data.version
            && v["index_sha256"] == index,
        "analog inputs changed",
    )?;
    for src in data.alternatives {
        if let Some(original) = v["sources"].get(&src.mpn) {
            require(source_book(&src)?.1 == *original, "ADC source changed")?;
        }
    }
    Ok(())
}

fn source_book(src: &Source) -> Res<(Book, Value)> {
    require(
        !src.book.is_empty()
            && src.book.len() <= 64
            && src
                .book
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'_')
            && src.version > 0,
        "ADC book name or version",
    )?;
    let (book, bytes) = Book::document(&src.book, &src.schema)?;
    let raw: Value = serde_json::from_str(&bytes).map_err(|e| format!("E_BOOK ADC {e}"))?;
    let r = &raw["parts"][&src.mpn];
    let model = &book.interfaces["adc"];
    require(
        model["mpn"] == src.mpn && r["package"] == src.package && !src.package.is_empty(),
        "ADC package or MPN conflict",
    )?;
    let digest = text(r, "source_sha256")?;
    require(
        digest.len() == 64
            && digest.bytes().all(|c| c.is_ascii_hexdigit())
            && !text(r, "locator")?.trim().is_empty()
            && !text(r, "source")?.is_empty(),
        "ADC origin",
    )?;
    // These are the two implemented 16-clock, 12-bit serial protocols.
    // Never infer the sampling edge from a missing conversion limit alone.
    let timed = model.get("conversion_min_ns").is_some();
    require(
        model["frame_clocks"] == 16
            && model["bits"] == 12
            && r["parameters"]["leading_zeros"] == 4
            && timed != r["limits"].get("acquisition_max_ns").is_some(),
        "ADC unsupported serial timing or incomplete acquisition model",
    )?;
    for field in [
        "min_sclk_hz",
        "max_sclk_hz",
        "max_sps",
        "release_max_ns",
        "quiet_min_ns",
        "setup_min_ns",
        "enable_max_ns",
        "access_max_ns",
        "hold_min_ns",
        "iq_test_sps",
        "iq_test_sclk_hz",
        "sdata_load_pf_test",
        "edge_ns_test",
    ] {
        if !model[field].as_f64().is_some_and(|v| v > 0.) {
            return Err(format!("E_ADC missing or invalid {field}"));
        }
    }
    let limits = &r["limits"];
    if timed {
        for key in [
            "conversion_min_ns",
            "acquisition_min_ns",
            "hold_eoc_min_ns",
            "t_cycle_max_ns",
            "cs_high_min_ns",
        ] {
            if number(model, key)? <= 0. {
                return Err(format!("E_ADC invalid {key}"));
            }
        }
    } else {
        require(
            number(limits, "acquisition_max_ns")? > 0.,
            "ADC acquisition_max_ns",
        )?;
    }
    let [lo, hi] = parse::<[f64; 2]>(&limits["voltage_v"])?;
    let range = &model["iq_test_v_range"];
    let v = &model["iq_test_v"];
    require(
        (range.is_null() && v.as_f64().is_some_and(|x| (lo..=hi).contains(&x)))
            || (v.is_null()
                && parse::<[f64; 2]>(range).is_ok_and(|[x, y]| lo <= x && x <= y && y <= hi)),
        "ADC iq_test_v or iq_test_v_range",
    )?;
    let map = &model["pin_map"];
    let mut used = Set::new();
    let mut pin = |i: usize, allowed: &[&str], role: &str| -> Res<()> {
        require(
            i > 0
                && used.insert(i)
                && r["pins"][i - 1].as_str() == Some(i.to_string().as_str())
                && r["functions"][i - 1]
                    .as_str()
                    .is_some_and(|v| allowed.contains(&v))
                && r["roles"][i - 1] == role,
            "ADC pin function or package conflict",
        )
    };
    for (name, allowed, role) in [
        ("vdd", &["VDD", "REF/VDD"][..], "power_in"),
        ("sdata", &["SDATA", "SDO"][..], "io"),
        ("cs_n", &["CS_N"][..], "input"),
        ("sclk", &["SCLK"][..], "input"),
        ("gnd", &["GND"][..], "ground_in"),
        ("vin", &["VIN"][..], "input"),
    ] {
        pin(parse(&map[name])?, allowed, role)?;
    }
    for i in parse::<Vec<usize>>(&map["mandatory_nc"])? {
        pin(i, &["NC"], "nc")?;
    }
    require(
        used.len() == book.get(&src.mpn)?.pads_um.len()
            && r["pins"].as_array().is_some_and(|a| a.len() == used.len()),
        "ADC unbound pins",
    )?;
    let evidence = json!({"book":src.book,"version":src.version,"schema":src.schema,"package":src.package,
        "parts_sha256":hash(&bytes),"source":r["source"],"source_sha256":digest,"locator":r["locator"]});
    Ok((book, evidence))
}

/// Project the registered serial converters into the same finite choices
/// accepted by the module. Package and limits come from the bound books.
pub(in crate::hdi) fn options(choices: &Value) -> V {
    let (base, _) = Book::document("analog", "AnalogParts/1")?;
    let index = registry()?.0;
    let mut out = json!({});
    for mpn in parse::<Vec<String>>(choices)? {
        if mpn == "auto" {
            continue;
        }
        let other;
        let selected = if base.interfaces["adc"]["mpn"] == mpn {
            &base
        } else {
            let source = index
                .alternatives
                .iter()
                .find(|a| a.mpn == mpn)
                .ok_or_else(|| format!("E_BOOK missing converter {mpn}"))?;
            other = source_book(source)?.0;
            &other
        };
        let part = selected.get(&mpn)?;
        let adc = &selected.interfaces["adc"];
        require(out.get(&mpn).is_none(), "duplicate converter option")?;
        out[&mpn] = json!({"package":part.package, "pads":part.pads_um.len(),
            "spi":carrier::mixed::spi::describe(&mpn)?, "pin_map":adc["pin_map"],
            "bits":adc["bits"],"sclk_hz":[adc["min_sclk_hz"],adc["max_sclk_hz"]],
            "frame_clocks":adc["frame_clocks"],"max_sps":adc["max_sps"],
            "test_ma":adc["iq_test_ma"],"bypass_mpn":adc["bypass_mpn"],"source":part.source});
    }
    Ok(out)
}

pub(super) fn select(r: &Request, stage: &str, solver: &str, out: Option<&Path>) -> V {
    let (mut b, base_bytes) = Book::document("analog", "AnalogParts/1")?;
    let base = text(&b.interfaces["adc"], "mpn")?.to_owned();
    let pref = r.adc_choice.as_deref().unwrap_or(&base);
    let lib = library()?;
    let mut rows = vec![];
    let mut best = None;
    let mut winner = None;
    let mut knowledge = json!({"base_sha256":hash(&base_bytes),"sources":{}});
    if r.detail && r.adc_choice.is_some() {
        let doc: Value =
            serde_json::from_str(&base_bytes).map_err(|e| format!("E_BOOK base {e}"))?;
        let parts = doc["parts"].as_object().ok_or("E_BOOK base parts")?;
        let mut materials = Map::new();
        for (mpn, part) in parts {
            materials.insert(
                mpn.clone(),
                json!({"package":part["package"],"source":part["source"],
              "locator":part["locator"],"source_sha256":part["source_sha256"]}),
            );
        }
        knowledge["base_schema"] = doc["schema"].clone();
        knowledge["materials"] = json!(materials);
    }
    let mut options = vec![(base.clone(), None)];
    let mut names = Set::from([base.clone()]);
    // An explicit selection is still a registry decision. Bind the index for
    // the default part too, without opening any unselected alternative book.
    if pref != base || r.adc_choice.is_some() {
        let (data, digest) = registry()?;
        knowledge["index_sha256"] = json!(digest);
        knowledge["version"] = json!(data.version);
        for source in data.alternatives {
            require(
                !source.mpn.is_empty() && names.insert(source.mpn.clone()),
                "duplicate converter",
            )?;
            options.push((source.mpn.clone(), Some(source)));
        }
    }
    for (mpn, src) in &options {
        if pref != "auto" && pref != mpn {
            continue;
        }
        if let Some(source) = src {
            let loaded = source_book(source).and_then(|(ext, meta)| {
                // Start every alternative with the same passive and reference data.
                b = Book::decode(&base_bytes, "AnalogParts/1")?;
                substitute(&mut b, ext)?;
                knowledge["sources"][mpn] = meta;
                Ok(())
            });
            if let Err(err) = loaded {
                if pref != "auto" {
                    return Err(err);
                }
                rows.push(json!({"mpn":mpn,"ok":false,"status":"rejected","error":err}));
                continue;
            }
        }
        let spec = &b.interfaces["adc"];
        if r.embedded && pref != "auto" {
            let bits = parse::<usize>(&spec["bits"])?;
            if r.min_bits > bits {
                return Err(format!(
                    "E_ADC {mpn} bits={bits} below min_bits={}",
                    r.min_bits
                ));
            }
            let max = number(spec, "max_sps")?;
            if r.rate_hz > max {
                return Err(format!(
                    "E_ADC {mpn} max_sps={max} below rate_hz={}",
                    r.rate_hz
                ));
            }
        }
        let Some(ma) = spec["iq_test_ma"].as_f64().filter(|v| *v > 0.) else {
            if pref != "auto" {
                return Err("E_ADC missing or invalid iq_test_ma".into());
            }
            rows.push(json!({"mpn":mpn,"status":"rejected","ok":false,"error":"E_ADC missing or invalid iq_test_ma"}));
            continue;
        };
        match candidate(r, stage, solver, &lib, &b, out.is_some()) {
            Ok(mut result) => {
                let rank = score(&result, ma);
                let p = &result["physical"];
                let mut row = json!({"mpn":mpn,"ok":result["ok"],"status":result["status"],"key":result["key"],
                    "stress_ma_per_adc":ma,"spread_rise_k":p["spread_rise_k"],"single_pin_rise_k":p["single_pin_rise_k"],
                    "dc_v":result["dc"]["conditional_v"],"board_dc_v":p["dc_with_pair_drop_v"],"attempts":result["attempts"]});
                if r.detail {
                    row["trials"] = result["trials"].clone();
                    row["iq_test"] = json!({"v":spec["iq_test_v"],"v_range":spec["iq_test_v_range"],"sps":spec["iq_test_sps"],"hz":spec["iq_test_sclk_hz"]});
                    if let Some(x) = spec.get("scope") {
                        row["scope"] = x.clone()
                    }
                } else {
                    row = json!({"mpn":mpn,"ok":result["ok"],"status":result["status"],"single_pin_rise_k":p["single_pin_rise_k"]});
                }
                rows.push(row);
                if best.is_none_or(|old| rank > old) {
                    if r.adc_choice.is_some() {
                        result["adc_mpn"] = json!(mpn)
                    }
                    best = Some(rank);
                    winner = Some(result)
                }
            }
            // Embedded requests can try another divider for the same part.
            // A failed timing point never authorizes substitution.
            Err(e) if pref == "auto" || r.embedded => {
                rows.push(json!({"mpn":mpn,"ok":false,"status":"rejected","error":e}))
            }
            Err(e) => return Err(e),
        }
    }
    require(!rows.is_empty(), "unknown ADC candidate")?;
    let mut result=winner.unwrap_or_else(||json!({"ok":false,"status":"no_eligible_converter","stage":stage,"qualified":false,"measured":false,"acceptance":"unknown"}));
    if r.adc_choice.is_some() {
        result["selection"] = json!({"candidates":rows});
        if r.detail {
            // Historical mixed reviews recorded the standalone SPI header in
            // the comparison set even after internalizing the connector. Keep
            // that source record for replay without instantiating a phantom part.
            let interface =
                (r.embedded && r.project.is_none() && result["schematic"]["bom"].is_object())
                    .then(|| text(&b.interfaces["headers"], "six"))
                    .transpose()?;

            if let Some(materials) = knowledge["materials"].as_object_mut() {
                materials.retain(|mpn, _| {
                    mpn == &base
                        || interface == Some(mpn.as_str())
                        || result["schematic"]["bom"]
                            .as_object()
                            .is_some_and(|bom| bom.values().any(|v| v == mpn))
                });
            }
            result["selection"]["knowledge"] = knowledge;
            result["selection"]["objective"] = json!(
                "Same requested stage and budget per ADC. Prefer conditional checks, then complete geometry, then lower worst thermal rise and lower test current. No upper bound for actual supply current."
            );
        }
    }
    if let Some(path) = out {
        if result["ok"] == true {
            let board = Board::compile(parse(&result["solution"]["board"])?, &lib)?;
            let runs: Vec<Run> = parse(&result["solution"]["routes"])?;
            require(board.verify(&runs)?.is_empty(), "selected ADC geometry")?;
            cam::emit(path, &board, &runs)?;
            result["cam"] = json!("geometry_review_only");
        } else if result["geometry_ok"] == true {
            result["cam"] = json!("blocked")
        }
        if !r.detail {
            result
                .as_object_mut()
                .ok_or("E_ADC result")?
                .remove("solution");
        }
    }
    Ok(result)
}
