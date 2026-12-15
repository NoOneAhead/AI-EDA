//! Optional low-side strap bias. Enumerate actual path endpoints rather
//! than assigning the switch and the pull-up the same board potential.
use super::*;

pub(super) fn choose(c: &Circuit, old: &Value, b: &Book) -> Res<Circuit> {
    let spec = &b.interfaces["contacts"]["divider_option"];
    let mut alternatives: Vec<String> = parse(&spec["choices"])?;
    alternatives.push(text(spec, "top")?.to_owned());
    let mut best = None;
    let mut above = f64::NEG_INFINITY;
    let mut log = vec![];
    for part in alternatives {
        let proposal = build(c, b, &part)?;
        let review = contacts::screen(&proposal, old, b)?;
        let m = &review["boot_divider"];
        let margin = number(m, "min_margin_v")?;
        let usable = review["resistive_screen"] == true;
        log.push(
            json!({"mpn":part,"idle_v":m["idle_range_v"],"contact_open_v":m["contact_open_v"],
            "margin_v":margin,"static_ok":usable}),
        );
        if usable && margin > above {
            best = Some(proposal);
            above = margin;
        }
    }
    // Infeasible options stay visible as failed screens; a subsequent
    // search can still consider other topologies.
    let mut selected = match best {
        Some(v) => v,
        None => build(c, b, text(spec, "top")?)?,
    };
    selected.moves.push(
        json!({"purpose":"boot strap and open-contact worst voltage margin","candidates":log,
        "selected":selected.a.bom[text(&selected.interface["boot_divider"],"top")?]}),
    );
    Ok(selected)
}
fn build(c: &Circuit, b: &Book, upper: &str) -> Res<Circuit> {
    let spec = &b.interfaces["contacts"]["divider_option"];
    let bottom = text(&c.interface["contact_legs"][1], "bias")?;
    let top = (1..=128)
        .map(|n| format!("R{n}"))
        .find(|id| !c.a.bom.contains_key(id))
        .ok_or("E_CONTACT upper reference")?;
    let mut out = copy(c);
    install(
        &mut out,
        b,
        bottom,
        text(spec, "bottom")?,
        &["BOOT0", "GND"],
    )?;
    install(&mut out, b, &top, upper, &["VCC", "BOOT0"])?;
    out.interface["boot_divider"] = json!({"top":top,"bottom":bottom});
    Ok(out)
}

#[derive(Clone, Copy)]
struct Range(f64, f64);

impl Range {
    fn empty() -> Self {
        Self(f64::INFINITY, f64::NEG_INFINITY)
    }
    fn add(&mut self, v: f64) {
        self.0 = self.0.min(v);
        self.1 = self.1.max(v);
    }
    fn list(self) -> [f64; 2] {
        [self.0, self.1]
    }
}

struct Divider {
    top: [f64; 2],
    bottom: [f64; 2],
    leg: [f64; 2],
    v: [f64; 2],
    reference: f64,
    leak: f64,
}

impl Divider {
    fn endpoints(&self, closed: bool) -> Res<[Range; 4]> {
        let mut result = [Range::empty(); 4];
        let supply = [self.v[0] - self.reference, self.v[1] + self.reference];
        // Positive leakage leaves the strap node. Each voltage and branch
        // current is linear-fractional in any one of the independent inputs.
        for i in 0usize..128 {
            let bit = |n: usize| (i >> n) & 1usize;
            let top = self.top[bit(0)];
            let bottom = self.bottom[bit(1)];
            let link = if closed { 1. / self.leg[bit(2)] } else { 0. };
            let a = supply[bit(3)];
            let b = supply[bit(4)];
            let g = [-self.reference, self.reference][bit(5)];
            let leakage = [-self.leak, self.leak][bit(6)];
            let v = (a / top + b * link + g / bottom - leakage) / (1. / top + link + 1. / bottom);
            let i_top = (a - v) / top;
            let i_sw = (b - v) * link;
            let i_bottom = (v - g) / bottom;
            require(
                v.is_finite()
                    && i_top >= 0.
                    && i_sw >= 0.
                    && i_bottom >= 0.
                    && (i_top + i_sw - i_bottom - leakage).abs() < 1e-12,
                "strap polarity or KCL",
            )?;
            for (slot, value) in result
                .iter_mut()
                .zip([v, i_top * 1e3, i_sw * 1e3, i_bottom * 1e3])
            {
                slot.add(value);
            }
        }
        Ok(result)
    }
}

pub(super) fn evaluate(c: &Circuit, b: &Book, dt: f64, rail: [f64; 2], mut limit: Value) -> V {
    let spec = &b.interfaces["contacts"]["divider_option"];
    let refs = &c.interface["boot_divider"];
    let top = text(refs, "top")?;
    let bottom = text(refs, "bottom")?;
    let leg = &limit["legs"][1];
    require(
        leg["net"] == "BOOT0" && leg["bias"] == bottom && leg["rail_pin"] == format!("{bottom}.2"),
        "divider boot assignment",
    )?;
    let choices: Vec<String> = parse(&spec["choices"])?;
    for (key, id, n1, n2) in [
        ("top", top, "VCC", "BOOT0"),
        ("bottom", bottom, "BOOT0", "GND"),
    ] {
        require(
            c.a.bom
                .get(id)
                .is_some_and(|p| spec[key] == *p || (key == "top" && choices.contains(p)))
                && c.symbol_net(&format!("{id}.1"))? == n1
                && c.symbol_net(&format!("{id}.2"))? == n2,
            "divider resistor identity",
        )?;
    }
    let f = &limit["conditions"];
    let [rs0, rs1]: [f64; 2] = parse(&limit["series_range_ohm"])?;
    let path = Divider {
        top: contacts::part(b, &c.a.bom[top], dt)?,
        bottom: contacts::part(b, text(spec, "bottom")?, dt)?,
        leg: [
            rs0,
            rs1 + number(&limit, "signal_allowance_ohm")? + number(f, "r_initial_max_ohm")?,
        ],
        v: rail,
        reference: number(&limit, "reference_allowance_mv")? * 1e-3,
        leak: number(f, "boot_leak_ua")? * 1e-6,
    };
    let [open, open_top, _, open_bottom] = path.endpoints(false)?;
    let [closed, closed_top, sw, closed_bottom] = path.endpoints(true)?;
    let [floor, ceiling]: [f64; 2] = parse(&spec["boot_input_v"])?;
    let [imin, imax]: [f64; 2] = parse(&f["rated_ma"])?;
    let peak = (rail[1] + 2. * path.reference) * 1e3 / rs0;
    let [vmin, vmax]: [f64; 2] = parse(&f["rated_v"])?;
    let contact = [
        rail[0] - path.reference - open.1,
        rail[1] + path.reference - open.0,
    ];
    let margin = (open.0 - floor).min(contact[0] - vmin);
    let valid = contact[0] >= vmin
        && contact[1] <= vmax
        && open.0 >= floor
        && closed.1 <= ceiling
        && open.1 < number(&limit, "boot_threshold_low_v")?
        && closed.0 > number(&limit, "boot_threshold_high_v")?
        && sw.0 >= imin
        && sw.1 <= imax
        && peak <= imax;
    let held = closed_top.1 + sw.1;
    require(held >= open_top.1, "idle current dominates closure")?;
    let [pull, _]: [f64; 2] = parse(&limit["bias_range_ohm"])?;
    let [inner, _]: [f64; 2] = parse(&f["nrst_ohm"])?;
    let reset = ((rail[1] + path.reference) * (1. / pull + 1. / inner) + path.leak) * 1e3;
    // Independent maxima of I^2 R for the local resistor heat envelope.
    let watts = |a: Range, r: f64| 1e-6 * a.1.powi(2) * r;
    let heat = |a, z, sw| {
        [
            watts(a, path.top[1]),
            watts(z, path.bottom[1]),
            watts(sw, rs1),
        ]
    };
    let boot = json!({"top":top,"bottom":bottom,"top_ohm":path.top,"bottom_ohm":path.bottom,"screen":valid,
        "contact_open_v":contact,"min_margin_v":margin,"idle_range_v":open.list(),"closed_range_v":closed.list(),"switch_ma":sw.list(),
        "top_closed_ma":closed_top.list(),"top_idle_ma":open_top.list(),"idle_ma":open_top.1,"held_ma":held,
        "idle_w":heat(open_top,open_bottom,Range(0.,0.)),"held_w":heat(closed_top,closed_bottom,sw),
        "scope":"Independent 50 mV terminal offsets. Upper currents on both VCC branches and I^2 R bounds are separate static envelopes. Heat order: upper, lower, switch series. No capacitor, ramp, transient or leakage guarantee."});
    let original_min = number(&limit, "min_closed_ma")?;
    let ok = limit["resistive_screen"] == true && valid;
    limit["boot_divider"] = boot;
    limit["boot_reference"] = json!({"model":"independent_ends","idle_min_v":open.0,"input_floor_verified":false,
        "scope":"Static model only. Check the actual local ground, power ramp, leakage and reset release."});
    limit["boot_low_v"] = json!(open.1);
    limit["boot_high_v"] = json!(closed.0);
    limit["boot_closed_max_ma"] = json!(sw.1);
    limit["min_closed_ma"] = json!(sw.0.min(original_min));
    limit["initial_ma"] = json!(peak);
    limit["series_peak_mw"] = json!(peak * (rail[1] + 2. * path.reference));
    limit["capacity_ma"] = json!(reset + held);
    limit["resistive_screen"] = json!(ok);
    Ok(limit)
}

pub(super) fn idle(spec: &Value, loads: &mut Vec<Value>, watts: &mut Value) -> Res<()> {
    let feed = format!("{}.1", text(spec, "top")?);
    let ground = format!("{}.2", text(spec, "bottom")?);
    let ma = number(spec, "idle_ma")?;
    loads.push(json!({"source":loads[1]["source"],"sink":[feed,ground],"amps":ma*1e-3,"voltage_v":loads[1]["voltage_v"]}));
    let [a, b, _]: [f64; 3] = parse(&spec["idle_w"])?;
    watts[feed] = json!(a);
    watts[ground] = json!(b);
    Ok(())
}

pub(super) fn hold(spec: &Value, leg: &Value, q: &mut Value) -> Res<f64> {
    let feed = format!("{}.1", text(spec, "top")?);
    let ground = format!("{}.2", text(spec, "bottom")?);
    let loads = q["loads"].as_array_mut().ok_or("E_CONTACT loads")?;
    let i = loads
        .iter()
        .position(|x| x["sink"][0] == feed)
        .ok_or("E_CONTACT idle position")?;
    let mut link = loads[i].clone();
    let old = number(&link, "amps")?;
    require(
        link["sink"][1] == ground && (old * 1000. - number(spec, "idle_ma")?).abs() < 1e-9,
        "idle branch current",
    )?;
    let [_, top]: [f64; 2] = parse(&spec["top_closed_ma"])?;
    let [_, sw]: [f64; 2] = parse(&spec["switch_ma"])?;
    loads[i]["amps"] = json!(top * 1e-3);
    link["sink"][0] = leg["common"].clone();
    link["amps"] = json!(sw * 1e-3);
    loads.push(link);
    let [a, b, r]: [f64; 3] = parse(&spec["held_w"])?;
    let p = &mut q["watts"];
    p[feed] = json!(a);
    p[ground] = json!(b);
    p[format!("{}.1", text(leg, "series")?)] = json!(r);
    Ok((top + sw) * 1e-3 - old)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn independently_vary_all_endpoints_and_replace_idle_current() {
        let mut c = Circuit {
            a: Assembly::default(),
            map: Map::new(),
            roles: Map::new(),
            moves: vec![],
            bypass: vec![],
            interface: json!({"contact_legs":[{},{"net":"BOOT0","bias":"R40","rail_pin":"R40.2","common":"S4.1","series":"R30"}]}),
        };
        c.a.bom.insert("IC".to_owned(), "STM32F072C8T6".to_owned());
        let old = json!({"design":{"trace":{"mux":{"controller":"IC","mpn":"STM32F072C8T6"}}},
            "intent":{"rail_v":3.3,"output_tolerance":0.03,"max_rise_c":30,"ambient_c":[0,45]}});
        let b = library(&c, &old).unwrap();
        for n in ["BOOT0", "GND", "VCC"] {
            c.a.nets.insert(n.into(), vec![]);
        }
        install(&mut c, &b, "R40", "CRCW08052K20FKEA", &["BOOT0", "GND"]).unwrap();
        let candidate = choose(&c, &old, &b).unwrap();
        let prior = build(&c, &b, "CRCW080510K0FKEA").unwrap();
        let rejected = contacts::screen(&prior, &old, &b).unwrap();
        assert_eq!(rejected["resistive_screen"], false);
        assert!(number(&rejected["boot_divider"], "min_margin_v").unwrap() < 0.);
        assert_eq!(c.a.bom["R40"], "CRCW08052K20FKEA");
        let screen = contacts::screen(&candidate, &old, &b).unwrap();
        let bias = &screen["boot_divider"];
        let [lo, hi]: [f64; 2] = parse(&bias["idle_range_v"]).unwrap();
        assert!(lo > 0.0 && hi < 0.151);
        assert!(number(bias, "min_margin_v").unwrap() > 0.);
        let [lo, hi]: [f64; 2] = parse(&bias["closed_range_v"]).unwrap();
        assert!(lo > 2.5 && hi < 3.1);
        assert_eq!(screen["resistive_screen"], true);
        let mut w = json!({});
        let mut loads = vec![json!({}), json!({"source":["VIN","GND"],"voltage_v":3.25})];
        idle(bias, &mut loads, &mut w).unwrap();
        let mut q = json!({"loads":loads,"watts":w});
        let before = number(&q["loads"][2], "amps").unwrap();
        let delta = hold(bias, &screen["legs"][1], &mut q).unwrap();
        let after =
            number(&q["loads"][2], "amps").unwrap() + number(&q["loads"][3], "amps").unwrap();
        assert!((before + delta - after).abs() < 1e-12 && after > 0.001 && before < 0.000060);
        assert!((after * 1e3 - number(bias, "held_ma").unwrap()).abs() < 1e-10);
        assert!(hold(bias, &screen["legs"][1], &mut q).is_err());
        let mut wrong = candidate;
        wrong.a.bom.insert("R40".into(), "CRCW08052K20FKEA".into());
        assert!(contacts::screen(&wrong, &old, &b).is_err());
    }
}
