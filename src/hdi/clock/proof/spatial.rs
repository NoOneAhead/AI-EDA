//! Revalidate the installed register image against a reviewed two-line
//! envelope. No CLI pressure, alternative assignment or addressed-role credit.
use super::admission::{Evidence, Scope, band};

#[derive(Clone, Copy)]
pub(super) struct Context {
    pub rail: [f64; 2],
    pub total_pf: f64,
    pub regs: [u32; 6], // DNF, PRESC, SCLH, SCLL, SDADEL, SCLDEL
    pub kernel_hz: u32,
    pub analog_filter: bool,
}

#[derive(Debug, PartialEq)]
pub(super) enum Check {
    Missing,
    Replayed { contains_target: bool },
}

fn within([x, y]: [f64; 2], lo: f64, hi: f64) -> bool {
    x >= lo && y <= hi && x <= y
}

struct Line {
    rise: [f64; 2],
    fall: [f64; 2],
    output: [f64; 2],
    wide: f64,
    wide_fall: f64,
    onset: f64,
    ready: f64,
}

fn line(e: &Evidence, name: &str) -> Option<Line> {
    let get = |k: &str| band(e, &format!("{name}_{k}")).filter(|v| v[0] >= 0.);
    let x = Line {
        rise: get("rise_ns")?,
        fall: get("fall_ns")?,
        output: get("output_fall_ns")?,
        wide: get("wide_ns")?[1],
        wide_fall: get("wide_fall_ns")?[1],
        onset: get("release_ns")?[0],
        ready: get("release_to_high_ns")?[1],
    };
    (get("recross_margin_ns")?[0] > 0.
        && x.wide >= x.rise[1]
        && x.wide_fall >= x.fall[1]
        && x.ready >= x.rise[1].max(get("release_ns")?[1]))
    .then_some(x)
}

// Every duration in the threshold comparisons is rounded against admission.
fn replay(s: &Scope, e: &Evidence, c: Context) -> Option<([f64; 2], bool)> {
    let [d, p0, h0, l0, sd, sc] = c.regs;
    if c.kernel_hz != 32_000_000
        || c.analog_filter
        || s.target != 400_000.
        || !(1..=15).contains(&d)
        || p0 > 15
        || h0 > 255
        || l0 > 255
        || sd > 15
        || sc > 15
        || c.total_pf != 120.
        || band(e, "bus_pf")? != [c.total_pf; 2]
    {
        return None;
    }
    for k in ["controller_vdd_v", "scl_pull_v", "sda_pull_v", "peer_vdd_v"] {
        if !within(band(e, k)?, c.rail[0], c.rail[1]) {
            return None;
        }
    }
    for k in ["logic_low_margin_v", "logic_high_margin_v"] {
        if band(e, k)?[0] < 0. {
            return None;
        }
    }
    let aggregate = |k: &str, lo, hi| band(e, k).filter(|&v| within(v, lo, hi));
    let rise = aggregate("rise_ns", 20., 300.)?;
    let fall = aggregate("fall_ns", s.fall[0], s.fall[1])?;
    let output = aggregate("output_fall_ns", s.fall[0], s.output_fall)?;
    let [a, b] = aggregate("absolute_tick_ns", s.tick[0], s.tick[1])?;
    let filter = aggregate("filter_ns", s.filter[0], s.filter[1])?;
    let clock = line(e, "scl")?;
    let data = line(e, "sda")?;
    for x in [&clock, &data] {
        if !within(x.rise, rise[0], rise[1])
            || !within(x.fall, fall[0], fall[1])
            || !within(x.output, output[0], output[1])
        {
            return None;
        }
    }
    let p = p0 + 1;
    let h = (h0 + 1) * p;
    let l = (l0 + 1) * p;
    let n = h + l + 2 * (d + 2);
    let setup = (sc + 1) * p;
    let hold = sd * p;
    let first = |k: u32| (a * f64::from(k)).next_down();
    let last = |k: u32| (b * f64::from(k)).next_up();
    let fall_guard = 300_f64.max(data.wide_fall).max(clock.wide_fall);
    let slew = fall_guard.max(data.wide).max(clock.rise[1]);
    let latency = last(hold + d + 4);
    if n != 80
        || l <= hold + setup
        || a <= 0.
        || b > 100.
        || last(d + 4) >= 1300.
        || filter[0] < 50.
        || first(d) < 50.
        || filter[0] < first(d)
        || filter[1] > last(d)
        || first(hold + d + 3) < fall_guard
        || (latency + slew).next_up() > 900.
        || (first(setup) - 100.).next_down() < slew
        || first(h) < 600.
        || first(l) < 1300.
        || (first(h + d + 2) - 600.).next_down() < clock.wide
        || (first(l + d + 2) - 1300.).next_down() < clock.wide_fall
        || (first(n) + clock.onset).next_down() < 2500.
        || (latency + data.ready).next_up() > 900.
        || ((latency + 260.).next_up() + data.wide.max(data.output[1])).next_up() > 900.
    {
        return None;
    }
    // Report coverage only. A compatible point is never a service guarantee.
    // Tighten the legacy service gate with the physical SCL interval.
    let lo = ((first(n) + clock.rise[0]).next_down() + clock.fall[0]).next_down();
    let hi = ((last(n + 2) + clock.rise[1]).next_up() + clock.fall[1]).next_up();
    Some((rise, lo <= 2500. && hi >= 2500.))
}

pub(super) fn apply(s: &mut Scope, e: &Evidence, c: Context) -> Check {
    if let Some((rise, contains_target)) = replay(s, e, c) {
        // The old lumped screen still drives the historical report. Only
        // the range check on reviewed transitions uses the new envelope.
        s.rise = rise;
        s.feasible &= contains_target;
        Check::Replayed { contains_target }
    } else {
        s.feasible = false;
        Check::Missing
    }
}

pub(super) fn violations(s: &Scope, e: &Evidence) -> Vec<&'static str> {
    let mut bad = Vec::new();
    for (key, lo, hi) in [
        ("logic_low_margin_v", 0., f64::MAX),
        ("logic_high_margin_v", 0., f64::MAX),
        ("scl_rise_ns", 20., 300.),
        ("scl_fall_ns", s.fall[0], 300.),
        ("scl_output_fall_ns", s.fall[0], s.output_fall),
        ("scl_recross_margin_ns", 0., f64::MAX),
        ("sda_rise_ns", 20., 300.),
        ("sda_fall_ns", s.fall[0], 300.),
        ("sda_output_fall_ns", s.fall[0], s.output_fall),
        ("sda_recross_margin_ns", 0., f64::MAX),
    ] {
        if band(e, key).is_some_and(|v| !within(v, lo, hi)) {
            bad.push(key);
        }
    }
    bad
}

#[cfg(test)]
mod tests {
    use super::super::admission::evaluate;
    use super::*;

    fn sample() -> (Context, Scope, Evidence) {
        let c = Context {
            rail: [3.201, 3.399],
            total_pf: 120.,
            regs: [2, 0, 23, 47, 6, 13],
            kernel_hz: 32_000_000,
            analog_filter: false,
        };
        let s = Scope {
            pvt: None,
            rated_hz: [7_999_560., 8_000_440.],
            max_drive: 100.,
            min_gain: 5.,
            tick: [31.24, 31.26],
            target: 400_000.,
            pin_hz: [320000., 377000.],
            leak: 10.,
            sink: 3.,
            rise: [155., 220.],
            fall: [12.36, 300.],
            output_fall: 250.,
            filter: [62.48, 62.52],
            feasible: true,
        };
        let mut e = Evidence::new();
        for (k, a, b) in [
            ("bus_pf", 120., 120.),
            ("absolute_tick_ns", 31.25, 31.25),
            ("filter_ns", 62.5, 62.5),
            ("rise_ns", 149., 227.),
            ("fall_ns", 32., 300.),
            ("output_fall_ns", 32., 250.),
            ("controller_vdd_v", 3.21, 3.38),
            ("scl_pull_v", 3.21, 3.38),
            ("sda_pull_v", 3.21, 3.38),
            ("peer_vdd_v", 3.21, 3.38),
            ("logic_low_margin_v", 0.1, 0.2),
            ("logic_high_margin_v", 0.1, 0.2),
        ] {
            e.insert(k.into(), [a, b, 0.]);
        }
        for p in ["scl", "sda"] {
            for (k, a, b) in [
                ("rise_ns", 149., 227.),
                ("fall_ns", 32., 300.),
                ("output_fall_ns", 32., 250.),
                ("wide_ns", 149., 229.),
                ("wide_fall_ns", 32., 300.),
                ("release_ns", 35., 90.),
                ("release_to_high_ns", 250., 307.),
                ("recross_margin_ns", 1., 2.),
            ] {
                e.insert(format!("{p}_{k}"), [a, b, 0.]);
            }
        }
        (c, s, e)
    }

    #[test]
    fn independent_failures_survive_other_missing_edges() {
        let (_, s, mut e) = sample();
        e.remove("scl_release_ns");
        e.insert("sda_output_fall_ns".into(), [30., 250., 1e-30]);
        e.insert("logic_high_margin_v".into(), [-0.1, 0.2, 0.]);
        assert_eq!(
            violations(&s, &e),
            ["logic_high_margin_v", "sda_output_fall_ns"]
        );
    }

    #[test]
    fn wider_fit_replays_edges_but_does_not_claim_service() {
        let (c, mut s, e) = sample();
        assert_eq!(
            apply(&mut s, &e, c),
            Check::Replayed {
                contains_target: false
            }
        );
        assert_eq!(s.rise, [149., 227.]);
        let out = evaluate(&s, &e);
        assert!(!out.missing.contains(&"actual_fall_and_filter"));
        assert!(out.missing.contains(&"physical_400khz_service"));
        assert!(out.service_hz.is_none());
    }

    #[test]
    fn incomplete_or_unsafe_is_not_a_rise_waiver() {
        let (_, _, sample_e) = sample();
        for key in sample_e.keys() {
            let (c, mut s, mut e) = sample();
            e.remove(key);
            assert_eq!(apply(&mut s, &e, c), Check::Missing, "{key}");
            assert_eq!(s.rise, [155., 220.]);
            assert!(!s.feasible);
        }
        for (key, v) in [
            ("scl_wide_ns", [149., 280., 0.]),
            ("sda_wide_ns", [149., 272., 0.]),
            ("scl_wide_fall_ns", [32., 325., 0.]),
            ("sda_release_to_high_ns", [250., 550., 0.]),
            ("scl_release_ns", [0., 90., 0.]),
            ("scl_rise_ns", [148., 226., 0.]),
            ("sda_recross_margin_ns", [0., 2., 0.]),
            ("peer_vdd_v", [3.201, 3.399, 1e-30]),
            ("scl_pull_v", [3.2, 3.3, 0.]),
            ("filter_ns", [62.49, 62.5, 0.]),
            ("scl_output_fall_ns", [32., 250., 1e-31]),
            ("bus_pf", [120., 120., 1e-30]),
        ] {
            let (c, mut s, mut e) = sample();
            e.insert(key.into(), v);
            assert_eq!(apply(&mut s, &e, c), Check::Missing, "{key}");
        }
        for regs in [
            [0, 0, 23, 47, 6, 13],
            [2, 0, 24, 46, 6, 13],
            [2, 0, 23, 47, 6, 11],
            [2, 0, 23, 47, 4, 13],
            [2, 0, 23, 48, 6, 13],
        ] {
            let (mut c, mut s, e) = sample();
            c.regs = regs;
            assert_eq!(apply(&mut s, &e, c), Check::Missing, "{regs:?}");
        }
    }
}
