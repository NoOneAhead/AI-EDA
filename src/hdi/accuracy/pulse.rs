//! Linear reference step response. Charge sharing projects onto two
//! positive RC modes after eliminating the copper and series resistors.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Pulse {
    source_mohm: f64,
    effective_nf: [f64; 2],
    esr_mohm: [f64; 2],
    delta_ma: f64,
    on_us: f64,
    period_us: f64,
    other_pp_mv: f64,
}
impl Pulse {
    pub(super) fn validate(&self) -> Res<()> {
        require(
            (0.0..=10000.).contains(&self.source_mohm)
                && self.esr_mohm.iter().all(|x| (0.01..=10000.).contains(x))
                && self.effective_nf.iter().all(|x| (0.001..=1e6).contains(x))
                && (0.001..=1e6).contains(&self.on_us)
                && (self.on_us + 0.001..=1e7).contains(&self.period_us)
                && (0.0..=10.).contains(&self.delta_ma)
                && (0.0..=100.).contains(&self.other_pp_mv),
            "reference pulse units, duty or range",
        )
    }
    pub(super) fn screen(&self, ports: &Value, limit_mv: f64) -> V {
        self.validate()?;
        let z: [[f64; 3]; 3] = parse(&ports["ohm"])?;
        let c = self.effective_nf.map(|x| (x * 1e-9).sqrt());
        let r = |i: usize, j: usize| self.source_mohm * 1e-3 + 0.5 * (z[i][j] + z[j][i]);
        let a = c[0].powi(2) * (r(1, 1) + self.esr_mohm[0] * 1e-3);
        let b = c[0] * c[1] * r(1, 2);
        let d = c[1].powi(2) * (r(2, 2) + self.esr_mohm[1] * 1e-3);
        let det = a * d - b * b;
        let slow = 0.5 * (a + d + (a - d).hypot(2. * b));
        require(det > 0. && slow > 0., "passive RC matrix")?;
        let (s, t) = (0.5 * (2. * b).atan2(a - d)).sin_cos();
        let u = c[0] * r(1, 0);
        let v = c[1] * r(2, 0);
        let mut instant = r(0, 0);
        let mut low = 0.;
        let mut high = 0.;
        let mut modes = vec![];
        for (tau, g) in [(slow, u * t + v * s), (det / slow, v * t - u * s)] {
            let k = g * g / tau;
            instant -= k;
            let peak =
                k * (-self.on_us * 1e-6 / tau).exp_m1() / (-self.period_us * 1e-6 / tau).exp_m1();
            low += peak * (-(self.period_us - self.on_us) * 1e-6 / tau).exp();
            high += peak;
            modes.push(json!({"tau_us":tau*1e6,"residue_ohm":k}));
        }
        require(
            instant >= -1e-10 && high >= low && high.is_finite(),
            "nonpassive port response",
        )?;
        let resistance = high + instant - low;
        require(resistance > 0., "pulse transimpedance")?;
        let pp = resistance * self.delta_ma;
        let margin = limit_mv - self.other_pp_mv - pp;
        Ok(
            json!({"level":2,"modes":modes,"instant_ohm":instant,"dc_ohm":r(0,0),
         "before_rise_mv":low*self.delta_ma,"end_on_mv":(high+instant)*self.delta_ma,
         "ripple_mv_pp":pp,"total_pp_mv":pp+self.other_pp_mv,"margin_mv":margin,
         "remaining_for_step_ma":(limit_mv-self.other_pp_mv).max(0.)/resistance,
         "within_pp_assumption":margin>=0.,"guaranteed":false,
         "scope":"Periodic incremental unipolar current at ADC reference. Fixed DC copper temperature; Thevenin source at OUT, equal ground injection. Effective C and ESR are input assumptions. No sense-loop dynamics, ESL, drift, self-heating or switching model. Does not establish ripple or mean shift on hardware."}),
        )
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn common_resistance_and_parallel_equal_capacitors() {
        // 1 ohm and two identical 2 ohm/1 uF branches reduce to
        // 1 ohm series ESR, 2 uF. Step jumps to 0.5 mV/mA.
        let mut p = Pulse {
            source_mohm: 1000.,
            effective_nf: [1000.; 2],
            esr_mohm: [2000.; 2],
            delta_ma: 1.,
            on_us: 2.,
            period_us: 4.,
            other_pp_mv: 0.,
        };
        let m = json!({"ohm":[[0,0,0],[0,0,0],[0,0,0]]});
        let v = p.screen(&m, 1.).unwrap();
        let expected = 0.5 + 0.5 * (0.25f64).tanh();
        assert!((number(&v, "ripple_mv_pp").unwrap() - expected).abs() < 1e-12);
        assert_eq!(v["within_pp_assumption"], true);
        p.delta_ma = 2.;
        assert_eq!(p.screen(&m, 1.).unwrap()["within_pp_assumption"], false);
        p.on_us = 4.;
        assert!(p.validate().is_err());
    }
}
