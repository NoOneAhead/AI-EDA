//! Bounded, passive, common-ground sensor inputs, before the precision
//! converter's series resistor. No loop excitation, isolation or clamping.
use super::*;
#[path = "sensor_board.rs"]
mod board_offsets;
#[cfg(test)]
#[path = "sensor_tests.rs"]
mod tests;

#[derive(Deserialize, Serialize)]
#[serde(tag = "kind", deny_unknown_fields)]
enum Input {
    #[serde(rename = "loop_4_20ma")]
    Loop { compliance_v: f64 },
    #[serde(rename = "voltage_0_10v")]
    Voltage { source_ohm: f64, min_input_ohm: f64 },
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Spec {
    op: String,
    size_um: Pt,
    layers: usize,
    supply_v: f64,
    input_tolerance: f64,
    inputs: Vec<Input>,
    min_bits: usize,
    rate_hz: f64,
    logic_v: f64,
    max_error_fraction: f64,
    max_reference_pp_mv: f64,
    ambient_c: [f64; 2],
    sclk_hz: Option<f64>,
    solver: Option<String>,
    stage: Option<String>,
    #[serde(default)]
    detail: bool,
}
impl Spec {
    fn adc(&self) -> Request {
        Request {
            op: "analog_capture".into(),
            size_um: self.size_um,
            layers: self.layers,
            supply_v: self.supply_v,
            input_tolerance: self.input_tolerance,
            channels: self.inputs.len(),
            input_v: [0., 0.],
            source_ohm: 0.,
            min_bits: self.min_bits,
            rate_hz: self.rate_hz,
            logic_v: self.logic_v,
            max_input_error_mv: 0.,
            max_reference_pp_mv: self.max_reference_pp_mv,
            front_end: None,
            ambient_c: self.ambient_c,
            sclk_hz: self.sclk_hz,
            solver: self.solver.clone(),
            stage: self.stage.clone(),
            detail: self.detail,
        }
    }
}

fn book() -> Res<Book> {
    let mut b = records()?;
    let data = Book::read("sensor", "SensorParts/1")?;
    require(
        data.parts.is_empty(),
        "unexpected local sensor substitution",
    )?;
    for (name, ids) in data.interfaces["imports"]
        .as_object()
        .ok_or("E_SENSOR imports")?
    {
        let schema = match name.as_str() {
            "can485" => "Can485Parts/1",
            "ddr" => "DdrParts/1",
            "ether" => "EtherParts/1",
            "phase" => "PhaseParts/1",
            _ => return Err("E_SENSOR unsupported import".into()),
        };
        let mut src = Book::read(name, schema)?;
        for code in parse::<Vec<String>>(ids)? {
            let r = src
                .parts
                .remove(&code)
                .ok_or("E_SENSOR absent or duplicate part")?;
            require(b.parts.insert(code, r).is_none(), "sensor part shadow")?;
        }
    }
    let cfg = &data.interfaces["frontend"];
    require(
        cfg["delay_tmod"] == 2048
            && cfg["pga_hex"] == "A0"
            && b.interfaces["mode"]["pga_hex"] == "60"
            && b.interfaces["adc"]["delay_tmod"] == 256
            && b.interfaces["adc"]["first_tmod"] == 296
            && b.interfaces["adc"]["data_sps"] == 1000,
        "sensor converter timing mode",
    )?;
    b.interfaces["adc"]["delay_tmod"] = cfg["delay_tmod"].clone();
    b.interfaces["mode"]["pga_hex"] = cfg["pga_hex"].clone();
    b.interfaces["frontend"] = cfg.clone();
    Ok(b)
}

struct R {
    value: f64,
    low: f64,
    high: f64,
    watts: f64,
}
fn component(b: &Book, key: &str, delta: f64, stress: f64) -> Res<R> {
    let v = b.get(key)?;
    let x = &v.parameters;
    let p = number(x, "r_ohm")?;
    let tol = number(x, "tolerance_pct")? * 0.01;
    let tcr = number(x, "tcr_ppm_per_k")? * delta * 1e-6;
    let watts = number(&v.limits, "rated_w_70c")?;
    require(
        (1.0..=1e6).contains(&p)
            && (0.0..0.1).contains(&tol)
            && (0.0..0.1).contains(&tcr)
            && watts > 0.
            && number(&v.limits, "rated_v")? >= stress,
        "sensor resistor data",
    )?;
    Ok(R {
        value: p,
        low: p * (1. - tol) * (1. - tcr),
        high: p * (1. + tol) * (1. + tcr),
        watts,
    })
}

struct Transfer {
    span: f64,
    full: f64,
    gain: [f64; 3],
    source: f64,
    min_source: f64,
    row: Value,
    failures: Vec<&'static str>,
}
impl Input {
    fn candidates(&self, b: &Book, delta: f64) -> Res<Vec<Transfer>> {
        let cfg = &b.interfaces["frontend"];
        let mut options = vec![];
        match *self {
            Self::Loop { compliance_v } => {
                require(
                    (0.01..=60.).contains(&compliance_v),
                    "loop compliance must describe the available burden voltage",
                )?;
                let shunt = text(cfg, "shunt")?;
                let s = component(b, shunt, delta, 0.)?;
                let upper = 0.020 * s.high;
                let w = 0.020 * upper;
                let mut failures = vec![];
                if compliance_v < upper {
                    failures.push("loop_burden");
                }
                if w > s.watts || upper > number(&b.get(shunt)?.limits, "rated_v")? {
                    failures.push("shunt_rating");
                }
                options.push(Transfer{span:0.016,full:0.020,gain:[s.low,s.value,s.high],source:s.high,min_source:s.low,
                    row:json!({"kind":"loop_4_20ma","shunt":shunt,"units":"A","range":[0.004,0.020],
                    "resistance_ohm":[s.low,s.high],"burden_margin_v_before_copper":compliance_v-upper,
                    "shunt_max_w":w,"p70_margin_w":s.watts-w,"stimulus_a":0.020,"stimulus_v":0.020*s.value}),failures});
            }
            Self::Voltage {
                source_ohm,
                min_input_ohm,
            } => {
                require(
                    (0.0..=1e5).contains(&source_ohm) && (0.0..=1e9).contains(&min_input_ohm),
                    "voltage source or input resistance",
                )?;
                let pairs = cfg["divider_pairs"]
                    .as_array()
                    .ok_or("E_SENSOR divider menu")?;
                require((1..=32).contains(&pairs.len()), "divider candidate count")?;
                for pair in pairs {
                    let top = text(pair, "top")?;
                    let bottom = text(pair, "bottom")?;
                    let x = component(b, top, delta, 10.)?;
                    let y = component(b, bottom, delta, 10.)?;
                    let rin = x.low + y.low;
                    let current = 10. / rin;
                    let top_w = current.powi(2) * x.high;
                    let bottom_w = current.powi(2) * y.high;
                    let mut failures = vec![];
                    if rin < min_input_ohm {
                        failures.push("input_impedance");
                    }
                    if top_w > x.watts || bottom_w > y.watts {
                        failures.push("divider_rating");
                    }
                    let pairs = [
                        y.low / (source_ohm + x.high + y.low),
                        y.value / (x.value + y.value),
                        y.high / (x.low + y.high),
                    ];
                    let source = (source_ohm + x.high) * y.high / (source_ohm + x.high + y.high);
                    options.push(Transfer{span:10.,full:10.,gain:pairs,source,min_source:x.low*y.low/rin,
                        row:json!({"kind":"voltage_0_10v","top":top,"bottom":bottom,"units":"V","range":[0.,10.],
                        "input_ohm_min_unloaded":rin,"impedance_margin_ohm":rin-min_input_ohm,
                        "top_max_w":top_w,"bottom_max_w":bottom_w,"p70_margin_w":[x.watts-top_w,y.watts-bottom_w],
                        "stimulus_a":current,"stimulus_v":10.}),failures});
                }
            }
        }
        Ok(options)
    }
}

pub(super) struct Selection {
    input: Value,
    rows: Vec<Value>,
    worst: f64,
    limit: f64,
    provenance: Value,
    size: Pt,
}
impl Selection {
    pub(super) fn attach(
        &self,
        a: &mut Assembly,
        b: &Book,
        n: usize,
        two: &str,
        raw: &str,
    ) -> Res<()> {
        let chosen = &self.rows[n - 1]["selected"];
        let add = |a: &mut Assembly, prefix: &str, k: &str, l: &str, r: &str| {
            a.add(
                b,
                &format!("{prefix}{n}"),
                text(chosen, k)?,
                Assignment::ordered(&[l, r]),
            )
        };
        let input = format!("RAW{n}");
        let current = chosen["kind"] == "loop_4_20ma";
        port(
            a,
            b,
            &format!("J{n}"),
            two,
            &[
                (if current { raw } else { &input }, "source"),
                ("GND", "passive"),
            ],
        )?;
        if current {
            add(a, "XS", "shunt", raw, "GND")?;
        } else {
            add(a, "XT", "top", &input, raw)?;
            add(a, "XB", "bottom", raw, "GND")?;
        }
        Ok(())
    }
    pub(super) fn conditions(&self, rail: &mut Value) -> Res<()> {
        let Pt(w, h) = self.size;
        let pitch = [500, 400, 250, 200, 125, 100, 1000]
            .into_iter()
            .find(|s| w % s == 0 && h % s == 0 && (w / s) * (h / s) <= 75000);
        rail["pitch_um"] = json!(pitch);
        for (i, r) in self.rows.iter().enumerate() {
            let n = i + 1;
            let t = &r["selected"];
            let mut heat = |name: &str, key: &str| -> Res<()> {
                let half = number(t, key)? / 2.;
                for pin in [1, 2] {
                    rail["watts"][format!("{name}{n}.{pin}")] = json!(half);
                }
                Ok(())
            };
            let (in_pad, out_pad) = if t["kind"] == "loop_4_20ma" {
                heat("XS", "shunt_max_w")?;
                ("XS", "XS")
            } else {
                heat("XT", "top_max_w")?;
                heat("XB", "bottom_max_w")?;
                ("XT", "XB")
            };
            rail["loads"].as_array_mut().ok_or("E_SENSOR loads")?.push(json!({
                "source":[format!("J{n}.1"),format!("J{n}.2")],"sink":[format!("{in_pad}{n}.1"),format!("{out_pad}{n}.2")],
                "voltage_v":t["stimulus_v"],"amps":t["stimulus_a"]
            }));
        }
        rail["basis"] = json!(format!(
            "{} Full scale external inputs. Nominal burden voltage for compliance sensitivity. Maximum resistor power envelopes at both pads. Middle divider trace and external wire resistance excluded.",
            text(rail, "basis")?
        ));
        Ok(())
    }
    pub(super) fn report(&self, z: &mut Value, detail: bool) -> Res<()> {
        z["adc_budget"] = z["budget"].take();
        z.as_object_mut()
            .ok_or("E_SENSOR response")?
            .remove("budget");
        z["input_error_channel"] = self
            .rows
            .iter()
            .find(|r| r["selected"]["max_error_fraction"] == self.worst)
            .map_or(Value::Null, |r| r["index"].clone());
        z["input_error"] = json!({"worst_fraction":self.worst,"limit_fraction":self.limit,"remaining_fraction":self.limit-self.worst,"guaranteed":false});
        z["safety"] = json!(
            "Common ground, external excitation only. No reverse polarity, ESD, overload, miswiring, powered-off input or isolation support."
        );
        if detail {
            z["inputs"] = self.input.clone();
            z["frontend"] = json!(self.rows);
            z["frontend_source"] = self.provenance.clone();
            z["not_covered"] = json!([
                "Leakage at zero and actual ADC load. Input copper, shunt return and contact offsets, self-heating, aging and thermal EMF.",
                "Full input resistance excludes finite ADC leakage. P70 comparison only. Film temperature and board derating not validated.",
                "First-order settling at the output of each continuously connected passive network. Switching charge, aliasing, reference ripple and host timing still open. Bits are nominal, not ENOB."
            ]);
        }
        Ok(())
    }
}

pub(in crate::hdi::analog) fn run(q: &Value, out: Option<&Path>) -> V {
    let mut result = evaluate(q, out, None)?;
    if q["detail"] == true {
        result["sensor_spec"] = q.clone();
    }
    Ok(result)
}

// Rebuild the electrical intent from the input, without regenerating the
// layout. Work on the actual copper after any access edits.
pub(in crate::hdi::analog) fn replay(q: &Value, board: &Board, routes: &[Run]) -> V {
    evaluate(q, None, Some((board, routes)))
}

fn evaluate(q: &Value, out: Option<&Path>, recheck: Option<(&Board, &[Run])>) -> V {
    let s: Spec = parse(q)?;
    require(
        s.op == "sensor_interface"
            && s.supply_v == 5.
            && (1..=4).contains(&s.inputs.len())
            && (1e-6..=0.025).contains(&s.max_error_fraction),
        "sensor channel, rail or error fraction",
    )?;
    let mut request = s.adc();
    validate(&request, out)?;
    let b = book()?;
    let delta = (s.ambient_c[0] - 20.)
        .abs()
        .max((s.ambient_c[1] + 30. - 20.).abs());
    let mut rows = vec![];
    let mut worst = -1.;
    let mut review = Value::Null;
    let mut failed = false;
    for (i, input) in s.inputs.iter().enumerate() {
        let mut options = vec![];
        let mut chosen = None;
        let mut best = f64::INFINITY;
        for mut t in input.candidates(&b, delta)? {
            let [low, gain, high] = t.gain;
            let scale = t.span * gain;
            let mut adc = s.adc();
            adc.input_v = [0., t.full * high];
            adc.source_ohm = t.source;
            adc.max_input_error_mv = 1000. * scale * s.max_error_fraction;
            let mut e = electrical::screen(&adc, &b)?;
            let d = (s.ambient_c[0] - 25.)
                .abs()
                .max((s.ambient_c[1] + 30. - 25.).abs());
            let lower = |key: &str, unit: &str| -> Res<f64> {
                let data = &b.get(text(&e["filter"], key)?)?.parameters;
                Ok(number(data, unit)?
                    * (1. - number(data, "tolerance_pct")? * 0.01)
                    * (1. - number(data, "tcr_ppm_per_k")? * 1e-6 * d))
            };
            let tau_min = (lower("resistor", "r_ohm")? + t.min_source) * lower("capacitor", "c_f")?;
            let upper_hz = 1. / (std::f64::consts::TAU * tau_min);
            let odr = number(&e["schedule"], "data_sps")?;
            e["filter"]["corner_hz"][1] = json!(upper_hz);
            e["filter"]["within_nominal_odr_to_10x"] =
                json!(parse::<f64>(&e["filter"]["corner_hz"][0])? >= odr && upper_hz <= 10. * odr);
            let first = t.full * (gain - low).max(high - gain);
            let total = first + number(&e["budget"], "conditional_mv")? * 0.001;
            let fraction = total / scale;
            if fraction > s.max_error_fraction {
                t.failures.push("span_error");
            }
            let mut row = t.row;
            row["nominal_v_per_unit"] = json!(gain);
            row["gain_range"] = json!([low, high]);
            row["first_stage_v"] = json!([(t.full - t.span) * low, t.full * high]);
            row["r_source_max_ohm"] = json!(t.source);
            row["r_source_min_ohm"] = json!(t.min_source);
            row["frontend_error_mv"] = json!(first * 1000.);
            row["adc_error_mv"] = e["budget"]["conditional_mv"].clone();
            row["max_error_fraction"] = json!(fraction);
            row["max_absolute_input_error"] = json!(total / gain);
            row["estimated_span_codes"] = json!(scale * 1e3 / number(&e["converter"], "lsb_mv")?);
            row["span_codes_low_gain"] =
                json!(t.span * low * 1e3 / number(&e["converter"], "lsb_mv")?);
            row["bias_rail_corner_typical_only"] = json!(true);
            row["filter"] = e["filter"].clone();
            row["rc_step_mv"] = e["schedule"]["rc_step_mv"].clone();
            row["failures"] = json!(t.failures);
            row["feasible"] = json!(t.failures.is_empty());
            if t.failures.is_empty() && fraction < best {
                best = fraction;
                chosen = Some((options.len(), adc, e));
            }
            options.push(row);
        }
        let selected = if let Some((index, r, e)) = chosen {
            if best > worst {
                worst = best;
                review = e;
                review["channel"] = json!(i + 1);
                request = r;
            }
            options[index].clone()
        } else {
            failed = true;
            Value::Null
        };
        rows.push(json!({"index":i+1,"selected":selected,"evaluated":options}));
    }
    if failed {
        let problems=rows.iter().filter(|v|v["selected"].is_null()).map(|v|json!({"index":v["index"],"failures":v["evaluated"].as_array().map(|a|a.iter().map(|r|&r["failures"]).collect::<Vec<_>>())})).collect::<Vec<_>>();
        let mut z = json!({"ok":false,"stage":s.stage.as_deref().unwrap_or("route"),"status":"sensor_constraints","qualified":false,"measured":false,"guaranteed":false,"problems":problems});
        if s.detail {
            z["frontend"] = json!(rows);
            z["inputs"] = json!(s.inputs);
        }
        return Ok(z);
    }
    let selection = Selection {
        input: json!(s.inputs),
        rows,
        worst,
        limit: s.max_error_fraction,
        provenance: b.interfaces["frontend"].clone(),
        size: s.size_um,
    };
    if let Some((board, runs)) = recheck {
        require(
            s.stage.as_deref().unwrap_or("route") == "route" && board.d.size == s.size_um,
            "sensor source or outline",
        )?;
        let a = topology_with(&b, &request, Some(&selection))?;
        verify(board, &a)?;
        require(
            board
                .d
                .parts
                .iter()
                .all(|p| a.bom.get(&p.id) == Some(&p.mpn)),
            "sensor BOM drift",
        )?;
        let mut rail = power::declare(&b, &request, &review)?;
        selection.conditions(&mut rail)?;
        let mut result = json!({});
        selection.audit(&mut result, board, runs, &rail, &review, false);
        let mut power = result["board_screen"].take();
        power["source"] = "sensor_recomputed".into();
        if review["status"] == "conditional_budget_exceeded" {
            power["ok"] = json!(false);
            power["status"] = review["status"].clone();
        }
        return Ok(power);
    }
    synthesize(request, b, review, Some(selection))
}

// Match the digital edge and ADC breakout pitch to the actual package.
// Escape dense parts first while preserving every electrical binding.
pub(super) fn orient(plan: &mut Value, r: &Request, b: &Book, vertical: bool) -> Res<()> {
    let adc = &b.interfaces["adc"];
    let p = b.get(text(adc, "mpn")?)?;
    let mut xy = Vec::new();
    for pin in parse::<Vec<usize>>(&adc["analog_pins"])? {
        let [x, y, _, _] = *p
            .pads_um
            .get(pin.wrapping_sub(1))
            .ok_or("E_SENSOR ADC lead")?;
        xy.push(Pt(x, y));
    }
    let pitch = xy
        .windows(2)
        .map(|v| v[0].taxicab(v[1]))
        .min()
        .ok_or("E_SENSOR pitch")?;
    require(
        (200..=1000).contains(&pitch) && pitch % 2 == 0,
        "sensor pitch",
    )?;
    let clock = p
        .functions
        .iter()
        .position(|s| s == "SCLK")
        .ok_or("E_SENSOR SCLK")?;
    let [x, y, _, _] = p.pads_um[clock];
    let a = xy[0];
    let desired = if vertical { Pt(0, -1) } else { Pt(-1, 0) };
    let axis = |Pt(x, y): Pt| {
        if x.abs() > y.abs() {
            Pt(x.signum(), 0)
        } else {
            Pt(0, y.signum())
        }
    };
    let angle = [0, 90, 180, 270]
        .into_iter()
        .find(|d| axis(a.rotate(*d)) == desired)
        .ok_or("E_SENSOR edge projection")?;
    let (spi, power) = match axis(Pt(x, y).rotate(angle)) {
        Pt(1, 0) => ("right", "left"),
        Pt(-1, 0) => ("left", "right"),
        Pt(0, 1) => ("bottom", "top"),
        Pt(0, -1) => ("top", "bottom"),
        _ => return Err("E_SENSOR clock orientation".into()),
    };
    plan["placement"]["edge"]["JSPI"] = edge_options(r.size_um, spi);
    plan["placement"]["edge"]["JPWR"] = edge_options(r.size_um, power);
    plan["board"]["parts"]
        .as_array_mut()
        .ok_or("E_SENSOR parts")?
        .sort_by_key(|p| std::cmp::Reverse(p["bind"].as_object().map_or(0, |v| v.len())));
    plan["board"]["grid"] = json!(pitch / 2);
    Ok(())
}
