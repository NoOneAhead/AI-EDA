//! Steady, simultaneous positive rail currents. Never use a demonstrated
//! operating point, transient, test endpoint or absolute maximum as a bound.
use super::*;

const MCU: &str = "all_active_modes_crystal_io_drive_internal_pulls_vbat";
const TAP: &str = "reference_port_nonnegative_signals_no_backdrive";
const CAP: &str = "dielectric_dc_leakage";
const LDO: &str = "ground_plus_enable_all_loads";

// The authority is a reviewed part-book entry, never a design request or
// a serialized audit. Matching just a source hash does not prove its contents.
fn applicable(row: &Value, kind: &str, mpn: &str, v: [f64; 2], t: [f64; 2]) -> Option<f64> {
    let covers = |range: &Value, wanted: [f64; 2]| -> Option<bool> {
        let [a, b]: [f64; 2] = parse(range).ok()?;
        Some(
            a.is_finite()
                && b.is_finite()
                && a <= wanted[0]
                && wanted[0] <= wanted[1]
                && wanted[1] <= b,
        )
    };
    let hash = row["source_sha256"].as_str()?;
    let limit = row["max_ma"].as_f64()?;
    let grade = if kind == TAP {
        "application_limit"
    } else {
        "operating_max"
    };
    (row["grade"] == grade
        && row["scope"] == kind
        && row["mpn"] == mpn
        && row["source"].as_str()?.starts_with("https://")
        && !row["locator"].as_str()?.trim().is_empty()
        && hash.len() == 64
        && hash
            .bytes()
            .all(|x| x.is_ascii_hexdigit() && !x.is_ascii_uppercase())
        && hash.bytes().any(|x| x != b'0')
        && limit.is_finite()
        && limit >= 0.
        && (kind == TAP || limit > 0.)
        && covers(&row["voltage_v"], v)?
        && covers(&row["temperature_c"], t)?)
    .then_some(limit)
}

// A header part number identifies a connector, not its external load.
// Bind the application limit to the feed and *all* connected pin functions.
fn matching_header(c: &Circuit, pad: &str, row: &Value) -> bool {
    let Some((id, feed)) = pad.split_once('.') else {
        return false;
    };
    let mut connections = Map::new();
    for (net, pins) in &c.a.nets {
        for p in pins {
            if let Some((owner, n)) = p.split_once('.')
                && owner == id
                && connections.insert(n, net).is_some()
            {
                return false;
            }
        }
    }
    let key = json!({"feed":feed,"connections":connections});
    row["interfaces"]
        .as_array()
        .is_some_and(|options| options.contains(&key))
}

#[derive(Default)]
struct Budget {
    terms: Map<String, Value>,
    missing: Vec<String>,
    known: f64,
}

impl Budget {
    fn add(
        &mut self,
        pad: &str,
        kind: &str,
        mpn: &str,
        max: Option<f64>,
        evidence: &Value,
    ) -> Res<()> {
        if let Some(amps) = max {
            require(amps.is_finite() && amps >= 0., "invalid branch limit")?;
            self.known += amps;
        } else {
            self.missing.push(pad.to_owned());
        }
        let item = json!({"scope":kind,"mpn":mpn,"max_ma":max,"evidence":evidence});
        require(
            self.known.is_finite() && self.terms.insert(pad.into(), item).is_none(),
            "duplicate or invalid current",
        )
    }
    fn upper(&self) -> Option<f64> {
        (self.missing.is_empty() && !self.terms.is_empty()).then_some(self.known)
    }
    fn report(&mut self, pressure: f64, rated: Option<f64>) -> Value {
        self.missing.sort();
        let max = self.upper();
        json!({"branches":self.terms, "missing":self.missing, "bounded_subtotal_ma":self.known,
            "upper_ma":max, "pressure_ma":pressure, "rated_ma":rated,
            "pressure_reserve_ma":rated.map(|r|r-pressure),
            "operating_reserve_ma":rated.zip(max).map(|(r,m)|r-m)})
    }
}

fn both(a: Option<f64>, b: Option<f64>) -> Option<f64> {
    let sum = a? + b?;
    sum.is_finite().then_some(sum)
}

fn within(rails: &Value) -> bool {
    ["VCC", "VEXT"].iter().all(|&rail| {
        let r = &rails[rail];
        r["rated_ma"]
            .as_f64()
            .zip(r["upper_ma"].as_f64().or_else(|| r["pressure_ma"].as_f64()))
            .is_some_and(|(max, demand)| max >= demand)
    })
}

// Reconcile every positive terminal with exactly one physical current path.
// Unsupported single-rail and legacy builds keep their existing null checks.
pub(super) fn annotate(c: &Circuit, x: &mut Value, b: &Book, intent: &Value) -> Res<()> {
    if !x["split"].is_object() || !x["contacts"]["boot_divider"].is_object() {
        return Ok(());
    }
    let cfg = &b.interfaces;
    let limits = &cfg["operating_limits"];
    let g = &x["supply_groups"];
    let mcu = text(g, "controller")?;
    let local = text(x, "regulator_id")?;
    let aux = text(&x["split"], "reg")?;
    let controller = &cfg["controller"];
    let reg = &x["regulation"]["limits"];
    let rating = number(reg, "rated_ma")?;
    let unit = text(x, "part")?;
    require(
        local != aux && c.a.bom[local] == unit && c.a.bom[aux] == unit,
        "independent regulator ratings",
    )?;
    let [lo, hi]: [f64; 2] = parse(&x["output_spec_v"])?;
    let vin: [f64; 2] = parse(&x["input_connector_v"])?;
    let [cold, ambient]: [f64; 2] = parse(&intent["ambient_c"])?;
    let hot = ambient + number(intent, "max_rise_c")?;
    let dt = (cold - 20.).abs().max((hot - 20.).abs());
    let rows = x["domains"].as_array().ok_or("E_SUPPLY domains")?;
    let by_name = |name: &str| {
        rows.iter()
            .find(|r| r["name"] == name)
            .ok_or("E_SUPPLY missing current domain")
    };
    let source = |name: &str| {
        by_name(name).and_then(|row| row["source"][0].as_str().ok_or("E_SUPPLY source pad"))
    };
    let mut ctrl: Set<String> = parse(&by_name("controller")?["feed"])?;
    require(
        ctrl.len() == 4 && ctrl.insert(text(g, "backup")?.to_owned()),
        "controller supply pads",
    )?;
    let references: Set<String> = parse(&by_name("reference")?["feed"])?;
    let ext = by_name("external")?["feed"][0]
        .as_str()
        .ok_or("E_SUPPLY external source")?;
    let boot = x["contacts"]["legs"]
        .as_array()
        .and_then(|legs| legs.iter().find(|v| v["net"] == "BOOT0"))
        .ok_or("E_SUPPLY boot leg")?;
    let mut mcu_max = None;
    let mut rails = json!({});
    let mut output = None;
    let mut missing = Vec::new();
    let mut downstream: Vec<(&str, Option<f64>)> = Vec::new();
    for (net, id) in [("VCC", local), ("VEXT", aux), ("VIN", source("input")?)] {
        let upstream = net == "VIN";
        let supply = if upstream {
            id.to_owned()
        } else {
            format!("{id}.5")
        };
        let pins = c.a.nets.get(net).ok_or("E_SUPPLY positive network")?;
        let mut consumed: Set<String> = Set::new();
        consumed.insert(supply);
        let mut part = Budget::default();
        let mut bound = |pad: &str, scope: &str, mpn: &str, t: [f64; 2]| -> Res<Option<f64>> {
            let row = &limits[scope][mpn];
            let val = applicable(row, scope, mpn, if upstream { vin } else { [lo, hi] }, t)
                .filter(|_| scope != TAP || matching_header(c, pad, row));
            part.add(
                pad,
                scope,
                mpn,
                val,
                if val.is_some() { row } else { &Value::Null },
            )?;
            Ok(val)
        };
        if net == "VCC" {
            let key = ctrl.iter().cloned().collect::<Vec<_>>().join("+");
            mcu_max = bound(&key, MCU, &c.a.bom[mcu], parse(&controller["junction_c"])?)?;
            consumed.extend(ctrl.iter().cloned());
            for pin in &references {
                let owner = pin.split_once('.').ok_or("E_SUPPLY reference")?.0;
                bound(pin, TAP, &c.a.bom[owner], [cold, hot])?;
                consumed.insert(pin.clone());
            }
        } else if upstream {
            for reg_id in [local, aux] {
                let (a, e) = (format!("{reg_id}.1"), format!("{reg_id}.3"));
                bound(&format!("{a}+{e}"), LDO, unit, parse(&reg["junction_c"])?)?;
                consumed.extend([a, e]);
            }
        }
        for pin in pins {
            if consumed.contains(pin) {
                continue;
            }
            let (owner, n) = pin.split_once('.').ok_or("E_SUPPLY terminal")?;
            let mpn = &c.a.bom[owner];
            if cfg["rail_uf"][mpn].is_number() {
                require(
                    n == "1" && c.symbol_net(&format!("{owner}.2"))? == "GND",
                    "bypass binding",
                )?;
                bound(pin, CAP, mpn, [cold, hot])?;
                consumed.insert(pin.clone());
            }
        }
        if net == "VEXT" {
            part.add(
                ext,
                "external_request",
                &c.a.bom[ext.split_once('.').ok_or("E_SUPPLY port")?.0],
                Some(number(intent, "external_ma")?),
                &Value::Null,
            )?;
            consumed.insert(ext.to_owned());
        }
        for pin in pins {
            if consumed.contains(pin) {
                continue;
            }
            let (owner, n) = pin.split_once('.').ok_or("E_SUPPLY feed")?;
            let resistor = if pin == text(boot, "common")? {
                let r = text(boot, "series")?;
                let mut expected = vec![text(boot, "contact")?.to_owned(), format!("{r}.1")];
                let mut actual =
                    c.a.nets
                        .get(text(boot, "leg")?)
                        .ok_or("E_SUPPLY switch")?
                        .clone();
                expected.sort();
                actual.sort();
                require(
                    expected == actual && c.symbol_net(&format!("{r}.2"))? == "BOOT0",
                    "series path",
                )?;
                r
            } else {
                owner
            };
            let mpn = &c.a.bom[resistor];
            if !upstream && n == "1" && mpn.starts_with("CRCW") {
                let bounds = contacts::part(b, mpn, dt)?;
                part.add(
                    pin,
                    "series_resistance",
                    mpn,
                    Some(1e3 * hi / bounds[0]),
                    &json!({"id":resistor,"ohm":bounds}),
                )?;
            } else {
                part.add(pin, "unclassified", mpn, None, &Value::Null)?;
            }
            consumed.insert(pin.clone());
        }
        require(
            consumed.len() == pins.len() && pins.iter().all(|p| consumed.contains(p)),
            "unmatched positive terminals",
        )?;
        if upstream {
            for (name, val) in &downstream {
                part.add(name, "output_transfer", unit, *val, &Value::Null)?;
            }
        } else {
            missing.extend(part.missing.iter().map(|p| format!("{net}/{p}")));
            downstream.push((net, part.upper()));
            output = if net == "VCC" {
                part.upper()
            } else {
                both(output, part.upper())
            };
        }
        let pressure = rows
            .iter()
            .filter(|r| r["net"] == net)
            .map(|r| number(r, "current_a"))
            .collect::<Res<Vec<_>>>()?
            .iter()
            .sum::<f64>()
            * 1000.;
        rails[net] = part.report(pressure, (!upstream).then_some(rating));
    }
    missing.sort();
    let capacity = within(&rails);
    let input = rails["VIN"]["upper_ma"].clone();
    x["checks"]["regulator_capacity"] = json!(capacity);
    x["checks"]["actual_active_upper_ma"] = json!(output);
    x["supply_groups"]["actual_operating_upper_ma"] = json!(mcu_max);
    x["demand"] = json!({"schema":"RailDemand/1","rails":rails,"output_missing":missing,
        "output_upper_ma":output,"input_upper_ma":input,"rated_for_operation":output.map(|_|capacity),
        "scope":"Static current at requested rail potentials, nonnegative signals, no backdrive. Initial resistor tolerance and film temperature only. Transfer each output once to VIN. Pressure, startup, thermal and DC accuracy remain separate."});
    if !capacity {
        x["checks"]["loaded"] = json!(false);
        x["preferred_ratings"] = json!(false);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn negative_controls_for_applicability() {
        let v = json!({"mpn":"synthetic","source":"https://example.invalid/test","locator":"test fixture",
            "source_sha256":"a".repeat(64),"grade":"operating_max","scope":CAP,
            "voltage_v":[0,6],"temperature_c":[-40,85],"max_ma":0.01});
        let read = |r: &Value| applicable(r, CAP, "synthetic", [3., 3.6], [0., 75.]);
        assert_eq!(read(&v), Some(0.01));
        for (key, value) in [
            ("scope", json!(MCU)),
            ("grade", json!("absolute")),
            ("grade", json!("typical")),
            ("mpn", json!("other")),
            ("temperature_c", json!([0, 74])),
            ("voltage_v", json!([0, 3.5])),
            ("locator", json!("")),
            ("max_ma", json!(-1)),
            ("source_sha256", json!("0".repeat(64))),
        ] {
            let mut changed = v.clone();
            changed[key] = value;
            assert_eq!(read(&changed), None);
        }
    }
    #[test]
    fn simultaneous_demand_and_separate_ratings() {
        let mut main = Budget::default();
        let mut other = Budget::default();
        main.add("A", "test", "test", Some(7.), &Value::Null)
            .unwrap();
        other
            .add("B", "test", "test", Some(7.), &Value::Null)
            .unwrap();
        assert_eq!(both(main.upper(), other.upper()), Some(14.));
        let mut rails = json!({"VCC":main.report(11.,Some(10.)),"VEXT":other.report(7.,Some(10.))});
        assert!(within(&rails));
        main.add("C", "test", "test", None, &Value::Null).unwrap();
        assert!(
            main.add("A", "test", "test", Some(3.), &Value::Null)
                .is_err()
        );
        assert_eq!(both(main.upper(), other.upper()), None);
        rails["VCC"] = main.report(11., Some(10.));
        assert!(!within(&rails));
    }
}
