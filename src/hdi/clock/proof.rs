//! Separate the rated component screen from a fitted PVT envelope.
//! Neither request.test nor a saved report can add an approved source.
use super::*;
mod admission;
mod applicability;
mod spatial;
use admission::{Evidence, Scope, evaluate};

const SOURCES: &str = include_str!("../../../library/timing/fitted_clock.json");

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Card {
    schema: String,
    rated: Value,
    reviewed: Vec<Review>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Review {
    binding: Value,
    source: Value,
    bounds: Evidence,
}

fn accepted<'a>(reviews: &'a [Review], binding: &Value) -> Res<Option<&'a Review>> {
    let mut selected = None;
    for row in reviews {
        let p = &row.source;
        let sha = text(p, "sha256")?;
        require(
            matches!(
                text(p, "kind")?,
                "manufacturer_guarantee" | "validated_interval_model"
            ) && p["scope"] == "installed_pvt_self_clocked"
                && text(p, "url")?.starts_with("https://")
                && !text(p, "locator")?.trim().is_empty()
                && p.as_object().is_some_and(|v| v.len() == 5)
                && sha.len() == 64
                && sha.bytes().all(|c| c.is_ascii_hexdigit())
                && !sha.bytes().all(|c| c == b'0')
                && !row.bounds.is_empty()
                && row.bounds.values().all(|[a, b, e]| {
                    a <= b && *e >= 0. && (a - e).is_finite() && (b + e).is_finite()
                }),
            "fitted clock source",
        )?;
        if &row.binding == binding {
            require(
                selected.replace(row).is_none(),
                "ambiguous fitted clock evidence",
            )?;
        }
    }
    Ok(selected)
}

pub(super) fn attach(
    report: &mut Value,
    circuit: &Circuit<'_>,
    controller: &Value,
    board: &Value,
) -> Res<()> {
    let card: Card = serde_json::from_str(SOURCES).map_err(|e| format!("E_CLOCK sources {e}"))?;
    let z = &report["contract"];
    let q = &report["conditions"];
    let selected = &z["clock_tree"]["selected"];
    let k = &z["limits"];
    let rc = &z["electrical"];
    let root = crate::catalog::root()?;
    let digest = |dir: &str| {
        fs::read_to_string(root.join(dir).join("parts.sha256"))
            .unwrap_or_default()
            .trim()
            .to_string()
    };
    let rated = json!({"timing_sha256":q["i2c"]["binding"]["timing_sha256"],
        "hse_sha256":digest("hse"),"parent_sha256":digest("mcu_carrier")});
    let mut counters = json!({});
    for field in [
        "pre",
        "multiplier",
        "ahb",
        "apb1",
        "pclk_hz",
        "hclk_hz",
        "presc",
        "scll",
        "sclh",
        "scldel",
        "sdadel",
        "dnf",
        "analog_filter",
        "use_pll",
    ] {
        counters[field] = selected[field].clone();
    }
    let fitted = z["candidate"]["key"] == report["parent"]
        && report["changed"] == false
        && z["crystal"] == circuit.resonator.mpn.as_str();
    let binding = json!({"controller":controller["mpn"],"crystal":circuit.resonator.mpn,
        "shunt":report["current"]["mpn"],"conditions":q,"rated":rated,
        "board_sha256":hash(&board.to_string()),"routes_sha256":report["routes_sha256"],"rail_v":k["rail_v"],"counters":counters,
        "bus_hz":k["bus_hz"],"hse_hz":k["hse_hz"],"vol_v":k["vol_v"],"fitted":fitted});
    require(card.schema == "ClockSources/1", "clock source schema")?;
    let eligible = card.rated == rated && fitted;
    let review = if eligible {
        accepted(&card.reviewed, &binding)?
    } else {
        None
    };
    let empty = Evidence::new();
    let e = review.map_or(&empty, |x| &x.bounds);
    let d = number(&report["bus"], "rated_load_positive_ppm")? * 1e-6;
    let hz = number(k, "hse_hz")?;
    // The rated library and the same pair used in the routed model supply
    // the application domain. No certificate may select another trial.
    let installed_domain = || -> Option<applicability::Domain> {
        let mpn = report["current"]["mpn"].as_str()?;
        let mut rows = report["trials"]
            .as_array()?
            .iter()
            .filter(|t| t["mpn"] == mpn);
        let trial = rows.next()?;
        let crystal = circuit.crystal;
        let limits = &crystal.limits;
        let reference_load = number(&crystal.parameters, "load_pf").ok()?;
        if rows.next().is_some()
            || trial["unchanged"] != true
            || trial["target_pf"] != reference_load
            || report["startup_at_rated_load"]["load_pf"] != reference_load
            || number(&crystal.parameters, "frequency_hz").ok()? != hz
            || number(limits, "drive_max_uw").ok()? != number(&report["drive"], "max_uw").ok()?
            || q["refs"] != json!(circuit.caps.map(|p| &p.id))
            || !circuit.caps.iter().all(|p| p.mpn.as_str() == mpn)
        {
            return None;
        }
        Some(applicability::Domain {
            ambient: parse(&q["ambient_c"]).ok()?,
            rail: parse(&k["rail_v"]).ok()?,
            ta: parse(&limits["ta_c"]).ok()?,
            reference_load,
            max_esr: number(limits, "esr_max_ohm").ok()?,
            max_c0: number(limits, "c0_max_pf").ok()?,
            shunt: parse(&trial["cap_corners_pf"]).ok()?,
        })
    };
    let mut scope = Scope {
        pvt: review.and_then(|_| installed_domain()),
        rated_hz: [hz * (1. - d), hz * (1. + d)],
        max_drive: number(&report["drive"], "max_uw")?,
        min_gain: number(&report["startup_at_rated_load"], "threshold")?,
        tick: parse(&selected["tick_ns"])?,
        target: number(k, "bus_hz")?,
        pin_hz: parse(&selected["an4235_hz"])?,
        leak: number(k, "per_pin_ua")?,
        sink: number(k, "peer_iol_ma")?,
        rise: [
            number(&rc["limits"], "fast_cross_ns")?.max(20.),
            number(rc, "rise_ns")?.min(300.),
        ],
        fall: [
            number(&rc["sink"], "required_min_bus_fall_ns")?,
            number(&rc["sink"], "assumed_bus_fall_ns")?.min(300.),
        ],
        output_fall: number(k, "output_fall_max_ns")?,
        filter: parse(&selected["digital_filter_ns"])?,
        feasible: rc["status"] == "PASS_IN_MODEL"
            && number(&rc["sink"], "dc_margin_ua")? >= 0.
            && number(&rc["sink"], "low_margin_v")? >= 0.
            && selected["nominal_hz"] == number(k, "bus_hz")?
            && selected["margins_ns"].as_object().is_some_and(|v| {
                !v.is_empty() && v.values().all(|x| x.as_f64().is_some_and(|n| n >= 0.))
            }),
    };
    // Only compiled, reviewed evidence may invoke the distributed extension.
    // Absence leaves all historical measurements and scores untouched.
    let revised = e
        .keys()
        .any(|k| k.starts_with("scl_") || k.starts_with("sda_") || k == "bus_pf");
    let mut incomplete = false;
    if revised {
        let reg = |k: &str| {
            selected[k]
                .as_u64()
                .and_then(|x| u32::try_from(x).ok())
                .unwrap_or(u32::MAX)
        };
        let ctx = spatial::Context {
            rail: parse(&k["rail_v"])?,
            total_pf: number(rc, "total_pf")?,
            regs: ["dnf", "presc", "sclh", "scll", "sdadel", "scldel"].map(reg),
            kernel_hz: reg("pclk_hz"),
            analog_filter: selected["analog_filter"] != false,
        };
        incomplete = spatial::apply(&mut scope, e, ctx) == spatial::Check::Missing;
    }
    let mut outcome = evaluate(&scope, e);
    if incomplete {
        outcome.missing.push("distributed_edge_context");
    }
    if revised {
        let negative = spatial::violations(&scope, e);
        if !negative.is_empty() {
            outcome.bus = "FAIL";
            outcome.service_hz = None;
            outcome.violations.extend(negative);
        }
    }
    let mut unresolved = outcome.missing.clone();
    unresolved.extend(&outcome.violations);
    let result = json!({"schema":"InstalledClock/1","registry_sha256":hash(SOURCES),
        "binding":binding,"eligible":eligible,
        "source":review.map(|r|&r.source),"bounds":e,
        "rated_only":{"hz":scope.rated_hz,"gain_above":scope.min_gain,"drive_max_uw":scope.max_drive},
        "m06":{"status":outcome.oscillator,"load_pf":outcome.load,"mounted_hz":outcome.frequency,
            "minimum_large_signal_gain":outcome.gain,"drive_limit_verified":outcome.drive},
        "m07":{"status":outcome.bus,"guaranteed_hz":outcome.service_hz,
            "finite_edge_shortfall_hz":(scope.target-scope.pin_hz[1]).max(0.)},
        "missing":outcome.missing,"violations":outcome.violations,
        "hardware":{"status":"UNKNOWN","measured":report["measured"]}});
    report["contract"]["fitted_proof"] = result;
    report["contract"]["not_verified"] = json!(unresolved);
    report["unknown"] = json!(outcome.missing);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn no_measurement_or_wrong_revision_or_duplicate_source() {
        let mut row = json!({"binding":{"digest":"A"},"bounds":{"mounted_hz":[1,2,0]},
            "source":{"url":"https://example.invalid/model","locator":"synthetic unit case","kind":"measurement","scope":"installed_pvt_self_clocked","sha256":"a".repeat(64)}});
        let key = row["binding"].clone();
        let records = |x: &Value| serde_json::from_value::<Vec<Review>>(json!([x])).unwrap();
        assert!(accepted(&records(&row), &key).is_err());
        row["source"]["kind"] = json!("validated_interval_model");
        assert!(
            accepted(&records(&row), &json!({"digest":"B"}))
                .unwrap()
                .is_none()
        );
        assert!(accepted(&records(&row), &key).unwrap().is_some());
        let twice = serde_json::from_value::<Vec<Review>>(json!([row, row])).unwrap();
        assert!(accepted(&twice, &key).is_err());
    }
}
