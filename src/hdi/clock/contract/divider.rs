//! Enumerate all integer RCC trees from an external crystal. APB2 is set
//! equal to HCLK and flash timing must be separately configured. For each
//! tree/duty the shortest valid period is derived algebraically from the
//! three monotone CCR constraints, without sampling the 12-bit register.
use super::*;

#[derive(Clone, Copy, Serialize)]
struct PathClock {
    use_pll: bool,
    pre: u32,
    multiplier: u32,
    ahb: u32,
    apb1: u32,
    hclk_hz: u32,
    pclk_hz: u32,
    trise: u32,
    ccr: u32,
    high: u32,
    low: u32,
    nominal_hz: f64,
    fast_hz: f64,
    high_margin_ns: Option<f64>,
    low_margin_ns: f64,
}

fn shown(p: &PathClock) -> Value {
    json!(p)
}

pub(super) fn search(
    k: &Limits,
    ppm: f64,
    rise: Option<f64>,
    fall: f64,
    profile: &Value,
    detail: bool,
) -> V {
    let source = k.hse_hz;
    let target = k.bus_hz;
    let hi = 1. + ppm * 1e-6;
    let lo = 1. - ppm * 1e-6;
    let (mut trees, mut ratio_exact, mut pclk_rejected, mut strict) = (0, 0, 0, 0);
    let mut exact = vec![];
    let mut alternative: Option<PathClock> = None;
    for (pre, mul) in std::iter::once((1, 1)).chain(
        [1, 2]
            .into_iter()
            .flat_map(|pre| (2..=16).map(move |m| (pre, m))),
    ) {
        let pll = mul != 1;
        let input = source / pre;
        let sys = input * mul;
        if pll
            && (f64::from(input) * lo < k.pll_in_mhz[0] * 1e6
                || f64::from(input) * hi > k.pll_in_mhz[1] * 1e6
                || f64::from(sys) * lo < k.pll_out_mhz[0] * 1e6
                || f64::from(sys) * hi > k.pll_out_mhz[1] * 1e6)
        {
            continue;
        }
        for ahb in [1, 2, 4, 8, 16, 64, 128, 256, 512] {
            let h = sys / ahb;
            if f64::from(h) * hi > k.max_hclk_mhz.min(k.max_apb2_mhz) * 1e6 {
                continue;
            }
            for apb1 in [1, 2, 4, 8, 16] {
                let p = h / apb1;
                let high_p = f64::from(p) * hi;
                if f64::from(p) * lo < 4e6
                    || high_p > k.max_apb1_mhz * 1e6
                    || !p.is_multiple_of(1_000_000)
                {
                    continue;
                }
                trees += 1;
                for (high, low) in [(1, 2), (9, 16)] {
                    let period = high + low;
                    let trise = 1 + (p / 1_000_000) * 300 / 1000;
                    let min_ccr = if high == 1 { 4 } else { 1 };
                    let cycle = |ccr: u32| {
                        let rate = f64::from(p) / f64::from(period * ccr);
                        PathClock {
                            use_pll: pll,
                            pre,
                            multiplier: mul,
                            ahb,
                            apb1,
                            hclk_hz: h,
                            pclk_hz: p,
                            trise,
                            ccr,
                            high,
                            low,
                            nominal_hz: rate,
                            fast_hz: rate * hi,
                            high_margin_ns: rise
                                .map(|r| 1e9 * f64::from(high * ccr) / high_p - r - 600.),
                            low_margin_ns: 1e9 * f64::from(low * ccr) / high_p - fall - 1300.,
                        }
                    };
                    if p.is_multiple_of(period * target) {
                        let ccr = p / (period * target);
                        if (min_ccr..=4095).contains(&ccr) {
                            ratio_exact += 1;
                            // DS5319 T41 note 2 specifically requires a 10 MHz
                            // multiple for operation at nominal 400 kHz.
                            if p.is_multiple_of(10_000_000) {
                                let plan = cycle(ccr);
                                if plan.fast_hz <= f64::from(target)
                                    && plan.high_margin_ns.is_some_and(|n| n >= 0.)
                                    && plan.low_margin_ns >= 0.
                                    && rise.is_some_and(|r| r <= 300.)
                                    && fall <= 300.
                                {
                                    strict += 1;
                                }
                                exact.push(plan);
                            } else {
                                pclk_rejected += 1;
                            }
                        }
                    }
                    let Some(rise) = rise else {
                        continue;
                    };
                    if rise > 300. || fall > 300. {
                        continue;
                    }
                    let ccr = min_ccr
                        .max((high_p / f64::from(period * target)).ceil() as u32)
                        .max(((rise + 600.) * high_p * 1e-9 / f64::from(high)).ceil() as u32)
                        .max(((fall + 1300.) * high_p * 1e-9 / f64::from(low)).ceil() as u32);
                    if ccr <= 4095 {
                        let c = cycle(ccr);
                        if c.fast_hz <= f64::from(target)
                            && c.high_margin_ns.is_some_and(|v| v >= 0.)
                            && c.low_margin_ns >= 0.
                            && alternative.is_none_or(|prev| c.nominal_hz > prev.nominal_hz)
                        {
                            alternative = Some(c);
                        }
                    }
                }
            }
        }
    }
    let requested = f64::from(target);
    let selected = one(
        exact.iter().filter(|p| {
            profile["pre"] == p.pre
                && profile["pll_x"] == p.multiplier
                && profile["hpre"] == p.ahb
                && profile["ppre1"] == p.apb1
                && profile["ccr"] == p.ccr
                && profile["duty"] == json!([p.high, p.low])
        }),
        "I2C profile in RCC search",
    )?;
    let mut out = json!({"trees":trees,"exact_before_pclk_note":ratio_exact,
        "incompatible_pclk":pclk_rejected,"nominal_exact":exact.len(),
        "strict_qualified_dividers":strict,
        "fast_hz":requested*hi,
        "margin_hz":requested*(1.-hi),
        "required_extra_delay_ns":1e9/requested*(1.-1./hi),
        "required_fast_scale_ppm":(1./hi-1.)*1e6,
        "lower_rate_is_repair":false});
    if detail {
        out["selected"] = shown(selected);
        out["exact"] = json!(exact);
        out["strict_rate_at_positive_corner"] = json!(requested * hi <= requested);
        out["minimum_guaranteed_extra_delay_ns"] = json!(0.);
        out["feedback_windows"] = json!(
            exact
                .iter()
                .map(|p| (p.pclk_hz, p.trise))
                .collect::<Set<_>>()
                .into_iter()
                .map(|(hz, n)| json!({
                "pclk_hz":hz,"trise":n,"max_rise_programmed_ns":1e9*f64::from(n-1)/f64::from(hz),
                "trise_count_ns":1e9*f64::from(n)/f64::from(hz)}))
                .collect::<Vec<_>>()
        );
        out["feedback_note"] = json!(
            "RM0008 pp758,782,783. Counters include tr and tf. Only a low feedback state at the TRISE check stops counting. Spike rejection and cycle jitter are not guaranteed extra delay."
        );

        out["diagnostic_lower_rate"] = alternative.as_ref().map(shown).unwrap_or(Value::Null);
        out["limits"] = json!(
            "Ideal fixed clocks, no guaranteed delay or stretching. PLL duty, jitter, TRISE feedback, actual analog filter delay and BUSY erratum not cleared."
        );
        out["conflict"] = json!({
             "if_no_guaranteed_extra_delay":["nominal_rate_at_least_target","positive_fast_corner","max_rate_at_most_target"],
             "dropping_nominal_allows_lower":alternative.is_some(),
             "zero_ppm_nominal_hz":requested,"dropping_max_allows_hz":requested*hi,
             "no_physical_rate_claim":true});
    }
    Ok(out)
}
