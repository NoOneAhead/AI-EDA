//! Separate external driver load from receiver-side load. Both receiver and
//! sink are on the same local domain. Independent corner pairing is retained
//! conservatively for logic thresholds, never for a rail vs itself.
use super::*;
use levels::bound;

struct Load {
    wire_a: f64,
    driver_a: f64,
    receiver_a: f64,
    front_series: f64,
    local_series: f64,
    pull_max: f64,
    receiver_bias_a: f64,
}

fn passive(row: &Value) -> Res<(f64, f64)> {
    let ohm = number(row, "ohm")?;
    let mpn = text(row, "mpn")?;
    require(
        matches!(
            (mpn, ohm),
            ("CRCW08054K70FKEA", 4700.) | ("CRCW080547R0FKEA", 47.) | ("CRCW080547K0FKEA", 47000.)
        ),
        "unreviewed receiver resistor",
    )?;
    Ok((
        ohm * 0.99 * (1. - 55. * 100e-6),
        ohm * 1.01 * (1. + 55. * 100e-6),
    ))
}

fn loads(cat: &Catalog, inv: &Inventory, v: &View, g: &Gate) -> Res<Load> {
    let gate = &cat.book.interfaces["logic"][&cat.chip];
    let recv = &inv.record["logic"][&g.chip];
    let vr = v.card.logic.range_v[1];
    let hi = vr.max(g.source[1]);
    let r = &cat.book.get(&cat.bias)?.parameters;
    require(
        number(r, "tolerance_pct")? == 1. && number(r, "tcr_ppm_per_k")? == 100.,
        "bias rating",
    )?;
    let weak = passive(&json!({"mpn":cat.bias,"ohm":number(r,"r_ohm")?}))?;
    let mut input = weak;
    let mut receiver_bias_a = 0.;
    let mut local_series = 0.;
    for p in rows(&g.rx["passives"])? {
        let pair = passive(p)?;
        if p["bias"] != true {
            local_series += pair.1
        } else if g.output_bias.is_some() {
            receiver_bias_a += vr / weak.0
        } else {
            input = pair
        }
    }
    let mut front_series = g.ohm;
    let mut tx_bias = 0.;
    for p in rows(&g.tx["passives"])? {
        let pair = passive(p)?;
        if p["bias"] == true {
            tx_bias += hi / pair.0
        } else {
            front_series += pair.1
        }
    }
    let wire_a = hi / input.0 + number(gate, "input_leak_ua")? * 1e-6;
    let receiver_a =
        receiver_bias_a + number(recv, "input_leak_ua")? * 1e-6 * g.active.len() as f64;
    Ok(Load {
        wire_a,
        driver_a: wire_a + tx_bias,
        receiver_a,
        front_series,
        local_series,
        pull_max: input.1,
        receiver_bias_a,
    })
}

pub(super) struct CableLoads {
    pub ground: Map<String, f64>,
    pub outputs: Map<String, Map<String, f64>>,
}
pub(super) fn returns(
    cat: &Catalog,
    inv: &Inventory,
    boards: &Map<String, View>,
    system: &Map<String, Vec<Gate>>,
) -> Res<CableLoads> {
    let mut outputs: Map<String, Map<String, f64>> = Map::new();
    let mut result = Map::new();
    for (id, gates) in system {
        for g in gates {
            let l = loads(cat, inv, &boards[id], g)?;
            let board = text(&g.tx, "board")?.to_owned();
            let pin: String = parse(&g.tx["active"][0])?;
            let part = pin.split_once('.').ok_or("E_PORT driver")?.0.to_owned();
            *outputs.entry(board).or_default().entry(part).or_default() += l.driver_a;
            *result.entry(g.link.clone()).or_default() += l.wire_a * g.ohm;
        }
    }
    Ok(CableLoads {
        ground: result,
        outputs,
    })
}

pub(super) fn screen(
    cat: &Catalog,
    inv: &Inventory,
    v: &View,
    gates: &[Gate],
    ret: &Map<String, f64>,
) -> V {
    let gate = &cat.book.interfaces["logic"][&cat.chip];
    let rr = v.card.logic.range_v;
    let mut pass = spans(parse(&gate["supply_v"])?, rr);
    let mut channels = vec![];
    let mut receiver_supply_a = 0.;
    let mut driver_supply_a = 0.;
    let mut slow = vec![];
    for g in gates {
        let item = loads(cat, inv, v, g)?;
        let tx = &inv.record["logic"][text(&g.tx, "active_mpn")?];
        let rx = &inv.record["logic"][&g.chip];
        let dr = g.source;
        let high = bound(gate, "vih", rr, false)?;
        let low = bound(gate, "vil", rr, true)?;
        let delta = ret[&g.link] + item.wire_a * item.front_series;
        let ext_hi = bound(tx, "voh", dr, true)? - high - delta;
        let ext_lo = low - bound(tx, "vol", dr, false)? - delta;
        let ext_range = bound(gate, "input_ceiling", rr, true)? - dr[1].max(rr[1]);
        let ext_current = number(tx, "test_ma")? * 1e-3 - item.driver_a;
        let near_drop = item.receiver_a * item.local_series;
        let local_hi = bound(gate, "voh", rr, true)? - bound(rx, "vih", rr, false)? - near_drop;
        let local_lo = bound(rx, "vil", rr, true)? - bound(gate, "vol", rr, false)? - near_drop;
        let local_range = rr
            .into_iter()
            .map(|v| Ok::<f64, String>(bound(rx, "input_ceiling", [v, v], true)? - v))
            .collect::<Res<Vec<_>>>()?
            .into_iter()
            .fold(f64::INFINITY, f64::min);
        let local_current = number(gate, "test_ma")? * 1e-3 - item.receiver_a;
        let idle_leak = item.pull_max * number(gate, "input_leak_ua")? * 1e-6;
        let idle = if g.pullup { rr[0] - high } else { low } - idle_leak;
        let range_ok = bound(gate, "input_floor", rr, false)? <= 0.
            && bound(rx, "input_floor", rr, false)? <= 0.;
        let ok = range_ok
            && [
                ext_hi,
                ext_lo,
                ext_range,
                ext_current,
                local_hi,
                local_lo,
                local_range,
                local_current,
                idle,
            ]
            .into_iter()
            .all(|m| m >= 0.);
        pass &= ok;
        let tau = item.pull_max * number(gate, "cap_input_typ_pf")? * 1e-3;
        let slew = if g.pullup {
            ((rr[0] - low) / (rr[0] - high)).ln()
        } else {
            (high / low).ln()
        } * tau
            / (high - low);
        if slew > number(gate, "transition_ns_per_v")? {
            slow.push(g.signal.clone());
        }
        receiver_supply_a += item.wire_a + item.receiver_a;
        driver_supply_a += item.driver_a;
        channels.push(json!({"signal":g.signal,"link":g.link,"conditional_dc":ok,
         "front":{"load_ua":item.driver_a*1e6,"wire_ua":item.wire_a*1e6,"drive_margin_ua":ext_current*1e6,
         "high_v":ext_hi,"low_v":ext_lo,"ceiling_v":ext_range,"series_ohm":item.front_series,
         "return_v":ret[&g.link],"drop_v":delta,"idle_v":idle,"idle_release_typ_ns_per_v":slew},
         "local":{"load_ua":item.receiver_a*1e6,"bias_ua":item.receiver_bias_a*1e6,"drive_margin_ua":local_current*1e6,
         "high_v":local_hi,"low_v":local_lo,"series_ohm":item.local_series,"drop_v":near_drop,"ceiling_v":local_range}}));
    }
    let quads = gates.len().div_ceil(4);
    let static_a = number(gate, "iq_max_ua")? * quads as f64 * 1e-6 + receiver_supply_a;
    Ok(
        json!({"conditional_dc":pass,"channels":channels,"rail_v":rr,"quads":quads,
       "receiver_static_stress_ma":static_a*1e3,"receiver_static_stress_mw":static_a*rr[1]*1e3,
       "remote_driver_load_sum_ma":driver_supply_a*1e3,"pull_only_slew_risk":slow,
       "timing_verified":false,"thermal_verified":false,"rated_dynamic_power":false,
       "assumptions":["receiver current adds all active input and local bias bounds, cable load and no-switch ICC, no credit for previous biases",
       "wire DCR nominal plus 55 K / 1% / 100ppm per K resistor corners, one common return per link; connector contact and PCB drops not included",
       "local logic shares one ideal rail, equal ground assumed for operating range only; cable return magnitude deducted from threshold margins",
       "only active drive, internal pulls off, no parallel master; floating release considers typical gate capacitance and gate leakage alone",
       "remote high impedance, IOZ, PA10 pull/USB function, sequencing, input floor, device ground offsets, delta ICC and drift not bounded"]}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn low_drive_budget_excludes_strong_output_pull() -> Res<()> {
        let (weak, _) = passive(&json!({"mpn":"CRCW080547K0FKEA","ohm":47000.}))?;
        let (strong, _) = passive(&json!({"mpn":"CRCW08054K70FKEA","ohm":4700.}))?;
        assert!(3.3495 / weak + 1e-6 <= 1e-4 && 3.3495 / strong + 1e-6 > 1e-4);
        assert!(passive(&json!({"mpn":"CRCW080547K0FKEA","ohm":4700.})).is_err());
        Ok(())
    }
}
