//! Bind a nominal power deck to physical force and return pads, then
//! evaluate every declared cooling and grid assumption on the final copper.
use super::*;
mod bias;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Setup {
    #[serde(default)]
    spread: bool,
    #[serde(default)]
    thermal_vias: usize,
    #[serde(default)]
    slice_counts: Vec<usize>,
    ports: BTreeMap<String, [String; 2]>,
    h_w_m2k: Vec<f64>,
    pitch_um: Vec<i32>,
    basis: String,
}

fn terminal(ir: &Value, pad: &str, net: &str) -> Res<()> {
    let (id, pin) = pad
        .split_once('.')
        .ok_or("E_MODULE_MODEL rail_screen expects part.pad")?;
    let part = &ir["bom"][id];
    let found = part["pins"].as_object().is_some_and(|pins| {
        pins.values()
            .any(|p| p["net"] == net && p["pad"].as_u64().is_some_and(|n| n.to_string() == pin))
    });
    if !found
        || crate::catalog::load(text(part, "mpn")?, false)?.raw["parameters"]["type"] != "connector"
    {
        return Err(format!(
            "E_MODULE_MODEL terminal={pad} net={net} expected connector contact"
        ));
    }
    Ok(())
}

pub(super) fn contact(ir: &Value, id: &str, pin: &str, net: &str) -> Res<String> {
    let v = &ir["bom"][id]["pins"][pin];
    if v["net"] != net {
        return Err(format!(
            "E_MODULE_MODEL terminal={id}.{pin} net={net} force pin mismatch"
        ));
    }
    Ok(format!("{id}.{}", parse::<u64>(&v["pad"])?))
}

struct Tap {
    voltage: f64,
    pads: [String; 2],
    amperes: f64,
}

pub(super) fn derive(
    spec: &Value,
    raw: &Value,
    m: &Value,
    dc: &Value,
    loads: &supply::Loads,
    signal: Option<&Transfer>,
) -> V {
    let s: Setup = parse(raw).map_err(|e| format!("E_MODULE_MODEL rail_screen {e}"))?;
    valid(
        s.thermal_vias <= 4 && (s.thermal_vias == 0 || s.spread),
        "rail_screen thermal_vias expects 0..4 with spread enabled",
    )?;
    if raw.get("slice_counts").is_some() {
        valid(
            (2..=4).contains(&s.slice_counts.len())
                && s.slice_counts[0] == 8
                && s.slice_counts.windows(2).all(|p| p[0] < p[1])
                && s.slice_counts.iter().all(|v| matches!(v, 8 | 16 | 32 | 64)),
            "rail_screen slice_counts must start with 8 and add distinct, increasing values from 16, 32, 64",
        )?;
    }
    let Pt(w, h) = parse(&spec["size_um"])?;
    let layers: i64 = parse(&spec["layers"])?;
    valid(
        !s.spread || layers == 4,
        "rail_screen spread requires a four-layer power plane",
    )?;
    valid(
        !s.basis.trim().is_empty()
            && s.basis.len() <= 256
            && (1..=2).contains(&s.h_w_m2k.len())
            && s.h_w_m2k.iter().all(|x| (0.1..=500.).contains(x))
            && s.h_w_m2k.windows(2).all(|a| a[0] < a[1]),
        "rail_screen requires basis and 1..2 increasing h_w_m2k values",
    )?;
    valid(
        (2..=4).contains(&s.pitch_um.len()) && s.pitch_um.windows(2).all(|a| a[0] > a[1]),
        "rail_screen needs 2..4 distinct pitches from coarse to fine",
    )?;
    for &pitch in &s.pitch_um {
        if !(100..=1500).contains(&pitch)
            || pitch % 2 != 0
            || w % pitch != 0
            || h % pitch != 0
            || w / pitch < 2
            || h / pitch < 2
            || i64::from(w / pitch) * i64::from(h / pitch) * layers > 300000
        {
            return Err(format!(
                "E_MODULE_MODEL rail_screen pitch_um={pitch} must be even, divide both board dimensions and fit 300000 layer cells"
            ));
        }
    }
    let mut required = loads.keys().collect::<std::collections::BTreeSet<_>>();
    if let Some(t) = signal {
        required.extend(t.inputs());
        required.extend(t.outputs.keys());
    }
    for net in required.iter().copied().chain(s.ports.keys()) {
        if !required.contains(net) || !s.ports.contains_key(net) {
            return Err(format!(
                "E_MODULE_MODEL net={net} rail_screen ports must cover each declared external load and signal once"
            ));
        }
    }
    let ir = &spec["composition"]["ir"];
    let parts = m["parts"].as_array().ok_or("E_MODULE_MODEL circuit")?;
    let metric = |name: &str, id: &str| number(&dc["metrics"], &format!("{name}:{id}"));
    let mut taps = BTreeMap::new();
    let mut paths = vec![];
    let mut watts = BTreeMap::new();
    let mut headroom = BTreeMap::new();
    let roles: Vec<(String, String)> = parse(&ir["roles"])?;
    for (positive, role) in &roles {
        let Role::Source(mv) = Role::parse(role)? else {
            continue;
        };
        let (owner, pin) = positive
            .split_once('.')
            .ok_or("E_MODULE_MODEL input terminal")?;
        let candidates: Vec<_> = roles
            .iter()
            .filter(|(key, r)| {
                key.split_once('.').is_some_and(|(a, _)| a == owner) && r == "ground"
            })
            .collect();
        let [negative] = candidates[..] else {
            return Err(format!(
                "E_MODULE_MODEL terminal={positive} need one declared ground on the supply connector"
            ));
        };
        let net = ir["bom"][owner]["pins"]
            .as_object()
            .and_then(|pins| {
                pins.values()
                    .find(|p| p["pad"].as_u64().is_some_and(|n| n.to_string() == pin))
            })
            .and_then(|p| p["net"].as_str())
            .ok_or("E_MODULE_MODEL missing supply net")?;
        terminal(ir, positive, net)?;
        terminal(ir, &negative.0, "GND")?;
        taps.insert(
            net.to_owned(),
            Tap {
                voltage: f64::from(mv) * 0.001,
                pads: [positive.clone(), negative.0.clone()],
                amperes: 0.,
            },
        );
    }
    let powered: Set<_> = parts
        .iter()
        .filter(|p| matches!(p["type"].as_str(), Some("V" | "ldo")))
        .map(|p| text(p, "p"))
        .collect::<Res<_>>()?;
    let feeds = &spec["transfer"]["series_feeds"];
    let mut series = feed::Injections::default();
    let mut bias = bias::Injections::default();
    // Compact arrays are solely external fixture elements created by circuit().
    for part in parts.iter().filter(|p| p.is_object()) {
        let id = text(part, "id")?;
        let net = text(part, "p")?;
        match text(part, "type")? {
            "V" | "C" => (),
            "load" if id.starts_with('@') => (),
            "load" if signal.is_some() => {
                let bias::Draw { pins, amps, loss } = bias.active(ir, part, dc)?;
                watts.insert(pins[1].clone(), display(loss)?);
                paths.push((net, pins, amps));
            }
            "amp" if signal.is_some() => {
                bias.channels.insert(id.to_string());
            }
            "ldo" => {
                let mpn = text(&ir["bom"][id], "mpn")?;
                let model = model(mpn)?.ok_or("E_MODULE_MODEL regulator")?;
                let stage = &model["branches"][0];
                let feed = text(part, "cp")?;
                let input = contact(ir, id, text(stage, "cp")?, feed)?;
                let output = contact(ir, id, text(stage, "p")?, net)?;
                let ground = contact(ir, id, text(stage, "n")?, "GND")?;
                let current = metric("demand_a", id)?;
                let loss = metric("loss_w", id)?;
                valid(
                    current >= 0. && loss >= 0.,
                    "rail_screen only models forward delivery",
                )?;
                watts.insert(ground.clone(), display(loss)?);
                headroom.insert(input.clone(), display(metric("headroom_v", id)? * 1000.)?);
                let amps = current + number(part, "iq")?;
                if let Some(bank) = feeds.get(feed) {
                    series.distribute(
                        bank,
                        id,
                        [input, ground.clone()],
                        amps,
                        &mut watts,
                        &mut paths,
                    )?;
                } else {
                    paths.push((feed, [input, ground.clone()], amps));
                }
                taps.insert(
                    net.to_owned(),
                    Tap {
                        voltage: number(part, "value")?,
                        pads: [output, ground],
                        amperes: 0.,
                    },
                );
            }
            "R" => {
                let other = text(part, "n")?;
                if [&feeds[net], &feeds[other]]
                    .iter()
                    .any(|bank| bank["resistors"].get(id).is_some())
                {
                    continue;
                }
                if signal.is_some() && !powered.contains(net) && !powered.contains(other) {
                    let card = crate::catalog::load(text(part, "mpn")?, false)?;
                    let current = metric("i", id)?;
                    let heat = display(metric("w", id)? / 2.)?;
                    for (idx, node, flow) in [(0, net, -current), (1, other, current)] {
                        let key = contact(ir, id, &card.pins[idx].0, node)?;
                        watts.insert(key.clone(), heat);
                        bias.inject(node, &key, flow);
                    }
                    continue;
                }
                let rail = match (net, other) {
                    (k, "GND") | ("GND", k) if k != "GND" => k,
                    _ => {
                        return Err(format!(
                            "E_MODULE_MODEL terminal={id} rail_screen needs a grounded shunt"
                        ));
                    }
                };
                let card = crate::catalog::load(text(part, "mpn")?, false)?;
                let pins = |k: &str| {
                    card.pins
                        .iter()
                        .find_map(|(name, _)| contact(ir, id, name, k).ok())
                        .ok_or("E_MODULE_MODEL shunt contact")
                };
                let pair = [pins(rail)?, pins("GND")?];
                for pin in &pair {
                    watts.insert(pin.clone(), display(metric("w", id)? / 2.)?);
                }
                paths.push((rail, pair, metric("i", id)?.abs()));
            }
            _ => {
                return Err(format!(
                    "E_MODULE_MODEL terminal={id} unsupported rail_screen branch"
                ));
            }
        }
    }
    for (net, ports) in &s.ports {
        terminal(ir, &ports[0], net)?;
        terminal(ir, &ports[1], "GND")?;
        valid(
            ports[0].split('.').next() == ports[1].split('.').next(),
            "rail_screen power and return must share a connector",
        )?;
        if let Some(ma) = loads.get(net) {
            paths.push((net.as_str(), ports.clone(), ma * 0.001));
        }
    }
    let mut legs = vec![];
    for (rail, sink, amps) in paths {
        let Some(tap) = taps.get_mut(rail) else {
            return Err(format!(
                "E_MODULE_MODEL net={rail} not driven for rail_screen"
            ));
        };
        valid(
            (0.0..=10.).contains(&amps),
            "rail_screen current outside 0..10 A",
        )?;
        if amps > 0. {
            tap.amperes += amps;
            legs.push(json!({"source":tap.pads,"voltage_v":display(tap.voltage)?,"sink":sink,"amps":display(amps)?}));
        }
    }
    valid(
        !legs.is_empty() && legs.len() <= 64 && taps.len() <= 15 && !headroom.is_empty(),
        "rail_screen requires 1..64 paths, a regulator and at most 15 supply nets",
    )?;
    for p in parts.iter().filter(|p| p["type"] == "ldo") {
        let rail = text(p, "p")?;
        let amps = metric("demand_a", text(p, "id")?)?;
        valid(
            (taps[rail].amperes - amps).abs() < 1e-10,
            "rail_screen current conservation",
        )?;
    }
    let mut report = json!({"loads":legs,"watts":watts,"headroom_mv":headroom,
        "scope":"Conditional DC. All regulator heat at the return force pad, shunt loss split between pads. Ideal sources, no package, contact or junction model."});
    if !series.paths.is_empty() {
        valid(signal.is_none(), "series feeds require fixed DC loads")?;
        report["bias_injections_a"] = json!(series.amps);
        report["feed_paths"] = json!(series.paths);
        report["scope"] = json!(
            "Nominal fixed DC currents. Regulator loss at return pad, resistor loss split across pads. Copper drops across both sides of each feed. No contact, junction, transient or drift model."
        );
    }
    if let Some(t) = signal {
        report["bias_injections_a"] = bias.finish(t, dc, &s.ports)?;
        report["scope"] = json!(
            "Nominal DC only. Positive pad current enters copper. Bias currents supplement supply paths and relocate amplifier returns. Regulator and amplifier losses at return pads, resistor heat split equally. External loads off board. No current feedback from copper drops, AC heating, contact or junction model."
        );
    }
    Ok(report)
}

pub(in crate::hdi) fn cases(spec: &Value) -> Res<Option<Value>> {
    let Some(input) = spec["electrical"].get("rail_screen") else {
        return Ok(None);
    };
    let setup: Setup = parse(input)?;
    let m = &spec["transfer"]["rail_screen"];
    let limits = &spec["common"];
    let ambient = limits["ambient_c"][1]
        .as_f64()
        .ok_or("E_MODULE_MODEL rail_screen requires hardware_project with ambient_c and limits")?;
    let rise = number(limits, "max_temperature_rise_c")?;
    let drop = number(limits, "dc_path_drop_fraction_max")?;
    let mut rows = vec![];
    for h in setup.h_w_m2k {
        for pitch in &setup.pitch_um {
            let mut condition = json!({"loads":m["loads"],"watts":m["watts"],
                "heat_model":"slices","plane_refinement":2,"pitch_um":pitch,
                "basis":setup.basis,"h_w_m2k":h,"ambient_c":ambient,
                "max_rise_c":rise,"max_drop_fraction":drop});
            if let Some(currents) = m.get("bias_injections_a") {
                condition["bias_injections_a"] = currents.clone();
            }
            if setup.slice_counts.is_empty() {
                rows.push(json!({"conditions":condition}));
            } else {
                for count in &setup.slice_counts {
                    condition["slice_samples"] = json!(count);
                    rows.push(json!({"conditions":condition}));
                }
            }
        }
    }
    Ok(Some(json!({"cases":rows})))
}

pub(in crate::hdi) fn assess(spec: &Value, row: &mut Value, solution: &Value) -> Res<bool> {
    let reserve = &spec["transfer"]["rail_screen"]["headroom_mv"];
    let terminals = solution["terminals"]
        .as_array()
        .ok_or("E_MODULE_MODEL rail_screen no terminal results")?;
    let mut drop_margin = f64::INFINITY;
    let mut regulation = f64::INFINITY;
    for x in terminals {
        drop_margin = drop_margin.min(number(x, "drop_margin_mv")?);
        if let Some(available) =
            reserve[x["sink"][0].as_str().ok_or("E_MODULE_MODEL sink")?].as_f64()
        {
            let drop = number(x, "feed_mv")? + number(x, "return_mv")?;
            regulation = regulation.min(available - drop);
        }
    }
    feed::margins(spec, row, solution, &mut drop_margin, &mut regulation)?;
    valid(
        drop_margin.is_finite() && regulation.is_finite(),
        "missing regulated path",
    )?;
    row["drop_margin_mv"] = json!(drop_margin);
    row["headroom_mv"] = json!(regulation);
    row["converged"] = solution["converged"].clone();
    row["ok"] = json!(solution["ok"] == true && regulation >= 0. && drop_margin >= 0.);
    if solution["ok"] == true && drop_margin < 0. {
        row["status"] = json!("feed_drop_exceeded");
    }
    if row["converged"] == true && regulation < 0. {
        row["status"] = json!("regulation_lost");
    }
    Ok(row["ok"] == true)
}

pub(in crate::hdi) fn summary(spec: &Value, results: &[Value]) -> V {
    let limit = number(&spec["common"], "max_temperature_rise_c")?;
    let peak = results
        .iter()
        .filter_map(|r| r["rise_k"].as_f64())
        .reduce(f64::max);
    let setup: Setup = parse(&spec["electrical"]["rail_screen"])?;
    let n = setup.pitch_um.len();
    let samples = setup.slice_counts.len().max(1);
    valid(
        n >= 2 && results.len() == n * setup.h_w_m2k.len() * samples,
        "incomplete cooling grid",
    )?;
    let i = results
        .iter()
        .position(|r| r["rise_k"].as_f64() == peak)
        .ok_or("E_MODULE_MODEL missing thermal screen")?;
    let mut worst = json!({"index":i,"pitch_um":setup.pitch_um[i/samples%n],"h_w_m2k":setup.h_w_m2k[i/samples/n]});
    let min_drop = results
        .iter()
        .filter_map(|r| r["drop_margin_mv"].as_f64())
        .reduce(f64::min);
    let min_headroom = results
        .iter()
        .filter_map(|r| r["headroom_mv"].as_f64())
        .reduce(f64::min);
    let exceed = results
        .iter()
        .any(|r| r["converged"] == true && r["ok"] == false);
    let uncertain = results.iter().any(|r| r["converged"] != true);
    if samples > 1 {
        worst["slice_samples"] = json!(setup.slice_counts[i % samples]);
    }
    let mut report = json!({"status":if exceed{"FAIL"}else if uncertain{"UNKNOWN"}else{"screened"},
        "mesh_qualified":false,"qualified":false,"max_rise_k":peak,"limit_k":limit,"hottest":worst,
        "cases":results.len(),"minimum_drop_margin_mv":min_drop,"minimum_headroom_mv":min_headroom});
    if samples > 1 {
        let mut span = 0_f64;
        let mut crossings = 0;
        let mut complete = 0;
        for group in results.chunks_exact(samples) {
            if group.iter().all(|r| r["converged"] == true) {
                let values = group
                    .iter()
                    .map(|r| number(r, "rise_k"))
                    .collect::<Res<Vec<_>>>()?;
                let lo = values.iter().copied().fold(f64::INFINITY, f64::min);
                let hi = values.iter().copied().fold(f64::NEG_INFINITY, f64::max);
                span = span.max(hi - lo);
                crossings += usize::from(lo <= limit && hi > limit);
                complete += 1;
            }
        }
        report["integration"] = json!({"slice_counts":setup.slice_counts,"complete_groups":complete,
            "groups":results.len()/samples,"max_span_k":(complete>0).then_some(span),"limit_crossings":crossings,
            "scope":"Same pitch and cooling. Every density is binding. Spread is a sensitivity, not a bound on mesh error."});
    }
    Ok(report)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn request() -> Value {
        let mut q: Value =
            serde_json::from_slice(&std::fs::read("examples/composition/regulated.json").unwrap())
                .unwrap();
        q["brief"]["layers"] = json!(4);
        q["brief"]["stage"] = json!("compile");
        q["brief"]["electrical"]["rail_screen"] = json!({
        "basis":"unit test, assumed convection",
        "ports":{"V33":["header_J.1","header_J.3"],"REF":["header_J.2","header_J.4"]},
        "pitch_um":[500,250],"h_w_m2k":[5,10],"spread":true});
        q
    }
    fn compile(q: &Value) -> V {
        let mut spec = crate::hdi::brief::run(&q["brief"], None)?["spec"].clone();
        crate::hdi::brief::modules::constrain(&mut spec, &q["common"])?;
        Ok(spec)
    }
    #[test]
    fn paired_integration_does_not_replace_a_failed_grid() {
        let mut q = request();
        for bad in [
            json!(null),
            json!([]),
            json!([8]),
            json!([16, 32]),
            json!([8, 32, 16]),
            json!([8, 8]),
            json!([8, 128]),
        ] {
            q["brief"]["electrical"]["rail_screen"]["slice_counts"] = bad;
            assert!(compile(&q).is_err());
        }
        q["brief"]["electrical"]["rail_screen"]["slice_counts"] = json!([8, 32, 64]);
        let spec = compile(&q).unwrap();
        let grid = cases(&spec).unwrap().unwrap();
        let rows = grid["cases"].as_array().unwrap();
        assert_eq!(rows.len(), 12);
        assert_eq!(rows[8]["conditions"]["slice_samples"], 64);
        assert_eq!(rows[8]["conditions"]["pitch_um"], 500);
        let limit = number(&spec["common"], "max_temperature_rise_c").unwrap();
        let mut results = vec![json!({"rise_k":limit-1.,"converged":true,"ok":true}); rows.len()];
        for index in [3, 5] {
            results[index] = json!({"rise_k":limit+1.,"converged":true,"ok":false});
            let r = summary(&spec, &results).unwrap();
            assert_eq!(r["status"], "FAIL");
            assert_eq!(r["integration"]["limit_crossings"], 1);
            assert_eq!(r["integration"]["max_span_k"], 2.);
            assert_eq!(
                r["hottest"]["slice_samples"],
                rows[index]["conditions"]["slice_samples"]
            );
            assert_eq!(r["hottest"]["pitch_um"], 250);
            results[index] = results[0].clone();
        }
        results[3]["converged"] = json!(false);
        let r = summary(&spec, &results).unwrap();
        assert_eq!(r["status"], "UNKNOWN");
        assert_eq!(r["integration"]["complete_groups"], 3);
        assert!(summary(&spec, &results[..11]).is_err());
    }
    #[test]
    fn force_pins_and_device_watts_follow_the_sealed_circuit() {
        let q = request();
        let spec = compile(&q).unwrap();
        let data = &spec["transfer"]["rail_screen"];
        let paths = data["loads"].as_array().unwrap();
        assert_eq!(paths.len(), 4);
        let load = paths.iter().find(|l| l["sink"][0] == "header_J.2").unwrap();
        assert_eq!(load["source"], json!(["reference_V1.6", "reference_V1.1"]));
        let feed = paths.iter().find(|l| l["sink"][0] == "ldo_U2.1").unwrap();
        assert!((number(feed, "amps").unwrap() - 0.080025).abs() < 1e-12);
        assert!((number(&data["watts"], "ldo_U2.2").unwrap() - 0.136125).abs() < 1e-12);
        assert!(data["watts"].get("reference_V1.2").is_none());
        let grid = cases(&spec).unwrap().unwrap();
        assert_eq!(grid["cases"].as_array().unwrap().len(), 4);
        let last = &grid["cases"][3]["conditions"];
        assert_eq!(number(last, "h_w_m2k").unwrap(), 10.);
        assert_eq!(last["pitch_um"], 250);
        assert_eq!(number(last, "ambient_c").unwrap(), 45.);
        assert_eq!(last["loads"], data["loads"]);
    }
    fn biased() -> Value {
        let mut q: Value = serde_json::from_slice(
            &std::fs::read("examples/composition/buffer-fanout.json").unwrap(),
        )
        .unwrap();
        q["brief"]["stage"] = json!("compile");
        q["brief"]["electrical"]["rail_screen"] = json!({
            "basis":"nominal DC, assumed boundary", "h_w_m2k":[12], "pitch_um":[1000,500],
            "ports":{"V33":["J1.3","J1.4"],"AIN":["J1.1","J1.4"],"AOUT":["J1.2","J1.4"],
                "BUFFERED":["taps_J.1","taps_J.3"], "BOUT":["taps_J.2","taps_J.4"]}
        });
        q
    }

    #[test]
    fn dc_bias_returns_at_the_actual_load_and_heats_only_on_board_devices() {
        let q = biased();
        let spec = compile(&q).unwrap();
        let model = &spec["transfer"];
        let power = &model["rail_screen"];
        let pads = &power["bias_injections_a"];
        let out = number(&model["outputs"]["BUFFERED"], "dc_v").unwrap();
        let expected = out * (1. / 10000. + 1. / 101000. + 1. / 32000.);
        let check = |x: f64, y: f64| assert!((x - y).abs() < 1e-10, "{x} vs {y}");
        check(number(pads, "buffer_U1.1").unwrap(), expected);
        check(number(pads, "buffer_U1.4").unwrap(), -expected);
        check(number(pads, "taps_J.3").unwrap(), out / 10000.);
        check(number(pads, "taps_J.4").unwrap(), out / 32000.);
        check(number(pads, "J1.4").unwrap(), out / 101000.);
        check(
            number(&power["watts"], "buffer_U1.4").unwrap(),
            3.3 * 0.00012 + (3.3 - out) * expected,
        );
        check(
            number(&power["watts"], "aux_R1.2").unwrap(),
            (out / 32000.).powi(2) * 5000.,
        );
        assert!(power["watts"].get("J1.2").is_none());
        let load = power["loads"]
            .as_array()
            .unwrap()
            .iter()
            .find(|leg| leg["sink"][0] == "buffer_U1.8")
            .unwrap();
        check(number(load, "amps").unwrap(), 0.00012 + expected);
        let grid = cases(&spec).unwrap().unwrap();
        assert_eq!(grid["cases"][1]["conditions"]["bias_injections_a"], *pads);
        let revived: Value = serde_json::from_str(&pads.to_string()).unwrap();
        assert_eq!(revived, *pads);
    }

    #[test]
    fn signal_ports_require_the_declared_connector_and_return() {
        for (name, val) in [
            ("AIN", json!(["J1.2", "J1.4"])),
            ("AOUT", json!(["J1.2", "taps_J.3"])),
            ("BUFFERED", json!(["buffer_U1.1", "buffer_U1.4"])),
            ("GROUND", json!(["J1.2", "J1.4"])),
            ("watts", json!({})),
        ] {
            let mut q = biased();
            q["brief"]["electrical"]["rail_screen"]["ports"][name] = val;
            assert!(compile(&q).unwrap_err().starts_with("E_MODULE_MODEL"));
        }
        let mut q = biased();
        q["brief"]["electrical"]["rail_screen"]["ports"]
            .as_object_mut()
            .unwrap()
            .remove("BOUT");
        assert!(compile(&q).unwrap_err().contains("net=BOUT"));
    }

    #[test]
    fn stack_errors_report_both_the_foil_and_the_conflicting_entry() {
        let mut q = request();
        q["brief"]["copper_um"] = json!([70, 35, 35, 70]);
        q["brief"]["laminate_entry"] = json!(46);
        let reason = compile(&q).unwrap_err();
        assert!(reason.starts_with("E_MODULE_BOARD copper_um=[70,35,35,70] laminate_entry=46"));
        assert!(
            crate::edit::error(&reason)["hint"]
                .as_str()
                .unwrap()
                .contains("laminate_entry")
        );
        q["brief"]["laminate_entry"] = json!(37);
        assert_eq!(compile(&q).unwrap()["material"]["laminate"]["entry"], 37);
    }
    #[test]
    fn reject_unbound_or_incomplete_screen_inputs() {
        for (field, value) in [
            ("/ports/REF/0", json!("header_J.1")),
            ("/ports/REF/0", json!("reference_V1.5")),
            ("/ports/REF/1", json!("inlet_J1.2")),
            ("/ports", json!({"REF":["header_J.2","header_J.3"]})),
            ("/pitch_um", json!([250])),
            ("/pitch_um", json!([250, 500])),
            ("/pitch_um", json!([500, 500])),
            ("/pitch_um", json!([500, 300])),
            ("/pitch_um", json!([500, 100])),
            ("/h_w_m2k", json!([0.])),
            ("/h_w_m2k", json!([8., 8.])),
            ("/basis", json!("  ")),
        ] {
            let mut q = request();
            *q["brief"]["electrical"]["rail_screen"]
                .pointer_mut(field)
                .unwrap() = value;
            assert!(
                compile(&q).unwrap_err().starts_with("E_MODULE_MODEL"),
                "{field}"
            );
        }
        let mut q = request();
        q["brief"]["electrical"]["rail_screen"]["watts"] = json!({});
        assert!(compile(&q).is_err());
        q = request();
        q["brief"]["layers"] = json!(2);
        assert!(compile(&q).unwrap_err().contains("spread"));
    }
}
