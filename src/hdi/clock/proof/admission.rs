//! Bounds apply to one complete fitted assembly. Each [min,max,error]
//! expands outward in the named unit. No typed bands means no promotion.
use std::collections::BTreeMap;
pub(super) type Evidence = BTreeMap<String, [f64; 3]>;

pub(super) struct Scope {
    pub rated_hz: [f64; 2],
    pub max_drive: f64,
    pub min_gain: f64,
    pub tick: [f64; 2],
    pub target: f64,
    pub pin_hz: [f64; 2],
    pub leak: f64,
    pub sink: f64,
    pub rise: [f64; 2],
    pub fall: [f64; 2],
    pub output_fall: f64,
    pub filter: [f64; 2],
    pub feasible: bool,
}

#[derive(Debug)]
pub(super) struct Outcome {
    pub load: Option<[f64; 2]>,
    pub frequency: Option<[f64; 2]>,
    pub gain: Option<f64>,
    pub drive: Option<bool>,
    pub service_hz: Option<f64>,
    pub missing: Vec<&'static str>,
    pub violations: Vec<&'static str>,
    pub oscillator: &'static str,
    pub bus: &'static str,
}

// TwoSum recovers the rounding residue of a binary64 addition. A
// nonzero error smaller than half an ulp must still expand the bound.
fn outward(a: f64, b: f64, upper: bool) -> f64 {
    let sum = a + b;
    let z = sum - a;
    let tail = (a - (sum - z)) + (b - z);
    if upper && tail > 0. {
        sum.next_up()
    } else if !upper && tail < 0. {
        sum.next_down()
    } else {
        sum
    }
}

fn band(e: &Evidence, k: &str) -> Option<[f64; 2]> {
    let [lo, hi, err] = *e.get(k)?;
    let x = outward(lo, -err, false);
    let y = outward(hi, err, true);
    (err >= 0. && lo <= hi && x.is_finite() && y.is_finite()).then_some([x, y])
}
fn fits(v: [f64; 2], domain: [f64; 2]) -> bool {
    domain[0] <= v[0] && v[1] <= domain[1]
}

pub(super) fn evaluate(s: &Scope, e: &Evidence) -> Outcome {
    let mut missing = vec![];
    let mut violations = vec![];
    let positive = |k| band(e, k).filter(|x| x[0] > 0.);
    let load = positive("load_pf");
    let frequency = positive("mounted_hz");
    let gain = positive("startup_gain").map(|v| v[0]);
    let drive = band(e, "drive_uw")
        .filter(|x| x[0] >= 0.)
        .map(|v| v[1] <= s.max_drive);
    if load.is_none() || !frequency.is_some_and(|v| fits(v, s.rated_hz)) {
        missing.push("mounted_load_and_frequency");
    }
    if gain.is_none() || drive.is_none() {
        missing.push("startup_and_drive");
    }
    if drive == Some(false) {
        violations.push("drive_uw");
    }
    if gain.is_some_and(|g| g <= s.min_gain) {
        violations.push("startup_gain");
    }
    let oscillator = if !violations.is_empty() {
        "FAIL"
    } else if !missing.is_empty() {
        "UNKNOWN"
    } else {
        "PASS"
    };
    let before = violations.len();
    let fits_source = |k, v| band(e, k).is_some_and(|b| fits(b, v));
    let target_ns = 1e9 / s.target;
    // Do not infer pin service from a nominal counter or an addressed slave.
    // A bound outside the synchronization model cannot be promoted either.
    if !s.feasible
        || !fits([s.target, s.target], s.pin_hz)
        || !fits_source("period_ns", [target_ns, target_ns])
    {
        missing.push("physical_400khz_service");
    }
    if !fits_source("absolute_tick_ns", s.tick) {
        missing.push("absolute_tick_error");
    }
    if !band(e, "peer_iol_ma_at_vol").is_some_and(|v| v[0] >= s.sink) {
        missing.push("remote_endpoint");
    }
    if !fits_source("all_pin_leak_ua", [-s.leak, s.leak]) {
        missing.push("external_endpoint_leakage");
    }
    if !fits_source("rise_ns", s.rise)
        || !fits_source("fall_ns", s.fall)
        || !fits_source("output_fall_ns", [s.fall[0], s.output_fall])
        || !fits_source("filter_ns", s.filter)
    {
        missing.push("actual_fall_and_filter");
    }
    if !band(e, "high_ns").is_some_and(|v| v[0] >= 600.)
        || !band(e, "low_ns").is_some_and(|v| v[0] >= 1300.)
        || !band(e, "protocol_margin_ns").is_some_and(|v| v[0] >= 0.)
    {
        missing.push("protocol_timing");
    }
    // Negative margins certified at a covered corner must survive
    // unrelated missing inputs. Domain mismatches alone stay UNKNOWN.
    for (k, lo, hi) in [
        ("rise_ns", 20., 300.),
        ("fall_ns", s.fall[0], 300.),
        ("output_fall_ns", s.fall[0], s.output_fall),
        ("high_ns", 600., f64::MAX),
        ("low_ns", 1300., f64::MAX),
        ("protocol_margin_ns", 0., f64::MAX),
        ("period_ns", target_ns, target_ns),
    ] {
        if band(e, k).is_some_and(|v| !fits(v, [lo, hi])) {
            violations.push(k);
        }
    }
    let bus = if violations.len() > before {
        "FAIL"
    } else if oscillator != "PASS" || !missing.is_empty() {
        "UNKNOWN"
    } else {
        "PASS"
    };
    Outcome {
        load,
        frequency,
        gain,
        drive,
        service_hz: (bus == "PASS").then_some(s.target),
        missing,
        violations,
        oscillator,
        bus,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn inward_rounding_cannot_certify_a_singleton_period() {
        let (s, mut e) = sample();
        let period = 2500.0_f64;
        for err in [f64::from_bits(1), 1e-14, 1e-13] {
            e.insert("period_ns".into(), [period, period, err]);
            assert_eq!(
                band(&e, "period_ns"),
                Some([period.next_down(), period.next_up()])
            );
            let row = evaluate(&s, &e);
            assert!(row.service_hz.is_none());
            assert_eq!(row.bus, "FAIL");
        }
        assert_eq!(outward(1., 0.5, true), 1.5);
        assert_eq!(outward(-1., -1e-20, false), (-1.0_f64).next_down());
    }
    fn sample() -> (Scope, Evidence) {
        let s = Scope {
            rated_hz: [990., 1010.],
            max_drive: 10.,
            min_gain: 5.,
            tick: [30., 32.],
            target: 400000.,
            pin_hz: [390000., 410000.],
            leak: 10.,
            sink: 3.,
            rise: [150., 250.],
            fall: [12., 300.],
            output_fall: 250.,
            filter: [60., 65.],
            feasible: true,
        };
        let e = [
            ("load_pf", 17.),
            ("mounted_hz", 1000.),
            ("startup_gain", 6.),
            ("drive_uw", 9.),
            ("period_ns", 2500.),
            ("absolute_tick_ns", 31.),
            ("peer_iol_ma_at_vol", 3.),
            ("all_pin_leak_ua", 9.),
            ("rise_ns", 200.),
            ("fall_ns", 100.),
            ("output_fall_ns", 90.),
            ("filter_ns", 62.),
            ("high_ns", 800.),
            ("low_ns", 1400.),
            ("protocol_margin_ns", 1.),
        ]
        .into_iter()
        .map(|(k, n)| (k.into(), [n, n, 0.]))
        .collect();
        (s, e)
    }
    #[test]
    fn covered_reference_then_remove_any_input() {
        let (s, e) = sample();
        let v = evaluate(&s, &e);
        assert_eq!(
            (v.oscillator, v.bus, v.service_hz),
            ("PASS", "PASS", Some(400000.))
        );
        assert_eq!(
            (v.gain, v.drive, v.load, v.frequency),
            (Some(6.), Some(true), Some([17.; 2]), Some([1000.; 2]))
        );
        assert!(v.missing.is_empty() && v.violations.is_empty());
        for k in e.keys() {
            let mut absent = e.clone();
            absent.remove(k);
            assert!(evaluate(&s, &absent).service_hz.is_none(), "{k}");
        }
    }
    #[test]
    fn error_precedes_scoring_and_negative_margins_survive() {
        let (mut s, mut e) = sample();
        s.pin_hz[1] = 380000.;
        assert_eq!(evaluate(&s, &e).bus, "UNKNOWN");
        e.insert("startup_gain".into(), [6., 6., 1.]);
        e.insert("drive_uw".into(), [9., 9., 2.]);
        e.insert("protocol_margin_ns".into(), [0., 1., 0.1]);
        e.remove("filter_ns");
        let v = evaluate(&s, &e);
        assert_eq!(
            (v.oscillator, v.bus, v.drive),
            ("FAIL", "FAIL", Some(false))
        );
        assert_eq!(
            v.violations,
            ["drive_uw", "startup_gain", "protocol_margin_ns"]
        );
    }
    #[test]
    fn output_fall_has_a_separate_fast_mode_lower_bound() {
        let (s, mut e) = sample();
        e.insert("output_fall_ns".into(), [s.fall[0]; 3]);
        assert_eq!(evaluate(&s, &e).violations, ["output_fall_ns"]);
        e.insert("output_fall_ns".into(), [s.fall[0], s.output_fall, 0.]);
        assert_eq!(evaluate(&s, &e).bus, "PASS");
        for v in [s.fall[0] - 0.1, s.output_fall + 0.1] {
            e.insert("output_fall_ns".into(), [v, v, 0.]);
            let result = evaluate(&s, &e);
            assert_eq!(result.violations, ["output_fall_ns"]);
            assert_eq!(result.bus, "FAIL");
        }
    }
    #[test]
    fn ordered_finite_ranges_and_no_typical_substitution() {
        let (s, mut e) = sample();
        for bad in [
            [31., 31., -1.],
            [32., 31., 0.],
            [31., f64::INFINITY, 0.],
            [31., 31., 2.],
        ] {
            e.insert("absolute_tick_ns".into(), bad);
            assert_eq!(evaluate(&s, &e).missing, ["absolute_tick_error"]);
        }
        assert_eq!(evaluate(&s, &Evidence::new()).missing.len(), 8);
    }
}
