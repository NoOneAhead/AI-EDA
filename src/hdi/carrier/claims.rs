//! Optional peer contracts for the generated MCU. Each occupied connector
//! is checked against physical pin bindings. The two plateaus are separate
//! DC cases; no load-step or simultaneous-output timing assertion.
use super::*;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Claim {
    port: String,
    draw_ma: [f64; 2],
    uart: Option<Peer>,
    i2c: Option<OpenDrain>,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Peer {
    rx_vih_v: f64,
    rx_vil_v: f64,
    rx_ceiling_v: f64,
    rx_load_ma: f64,
    tx_voh_v: f64,
    tx_vol_v: f64,
    tx_ceiling_v: f64,
    tx_drive_ma: f64,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct OpenDrain {
    total_pf: f64,
    sink_ma_at_0v4: f64,
    rx_ceiling_v: f64,
    open_drain: bool,
    local_pullups_only: bool,
}

fn uart(p: &Peer, rx: &Value, limits: &Value, [min, max]: [f64; 2]) -> V {
    let vals = [
        p.rx_vih_v,
        p.rx_vil_v,
        p.rx_ceiling_v,
        p.rx_load_ma,
        p.tx_voh_v,
        p.tx_vol_v,
        p.tx_ceiling_v,
        p.tx_drive_ma,
    ];
    require(
        vals.iter().all(|v| (0.0..=100.).contains(v))
            && p.rx_vih_v > p.rx_vil_v
            && p.rx_ceiling_v >= p.rx_vih_v
            && p.tx_voh_v > p.tx_vol_v
            && p.tx_voh_v <= p.tx_ceiling_v
            && p.tx_drive_ma > 0.,
        "UART peer declaration",
    )?;
    let pin = text(rx, "pin")?;
    let mut conditions = vec![];
    let ceiling = if limits["operating_ft_v"]["pins"]
        .as_array()
        .is_some_and(|v| v.iter().any(|x| *x == pin))
    {
        conditions.push("FT mode requires internal pulls disabled; leakage outside the manufacturer test condition unknown");
        number(limits, "ft_leak_at_5v_ua")?
    } else {
        require(
            limits["operating_standard_v"]["pins"]
                .as_array()
                .is_some_and(|v| v.iter().any(|x| *x == pin)),
            "unsupported RX pad",
        )?;
        number(limits, "input_leak_ua")?
    };
    let line = |field: &str, rail: f64| -> Res<f64> {
        let [k, b]: [f64; 2] = parse(&limits[field])?;
        Ok(k * rail + b)
    };
    let margins = [
        line("voh", min)? - p.rx_vih_v,
        p.rx_vil_v - line("vol", max)?,
        p.rx_ceiling_v - max,
        p.tx_voh_v - line("vih", max)?,
        line("vil", min)? - p.tx_vol_v,
        line("input_ceiling", min)? - p.tx_ceiling_v,
    ];
    let drive = [
        number(limits, "test_ma")? - p.rx_load_ma,
        p.tx_drive_ma - ceiling * 1e-3,
    ];
    let ok = margins.iter().chain(drive.iter()).all(|x| *x >= 0.);
    Ok(
        json!({"ok":ok,"assumed_peer":p,"host_to_peer_high_low_range_v":margins[..3],"peer_to_host_high_low_range_v":margins[3..],
        "drive_margin_ma":drive,"pin":pin,"conditions":conditions,
        "scope":"Cross TX/RX, common return. Rail-restricted receive screen, no cable drop, powered-off injection or baud claim."}),
    )
}

fn i2c(p: &OpenDrain, s: &Value) -> V {
    require(
        (0.1..=10000.).contains(&p.total_pf)
            && (0.0..=100.).contains(&p.sink_ma_at_0v4)
            && (0.0..=10.).contains(&p.rx_ceiling_v),
        "invalid open-drain peer",
    )?;
    let target = number(s, "load_pf")?;
    let c = target.max(p.total_pf);
    let [_, high]: [f64; 2] = parse(&s["r_bounds_ohm"])?;
    let ns = (7f64 / 3.).ln() * high * c * 1e-3;
    let limit = number(s, "rise_limit_ns")?;
    let sink = number(s, "sink_a_at_0v4")? * 1e3;
    Ok(
        json!({"ok":p.open_drain&&p.local_pullups_only&&ns<=limit&&p.sink_ma_at_0v4>=sink,
        "assumed_peer":p,"screen_total_pf":c,"original_total_pf":target,"maximum_pf":limit*1000./((7f64/3.).ln()*high),
        "rise_ns":ns,"rise_margin_ns":limit-ns,"sink_margin_ma":p.sink_ma_at_0v4-sink,
        "scope":"Total includes trace, connector, cable and active loads exactly once. No extra or internal pull-ups. Original clock uncertainty retained."}),
    )
}

struct Sink {
    terminals: [String; 2],
    current: [f64; 2],
}

// Preserve the original full-load test separately. Each requested plateau
// redistributes only the connector load, plus a conservative equal-share
// MCU TX supply stress. DC min rail and heat high rail remain distinct.
fn redistribute(d: &Value, sinks: &[Sink], idx: usize, extra_ma: f64) -> V {
    let mut c = d["recommended_conditions"].clone();
    let supply = text(&d["headers"]["supply"], "id")?;
    let uc = format!("{}.", text(&d["mux"], "controller")?);
    let rows = c["loads"]
        .as_array_mut()
        .ok_or("E_PORT missing supply loads")?;
    let i = rows
        .iter()
        .position(|r| r["sink"] == json!([format!("{supply}.3"), format!("{supply}.4")]))
        .ok_or("E_PORT supply load")?;
    require(i > 0, "regulator input order")?;
    let head = rows.remove(i);
    let current = sinks.iter().map(|s| s.current[idx]).sum::<f64>();
    let delta = (current + extra_ma) * 1e-3 - number(&head, "amps")?;
    let a = number(&rows[0], "voltage_v")?;
    let z = number(&head, "voltage_v")?;
    let mut heat = vec![];
    rows[0]["amps"] = json!(number(&rows[0], "amps")? + delta);
    for terminal in [&rows[0]["sink"][0], &head["source"][0], &head["source"][1]] {
        heat.push((parse::<String>(terminal)?, delta * (a - z) / 3.));
    }
    let core = |row: &Value| row["sink"][0].as_str().is_some_and(|t| t.starts_with(&uc));
    let n = rows.iter().filter(|x| core(x)).count();
    require(n > 0, "no MCU supply ports")?;
    let extra = extra_ma * 1e-3 / n as f64;
    for row in rows.iter_mut().filter(|x| core(x)) {
        row["amps"] = json!(number(row, "amps")? + extra);
        let hi = number(&d["regulation"], "rail_v")?
            * (1. + number(&d["regulation"]["limits"], "output_tolerance")?);
        heat.push((parse(&row["sink"][0])?, extra * hi));
    }
    for s in sinks.iter().filter(|s| s.current[idx] > 0.) {
        rows.push(json!({"source":head["source"],"sink":s.terminals,"amps":s.current[idx]*1e-3,"voltage_v":z}));
    }
    for (name, add) in heat {
        c["watts"][&name] = json!(number(&c["watts"], &name)? + add);
    }
    c["basis"] = json!(
        "Declared port draw plateau, TX currents retained on all MCU supply groups as extra equal shares. External power leaves the PCB. Original DC and thermal envelopes are separate."
    );
    Ok(c)
}

pub(super) fn assess(z: &Value, req: &Value, claims: &[Claim]) -> V {
    let d = &z["design"];
    let b = &z["review"]["candidate"];
    let board = Board::compile(parse(&b["board"])?, &library()?)?;
    let runs: Vec<Run> = parse(&b["routes"])?;
    require(
        b["key"] == board.key && board.verify(&runs)?.is_empty(),
        "port copper",
    )?;
    fabrication::terminals(&d["schematic"], &board)?;
    let ctrl = text(&d["mux"], "controller")?;
    let mpn = text(&d["schematic"]["bom"], ctrl)?;
    let cat = Book::read("logic_ports", "LogicPorts/1")?;
    let limits = &cat.interfaces["logic"][mpn];
    let rail = number(req, "rail_v")?;
    let tol = number(req, "output_tolerance")?;
    let range = [rail * (1. - tol), rail * (1. + tol)];
    let [lo, hi]: [f64; 2] = parse(&limits["supply_v"])?;
    require(range[0] > lo && range[1] < hi, "MCU digital domain")?;
    let mut seen = Set::new();
    let mut assigned = vec![];
    let mut sinks = vec![];
    let mut failures = vec![];
    let mut extra = 0.;
    let budget = number(req, "external_ma")?;
    let mut total = [0.; 2];
    require(!claims.is_empty() && claims.len() <= 8, "claim count")?;
    for p in claims {
        let name = p.port.as_str();
        let h = &d["headers"][name];
        let jack = text(h, "id")?;
        let supply = name == "supply";
        require(
            name != "debug" && seen.insert(jack),
            "occupied or reserved header",
        )?;
        let a = if supply { 3 } else { 1 };
        let lead = [format!("{jack}.{a}"), format!("{jack}.{}", a + 1)];
        for (k, n) in lead.iter().zip(["VCC", "GND"]) {
            require(
                board.pins.iter().any(|q| q.id == *k && q.net == n),
                "header supply binding",
            )?;
        }
        let [standby, peak] = p.draw_ma;
        require(
            standby >= 0. && peak >= standby && peak <= 1000.,
            "negative or reversed port draw",
        )?;
        total[0] += standby;
        total[1] += peak;
        let mut pins = vec![];
        let evaluation = if supply {
            require(p.uart.is_none() && p.i2c.is_none(), "supply-only header")?;
            json!({"ok":true})
        } else {
            let spec = d["mux"]["selected"]
                .as_array()
                .and_then(|v| {
                    v.iter()
                        .find(|m| m["header"] == jack && m["interface"] == name)
                })
                .ok_or("E_PORT mux mismatch")?;
            let signals = &spec["assignments"];
            let names = if let (Some(_), None) = (&p.uart, &p.i2c) {
                [("TX", "output"), ("RX", "input")]
            } else {
                [("SCL", "open_drain"), ("SDA", "open_drain")]
            };
            for (mode, role) in names {
                let t = &signals[mode];
                let n = text(t, "net")?;
                let id = format!("{jack}.{}", parse::<usize>(&t["header_pin"])?);
                let pad = format!("{ctrl}.{}", parse::<usize>(&t["pad"])?);
                require(
                    t["role"] == role
                        && [&id, &pad]
                            .iter()
                            .all(|&k| board.pins.iter().any(|q| q.id == *k && q.net == n)),
                    "physical signal direction or mux",
                )?;
                pins.push(json!({"signal":mode,"pin":id,"chip":pad,"net":n,"role":role}));
            }
            match (&p.uart, &p.i2c) {
                (Some(u), None) => {
                    extra += u.rx_load_ma;
                    uart(u, &signals["RX"], limits, range)?
                }
                (None, Some(i)) => {
                    let mut result = i2c(i, &d["electrical"]["i2c"])?;
                    result["rx_margin_v"] = json!(i.rx_ceiling_v - range[1]);
                    if i.rx_ceiling_v < range[1] {
                        result["ok"] = json!(false);
                    }
                    result
                }
                _ => return Err("E_PORT exactly one peer contract".into()),
            }
        };
        if evaluation["ok"] != true {
            failures.push(format!("{name}.peer"));
        }
        assigned.push(json!({"port":name,"header":jack,"pins":pins,"power":lead,"draw_ma":p.draw_ma,"evaluation":evaluation}));
        sinks.push(Sink {
            terminals: lead,
            current: p.draw_ma,
        });
    }
    let mut cases = vec![];
    if total[1] > budget + 1e-10 {
        failures.push("external_current_exceeded".into())
    }
    if failures.is_empty() {
        for i in 0..2 {
            let c = redistribute(d, &sinks, i, extra)?;
            let r = physics::rail::audit(&board, &runs, &json!({"conditions":c}))?;
            let case = check_rail(req, &d["regulation"]["limits"], c, r)?;
            if case["ok"] != true {
                failures.push(format!("plateau_{i}.power"));
            }
            cases.push(case);
        }
    }
    Ok(
        json!({"ok":failures.is_empty(),"failures":failures,"dft_key":board.key,"ports":assigned,"power_cases":cases,
    "total_ma":total,"tx_extra_ma":extra,"external_budget_ma":budget,"remaining_peak_ma":budget-total[1],
    "accepted":false,"qualified":false,"measured":false,"transient_verified":false,
    "scope":"Two DC snapshots. Original full-load envelope retained, connector limits, transient, peer declarations, edge timing, cumulative GPIO drive and injection unverified."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn i2c_total_includes_the_board_once() -> Res<()> {
        let q = json!({"load_pf":120.,"r_bounds_ohm":[2166.021,2234.221],"rise_limit_ns":300.,"sink_a_at_0v4":0.001385});
        let mut p = OpenDrain {
            total_pf: 120.,
            sink_ma_at_0v4: 3.,
            rx_ceiling_v: 3.6,
            open_drain: true,
            local_pullups_only: true,
        };
        let s = i2c(&p, &q)?;
        assert!(s["ok"] == true && (number(&s, "rise_ns")? - 227.16608075185903).abs() < 1e-8);
        p.total_pf = 158.;
        assert_eq!(i2c(&p, &q)?["ok"], true);
        p.total_pf = 159.;
        assert_eq!(i2c(&p, &q)?["ok"], false);
        p.total_pf = 10.;
        assert_eq!(i2c(&p, &q)?["screen_total_pf"], 120.);
        p.open_drain = false;
        assert_eq!(i2c(&p, &q)?["ok"], false);
        Ok(())
    }
    #[test]
    fn missing_direction_is_not_an_assumed_input() {
        assert!(parse::<Claim>(&json!({"port":"i2c1","draw_ma":[1.,12.],"i2c":{"total_pf":120.,"sink_ma_at_0v4":3.,"rx_ceiling_v":3.6}})).is_err());
    }
}
