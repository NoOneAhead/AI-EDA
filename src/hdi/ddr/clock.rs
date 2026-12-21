//! Screen registered OSC0 order codes at the specified PLL ratio. The
//! processor input window, controller ceiling and memory bin are independent.
use super::*;

// The base book is a shared donor for unrelated power and interface boards.
// Keep programmable order options local to the controller and digest them independently.
pub(super) fn orders(b: &mut Book) -> Res<()> {
    let (mut extra, _) = Book::section("ddr", "oscillators", "DdrReferenceOptions/1")?;
    let cfg = extra.interfaces["clock"].take();
    let choices: Vec<String> = parse(&cfg["project_candidates"])?;
    let original = text(&b.interfaces["clock"], "mpn")?;
    require(
        text(&cfg, "mpn")? == original
            && choices.first().is_some_and(|x| x == original)
            && choices.len() == extra.parts.len() + 1
            && choices[1..].iter().collect::<Set<_>>() == extra.parts.keys().collect(),
        "reference clock catalog",
    )?;
    for (mpn, item) in extra.parts {
        require(b.parts.insert(mpn, item).is_none(), "duplicate clock order")?;
    }
    b.interfaces["clock"] = cfg;
    Ok(())
}

pub(super) struct Clock {
    pub reference: f64,
    pub target: f64,
    pub slow: f64,
    pub fast: f64,
    pub memory_ok: bool,
}

impl Clock {
    pub fn read(b: &Book, mpn: &str) -> Res<Self> {
        let x = b.get(mpn)?;
        let api = &b.interfaces;
        let cfg = &api["clock"];
        let reference = number(cfg, "reference_hz")?;
        let budget = number(cfg, "reference_tolerance_ppm")?;
        let hz = number(&x.parameters, "frequency_hz")?;
        let ppm = number(&x.parameters, "stability_ppm")?;
        // The allowed input error includes the offset of the programmed
        // center, not just the oscillator's advertised stability.
        require(
            reference == 24e6
                && budget > 0.
                && budget <= 50.
                && ppm > 0.
                && ppm <= budget
                && hz * (1e6 - ppm) >= reference * (1e6 - budget)
                && hz * (1e6 + ppm) <= reference * (1e6 + budget)
                && number(&x.parameters, "supply_v")? == 1.8
                && number(&x.limits, "rise_fall_20_80_max_ns")? <= 5.,
            "OSC0 source outside reference limits",
        )?;
        let target = number(&api["mpu"]["limits"], "ddr_clock_hz")?;
        let center = target * hz / reference;
        let slow = center * (1. - ppm * 1e-6);
        let fast = center * (1. + ppm * 1e-6);
        let [lo, hi] = parse::<[f64; 2]>(&api["ddr"]["limits"]["tck_cl6_cwl5_ns"])?;
        let memory_ok = 1e9 / fast >= lo && 1e9 / slow < hi;
        Ok(Self {
            reference,
            target,
            slow,
            fast,
            memory_ok,
        })
    }

    pub fn selected(b: &Book) -> Res<Self> {
        Self::read(b, text(&b.interfaces["clock"], "mpn")?)
    }
}

pub(super) fn select(b: &mut Book) -> Res<()> {
    let cfg = &b.interfaces["clock"];
    let original = b.get(text(cfg, "mpn")?)?;
    let candidates: Vec<String> = parse(&cfg["project_candidates"])?;
    for mpn in candidates {
        let x = b.get(&mpn)?;
        require(
            x.functions == original.functions
                && x.pads_um == original.pads_um
                && x.limits == original.limits,
            "incompatible reference oscillator",
        )?;
        let clock = Clock::read(b, &mpn)?;
        if clock.fast <= clock.target && clock.memory_ok {
            b.interfaces["clock"]["mpn"] = json!(mpn);
            break;
        }
    }
    // If no order covers both ends, preserve the default and its violations.
    Ok(())
}
