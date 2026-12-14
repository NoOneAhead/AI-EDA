use super::*;
pub(super) fn link(p: &V, baud: f64, part: &str) -> Res<V> {
    let b = &p["bus"];
    let scans = num(&b["scans"]);
    let sps = num(&p["sps"]);
    let bytes = scans * num(&p["channels"]) * num(&b["payload_bytes"])
        + num(&b["header_bytes"])
        + num(&b["crc_bytes"]);
    let period = 1e6 * scans / sps;
    let divisor = (8e6 / baud).round();
    let actual = 8e6 / divisor;
    let serial = bytes * 10. * 1e6 / actual;
    let t = num(&b["turnaround_us"]);
    let d = catalog::load(part, false)?;
    Ok(
        json!({"device":part,"baud":baud,"actual_baud":actual,"brr":divisor,"deviation":(actual/baud-1.).abs(),"max_baud":d.raw["parameters"]["baud"],"frame_bytes":bytes,"double_buffer_bytes":2.*bytes,"period_us":period,"serial_us":serial,"turnaround_us":t,"fraction":(serial+t)/period,"logic_v":[0.8,2.0],"mode":"half duplex 8N1, DIR drives DE and /RE, reset pull-down, TX guard + TC + RX guard","bias":"internal receiver fail-safe, no local bus bias","protection":"integrated transceiver bus ESD only","connector":["J3.1 A","J3.2 B","J3.3/4 GND"],"on_board_ohm":if b["role"]=="end"{Some(120)}else{None},"external":b}),
    )
}
pub(super) fn power(p: &V, state: &V) -> V {
    let n = num(&p["channels"]);
    let vin = num(&p["vin_v"]);
    let ref_a = 95e-6 + n * 3.3 / 200000.;
    let iq = 31e-6;
    let mut modes = json!({});
    for (mode, cpu, bus, led) in [
        ("standby", 0.005, 0.004, 0.0034),
        ("scan", 0.035, 0.005, 0.0068),
        ("transmit", 0.04, 0.065, 0.0068),
        ("peak", 0.05, 0.075, 0.0068),
    ] {
        let afe = 0.0005 * n;
        let out = cpu + bus + led + afe + 0.001;
        let p_ldo = (vin - 3.3) * out + vin * iq;
        let watts = vin * (out + iq + ref_a);
        let rise = p_ldo * num(&state["theta_k_w"]);
        modes[mode] = json!({"loads_a":{"mcu":cpu,"rs485":bus,"led":led,"front_ends":afe,"pulls":0.001},"vcc_a":out,"vin_a":watts/vin,"input_w":watts,"ldo_w":p_ldo,"ldo_efficiency":3.3*out/(vin*(out+iq)),"rise_k":rise,"headroom_a":num(&state["capacity_a"])-out,"estimate_c":num(&p["limits"]["ambient_c"])+rise});
    }
    json!({"modes":modes,"source":"J1.1","dropout_available_v":vin-3.3,"dropout_allowance_v":0.5,"vref_in_a":ref_a,"vref_load_a":ref_a-95e-6,"iq_a":iq,"theta_k_w":state["theta_k_w"],"tree":{"VIN":["U2.IN","V1.IN"],"U2.OUT":["U1.VDDA","U1.VDD_1..3","U1.VBAT","U3.VCC","per-channel op amps","passives"],"V1.OUT_F":["channel dividers"]},"scenario":"current allocations, not datasheet maxima. TLV75533 IQ at no load 25C reused, thermal path assumed. 5V valid before ADC enable.","unknown":["inrush","loop stability","fault current and backfeed","junction temperature","DC/DC behavior outside qualified family"]})
}
pub fn architecture(p: &V) -> Res<V> {
    let mut tried = vec![];
    let mut eligible = vec![];
    let width = num(&p["max_mm"][0]);
    let height = num(&p["max_mm"][1]);
    for tx in list(&p["allow"]["transceiver"]) {
        if !matches!(s(tx), "THVD1410DR" | "THVD1450DR") {
            continue;
        }
        for baud in list(&p["allow"]["baud"]) {
            let u = link(p, num(baud), s(tx))?;
            let feasible = num(&u["fraction"]) <= num(&p["limits"]["bus_fraction"])
                && num(&u["deviation"]) <= 0.01
                && num(&u["actual_baud"]) <= num(&u["max_baud"])
                && num(&u["brr"]) >= 16.
                && num(&u["brr"]) <= 65535.;
            for scale in [1., 0.94] {
                let area = [(width * scale).floor(), (height * scale).floor()];
                let density = (29. + 13. * num(&p["channels"])) / (area[0] * area[1]);
                let index = tried.len();
                if feasible {
                    eligible.push(index)
                }
                let db = if tx == "THVD1410DR" {
                    500000.
                } else {
                    50000000.
                };
                tried.push(json!({"id":index,"mm":area,"link":u,"feasible_link":feasible,"minimize":[area[0]*area[1],density,num(&u["fraction"]),num(baud),db],"rate_headroom":db/num(baud),"route":"unproven","price":null}));
            }
        }
    }
    let dominates = |a: usize, b: usize| {
        let cost = |i: usize| list(&tried[i]["minimize"]);
        cost(a).iter().zip(cost(b)).all(|(x, y)| num(x) <= num(y))
            && cost(a).iter().zip(cost(b)).any(|(x, y)| num(x) < num(y))
    };
    let frontier: Vec<_> = eligible
        .iter()
        .filter(|&&i| !eligible.iter().any(|&j| dominates(j, i)))
        .copied()
        .collect();
    let score = |i: usize| {
        let v = list(&tried[i]["minimize"]);
        [
            num(&v[4]),
            num(&v[3]),
            num(&v[usize::from(p["objective"] != "economy")]),
        ]
    };
    let chosen = frontier
        .iter()
        .min_by(|&&i, &&j| score(i).partial_cmp(&score(j)).unwrap())
        .or_else(|| (!tried.is_empty()).then_some(&0))
        .copied()
        .ok_or("E_SYSTEM no qualified transceiver")?;
    Ok(
        json!({"selected":tried[chosen],"evaluated":tried,"pareto":frontier,
 "axes":["area_mm2","component_density_proxy","utilization","line_rate","transceiver_rate_class"],
 "policy":"Prefer slow-edge family then lowest feasible line rate. Economy minimizes area, margin minimizes density. Recheck actual placement and routing.",
 "shared":{"converter":"ADC1 internal","input":"single-ended","channels":"dedicated","bias":"shared REF3433 + individual buffers","regulator":"LDO","filter":"active first-order + isolated ADC","processor":"STM32F103C8T6","layers":4},
 "alternatives":[["external ADC","requires converter model and interface"],["differential","requires common-mode range and differential drive"],["multiplexed front end","violates independent input paths, transient model missing"],["independent references","violates shared bias"],["buck","unqualified ripple and startup"],["passive RC alone","cannot provide negative gain"],["second-order","no qualified coefficient set"],["STM32F405VGT6","no qualified ADC profile here"],["2 or 6 layers","outside four-layer implementation"]],
 "unranked":["noise","supply availability","price","production yield","unverified thermal path"]}),
    )
}
