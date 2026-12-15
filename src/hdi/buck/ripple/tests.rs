use super::*;

#[test]
fn triangular_fundamental_and_sampling_bound() {
    let f = 0.5e6;
    let c = 40e-6;
    let [pp, bound, n] = wave::spectrum(0.5, 1., f, [c, 0., 0.], f, 2048).unwrap();
    let analytic = 8. / (std::f64::consts::PI.powi(2) * TAU * f * c);
    assert_eq!(n, 1.);
    assert!((pp - analytic).abs() <= bound);
    let [full, _, terms] = wave::spectrum(0.5, 1., f, [c, 0., 0.], 20e6, 2048).unwrap();
    let ideal = 1. / (8. * f * c);
    assert_eq!(terms, 40.);
    assert!((full - ideal).abs() / ideal < 0.0001);
    let a = wave::spectrum(0.319, 1., f, [c, 0.003, 0.8e-9], 20e6, 1024).unwrap();
    let b = wave::spectrum(0.319, 1., f, [c, 0.003, 0.8e-9], 20e6, 16384).unwrap();
    assert!(b[0] >= a[0] - 1e-13 && b[0] <= a[0] + a[1]);
}

#[test]
fn reject_unjustified_profiles() {
    let mut q = json!({"loss_profiles":profiles(&json!({})).unwrap()});
    let row = q["loss_profiles"][0].clone();
    assert!(profiles(&q).is_ok());
    q["loss_profiles"][1] = row.clone();
    assert!(profiles(&q).is_err());
    for (key, value) in [
        ("dc_bias_fraction", json!(1.2)),
        ("inductance_fraction", json!(0.)),
        ("control_w", json!(-1.)),
        ("name", json!("")),
        ("cap_esr_ohm", json!(0.)),
        ("unknown", json!(10)),
    ] {
        q["loss_profiles"] = json!([row]);
        q["loss_profiles"][0][key] = value;
        assert!(profiles(&q).is_err(), "{key}");
    }
    for bw in [1., 1e9] {
        assert!(wave::spectrum(0.4, 1., 0.5e6, [0.1, 0., 0.], bw, 2048).is_err());
    }
}

#[test]
fn signed_kelvin_shift_and_measurement_polarity() {
    let ic = json!({"feedback_v":[0.6,0.6],"fb_bias_max_na":1.});
    let upper = json!({"r_ohm":90000.,"tolerance":0.,"tcr_ppm_per_k":0.,"reference_c":20.});
    let lower = json!({"r_ohm":10000.,"tolerance":0.,"tcr_ppm_per_k":0.,"reference_c":20.});
    let c = Channel {
        id: "A",
        v: 6.,
        rated: 1.,
        ic: &ic,
        coil: &Value::Null,
        top: &upper,
        bottom: &lower,
        caps: vec![],
        input: vec![],
    };
    let d = Drop {
        output_v: 0.02,
        ground_v: 0.01,
        sense_v: 0.005,
        fb_return_v: 0.002,
        ..Drop::default()
    };
    let z = divider(&c, d, [0., 75.]).unwrap();
    let middle = 6. - 0.02 - 0.01 + 0.005 - 0.002 * 9.;
    assert!((z[0] - middle + 90e-6).abs() < 1e-12);
    assert!((z[1] - middle - 90e-6).abs() < 1e-12);
}
