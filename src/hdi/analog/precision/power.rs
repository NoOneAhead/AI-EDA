//! One externally reviewable load vector. OUTS current is part of the
//! reference quiescent current, not a second power demand.
use super::*;

pub(super) fn declare(b: &Book, r: &Request, e: &Value) -> V {
    let c = &b.interfaces;
    let rf = |k| number(&c["reference"], k);
    let adc = |k| number(&c["adc"], k);
    let part = |k| b.get(text(&c["passives"], k)?);
    let ldo = &part("ldo")?.limits;
    let logic = r.logic_v;
    let reference = rf("output_v")?;
    let vin = r.supply_v;
    let hot = e["temperature_c"][1].as_f64().ok_or("E_RAIL temperature")?;
    let delta = (hot - 25.).abs().max((25. - r.ambient_c[0]).abs());
    let pull = &part("pull")?.parameters;
    let rlo = number(pull, "r_ohm")?
        * (1. - 0.01 * number(pull, "tolerance_pct")?)
        * (1. - delta * 1e-6 * number(pull, "tcr_ppm_per_k")?);
    let cs = logic * (1. + number(ldo, "output_tolerance")?) / rlo;
    let digital = adc("digital_ua_max")? * 1e-6;
    let analog = (adc("analog_ua_typ")? + adc("ref_buffer_ua_max")?) * 1e-6;
    let io = 2. * adc("drive_ma")? * 1e-3;
    let logic_demand = digital + io + cs;
    let ldo_i = logic_demand + number(ldo, "idle_ground_max_ua")? * 1e-6;
    let iq = rf("iq_max_ma")? * 1e-3;
    let enable = rf("enable_ua_max")? * 1e-6;
    let sense = 0.004;
    let external = REF_LOAD_MA * 1e-3;
    require(
        iq * 0.75 > sense
            && REF_LOAD_MA <= rf("rated_ma")?
            && logic_demand <= number(ldo, "rated_ma")? * 1e-3
            && cs > 0.,
        "rail currents",
    )?;
    let src = ["JPWR.1", "JPWR.2"];
    let ref_src = ["UR.7", "UR.8"];
    let dig_src = ["UP.5", "UP.2"];
    let mut loads = vec![];
    let mut add = |s: [&str; 2], sink: [&str; 2], v: f64, i: f64| {
        loads.push(json!({"source":s,"sink":sink,"voltage_v":v,"amps":i}));
    };
    add(src, ["U1.26", "U1.27"], vin, analog);
    add(src, ["UP.1", "UP.2"], vin, ldo_i);
    add(dig_src, ["U1.16", "U1.14"], logic, digital * 0.5);
    add(dig_src, ["U1.15", "U1.14"], logic, digital * 0.5);
    add(dig_src, ["U1.15", "JSPI.1"], logic, io);
    add(dig_src, ["RP.1", "JSPI.1"], logic, cs);
    add(ref_src, ["U1.30", "U1.29"], reference, external);
    // Source return UR.8 is fixed for VREF. Partition the sense current
    // through the other ground pins. Counterbalance on VIN so the net
    // ground injection at each of the four reference pins is (IQ+IEN)/4.
    add(src, ["UR.2", "UR.8"], vin, external + sense + iq * 0.25);
    for ground in ["UR.3", "UR.4", "UR.5"] {
        add(src, ["UR.2", ground], vin, iq * 0.25 - sense / 3.);
        add(ref_src, ["UR.6", ground], reference, sense / 3.);
    }
    for g in ["UR.3", "UR.4", "UR.5", "UR.8"] {
        add(src, ["UR.1", g], vin, enable * 0.25);
    }
    let mut watts = Map::new();
    let high = vin * (1. + r.input_tolerance);
    let low = logic * (1. - number(ldo, "output_tolerance")?);
    let mut share = |pins: &[&str], w: f64| {
        for &p in pins {
            watts.insert(p.to_owned(), w / pins.len() as f64);
        }
    };
    share(
        &["UR.2", "UR.3", "UR.4", "UR.5", "UR.6", "UR.7", "UR.8"],
        high * (iq + enable + external) - reference * external,
    );
    share(
        &["UP.1", "UP.2", "UP.3", "UP.5"],
        high * ldo_i - low * logic_demand,
    );
    share(
        &[
            "U1.14", "U1.15", "U1.16", "U1.26", "U1.27", "U1.29", "U1.30",
        ],
        high * analog + low * (digital + io) + reference * external,
    );
    share(&["RP.1", "RP.2"], low * cs);
    let input = iq + enable + external + analog + ldo_i;
    require(
        (watts.values().sum::<f64>() - high * input).abs() < 1e-10,
        "rail power",
    )?;
    Ok(
        json!({"basis":"Static sensitivity only. Equal net ground injection at reference ground pins. 4mA OUTS part of IQ, assumed 100uA external reference demand. Digital split equally plus two 1mA host loads. No reference ripple guarantee.",
     "loads":loads,"watts":watts,"ambient_c":r.ambient_c[1],"h_w_m2k":10,"pitch_um":500,
     "max_rise_c":30,"max_drop_fraction":0.03}),
    )
}
