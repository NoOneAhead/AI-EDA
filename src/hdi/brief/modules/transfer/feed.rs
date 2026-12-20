//! Resolve a private regulator input through real series resistance.
//! The electric solver stamps the upstream current of each LDO. A separate
//! conductance calculation checks those currents and the full initial R range.
use super::*;

struct Arm<'a> {
    id: &'a str,
    pads: [String; 2],
    ohm: f64,
    tolerance: f64,
    volts: f64,
    watts: f64,
}

impl Arm<'_> {
    fn conductance(&self, corner: f64) -> f64 {
        (self.ohm * (1. + corner * self.tolerance)).recip()
    }
}

pub(super) struct Bank<'a> {
    input: &'a str,
    external: &'a str,
    source_v: f64,
    stages: Vec<&'a Value>,
    arms: Vec<Arm<'a>>,
}

// Insist on a single external source and only resistors in parallel.
// A bypass to ground doesn't take part in the DC solution. Never promote a
// connector pin, an op-amp signal or an arbitrary pull-up to an ideal supply.
pub(super) fn identify<'a>(
    ir: &Value,
    m: &'a Value,
    select: &mut Vec<String>,
) -> Res<Vec<Bank<'a>>> {
    let parts = m["parts"].as_array().ok_or("E_MODULE_MODEL circuit")?;
    let mut pending: BTreeMap<&str, Vec<&Value>> = BTreeMap::new();
    for reg in parts.iter().filter(|p| p["type"] == "ldo") {
        let input = text(reg, "cp")?;
        if !parts
            .iter()
            .any(|p| matches!(p["type"].as_str(), Some("ldo" | "V")) && p["p"] == input)
        {
            pending.entry(input).or_default().push(reg);
        }
    }
    let mut banks = vec![];
    for (input, stages) in pending {
        let mut arms = vec![];
        let mut upstream = None;
        let fail = |why: &str| format!("E_MODULE_POWER net={input} series feed {why}");
        // A name alone cannot create a power source. Missing paths retain
        // the existing physical diagnostic and never enter the DC solve.
        if !parts
            .iter()
            .any(|p| p["type"] == "R" && (p["p"] == input || p["n"] == input))
        {
            continue;
        }
        if input == "GND" {
            return Err(fail("requires a private input"));
        }
        for part in parts.iter().filter(|p| p["p"] == input || p["n"] == input) {
            let other = text(part, if part["p"] == input { "n" } else { "p" })?;
            if part["type"] == "C" && other == "GND" {
                continue;
            }
            let id = text(part, "id")?;
            let src = parts
                .iter()
                .find(|p| p["type"] == "V" && p["p"] == other && p["supply"] == true);
            if part["type"] != "R" || src.is_none() || upstream.is_some_and(|(n, _)| n != other) {
                return Err(fail(&format!(
                    "terminal={id} expected parallel resistors from one connector, found {other}"
                )));
            }
            upstream = Some((other, number(src.unwrap(), "value")?));
            let mpn = text(part, "mpn")?;
            let card = crate::catalog::load(mpn, false)?;
            let pad = |i: usize| {
                screen::contact(
                    ir,
                    id,
                    &card.pins[i].0,
                    if i == 0 {
                        text(part, "p")?
                    } else {
                        text(part, "n")?
                    },
                )
            };
            let mut pads = [pad(0)?, pad(1)?];
            if part["p"] == input {
                pads.swap(0, 1);
            }
            let book = model(mpn)?.ok_or("E_MODULE_MODEL resistor model")?;
            let tolerance = number(&book["parameters"], "tolerance")?;
            let ohm = crate::electric::ir::num(&part["value"], "Ohm")?;
            if m["devices"][mpn]["p70"]["mode"] != "standard"
                || !(ohm > 0. && tolerance > 0. && tolerance < 1.)
            {
                return Err(format!(
                    "E_MODULE_MODEL terminal={id} series feed needs a standard P70 rating and initial tolerance"
                ));
            }
            arms.push(Arm {
                id,
                pads,
                ohm,
                tolerance,
                watts: number(part, "rated_w")?,
                volts: number(part, "rated_v")?,
            });
            for k in ["i", "w"] {
                select.push(format!("{k}:{id}"));
            }
        }
        let (external, source_v) = upstream.ok_or_else(|| fail("missing upstream source"))?;
        for (id, row) in ir["bom"].as_object().ok_or("E_MODULE_MODEL BOM")? {
            let pins = row["pins"].as_object().ok_or("E_MODULE_MODEL pins")?;
            if pins.values().any(|p| p["net"] == input)
                && !parts.iter().any(|p| {
                    p["id"] == *id
                        && ((p["type"] == "ldo" && p["cp"] == input)
                            || (matches!(p["type"].as_str(), Some("R" | "C"))
                                && (p["p"] == input || p["n"] == input)))
                })
            {
                return Err(fail(&format!("terminal={id} unmodelled connection")));
            }
        }
        select.push(format!("v:{input}"));
        banks.push(Bank {
            input,
            external,
            source_v,
            stages,
            arms,
        });
    }
    Ok(banks)
}

fn same(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-10 * (1. + a.abs())
}

impl Bank<'_> {
    fn report(&self, ir: &Value, dc: &Value) -> V {
        let input = self.input;
        let metric = |k: &str, id: &str| number(&dc["metrics"], &format!("{k}:{id}"));
        let nominal = metric("v", input)?;
        let mut current = 0.;
        for stage in &self.stages {
            let id = text(stage, "id")?;
            valid(
                metric("amp_draw_a", id)? == 0. || stage.get("input_range_mv").is_some(),
                "series feed cannot omit active amplifier draw",
            )?;
            current += metric("demand_a", id)? + number(stage, "iq")?;
        }
        valid(
            current > 0. && current <= 10.,
            "series feed current outside (0,10] A",
        )?;
        let total = |c| self.arms.iter().map(|a| a.conductance(c)).sum::<f64>();
        let eq = 1. / total(0.);
        valid(
            same(nominal, self.source_v - current * eq),
            "series feed KCL mismatch",
        )?;
        let drop_max = current / total(1.);
        let min_v = self.source_v - drop_max;
        let max_v = self.source_v - current / total(-1.);
        let mut stages = json!({});
        for stage in &self.stages {
            let id = text(stage, "id")?;
            let card = crate::catalog::load(text(&ir["bom"][id], "mpn")?, false)?;
            let [lo, hi]: [u32; 2] = parse(&card.raw["supply_mv"])?;
            let dropout = number(stage, "value")? + number(stage, "dropout")?;
            let required = (f64::from(lo) / 1000.).max(dropout);
            if min_v < required || max_v > f64::from(hi) / 1000. {
                return Err(format!(
                    "E_MODULE_POWER terminal={id} net={input} series feed input_min_v={min_v} input_max_v={max_v} required_min_v={required} required_max_v={} including dropout and initial resistance tolerance",
                    f64::from(hi) / 1000.
                ));
            }
            stages[id] = json!({"limit_mv":[lo,hi],"min_headroom_mv":display(1000.*(min_v-dropout))?,
                "lower_margin_mv":display(1000.*(min_v-required))?,"upper_margin_mv":display(f64::from(hi)-1000.*max_v)?});
        }
        let mut resistors = json!({});
        let mut watts = 0.;
        for arm in &self.arms {
            let a = current * eq / arm.ohm;
            let w = a * a * arm.ohm;
            valid(
                same(a, metric("i", arm.id)?.abs()) && same(w, metric("w", arm.id)?),
                "series feed arm mismatch",
            )?;
            // At fixed total current, worst power occurs with the smallest
            // other conductances. The stationary point is G_i = sum(G_j).
            let others = self
                .arms
                .iter()
                .filter(|b| b.id != arm.id)
                .map(|b| b.conductance(1.))
                .sum::<f64>();
            let peak = others.clamp(arm.conductance(1.), arm.conductance(-1.));
            let worst = current * current * peak / (others + peak).powi(2);
            if worst > arm.watts {
                return Err(format!(
                    "E_MODULE_LIMIT terminal={0} net={input} series feed power_w:{0}={worst} outside [0,{1}] basis=standard_p70",
                    arm.id, arm.watts
                ));
            }
            if drop_max > arm.volts {
                return Err(format!(
                    "E_MODULE_LIMIT terminal={0} net={input} series feed voltage_v:{0}={drop_max} outside [0,{1}]",
                    arm.id, arm.volts
                ));
            }
            watts += w;
            resistors[arm.id] = json!({"pads":arm.pads,"ohm":arm.ohm,"tolerance":arm.tolerance,"current_a":display(a)?,
                "loss_w":display(w)?,"max_loss_w":display(worst)?,"limit_w":arm.watts,"rated_v":arm.volts});
        }
        let scope = if self
            .stages
            .iter()
            .any(|r| r.get("input_range_mv").is_some())
        {
            "Fixed source at nominal DC signal bias including amplifier sourcing. Range varies only feed resistances. Other passive tolerances checked separately when requested. Copper solved at nominal R. Inrush, stability, device and supply variation, temperature derating and transient limits unverified."
        } else {
            "Fixed source and forward DC loads. Initial resistor tolerance only. Copper solved at nominal R. Inrush, stability, device and supply variation, temperature derating and transient limits unverified."
        };
        Ok(
            json!({"source":self.external,"source_v":self.source_v,"input_v":display(nominal)?,"input_range_v":[display(min_v)?,display(max_v)?],
            "current_a":display(current)?,"equivalent_ohm":display(eq)?,"loss_w":display(watts)?,"resistors":resistors,"regulators":stages,
            "scope":scope}),
        )
    }
}

pub(super) fn report(banks: &[Bank<'_>], spec: &Value, dc: &Value) -> V {
    let mut out = json!({});
    for b in banks {
        out[b.input] = b.report(&spec["composition"]["ir"], dc)?;
    }
    Ok(out)
}

// Copper after the series elements has no ideal driver. Keep it in the
// existing signed-injection solver. For the upstream legs, combine the
// positive and return pads proportionately to preserve both sets of currents.
#[derive(Default)]
pub(super) struct Injections {
    pub(super) amps: BTreeMap<String, f64>,
    pub(super) paths: BTreeMap<String, Value>,
}
impl Injections {
    pub(super) fn distribute<'a>(
        &mut self,
        bank: &'a Value,
        id: &str,
        sink: [String; 2],
        current: f64,
        heat: &mut BTreeMap<String, f64>,
        paths: &mut Vec<(&'a str, [String; 2], f64)>,
    ) -> Res<()> {
        let [input, ground] = sink;
        let mut branches = vec![];
        let total = number(bank, "current_a")?;
        let external = text(bank, "source")?;
        for arm in bank["resistors"]
            .as_object()
            .ok_or("E_MODULE_MODEL feed arms")?
            .values()
        {
            let [hi, lo]: [String; 2] = parse(&arm["pads"])?;
            let amps = number(arm, "current_a")?;
            for pad in [&hi, &lo] {
                heat.insert(pad.clone(), display(number(arm, "loss_w")? / 2.)?);
            }
            self.amps.insert(lo.clone(), amps);
            paths.push((
                external,
                [hi.clone(), ground.clone()],
                amps * current / total,
            ));
            branches.push([hi, lo]);
        }
        // Adding Iq after the DC solve can introduce a new rounding bit.
        // Stabilize the applied current just like the other pad excitations.
        self.amps.insert(input.clone(), display(-current)?);
        self.paths.insert(input,json!({"ground":ground,"branches":branches,"source_v":bank["source_v"],"window":bank["regulators"][id]}));
        Ok(())
    }
}

// Bound the complete copper path through either orientation of every arm.
// Never subtract an intentional resistor drop twice. Each input must meet
// both its operating window and dropout at the same board revision.
pub(super) fn margins(
    spec: &Value,
    row: &mut Value,
    solution: &Value,
    drop: &mut f64,
    head: &mut f64,
) -> Res<()> {
    let Some(feeds) = spec["transfer"]["rail_screen"]["feed_paths"].as_object() else {
        return Ok(());
    };
    let mut audit = json!({});
    let ports = &solution["bias_port_offset_v"];
    let fraction = number(&spec["common"], "dc_path_drop_fraction_max")?;
    let legs = solution["terminals"]
        .as_array()
        .ok_or("E_MODULE_MODEL rail drops")?;
    for (input, entry) in feeds {
        let mut worst = f64::NEG_INFINITY;
        let mut lowest = f64::INFINITY;
        let arms: Vec<[String; 2]> = parse(&entry["branches"])?;
        valid(!arms.is_empty(), "series feed paths missing")?;
        for [high, low] in arms {
            let term = legs
                .iter()
                .find(|p| p["sink"][0] == high && p["sink"][1] == entry["ground"])
                .ok_or("E_MODULE_MODEL series feed terminal")?;
            let upstream = number(term, "feed_mv")? + number(term, "return_mv")?;
            let dv = upstream + 1000. * (number(ports, &low)? - number(ports, input)?);
            worst = worst.max(dv);
            lowest = lowest.min(dv);
        }
        let limits = &entry["window"];
        let margin = (number(limits, "lower_margin_mv")? - worst)
            .min(number(limits, "upper_margin_mv")? + lowest);
        *drop =
            drop.min(number(entry, "source_v")? * 1000. * fraction - worst.abs().max(lowest.abs()));
        *head = head.min(margin);
        audit[input] = json!({"copper_mv":[lowest,worst],"input_margin_mv":margin,"dropout_margin_mv":number(limits,"min_headroom_mv")?-worst});
    }
    row["series_feeds"] = audit;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn request(n: usize, ma: f64) -> Value {
        let mut q: Value = serde_json::from_str(include_str!(
            "../../../../../examples/composition/rail-screen.json"
        ))
        .unwrap();
        let b = &mut q["brief"];
        b["stage"] = json!("compile");
        b["electrical"]["rail_load_ma"]["V33"] = json!(ma);
        let rows = b["instances"].as_array_mut().unwrap();
        rows.iter_mut().find(|i| i["module"] == "ldo").unwrap()["bind"]["VIN"] = json!("FEED");
        for i in 0..n {
            let pins = if i % 2 == 0 {
                ["VIN", "FEED"]
            } else {
                ["FEED", "VIN"]
            };
            rows.push(json!({"id":format!("r{i}"),"mpn":"CRCW080533R0FKEA","bind":{"1":pins[0],"2":pins[1]}}));
        }
        q
    }
    fn compile(q: &Value) -> V {
        let mut spec = crate::hdi::brief::run(&q["brief"], None)?["spec"].clone();
        crate::hdi::brief::modules::constrain(&mut spec, &q["common"])?;
        Ok(spec)
    }

    #[test]
    fn current_after_adding_iq_survives_reopening_the_rail_case() {
        let current = 0.010137161348576536 + 0.000025;
        let bank = json!({"source":"vin","source_v":5.0,"current_a":display(current).unwrap(),
            "resistors":{"r":{"pads":["r.1","r.2"],"current_a":display(current).unwrap(),"loss_w":0.01}},
            "regulators":{"U":{}}});
        let mut feed = Injections::default();
        feed.distribute(
            &bank,
            "U",
            ["U.1".into(), "U.2".into()],
            current,
            &mut BTreeMap::new(),
            &mut vec![],
        )
        .unwrap();
        let wire = serde_json::to_string(&feed.amps).unwrap();
        assert_eq!(
            feed.amps,
            serde_json::from_str::<BTreeMap<String, f64>>(&wire).unwrap()
        );
        assert!(same(-feed.amps["U.1"], current));
    }
    #[test]
    fn feed_current_drop_and_pad_heat() {
        let q = request(5, 110.);
        let s = compile(&q).unwrap();
        let r = &s["transfer"];
        let f = &r["series_feeds"]["FEED"];
        let i = 0.110025;
        assert!(same(number(f, "equivalent_ohm").unwrap(), 6.6));
        assert!(same(number(f, "input_v").unwrap(), 5. - 6.6 * i));
        assert!(same(
            f["input_range_v"][0].as_f64().unwrap(),
            5. - 6.666 * i
        ));
        let m = &r["rail_screen"];
        assert!(same(
            number(&m["watts"], "ldo_U2.2").unwrap() + number(f, "loss_w").unwrap(),
            0.187125
        ));
        assert!(same(
            number(&m["bias_injections_a"], "ldo_U2.1").unwrap(),
            -i
        ));
        assert!(same(
            number(&m["bias_injections_a"], "r1.1").unwrap(),
            i / 5.
        ));
        assert!(same(
            number(&m["bias_injections_a"], "r0.2").unwrap(),
            i / 5.
        ));
        assert!(same(
            number(&m["watts"], "r1.2").unwrap(),
            33. * i * i / 50.
        ));
        assert_eq!(
            m["feed_paths"]["ldo_U2.1"]["branches"]
                .as_array()
                .unwrap()
                .len(),
            5
        );
    }
    #[test]
    fn tolerance_alone_can_violate_input_window() {
        let q = request(4, 121.);
        let ma = number(&q["brief"]["electrical"]["rail_load_ma"], "V33").unwrap();
        assert!(5. - (ma + 0.025) * 0.001 * 8.25 > 4.);
        let problem = compile(&q).unwrap_err();
        assert!(problem.contains("resistance tolerance"));
        let detail = crate::edit::error(&problem);
        assert_eq!(detail["location"], "ldo_U2");
        assert_eq!(detail["feed"]["net"], "FEED");
        assert!(detail["feed"]["input_min_v"].as_f64().unwrap() < 4.);
        assert_eq!(detail["feed"]["required_min_v"], 4.0);
        assert!(compile(&request(4, 119.)).is_ok());
        assert!(
            compile(&request(0, 110.))
                .unwrap_err()
                .contains("missing or cyclic")
        );
    }
    #[test]
    fn reject_backfeed_and_unrated_paths() {
        let mut q = request(4, 90.);
        q["brief"]["instances"][4]["bind"]["1"] = json!("REF");
        assert!(compile(&q).unwrap_err().contains("one connector"));
        q["brief"]["instances"][4]["bind"]["1"] = json!("VIN");
        q["brief"]["instances"][4]["mpn"] = json!("CRCW0805120RFKEA");
        assert!(compile(&q).is_err());
        let mut q = request(4, 90.);
        let mut extra = q["brief"]["instances"][3].clone();
        extra["id"] = json!("exposed");
        extra["bind"]["P"] = json!("FEED");
        q["brief"]["instances"].as_array_mut().unwrap().push(extra);
        assert!(compile(&q).unwrap_err().contains("unmodelled connection"));
    }
    #[test]
    fn return_via_limits_require_bounded_spreading() {
        let mut q = request(5, 110.);
        for (limit, spread, ok) in [
            (4, true, true),
            (5, true, false),
            (1, false, false),
            (0, false, true),
        ] {
            let screen = &mut q["brief"]["electrical"]["rail_screen"];
            screen["spread"] = json!(spread);
            screen["thermal_vias"] = json!(limit);
            assert_eq!(compile(&q).is_ok(), ok);
        }
    }
    #[test]
    fn copper_on_both_sides_counts_once() {
        let spec = compile(&request(2, 50.)).unwrap();
        let mut row = json!({});
        let mut solution = json!({"bias_port_offset_v":{"r0.2":0.0005,"r1.1":0.002,"ldo_U2.1":-0.001},
            "terminals":[{"sink":["r0.1","ldo_U2.2"],"feed_mv":1.5,"return_mv":2.},
                {"sink":["r1.2","ldo_U2.2"],"feed_mv":2.,"return_mv":2.}]});
        let mut drop = f64::INFINITY;
        let mut head = f64::INFINITY;
        margins(&spec, &mut row, &solution, &mut drop, &mut head).unwrap();
        assert_eq!(
            row["series_feeds"]["ldo_U2.1"]["copper_mv"],
            json!([5., 7.])
        );
        assert!(same(drop, 143.));
        solution["bias_port_offset_v"]["r1.1"] = json!(0.190);
        margins(&spec, &mut row, &solution, &mut drop, &mut head).unwrap();
        assert!(head < 0. && drop < 0.);
    }
}
