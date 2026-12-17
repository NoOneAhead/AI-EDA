//! Non-isolated transceiver attached to an existing controller. Only the
//! controller's declared peripheral pads may drive or receive these nets.
use super::*;

fn leaf(q: &Value) -> Res<&Value> {
    let g = &q["composition"];
    Ok(&g["ir"]["hierarchy"]["instances"][text(&g["can"], "path")?])
}

fn device<'a>(leaf: &'a Value, mcu: &str) -> Res<&'a Value> {
    leaf["constraints"]["devices"]
        .get(mcu)
        .ok_or_else(|| "E_CAN unsupported controller".into())
}

pub(super) fn mux(
    q: &Value,
    old: &Value,
    available: impl Fn(&str) -> bool,
) -> Res<Vec<(String, &'static str, String)>> {
    if q["composition"].get("can").is_none() {
        return Ok(vec![]);
    }
    let model = device(leaf(q)?, text(old, "mcu")?)?;
    for option in model["options"].as_array().ok_or("E_CAN mux library")? {
        let (tx, rx) = (text(option, "tx")?, text(option, "rx")?);
        if tx != rx && available(tx) && available(rx) {
            return Ok(vec![
                ("CAN_TX".into(), "output", tx.into()),
                ("CAN_RX".into(), "input", rx.into()),
            ]);
        }
    }
    Err("E_CAN no simultaneous TX and RX pads".into())
}

fn timing(model: &Value, hz: f64, bps: u64) -> V {
    require(
        bps > 0 && hz > 0. && hz.fract() == 0. && hz <= 1e9,
        "CAN clock",
    )?;
    let mut choices = vec![];
    let high = parse::<u64>(&model["prescaler_max"])?;
    let max1 = parse::<u64>(&model["bs1_max"])?;
    let max2 = parse::<u64>(&model["bs2_max"])?;
    require(
        high <= 1024 && max1 <= 16 && max2 <= 8,
        "CAN time segment range",
    )?;
    for bs1 in 1..=max1 {
        for bs2 in 1..=max2 {
            let ticks = 1 + bs1 + bs2;
            let base = bps.checked_mul(ticks).ok_or("E_CAN rate overflow")?;
            let div = hz as u64 / base;
            let pct = 1000 * (1 + bs1) / ticks;
            if (1..=high).contains(&div) && div * base == hz as u64 && (750..=875).contains(&pct) {
                choices.push((pct.abs_diff(800), div, bs1, bs2));
            }
        }
    }
    let (_, div, bs1, bs2) = choices
        .into_iter()
        .min()
        .ok_or("E_CAN no exact nominal bit timing in sample window")?;
    Ok(
        json!({"clock_hz":hz,"nominal_bps":bps,"prescaler":div,"bs1":bs1,"bs2":bs2,"sjw":1,
         "sample_fraction":(1+bs1) as f64 / (1+bs1+bs2) as f64,
         "scope":"Nominal APB timing. Sample window 75 to 87.5 percent, target 80. No timing or cable guarantee."}),
    )
}

pub(super) fn attach(
    q: &Value,
    c: &mut Circuit,
    e: &Value,
    plan: &mut Value,
    lib: &Value,
    port: &Value,
    chip: &str,
) -> Res<(Value, Map<String, String>)> {
    let node = leaf(q)?;
    let wires = &node["nets"];
    let id = text(&q["composition"]["can"], "id")?;
    let header = text(&q["composition"]["can"], "header")?;
    let model = device(node, chip)?;
    let roles = &port["roles"];
    let pads = model["options"]
        .as_array()
        .ok_or("E_CAN options")?
        .iter()
        .find(|p| p["tx"] == roles["CAN_TX"]["pin"] && p["rx"] == roles["CAN_RX"]["pin"])
        .ok_or("E_CAN mux conflict")?;
    let book = Book::read("can485", "Can485Parts/1")?;
    let bus = &book.interfaces["can"];
    let part = text(bus, "mpn")?;
    let cap = text(bus, "bypass_mpn")?;
    let pull = text(bus, "bias_mpn")?;
    let data = &book.get(part)?.limits;
    let resistor = book.get(pull)?;
    let capacitor = book.get(cap)?;
    for mpn in [part, cap, pull] {
        book.get(mpn)?.screen(150, 80, 250)?;
    }
    let spec = &q["digital"];
    let v = number(spec, "rail_v")?;
    let tol = number(spec, "output_tolerance")?;
    let (lo, hi) = (v * (1. - tol), v * (1. + tol));
    let rate = parse::<u64>(&node["parameters"]["rate_bps"])?;
    let [vmin, vmax]: [f64; 2] = parse(&data["voltage_v"])?;
    let [tmin, tmax]: [f64; 2] = parse(&data["ambient_c"])?;
    let [cold, hot]: [f64; 2] = parse(&spec["ambient_c"])?;
    let rise = number(spec, "max_rise_c")?;
    let dt = (cold - 25.).abs().max((hot + rise - 25.).abs());
    let r = number(&resistor.parameters, "r_ohm")?;
    let min_r = r
        * (1. - number(&resistor.parameters, "tolerance_pct")? / 100.)
        * (1. - dt * number(&resistor.parameters, "tcr_ppm_per_k")? * 1e-6);
    require(
        lo >= vmin
            && hi <= vmax
            && cold >= tmin
            && hot + rise <= tmax
            && rate <= parse(&data["max_bps"])?
            && data["max_bps"] == bus["max_bps"]
            && data["i_cc_max_ma"] == bus["i_cc_max_ma"]
            && number(bus, "bias_ohm")? == r
            && min_r >= 1000.
            && hi <= number(&resistor.limits, "rated_v")?
            && hi * hi / min_r < number(&resistor.limits, "rated_w_70c")?
            && hi <= number(&capacitor.limits, "rated_v")?
            && (number(&capacitor.parameters, "c_f")? * 1e9 - number(bus, "bypass_nf")?).abs()
                < 1e-6,
        "CAN rating or component mismatch",
    )?;
    let levels = Book::read("mixed_spi", "MixedSPI/1")?;
    let ctrl = &levels.interfaces["controller"];
    require(ctrl["mpn"] == chip, "CAN host levels")?;
    let drop = number(ctrl, "vo_drop_v")?;
    let [low, high]: [f64; 2] = parse(&ctrl["vi_ttl_fraction"])?;
    let margins = [
        lo - drop - number(data, "v_ih_min_v")?,
        number(data, "v_il_max_v")? - drop,
        lo * number(data, "voh_min_vcc_fraction")? - high * hi,
        low * lo - number(data, "vol_max_v")?,
    ];
    require(
        margins.iter().all(|m| *m > 0.),
        "CAN conditional logic levels",
    )?;
    let clock = number(&e["i2c"], text(model, "clock")?)?;
    let bit = timing(model, clock, rate)?;
    let (tx, rx) = (text(wires, "TXD")?, text(wires, "RXD")?);
    let (h, l) = (text(wires, "H")?, text(wires, "L")?);
    require(
        !c.a.nets.contains_key(h) && !c.a.nets.contains_key(l),
        "CAN bus conflicts with controller",
    )?;
    let (u, bias, bypass) = (format!("{id}_U"), format!("{id}_R"), format!("{id}_C"));
    let mut a = Assembly::default();
    a.add(
        &book,
        &u,
        part,
        assembly::pins(
            bus,
            &[
                ("txd", tx),
                ("gnd", "GND"),
                ("vcc", "VCC"),
                ("rxd", rx),
                ("positive", h),
                ("negative", l),
            ],
        )?,
    )?;
    a.add(&book, &bias, pull, Assignment::ordered(&["VCC", tx]))?;
    a.add(&book, &bypass, cap, Assignment::ordered(&["VCC", "GND"]))?;
    let chosen = revision::automatic_revisions(&a, lib)?;
    c.a.parts.extend(revision::apply(&a, lib, &chosen)?);
    for (k, v) in a.bom {
        require(c.a.bom.insert(k, v).is_none(), "CAN duplicate reference")?;
    }
    c.a.nc.extend(a.nc);
    for (k, pads) in a.nets {
        c.a.nets.entry(k).or_default().extend(pads);
    }
    let pin =
        |k: &str| -> Res<String> { Ok(format!("{u}.{}", parse::<usize>(&bus["pin_map"][k])?)) };
    let near = plan["placement"]["near"]
        .as_array_mut()
        .ok_or("E_CAN placement")?;
    let plate = format!("{bypass}.1");
    let power = pin("vcc")?;
    c.bypass.push((plate.clone(), power.clone(), 4500, 6500));
    near.push(json!([plate, power, 4500]));
    near.push(json!([format!("{bias}.2"), pin("txd")?, 9500]));
    for (k, i) in [("positive", 1), ("negative", 2)] {
        near.push(json!([pin(k)?, format!("{header}_J.{i}"), 12000]));
    }
    let tx_pad = text(&roles["CAN_TX"], "terminal")?;
    let (owner, num) = tx_pad.split_once('.').ok_or("E_CAN TX terminal")?;
    let number_of = |n: &str| n.parse::<usize>().ok();
    let key = number_of(num).ok_or("E_CAN pad ordinal")?;
    let ret = c.a.nets["GND"]
        .iter()
        .filter_map(|pin| {
            let (part, pad) = pin.split_once('.')?;
            (part == owner).then_some((number_of(pad)?.abs_diff(key), pin))
        })
        .min()
        .ok_or("E_CAN return")?
        .1;
    let loads = json!([{"sink":[power,pin("gnd")?],"amps":number(data,"i_cc_max_ma")?*1e-3},
      {"sink":[format!("{bias}.1"),ret],"amps":hi/min_r}]);
    c.interface["module_loads"] = loads.clone();
    let info = json!({"unit":model["unit"],"pins":pads,"timing":bit,"loads":loads,"mpn":part,"supply_v":[lo,hi],
       "level_margins_v":margins,"level_order":["TX high","TX low","RX high","RX low"],
       "heat":"All IC and bias power split equally over connected contacts. Thermal contact and cable power not established.",
       "tx_return":"nearest MCU ground pad by package ordinal","source":bus["source"],"condition":bus["current_scope"],"termination":"external","verified":false,
       "scope":node["constraints"]["scope"]});
    Ok((info, chosen))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn simultaneous_peripherals_and_exact_clock() {
        let def = crate::system::hierarchy::library("can_phy", "=1.0.0").unwrap();
        let q = json!({"composition":{"can":{"path":"root/p[0]"},"ir":{"hierarchy":{"instances":{"root/p[0]":def}}}}});
        let m = json!({"mcu":"STM32F103C8T6"});
        let second = mux(&q, &m, |pin| pin != "PA12").unwrap();
        assert_eq!((second[0].2.as_str(), second[1].2.as_str()), ("PB9", "PB8"));
        assert!(mux(&q, &m, |pin| pin != "PA11" && pin != "PB9").is_err());
        assert!(mux(&q, &json!({"mcu":"unbound"}), |_| true).is_err());
        let model = device(leaf(&q).unwrap(), "STM32F103C8T6").unwrap();
        for rate in [125_000, 250_000, 500_000, 1_000_000] {
            let result = timing(model, 20e6, rate).unwrap();
            let field = |k: &str| result[k].as_u64().unwrap();
            assert_eq!(
                rate * field("prescaler") * (1 + field("bs1") + field("bs2")),
                20_000_000
            );
        }
        assert!(timing(model, 20e6, 333_333).is_err());
        assert!(timing(model, 20e6, 0).is_err());
    }
}
