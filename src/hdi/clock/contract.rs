//! Keep RC rise-time feasibility, nominal clock generation and the
//! strict Fast-mode frequency envelope as three different questions.
use super::*;
mod divider;
mod network;
mod synchronized;

#[derive(Deserialize)]
struct Limits {
    rail_v: [f64; 2],
    per_pin_ua: f64,
    mc_iol_ma: f64,
    peer_iol_ma: f64,
    vol_v: f64,
    output_fall_max_ns: f64,
    hse_hz: u32,
    bus_hz: u32,
    max_hclk_mhz: f64,
    max_apb1_mhz: f64,
    max_apb2_mhz: f64,
    pll_in_mhz: [f64; 2],
    pll_out_mhz: [f64; 2],
    crystals: Vec<String>,
}

pub(super) struct Screen<'a> {
    pub req: &'a Request,
    pub b: &'a Board,
    pub runs: &'a [Run],
    pub c: &'a Circuit<'a>,
    pub book: &'a Book,
    pub lib: &'a Value,
    pub trials: &'a [model::Rank],
}

fn ppm(r: &Record) -> Res<f64> {
    let f = |k| number(&r.parameters, k);
    let d = f("tolerance_ppm")? + f("stability_ppm")? + f("aging_first_year_ppm")?;
    require((0.0..1e6).contains(&d), "crystal spread")?;
    Ok(d)
}
fn pull_requirement(load: f64, target: f64, c0: f64, ppm: f64) -> Option<f64> {
    // Invert AN2867 eq.4 at the fast corner. This asks what Cm WOULD
    // be needed. No unmeasured Cm is treated as part of the BOM.
    let d = ppm * 1e-6;
    let denom = (c0 + target).recip() - (1. + d) / (c0 + load);
    (denom > 0.).then(|| 2e3 * d / denom)
}

impl Screen<'_> {
    fn variant(&self, base: &Value, mpn: &str) -> V {
        let current = self.c.resonator;
        let mut next = base.clone();
        let parts = next["board"]["parts"].as_array_mut().ok_or("E_HSE parts")?;
        let y = parts
            .iter_mut()
            .find(|p| p["id"] == current.id)
            .ok_or("E_HSE resonator")?;
        y["mpn"] = json!(mpn);
        y["package"]["source"]["ref"] = json!(self.book.get(mpn)?.source);
        next["schematic"]["bom"][&current.id] = json!(mpn);
        let alt = Board::compile(parse(&next["board"])?, self.lib)?;
        require(
            alt.verify(self.runs)?.is_empty(),
            "HSE crystal alternative open",
        )?;
        fabrication::terminals(&next["schematic"], &alt)?;
        let rebound = circuit(&alt, self.book)?;
        require(
            rebound.resonator.mpn == mpn && rebound.nets == self.c.nets,
            "HSE replacement nets",
        )?;
        next["key"] = json!(alt.key);
        Ok(next)
    }

    fn pull_sweep(&self, xtal: &Record, ppm: f64, upper_hz: u32) -> V {
        let c0 = number(&xtal.limits, "c0_max_pf")?;
        let load = number(&xtal.parameters, "load_pf")?;
        let mut rows = Vec::new();
        for row in self.trials {
            let [lo, _]: [f64; 2] = parse(&row.values["corner_pf"])?;
            let cm = pull_requirement(lo, load, c0, ppm);
            let shifted = if row.values["pull_ppm"].is_null() {
                None
            } else {
                let [_, fast]: [f64; 2] = parse(&row.values["pull_ppm"])?;
                Some(f64::from(upper_hz) * (1. + ppm * 1e-6) * (1. + fast * 1e-6))
            };
            rows.push(json!({"mpn":row.mpn,"min_modeled_load_pf":lo,"required_cm_ff_at_c0max":cm,
                "hypothetical_fast_scl_hz":shifted,"would_bound_fast_rate":shifted.map(|f|f<=f64::from(upper_hz))}));
        }
        Ok(
            json!({"sweep":rows,"c0_max_pf":c0,"cm_min_from_vendor":null,
             "approved":false,"scope":"Eq.4 first-order sensitivity only. Deliberate overloading invalidates a rated-load gain or frequency claim. Null threshold means no positive Cm can supply the offset under the stated assumptions."}),
        )
    }

    fn pins(&self) -> Res<()> {
        let f = &self.book.interfaces;
        let u = part(self.b, text(&f["controller"], "mpn")?)?;
        let [scl, sda]: [String; 2] = parse(&self.c.i2c["pins"])?;
        let timed = f.get("synchronized").is_some();
        let names = match (scl.as_str(), sda.as_str()) {
            ("42", "43") => ["PB6", "PB7"],
            ("45", "46") => ["PB8", "PB9"],
            ("21", "22") => ["PB10", "PB11"],
            ("26", "27") if timed => ["PB13", "PB14"],
            _ => return Err("E_HSE unverified bus pins".into()),
        };
        let pkg = u.package.as_ref().ok_or("E_HSE missing controller")?;
        for (n, name) in [
            ("5", if timed { "PF0" } else { "PD0" }),
            ("6", if timed { "PF1" } else { "PD1" }),
            ("24", "VDD_1"),
            (&scl, names[0]),
            (&sda, names[1]),
        ] {
            require(
                pkg.sites.iter().any(|s| s.0 == n && s.1 == name),
                "HSE/I2C controller pin",
            )?;
        }
        Ok(())
    }

    pub(super) fn assess(&self, base: &Value) -> V {
        self.pins()?;
        let cfg = &self.book.interfaces["contract"];
        let k: Limits = parse(cfg)?;
        require(
            k.bus_hz == 400000 && k.hse_hz == 8_000_000,
            "clock contract frequency",
        )?;
        let bus = network::check(self, &k)?;
        let mut options = Vec::new();
        let parent = self.c.resonator;
        for sku in &k.crystals {
            let card = self.book.get(sku)?;
            let [lo, hi]: [f64; 2] = parse(&card.limits["ta_c"])?;
            require(
                matches_land(parent, sku, self.book, self.c.mask50)?
                    && card.parameters["frequency_hz"] == k.hse_hz
                    && card.parameters["load_pf"] == self.c.crystal.parameters["load_pf"]
                    && card.limits == self.c.crystal.limits
                    && lo <= self.req.ambient_c[0]
                    && hi >= self.req.ambient_c[1],
                "clock crystal scope",
            )?;
            options.push((ppm(card)?, sku));
        }
        options.sort_by(|(x, m), (y, n)| {
            x.total_cmp(y)
                .then_with(|| (*m != &parent.mpn).cmp(&(*n != &parent.mpn)))
                .then_with(|| m.cmp(n))
        });
        let &(best, selected) = options.first().ok_or("E_HSE empty crystals")?;
        let candidate = self.variant(base, selected)?;
        let timed = self.book.interfaces.get("synchronized").is_some();
        let clocks = if timed {
            synchronized::search(&bus, &k, best, self.req.detail)?
        } else {
            divider::search(
                &k,
                best,
                bus.rise,
                bus.fall,
                self.c.profile,
                self.req.detail,
            )?
        };
        let mut summary = json!({"crystal":selected,"positive_ppm":best,"rise_ns":bus.rise,
            "rise_result":bus.value["status"],"nominal_trees":clocks["nominal_exact"],
            "strict_matches":clocks["strict_qualified_dividers"],"max_rate_headroom_hz":clocks["margin_hz"],
            "scope":"conditional fixed ratios","qualification":false});
        if timed {
            let current = ppm(self.c.crystal)?;
            let installed = if current == best {
                None
            } else {
                Some(synchronized::search(&bus, &k, current, false)?)
            };
            summary["installed_bus"] = synchronized::installed(
                installed.as_ref().unwrap_or(&clocks),
                self.c.profile,
                &bus,
                current,
            )?;
            summary["scope"] = clocks["scope"].clone();
            summary["clock_tree"] = clocks.clone();
        }
        if self.req.detail {
            summary["candidate"] = candidate;
            summary["limits"] = cfg.clone();
            summary["limits"]["nominal_pullup"] = self.c.profile["pull_ohm"].clone();
            summary["electrical"] = bus.value;
            summary["clock_tree"] = clocks;
            if timed {
                summary["crystals"] = json!(
                    options
                        .iter()
                        .map(|(span, name)| json!({"mpn":name,
                    "unchanged":parent.mpn==**name,"positive_ppm":span,
                    "fast_hse_hz":f64::from(k.hse_hz)*(1.+span*1e-6)}))
                        .collect::<Vec<_>>()
                );
                summary["not_verified"] = json!([
                    "mounted_load_and_frequency",
                    "startup_and_drive",
                    "physical_400khz_service",
                    "absolute_tick_error",
                    "remote_endpoint",
                    "external_endpoint_leakage",
                    "actual_fall_and_filter",
                    "protocol_timing",
                    "hardware"
                ]);
                return Ok(summary);
            }
            summary["crystals"] = json!(
                options
                    .iter()
                    .map(|(span, name)| json!({"mpn":name,
                "unchanged":parent.mpn==**name,"positive_ppm":span,
                "fast_hz":f64::from(k.bus_hz)*(1.+span*1e-6)}))
                    .collect::<Vec<_>>()
            );
            summary["bias_constraints"] =
                self.pull_sweep(self.book.get(selected)?, best, k.bus_hz)?;
            summary["not_verified"] = json!([
                "mounted_load_and_frequency",
                "startup_and_drive",
                "BUSY_after_powerup_or_ESD",
                "external_endpoint_leakage",
                "actual_fall_and_filter",
                "protocol_timing",
                "hardware"
            ]);
        }
        Ok(summary)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn compensation_requires_positive_load_difference() {
        assert_eq!(pull_requirement(18., 18., 7., 55.), None);
        let threshold = pull_requirement(22., 18., 7., 55.).unwrap() * 1e-3;
        let ratio = (1. + threshold / (2. * 29.)) / (1. + threshold / (2. * 25.));
        assert!((ratio * 1.000055 - 1.).abs() < 1e-13);
    }
}
