//! Pre-placement connectivity and explicitly conditional electrical margins.
use super::*;

pub(super) fn validate(s: &System, req: &Value, lib: &Value) -> Res<()> {
    binding(
        s,
        req,
        lib,
        8,
        &[
            ("VIN", "JPWR.1"),
            ("GND", "JPWR.2"),
            ("V5", "LA.2"),
            ("V33", "LB.2"),
            ("VREF", "UREF.6"),
            ("E33", "FE.2"),
            ("VBUS", "JUSB.1"),
        ],
    )
}
pub(super) fn binding(
    s: &System,
    req: &Value,
    lib: &Value,
    layers: usize,
    feeds: &[(&str, &str)],
) -> Res<()> {
    let mut nets = Map::<String, Vec<Pin>>::new();
    let mut isolated = Set::new();
    let mut ids = Set::new();
    let mut pth = 0;
    let mut vip = 0;
    for p in req["board"]["parts"].as_array().ok_or("E_BOOK parts")? {
        let mut v = p.clone();
        v["at"] = json!([0, 0]);
        let part: Part = parse(&v)?;
        require(
            ids.insert(part.id.clone()) && s.a.bom.get(&part.id) == Some(&part.mpn),
            "part or BOM identity",
        )?;
        let (_, pins) = part
            .map(lib, layers, true)
            .map_err(|e| format!("{e} {}", part.id))?;
        for pin in pins {
            if let Some(l) = &pin.land {
                if part.id == "JETH" {
                    pth += usize::from(l.pth_um.is_some())
                }
                if pin.id == "UPHY.25" {
                    vip += l.vip_um.len()
                }
            }
            if pin.net.is_empty() {
                isolated.insert(pin.id);
            } else {
                nets.entry(pin.net.clone()).or_default().push(pin);
            }
        }
    }
    require(
        pth == (if s.i["isolated"].is_object() { 0 } else { 10 }) && vip == 9,
        "jack PTH or PHY thermal array omitted",
    )?;
    require(
        nets.len() == s.a.nets.len()
            && ids.len() == s.a.bom.len()
            && isolated == s.a.nc.iter().cloned().collect(),
        "binding coverage",
    )?;
    for (name, terms) in &nets {
        let actual = terms.iter().map(|x| x.id.as_str()).collect::<Set<_>>();
        let expected = s.a.nets.get(name).ok_or("E_BOOK additional net")?;
        let n = |role: &str| terms.iter().filter(|p| p.role == role).count();
        require(
            terms.len() == expected.len()
                && terms.len() >= 2
                && expected.iter().all(|p| actual.contains(p.as_str()))
                && n("output") <= 1
                && n("source") <= 1
                && (n("ground") == 0 || name == "GND" && n("source") == 1)
                && (n("power") == 0 || name != "GND" && n("source") == 1),
            &format!("ERC or netlist mismatch {name}"),
        )?;
    }
    for &(k, pin) in feeds {
        require(
            nets.get(k)
                .is_some_and(|n| n.iter().any(|p| p.id == pin && p.role == "source")),
            &format!("missing feed {pin}"),
        )?;
    }
    Ok(())
}

pub(super) fn run(q: &Request, s: &System, req: &Value, lib: &Value, p: &Value) -> V {
    validate(s, req, lib)?;
    let adc = analog(q, s)?;
    let clocks = timing(q, s)?;
    let vbus = presence(q, s)?;
    let mut report = json!({
        "adc":adc,"power":{"branches":p["branches"],"source_digest":p["book_sha256"],"part_sha256":p["sha256"],
        "scope":"0.2 A and 1 A are planning allowances for V5 and V33. Passive feed terminals identify DC paths only. No transient qualification, sequencing, load, surge, reverse polarity, DC bias, thermal or current-density closure. Buck MLCC height uses a 3000 um planning envelope where the manufacturer value is missing."},
        "clocks":clocks,"vbus_present":vbus,
        "ports":{"JADC":"GND then ascending IN, unused headers open","JSWD":"GND SWDIO SWCLK NRST(open drain) V33(sense only)","JCAN":"H L GND","JETH":"isolated magnetic port, shield termination policy open","JUSB":"self-powered device, Micro-B plug only, VBUS sensing through divider, ID NC. Verify back-power with host attached while unpowered."},
        "link_constraints":{"eth_ohm":q.ether_ohm,"usb_ohm":q.usb_ohm,"fraction":q.tolerance,"pairs":req["board"]["coupled"],"status":"engineering length budgets only, impedance and continuity not assessed"},
        "evidence":["STM32F469xx DS11189 Rev 8 pp.28–29,89–93,134,150,155–162","ST AN4879 VBUS sensing detection, simple resistor divider","LAN8742A RMII REF_CLK IN and strap tables","component source references and signed local library snapshots"],
        "limits":"Assembly and schematic checks only. No measured data. ESD placement and discharge paths, magnetics isolation, PHY bias, clocks, analog response, package height and upstream power protection require review."
    });
    if s.i["isolated"].is_object() {
        report["line_interface"] = s.i["isolated"].clone();
        report["ports"]["JETH"] = json!(
            "Vertical 8P8C, pins 3/6 TX +/-, 1/2 RX +/-, crossover with HP Auto-MDIX, unshielded, no PoE. Board isolation unverified."
        );
        report["ports"]["JCH"] = json!(
            "Both contacts to chassis, separate from signal return. Check bonding, surge and isolation."
        );
    }
    Ok(report)
}

fn timing(q: &Request, s: &System) -> V {
    let clock = |k| s.book.get(text(&s.i["clocks"], k)?);
    let h = &clock("hse")?.parameters;
    let r = &clock("rmii")?.parameters;
    let hse = number(h, "frequency_hz")?;
    let rmii = number(r, "frequency_hz")?;
    let hd = number(h, "stability_ppm")? * 1e-6;
    let rd = number(r, "stability_ppm")? * 1e-6;
    require(
        hse == 24e6 && rmii == 50e6 && (0.0..0.001).contains(&hd) && (0.0..0.001).contains(&rd),
        "oscillator data",
    )?;
    let range = |f: f64| [f * (1. - hd), f * (1. + hd)];
    let vco = hse / 16. * 192.;
    let sys = vco / 2.;
    let apb1 = sys / 4.;
    let prescaler = 2_000_000 / q.can_bps;
    let can = apb1 / 18. / f64::from(prescaler);
    let max_bps = number(&s.book.get(text(&s.i["can"], "mpn")?)?.limits, "max_bps")?;
    require(can == f64::from(q.can_bps) && can <= max_bps, "CAN rate")?;
    let cycle = 1e9 / (rmii * (1. + rd));
    let margin = |min_t: f64, max_t: f64, setup: f64, hold: f64| json!({"setup_ns":cycle-max_t-setup,"hold_ns":min_t-hold});
    Ok(
        json!({"hse_bypass_hz":hse,"pll":{"m":16,"n":192,"p":2,"q":6},"sys_hz":sys,"usb_hz":vco/6.,"apb1_hz":apb1,"apb2_hz":sys/2.,
        "vos":"scale 1, overdrive off","usb_frequency_only_hz":range(vco/6.),"adc_frequency_only_hz":range(sys/8.),
        "can":{"nominal_bps":can,"oscillator_sensitivity_bps":range(can),"max_nominal_bps":max_bps,"upper_corner_above_nominal_rating":range(can)[1]>max_bps,"prescaler":prescaler,"bs1":14,"bs2":3,"sjw":1,"sample_point":15./18.,"termination":"120 ohms only with jumper installed; open for through node"},
        "rmii":{"hz":rmii,"min_period_ns":cycle,"topology":"two separate 33 ohm source legs","strap":"MODE111 address 0, low nRST until at least 25 ms after valid rails and stable clock. Ensure >=100 us pulse. Host must release GPIO. Do not drive straps at reset.",
            "zero_skew_screen":{"rxd":margin(3.,15.,2.5,2.),"synchronous_crs_dv":margin(3.,15.,0.5,1.5),"txd":margin(6.,11.,4.,1.5),"txen":margin(5.5,11.,4.,1.5)},
            "limits":"DS11189 table 75, DS00001989A table 5-13. PHY load 10..25 pF. No clock or data interconnect delay, jitter or asynchronous CRS assertion included. Check shared source against 15 pF load."},
        "scope":"nominal resources and oscillator variation only; oscillator load, jitter, PLL lock, GPIO states, reset, CAN bit timing tolerance, startup and peer unverified"}),
    )
}

fn delta(q: &Request) -> f64 {
    (q.ambient_c[0] - 20.)
        .abs()
        .max((q.ambient_c[1] + q.max_rise_k - 20.).abs())
}
fn resistor(s: &System, key: &str, dt: f64) -> Res<(f64, f64, f64)> {
    let v = &s.book.get(text(&s.i["passives"], key)?)?.parameters;
    let r = number(v, "r_ohm")?;
    let t = number(v, "tolerance_pct")? * 0.01;
    let d = number(v, "tcr_ppm_per_k")? * 1e-6 * dt;
    require(
        r > 0. && (0.0..1.).contains(&t) && (0.0..1.).contains(&d),
        "divider tolerance",
    )?;
    Ok((r, r * (1. - t) * (1. - d), r * (1. + t) * (1. + d)))
}

fn presence(q: &Request, s: &System) -> V {
    let (_, a, b) = resistor(s, "r4k7", delta(q))?;
    let (_, c, d) = resistor(s, "r10k", delta(q))?;
    let z = b * d / (b + d);
    let leakage = 3e-6;
    let low = 4.4 * c / (b + c) - leakage * z;
    let high = 5.5 * d / (a + d) + leakage * z;
    Ok(
        json!({"mode":"PA9 ordinary GPIO, no pull. Disable OTG FS and HS embedded VBUS sensing. PB13 may serve ETH_TXD1.",
       "source_range_v":[4.4,5.5],"divider_range_v":[low,high],"estimated_vih_margin_v":low-0.7*3.6,
       "estimated_unpowered_abs_margin_v":4.-high,"leakage_sensitivity_a":leakage,
       "limits":"Input current above VDD and when off is unknown. 3 uA at 5 V is a sensitivity, no general bound. Check inrush, removal, ESD leakage and regulator sequencing. No assumption of valid operation on an unpowered chip."}),
    )
}

fn analog(q: &Request, s: &System) -> V {
    let dt = delta(q);
    let (r, lo, hi) = resistor(s, "r1k", dt)?;
    let (b, bl, bh) = resistor(s, "r49k9", dt)?;
    let source = q.source_max_ohm.unwrap_or(100.);
    let ratio = b / (r + b);
    let lower = bl / (bl + hi + source);
    let upper = bh / (bh + lo);
    let refdev = s.book.get(text(&s.i["reference"], "mpn")?)?;
    let reference = number(&refdev.parameters, "output_v")?;
    let lim = &refdev.limits;
    let [vmin, vmax]: [f64; 2] = parse(&lim["voltage_v"])?;
    let [tmin, tmax]: [f64; 2] = parse(&lim["ambient_c"])?;
    let adc = &s.i["mcu"]["limits"];
    let leak = number(adc, "io_leakage_ua")? * 1e-6;
    let tue = number(adc, "adc_18mhz_tue_lsb")?;
    let drift = (tmax - tmin) * number(lim, "drift_box_ppm_per_k")?;
    let line = (vmax - vmin) * number(lim, "line_ppm_per_v")?;
    let load = number(lim, "rated_ma")? * number(lim, "source_ppm_per_ma")?;
    let initial = number(lim, "initial_pct_25c")? * 1e4;
    let reference_fraction = (initial + drift + line + load) * 1e-6;
    require(
        reference > 0. && (0.0..0.1).contains(&reference_fraction) && leak > 0. && tue > 0.,
        "ADC data",
    )?;
    let fs = q.input_v[1];
    let z = (hi + source) * bh / (hi + source + bh);
    let low = reference * (1. - reference_fraction);
    let high = reference * (1. + reference_fraction);
    let vin = fs * upper + leak * z;
    let divider = (1. - lower / ratio).abs().max((upper / ratio - 1.).abs());
    let total = (divider + reference_fraction + (leak * z + tue * high / 4096.) / (fs * ratio))
        / (1. - reference_fraction);
    let scan_hz = 18e6 / ((480. + 12.) * q.channels as f64);
    let ppm = number(
        &s.book.get(text(&s.i["clocks"], "hse")?)?.parameters,
        "stability_ppm",
    )?;
    let slow = scan_hz * (1. - ppm * 1e-6);
    let ok = vin < low && slow >= q.sps as f64 && total <= q.adc_error;
    Ok(
        json!({"summary":{"conditional_ok":ok,"scaled_error_fraction":total,"raw_nominal_error_fraction":1.-ratio,"raw_nominal_ok":1.-ratio<=q.adc_error,"required":q.adc_error,"headroom_v":low-vin,"nominal_max_sps_per_channel":scan_hz},
        "scaling":{"ratio":ratio,"ratio_range":[lower,upper],"backscale":1./ratio,"adc_hz":18000000,"sample_cycles":480,"conversion_cycles":12,"channel_order":"scan ascending input index"},
        "reference_ppm":{"initial":initial,"box":drift,"line":line,"load":load},
        "assumptions":{"max_source_ohm":source,"default_source":q.source_max_ohm.is_none(),"reference_fraction":reference_fraction,"leakage_a":leak,"tue_lsb":tue,"temperature_delta_k":dt,"max_thevenin_ohm":z,"slow_sps_per_channel":slow},
        "limits":"DC at full scale after explicit nominal divider correction. REF3430 box limits combined as a sensitivity at full rated load. Actual VREF capacitance differs from datasheet tests. TUE characterized at nominal 18 MHz. Source impedance, settling, aliasing, crosstalk, external ground, VREF sequencing vs VDDA, acquisition kickback, route drops and noise remain open. No host code or calibration generated."}),
    )
}
