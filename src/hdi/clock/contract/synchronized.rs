//! RM0091 §§26.4.4, 26.4.10, AN4235 pp. 9–12.
//! A digital nominal period is not a pin-to-pin throughput guarantee.
use super::*;

const HZ: u32 = 32_000_000;
const RATE: u32 = 400_000;
const PERIOD: f64 = 1e9 / RATE as f64;
const TICKS: u32 = HZ / RATE;

#[derive(Clone, Copy)]
struct Edges {
    onset: f64,
    wide: f64,
    fall: f64,
    fast: f64,
    slow: f64,
}
#[derive(Clone, Copy)]
struct Range {
    early: f64,
    late: f64,
}
impl Range {
    fn new(ppm: f64, stress: f64) -> Self {
        let d = ppm * 1e-6;
        let ns = 1e9 / f64::from(HZ);
        Self {
            early: ns / (1. + d) - stress,
            late: ns / (1. - d) + stress,
        }
    }
    fn times(self, start: u32, end: u32) -> [f64; 2] {
        [self.early * f64::from(start), self.late * f64::from(end)]
    }
}

#[derive(Clone, Copy, Serialize)]
struct Margins {
    data_hold: f64,
    data_valid: f64,
    data_setup: f64,
    raw_high: f64,
    raw_low: f64,
    early_high: f64,
    early_low: f64,
    spike: f64,
    passive_cycle: f64,
}
impl Margins {
    fn score(self) -> f64 {
        self.data_hold
            .min(self.data_valid)
            .min(self.data_setup)
            .min(self.raw_high)
            .min(self.raw_low)
            .min(self.early_high)
            .min(self.early_low)
    }
    fn feasible(self) -> bool {
        self.score() >= 0. && self.spike >= 0. && self.passive_cycle >= 0.
    }
}

#[derive(Clone, Copy)]
struct Counters {
    p: u32,
    high: u32,
    low: u32,
    dnf: u32,
    setup: u32,
    hold: u32,
}
impl Counters {
    fn margins(self, t: Range, e: Edges) -> Margins {
        let a = |ticks| t.early * f64::from(ticks);
        let z = |ticks| t.late * f64::from(ticks);
        let d = self.dnf;
        let high = self.high * self.p;
        let low = self.low * self.p;
        let slew = e.slow.max(e.fall).max(300.);
        Margins {
            data_hold: a(self.hold * self.p + d + 3) - e.fall.max(300.),
            data_valid: 900. - slew - z(self.hold * self.p + d + 4),
            data_setup: a((self.setup + 1) * self.p) - 100. - slew,
            raw_high: a(high) - 600.,
            raw_low: a(low) - 1300.,
            // Extra screen for internal threshold detection ahead of a peer.
            early_high: a(high + d + 2) - 600. - e.wide,
            early_low: a(low + d + 2) - 1300. - e.fall,
            spike: a(d) - 50.,
            passive_cycle: a(high + low + 2 * d + 4) + e.onset - PERIOD,
        }
    }
}

// With 32 MHz ticks and an exact 400 kHz zero-edge calibration, the 2 x 50 ns
// minimum analog delay would require 3.2 fractional ticks. Use digital filtering
// only, also retaining the mandatory 50 ns spike suppression.
fn select(t: Range, e: Edges) -> Res<(Counters, Margins, u32)> {
    require(t.late <= 100. && t.early > 0., "ES0223 2.11.7 kernel rate")?;
    let mut count = 0;
    let mut best = None;
    let mut score = f64::NEG_INFINITY;
    for dnf in 1..=15 {
        if t.early * f64::from(dnf) < 50. || t.late * f64::from(dnf + 4) >= 1300. {
            continue;
        }
        let budget = TICKS - 2 * (dnf + 2);
        for p in 1..=16 {
            if !budget.is_multiple_of(p) {
                continue;
            }
            for hold in 0..=15 {
                for setup in 0..=15 {
                    for high in 1..budget / p {
                        let low = budget / p - high;
                        if low * p <= (hold + setup + 1) * p {
                            continue;
                        }
                        let c = Counters {
                            p,
                            high,
                            low,
                            dnf,
                            setup,
                            hold,
                        };
                        let m = c.margins(t, e);
                        count += u32::from(m.feasible());
                        // Deterministic iteration order breaks ties. Keep the
                        // strongest negative result for infeasible loads.
                        if m.score() > score {
                            best = Some((c, m));
                            score = m.score();
                        }
                    }
                }
            }
        }
    }
    let (c, m) = best.ok_or("E_TIMING empty F0 clock set")?;
    Ok((c, m, count))
}

// Same prescaler, data-delay fields, digital filter and clock, with SCL
// supplied by a single external controller. RM0091 pp.635, 638–640, 645.
// This checks the pin timing window only. It does not establish peer, local
// data availability, actual slew, transfer throughput or controller speed.
fn addressed_port(c: Counters, t: Range, e: Edges, m: Margins) -> Value {
    let low = 1300.;
    let high = 600.;
    let fall = 300_f64.max(e.fall);
    let room = PERIOD - low - high - e.slow - fall;
    let late = t.late;
    let data = f64::from(c.hold * c.p + c.dnf + 4) * late + e.slow.max(fall);
    let kernel_low = low - f64::from(c.dnf + 4) * late;
    let kernel_high = high - late;
    let pclk = 4. * PERIOD / 3. - late;
    let remote = 100. - late;
    let setup = low - data - 100.;
    let ok = kernel_low > 0.
        && kernel_high > 0.
        && pclk > 0.
        && remote >= 0.
        && setup >= 0.
        && m.spike >= 0.
        && m.data_hold >= 0.
        && m.data_valid >= 0.
        && m.data_setup >= 0.
        && e.fast >= 20.
        && e.slow <= 300.
        && e.fall <= 300.
        && room >= 0.;
    json!({"external_hz":RATE,"mode":"addressed_7bit","nostretch":true,
        "period_ns":PERIOD,"fall_ceiling_ns":fall,"delay_fields_shared":true,
        "scl_low_interval_ns":if room>=0.{Some([low,low+room])}else{None},
        "scl_high_at_min_low_ns":PERIOD-low-e.slow-fall,
        "cycle_slack_ns":room,"data_ack_valid_latest_ns":data,
        "margins_ns":{"kernel_low":kernel_low,"kernel_high":kernel_high,"apb":pclk,
            "remote_setup_vs_tick":remote,"tx_setup_no_stretch":setup,
            "data_delay_hold":m.data_hold,"data_delay_valid":m.data_valid,
            "programmed_setup":m.data_setup,"spike":m.spike},
        "window_in_model":ok,"peer_verified":false,"guaranteed_hz":null,
        "scope":"One external Fast-mode controller. Pins see a compliant 2500 ns period with actual threshold dwell and fall limits, one 7-bit target, no Stop mode, no reload, no clock stretch and timely TX/RX service. Does not qualify self-clocked operation."})
}

fn report(t: Range, e: Edges, guard: f64) -> V {
    let (c, m, n) = select(t, e)?;
    let d = c.dnf;
    let h = c.high * c.p + d;
    let l = c.low * c.p + d;
    let hi = t.times(h + 2, h + 3);
    let lo = t.times(l + 2, l + 3);
    let ideal = t.times(h + l + 4, h + l + 6);
    let wire = [ideal[0] + e.fast, ideal[1] + e.slow + e.fall];
    let pin_rates = [1e9 / wire[1], 1e9 / wire[0]];
    let release_rate = 1e9 / (ideal[0] + e.onset);
    let hold = c.hold * c.p;
    let setup = (c.setup + 1) * c.p;
    let target = f64::from(RATE);
    let loaded = pin_rates[0] <= target && pin_rates[1] >= target;
    let mut v = json!({"nominal_hz":target,"fast_hz":release_rate,
        "abs_tick_stress_ns":guard,"tick_ns":[t.early,t.late],
        "high_margin_ns":m.early_high,"low_margin_ns":m.early_low,"margins_ns":m,
        "pre":1,"multiplier":4,"ahb":1,"apb1":1,"use_pll":true,
        "hclk_hz":HZ,"pclk_hz":HZ,"presc":c.p-1,"sclh":c.high-1,"scll":c.low-1,
        "scldel":c.setup,"sdadel":c.hold,"dnf":d,"analog_filter":false,
        "feasible_exact":n,"physical_nominal_hz":null,"reaches_400k_with_finite_edges_in_model":loaded});
    v["external_scl"] = addressed_port(c, t, e, m);
    v["upper_hz_if_slope_zero"] = json!(1e9 / ideal[0]);
    v["upper_hz_if_passive_settled"] = json!(release_rate);
    v["period_no_edge_ns"] = json!(ideal);
    v["high_ns"] = json!(hi);
    v["low_ns"] = json!(lo);
    v["an4235_hz"] = json!(pin_rates);
    v["an4235_period_ns"] = json!(wire);
    v["digital_filter_ns"] = json!(t.times(d, d));
    v["sync_excluding_slope_each_ns"] = json!(t.times(d + 2, d + 3));
    v["sdadel_programmed_ns"] = json!(t.times(hold, hold));
    v["sdadel_effective_ns"] = json!(t.times(hold + 1, hold + 1));
    v["scldel_ns"] = json!(t.times(setup, setup));
    Ok(v)
}

pub(super) fn search(line: &network::Line, k: &Limits, ppm: f64, detail: bool) -> V {
    let n = &line.value["feedback"];
    let fast = number(&line.value["limits"], "fast_cross_ns")?;
    let e = Edges {
        onset: number(n, "release_to_input_low_threshold_min_ns")?,
        wide: number(n, "wide_threshold_ns")?,
        slow: line.rise.ok_or("E_TIMING no high threshold crossing")?,
        fall: line.fall,
        fast,
    };
    require(
        k.hse_hz * 4 == HZ
            && k.bus_hz == RATE
            && 8. * (1. - ppm * 1e-6) >= k.pll_in_mhz[0]
            && 8. * (1. + ppm * 1e-6) <= k.pll_in_mhz[1]
            && 32. * (1. - ppm * 1e-6) >= k.pll_out_mhz[0]
            && 32. * (1. + ppm * 1e-6) <= k.pll_out_mhz[1].min(k.max_apb1_mhz).min(k.max_hclk_mhz)
            && e.onset >= 0.
            && e.wide >= 0.
            && fast > 0.
            && e.slow >= fast,
        "F0 clock or edge bounds",
    )?;
    let selected = report(Range::new(ppm, 0.), e, 0.)?;
    let margin = f64::from(RATE) - number(&selected, "fast_hz")?;
    let mut result = json!({
        "model":"synchronized",
        "nominal_exact":selected["feasible_exact"],
        "strict_qualified_dividers":null,
        "margin_hz":margin,
        "threshold_model":"Settled low before release, lumped passive load, no active acceleration or parallel pulls. Rise and fall at actual pins are unverified.",
        "scope":"400 kHz nominal uses zero slew and minimum synchronizer latency. The AN4235 interval includes finite edges, excluding external stretching. A lower physical rate is not evidence of sustained 400 kHz.",
        "selected":selected});
    if detail {
        result["absolute_tick_sensitivity"] = report(Range::new(ppm, 0.30), e, 0.30)?;
        result["stress_scope"] = json!(
            "Separate re-optimization assuming an absolute 0.30 ns error per tick. Cycle-to-cycle jitter does not bound absolute period error."
        );
    }
    Ok(result)
}

pub(super) fn installed(clock: &Value, profile: &Value, line: &network::Line, ppm: f64) -> V {
    let z = &clock["selected"];
    let fast = number(z, "fast_hz")?;
    let target = f64::from(RATE);
    let high = number(z, "high_margin_ns")?;
    let low = number(z, "low_margin_ns")?;
    let rise_ok = line.rise.is_some_and(|x| x <= 300.);
    Ok(
        json!({"pclk1_hz":HZ,"pclk2_hz":HZ,"hclk_hz":HZ,"pull_ohm":profile["pull_ohm"],
        "nominal_hz":target,"rated_load_positive_ppm":ppm,
        "fast_hz":fast,"frequency_headroom_hz":target-fast,"rise_ns":line.rise,
        "rise_ok":rise_ok,"high_margin_ns":high,"low_margin_ns":low,"fall_ns":line.fall,
        "edges_ok":rise_ok && high>=0. && low>=0. && line.fall<=300.,
        "ideal_rate_ok":number(z,"upper_hz_if_slope_zero")?<=target,"passive_rate_ok":fast<=target,"an4235_hz":z["an4235_hz"],"measured_hz":null}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Edges {
        Edges {
            onset: 40.,
            wide: 225.,
            fall: 300.,
            fast: 155.,
            slow: 220.,
        }
    }
    #[test]
    fn minimum_digital_period_and_actual_edge_interval() {
        let z = report(Range::new(55., 0.), sample(), 0.).unwrap();
        assert_eq!(z["external_scl"]["window_in_model"], true);
        assert_eq!(z["external_scl"]["cycle_slack_ns"], 80.);
        assert!(z["external_scl"]["guaranteed_hz"].is_null());
        assert!(z["feasible_exact"].as_u64().unwrap() > 0);
        let cycles = (number(&z, "sclh").unwrap() + number(&z, "scll").unwrap() + 2.)
            * (number(&z, "presc").unwrap() + 1.)
            + 2. * (number(&z, "dnf").unwrap() + 2.);
        assert_eq!(cycles, 80.);
        assert!(number(&z, "upper_hz_if_slope_zero").unwrap() > 400_000.);
        assert!(number(&z, "fast_hz").unwrap() < 400_000.);
        assert_eq!(z["reaches_400k_with_finite_edges_in_model"], false);
        assert!(z["an4235_hz"][1].as_f64().unwrap() < 400_000.);
    }
    #[test]
    fn removing_release_bound_or_extending_slew_blocks_the_screen() {
        for (onset, wide) in [(0., 220.), (50., 600.)] {
            let e = Edges {
                onset,
                wide,
                ..sample()
            };
            let (_, m, n) = select(Range::new(55., 0.), e).unwrap();
            assert_eq!(n, 0);
            assert!(!m.feasible());
        }
        assert!(select(Range::new(55., 80.), sample()).is_err());
    }
}
