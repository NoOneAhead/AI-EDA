//! One reviewed PVT box applies to one exact installed binding. The CL used to
//! define a crystal part is a *point*. It confers no off-point tolerance.
//! Output enclosures expand, but uncertainty in an applicability limit must
//! shrink its usable interval. A missing limit never means "unbounded".
use super::admission::{Evidence, band, outward};

#[derive(Clone, Copy, Debug)]
pub(super) struct Domain {
    pub ambient: [f64; 2],
    pub rail: [f64; 2],
    pub ta: [f64; 2],
    pub reference_load: f64,
    pub max_esr: f64,
    pub max_c0: f64,
    /// Reference-condition component selection range on *each* leg.
    /// This is not a claim about effective capacitance at the oscillator pins.
    pub shunt: [f64; 2],
}

fn ordered([a, b]: [f64; 2]) -> bool {
    a.is_finite() && b.is_finite() && a <= b
}

fn contains(domain: [f64; 2], observed: [f64; 2]) -> bool {
    ordered(domain) && ordered(observed) && domain[0] <= observed[0] && observed[1] <= domain[1]
}

fn inner(e: &Evidence, name: &str) -> Option<[f64; 2]> {
    let [lo, hi, err] = *e.get(name)?;
    band(e, name)?; // Reject malformed, overflowing or reversed intervals.
    let v = [outward(lo, err, true), outward(hi, -err, false)];
    ordered(v).then_some(v)
}

fn covers(e: &Evidence, name: &str, v: [f64; 2]) -> bool {
    inner(e, name)
        .is_some_and(|domain| (name == "pvt_ambient_c" || domain[0] >= 0.) && contains(domain, v))
}

fn context(e: &Evidence, d: Domain) -> bool {
    // For C0 and ESR cover every nonnegative value up to the published upper limit.
    contains(d.ta, d.ambient)
        && d.rail[0] > 0.
        && d.shunt[0] > 0.
        && [d.reference_load, d.max_esr, d.max_c0]
            .into_iter()
            .all(|x| x.is_finite() && x > 0.)
        && e.get("rated_load_pf") == Some(&[d.reference_load, d.reference_load, 0.])
        && covers(e, "pvt_ambient_c", d.ambient)
        && covers(e, "pvt_rail_v", d.rail)
        && covers(e, "pvt_input_shunt_pf", d.shunt)
        && covers(e, "pvt_output_shunt_pf", d.shunt)
        && covers(e, "pvt_esr_ohm", [0., d.max_esr])
        && covers(e, "pvt_c0_pf", [0., d.max_c0])
}

/// Returns whether a positive drive verdict is admissible. A negative
/// verdict is retained in admission even when other inputs are missing.
pub(super) fn check(e: &Evidence, domain: Option<Domain>, missing: &mut Vec<&'static str>) -> bool {
    if e.is_empty() {
        return false;
    }
    let common = domain.is_some_and(|d| context(e, d));
    if !common {
        missing.push("oscillator_pvt_context");
    }
    let load = band(e, "load_pf").filter(|v| v[0] > 0.);
    let hz = band(e, "mounted_hz").filter(|v| v[0] > 0.);
    let load_ok = |key| load.is_some_and(|v| covers(e, key, v));
    let hz_ok = |key| hz.is_some_and(|v| covers(e, key, v));
    let frequency = load_ok("frequency_load_pf") && hz.is_some();
    let startup = load_ok("startup_load_pf") && hz_ok("startup_hz");
    let drive = load_ok("drive_load_pf")
        && hz_ok("drive_hz")
        && band(e, "drive_uw").is_some_and(|v| v[0] >= 0. && v[1] > 0.);
    if !frequency {
        missing.push("frequency_load_domain");
    }
    if !startup {
        missing.push("startup_load_frequency_domain");
    }
    if !drive {
        missing.push("drive_load_frequency_domain");
    }
    common && frequency && drive
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_validity_endpoint_never_expands_with_its_uncertainty() {
        let mut e = Evidence::new();
        for err in [f64::from_bits(1), 1e-30] {
            e.insert("u".into(), [16., 18., err]);
            assert_eq!(
                inner(&e, "u"),
                Some([16.0_f64.next_up(), 18.0_f64.next_down()])
            );
            assert!(!covers(&e, "u", [16., 18.]));
            e.insert("u".into(), [18., 18., err]);
            assert_eq!(inner(&e, "u"), None);
        }
        e.insert("u".into(), [-1., 1., 0.5]);
        assert!(!covers(&e, "u", [-0.5, 0.5]));
        e.insert("pvt_ambient_c".into(), [-1., 1., 0.5]);
        assert!(covers(&e, "pvt_ambient_c", [-0.5, 0.5]));
        for v in [
            [1., 0., 0.],
            [1., 2., -1.],
            [1., 2., 1.],
            [1., f64::INFINITY, 0.],
        ] {
            e.insert("u".into(), v);
            assert_eq!(inner(&e, "u"), None);
        }
    }
}
