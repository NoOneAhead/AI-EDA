use super::*;

pub(super) struct Model<'a> {
    req: &'a Request,
    f: &'a Value,
    gm: f64,
    h: f64,
    area: [f64; 2],
    original: String,
    hz: f64,
    target: f64,
    esr: f64,
    c0: f64,
    max_uw: f64,
    ppm: f64,
    cap_range: [f64; 2],
}

pub(super) struct Rank {
    pub mpn: String,
    pub error: f64,
    pub nominal_error: f64,
    pub unchanged: bool,
    pub values: Value,
}
impl Rank {
    pub fn summary(&self) -> Value {
        json!({"mpn":self.mpn,"load_pf":self.values["nominal_pf"],"corner_pf":self.values["corner_pf"],
              "max_abs_error_pf":self.error,"reaches_target_in_range":self.values["bracket"]})
    }
}

fn series(a: f64, b: f64) -> f64 {
    a * b / (a + b)
}

impl<'a> Model<'a> {
    pub(super) fn new(
        req: &'a Request,
        mcu: &Value,
        book: &'a Book,
        c: &Circuit<'_>,
        sections: [[f64; 3]; 2],
        height: i32,
    ) -> Res<Self> {
        let p = &c.crystal.parameters;
        let limits = &c.crystal.limits;
        let hz = number(p, "frequency_hz")?;
        let h = req.test.face_um.unwrap_or(f64::from(height));
        require(
            (h - f64::from(height)).abs() <= 0.5,
            "HSE face outside 1 um rounding",
        )?;
        let esr = number(limits, "esr_max_ohm")?;
        let c0 = number(limits, "c0_max_pf")?;
        let max_uw = number(limits, "drive_max_uw")?;
        let target = number(p, "load_pf")?;
        let gm = number(mcu, "gm_min_ma_v")?;
        let [min, max] = parse::<[f64; 2]>(&mcu["hse_mhz"])?;
        let [low, high] = parse::<[f64; 2]>(&limits["ta_c"])?;
        let ppm = number(p, "tolerance_ppm")?
            + number(p, "stability_ppm")?
            + number(p, "aging_first_year_ppm")?;
        require(
            hz >= min * 1e6
                && hz <= max * 1e6
                && esr > 0.
                && c0 > 0.
                && max_uw > 0.
                && target > 0.
                && gm > 0.
                && height > 0
                && (0.0..1e6).contains(&ppm)
                && low <= req.ambient_c[0]
                && high >= req.ambient_c[1]
                && req.test.shunt_pf.is_none_or(|s| s <= c0),
            "HSE model bounds",
        )?;
        Ok(Self {
            req,
            f: &book.interfaces,
            gm,
            h,
            area: sections.map(|x| x[1]),
            original: c.caps[0].mpn.clone(),
            hz,
            target,
            esr,
            c0,
            max_uw,
            ppm,
            cap_range: parse(&mcu["hse_c_pf"])?,
        })
    }
    pub(super) fn startup(&self) -> Value {
        // DS5319 Table 22 gives min oscillator gm, not Gm_crit_max.
        let alpha =
            4. * (std::f64::consts::TAU * self.hz * (self.c0 + self.target) * 1e-12).powi(2) * 1e3;
        let gmcrit = alpha * self.esr;
        let ratio = self.gm / gmcrit;
        let threshold = &self.f["oscillator"]["required_gain_above"];
        json!({"load_pf":self.target,"gmcrit_ma_v":gmcrit,"gm_min_ma_v":self.gm,
           "gain_ratio":ratio,"threshold":threshold,"gain_ok":threshold.as_f64().is_some_and(|t|ratio>t),
           "condition":"matched equal capacitors at rated load only","mounted_startup":null})
    }
    pub(super) fn drive(&self) -> Value {
        let max = (self.max_uw / self.esr).sqrt();
        let power = self.req.test.crystal_ma_rms.map(|i| self.esr * i * i);
        json!({"esr_max_ohm":self.esr,"max_uw":self.max_uw,"at_max_esr_rms_limit_ma":max,
             "assumed_ma_rms":self.req.test.crystal_ma_rms,"corner_uw":power,
             "headroom_uw":power.map(|uw|self.max_uw-uw),"corner_ok":power.map(|p|p<=self.max_uw)})
    }
    // AN2867 eq.4, linearized crystal model. No resonator Cm estimate is
    // inferred from unrelated typical data. The ratio cancels unknown Fs.
    fn pull(&self, load: f64) -> Option<f64> {
        let cm = self.req.test.motional_ff? * 1e-3;
        let c0 = self.req.test.shunt_pf?;
        let scale = |cap| 1. + cm / (2. * (c0 + cap));
        Some((scale(load) / scale(self.target) - 1.) * 1e6)
    }
    fn load(&self, c: f64, er: f64) -> Res<f64> {
        // Re-use only the increment of the plate term. The supplied anchor
        // is an equivalent stray at the crystal, including its old plate.
        let anchor = &self.req.anchor;
        let base = self
            .area
            .map(|a| 8.854_187_812_8e-6 * er * a / anchor.dielectric_um);
        require(
            anchor.stray_pf >= series(base[0], base[1]),
            "HSE anchor below its modeled plate load",
        )?;
        let delta = base.map(|cap| cap * (anchor.dielectric_um / self.h - 1.));
        let a = c + delta[0];
        let b = c + delta[1];
        require(a > 0. && b > 0., "HSE projection outside anchor model")?;
        Ok(series(a, b) + anchor.stray_pf)
    }
    pub(super) fn rank(&self, mpn: &str, card: &Record) -> Res<Rank> {
        let p = &card.parameters;
        let l = &card.limits;
        let cap = number(p, "c_f")? * 1e12;
        let tol = number(p, "tolerance_pct")? * 0.01;
        let tcr = number(p, "tcr_ppm_per_k")? * 1e-6;
        let [cold, hot] = self.req.ambient_c;
        let [min, max] = parse::<[f64; 2]>(&l["ta_c"])?;
        let shift = tcr * (cold - 25.).abs().max((hot - 25.).abs());
        require(
            card.source.starts_with("https://")
                && p["dielectric"] == "C0G"
                && min <= cold
                && hot <= max
                && cap >= self.cap_range[0]
                && cap <= self.cap_range[1]
                && number(l, "rated_v")? >= 3.6
                && (0.0..1.).contains(&tol)
                && (0.0..1.).contains(&shift),
            "HSE capacitor applicability",
        )?;
        let lo = cap * (1. - tol) * (1. - shift);
        let hi = cap * (1. + tol) * (1. + shift);
        let [a, b] = self.req.er;
        let nominal = self.load(cap, (a + b) / 2.)?;
        let mut ymin = nominal;
        let mut ymax = nominal;
        let mut corners = vec![];
        for er in [a, b] {
            let x = self.load(lo, er)?;
            let y = self.load(hi, er)?;
            ymin = ymin.min(x);
            ymax = ymax.max(y);
            corners.push(json!({"er":er,"load_pf":[x,y]}));
        }
        let error = (ymin - self.target).abs().max((ymax - self.target).abs());
        let nominal_error = (nominal - self.target).abs();
        let unchanged = mpn == self.original;
        let pull = self.pull(ymax).zip(self.pull(ymin)).map(|(x, y)| [x, y]);
        let freq = pull.map(|[l, h]| {
            [
                self.hz * (1. + l * 1e-6) * (1. - self.ppm * 1e-6),
                self.hz * (1. + h * 1e-6) * (1. + self.ppm * 1e-6),
            ]
        });
        let values = json!({"mpn":mpn,"source":card.source,"unchanged":unchanged,
           "cap_pf":cap,"cap_corners_pf":[lo,hi],"nominal_pf":nominal,"target_pf":self.target,
           "corner_pf":[ymin,ymax],"max_abs_error_pf":error,"nominal_abs_error_pf":nominal_error,
           "bracket":ymin<=self.target && ymax>=self.target,"corners":corners,"pull_ppm":pull,
           "hypothetical_hse_hz":freq,"mounted_hz":null});
        Ok(Rank {
            mpn: mpn.to_owned(),
            error,
            nominal_error,
            unchanged,
            values,
        })
    }
    pub(super) fn timing(&self, profile: &Value) -> V {
        let t = &self.f["bus"];
        let f = |k| number(t, k);
        let setting = |k| number(profile, k);
        let [high, low] = parse::<[f64; 2]>(&profile["duty"])?;
        let ccr = setting("ccr")?;
        let hclk = self.hz / setting("pre")? * setting("pll_x")? / setting("hpre")?;
        let pclk = hclk / setting("ppre1")?;
        let freq = pclk / (ccr * (high + low));
        require(
            freq == f("fmax_hz")? && pclk <= 36e6 && pclk % 1e7 == 0.,
            "HSE clock tree",
        )?;
        let [cold, hot] = self.req.ambient_c;
        let delta = (cold - 20.).abs().max((hot - 20.).abs());
        let rmax = setting("pull_ohm")?
            * (1. + 0.01 * f("tolerance_pct")?)
            * (1. + 1e-6 * f("tcr_ppm_per_k")? * delta);
        let rise = (7f64 / 3.).ln() * rmax * self.req.bus_pf * 1e-3;
        let hypothetic_fall = self.req.test.fall_ns.unwrap_or(f("fall_max_ns")?);
        let rate = freq * (1. + self.ppm * 1e-6);
        let tmin = 1e9 * ccr / (pclk * (1. + self.ppm * 1e-6));
        let slow_allowance = low * tmin - f("low_min_ns")?;
        let high_margin = tmin * high - rise - f("high_min_ns")?;
        let low_margin = slow_allowance - hypothetic_fall;
        let rise_ok = rise <= f("rise_max_ns")? && self.req.bus_pf <= f("load_max_pf")?;
        Ok(
            json!({"pclk1_hz":pclk,"hclk_hz":hclk,"pclk2_hz":hclk,"pull_ohm":setting("pull_ohm")?,"nominal_hz":freq,"rated_load_positive_ppm":self.ppm,
            "fast_hz":rate,"frequency_headroom_hz":freq-rate,"rise_ns":rise,"rise_ok":rise_ok,
            "high_margin_ns":high_margin,"fall_ns":hypothetic_fall,"allowed_fall_ns":slow_allowance.min(f("fall_max_ns")?),
            "low_margin_ns":low_margin,"edges_ok":rise_ok && high_margin>=0. && low_margin>=0. && hypothetic_fall<=f("fall_max_ns")?,
            "ideal_rate_ok":rate<=freq,"measured_hz":null}),
        )
    }
}
