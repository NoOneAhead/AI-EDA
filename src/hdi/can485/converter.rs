//! Optional point-of-load converter. Efficiency is an explicit scenario
//! parameter for total conversion loss, including the passive components.
use super::*;
pub(super) fn book(book: &mut Book) -> Res<()> {
    let mut ext = Book::read("thermal_parts", "ThermalParts/1")?;
    let k = ext.interfaces["buck"].clone();
    let mpn = text(&k, "mpn")?;
    let chip = ext.parts.remove(mpn).ok_or("E_BOOK regulator")?;
    require(
        book.parts.insert(mpn.into(), chip).is_none(),
        "duplicate regulator",
    )?;
    let mut lib = Book::read("ddr", "DdrParts/1")?;
    for mpn in parse::<Vec<String>>(&ext.interfaces["imports"]["ddr"])? {
        let a = lib.parts.remove(&mpn).ok_or("E_BOOK converter passive")?;
        require(book.parts.insert(mpn, a).is_none(), "duplicate passive")?;
    }
    book.interfaces["buck"] = k;
    Ok(())
}

pub(super) fn validate(book: &Book, vin: [f64; 2], logic: f64) -> V {
    let k = &book.interfaces["buck"];
    let chip = book.get(text(k, "mpn")?)?;
    let spec = &chip.limits;
    let nominal = number(k, "output_v")?;
    let rated: [f64; 2] = parse(&spec["voltage_v"])?;
    let pwm: [f64; 2] = parse(&spec["pwm_initial_pct"])?;
    let psm: [f64; 2] = parse(&spec["psm_initial_pct"])?;
    let out = [
        nominal * (1. + pwm[0].min(psm[0]) / 100.),
        nominal * (1. + pwm[1].max(psm[1]) / 100.),
    ];
    require(
        logic == nominal
            && number(spec, "rated_ma")? == number(k, "rated_ma")?
            && vin[0] >= out[1] + number(spec, "pwm_headroom_v")?
            && vin[0] >= rated[0]
            && vin[1] <= rated[1]
            && out[0] > 0.
            && out[0] <= nominal
            && nominal <= out[1]
            && spec["efficiency_min"].is_null(),
        "buck rated voltage, headroom or efficiency",
    )?;
    for (cap, uf, v) in [
        ("input_bypass_mpn", "input_uf", vin[1]),
        ("output_bypass_mpn", "output_uf", out[1]),
    ] {
        let a = book.get(text(k, cap)?)?;
        require(
            number(&a.limits, "rated_v")? >= v
                && (number(&a.parameters, "c_f")? * 1e6 - number(k, uf)?).abs() < 1e-7,
            "regulator capacitance or rating",
        )?;
    }
    let choke = book.get(text(k, "inductor")?)?;
    require(
        (number(&choke.parameters, "l_h")? * 1e6 - number(k, "inductor_uh")?).abs() < 1e-7
            && number(&choke.limits, "irp_40k_a")? >= number(spec, "rated_ma")? / 1000.
            && number(k, "output_uf")? == number(spec, "psm_output_uf")?,
        "buck inductor and capacitor pair",
    )?;
    Ok(
        json!({"initial_v":out,"conditions":k,"limits":spec,"loaded_accuracy":null,
        "hold":"Effective capacitance, switching loop, transients, enabled startup, VOS pickup and total efficiency are unverified."}),
    )
}
pub(super) fn add(a: &mut Assembly, b: &Book) -> Res<()> {
    let k = &b.interfaces["buck"];
    let mapping = [
        ("pgnd", "GND"),
        ("input", "VIN"),
        ("enable", "VIN"),
        ("agnd", "GND"),
        ("fb", "GND"),
        ("vos", "V33"),
        ("sw", "SW"),
        ("pg", ""),
        ("ep", "GND"),
    ];
    for (i, (name, _)) in mapping.iter().enumerate() {
        require(k["pin_map"][name] == i + 1, "fixed regulator pinout")?;
    }
    a.add(
        b,
        "UP",
        text(k, "mpn")?,
        Assignment::ordered(&mapping.map(|(_, net)| net)),
    )?;
    a.add(
        b,
        "LP",
        text(k, "inductor")?,
        Assignment::ordered(&["SW", "V33"]),
    )?;
    let role = &mut a.parts.last_mut().ok_or("E_BOOK choke")?["package"]["sites"][1][2];
    require(*role == "passive", "converter output terminal")?;
    *role = json!("source");
    for (id, mpn, feed) in [
        ("CIN", "input_bypass_mpn", "VIN"),
        ("COUT", "output_bypass_mpn", "V33"),
    ] {
        a.add(b, id, text(k, mpn)?, Assignment::ordered(&[feed, "GND"]))?;
    }
    Ok(())
}
