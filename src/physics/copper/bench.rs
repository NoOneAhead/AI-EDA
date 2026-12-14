use super::*;
pub(super) fn bars(q: &Value) -> V {
    let m = ir::Material::load(q)?;
    let rho = m.resistivity(m.temp)?;
    let h = count(q, "h_um", 350, 10000)?;
    let i = pos(q, "amps")?;
    let mut branches = vec![];
    let mut g = 0.;
    for chain in list(q, "bars", 32)? {
        let mut series = 0.;
        let mut v = vec![];
        for part in chain
            .as_array()
            .filter(|x| !x.is_empty() && x.len() <= 32)
            .ok_or("E_SERIES")?
        {
            let l = count(part, "length_um", 0, 100000)?;
            if l < 10 || l % 2 != 0 {
                return Err(invalid("bar length"));
            }
            let val = if part.get("bore_um").is_some() {
                let d = pos(part, "bore_um")?;
                let t = pos(part, "plate_um")?;
                if t >= d * 0.5 {
                    return Err(invalid("plating"));
                }
                json!({"ohm":ir::barrel(l as f64,d,t,rho),"model":"annular axial"})
            } else {
                let w = count(part, "width_um", 0, 30000)?;
                if w < 10 || w % 2 != 0 || l * w / h / h > 40000 {
                    return Err(invalid("width or mesh cost"));
                }
                fem::rectangle(
                    l as i32,
                    w as i32,
                    pos(part, "thickness_um")?,
                    rho,
                    h as f64,
                )?
            };
            series += pos(&val, "ohm")?;
            v.push(val)
        }
        g += 1. / series;
        branches.push(json!({"ohm":series,"parts":v}))
    }
    let voltage = i / positive(g, "admittance")?;
    let mut total = 0.;
    let mut joule = 0.;
    for b in &mut branches {
        let r = pos(b, "ohm")?;
        let current = voltage / r;
        b["amps"] = json!(current);
        total += current;
        joule += current * current * r;
    }
    Ok(
        json!({"rho_ohm_m":rho,"drop_v":voltage,"ohm":1./g,"branches":branches,"kcl_a":(total-i).abs(),"work_error_w":(voltage*i-joule).abs(),"loss_w":joule,"scope":"P1 sheets with full-width equipotential ends, ideal series connections, axial annuli"}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sheet_energy_and_parallel_symmetry() {
        let r = json!({"length_um":4000,"width_um":800,"thickness_um":35});
        let result = bars(&json!({"amps":6.,"bars":[[r],[r]]})).unwrap();
        assert!((result["branches"][0]["amps"].as_f64().unwrap() - 3.).abs() < 1e-10);
        assert!(result["work_error_w"].as_f64().unwrap() < 1e-10);
        assert!(
            result["branches"][1]["parts"][0]["energy_residual"]
                .as_f64()
                .unwrap()
                < 1e-7
        );
    }
    #[test]
    fn no_empty_path_or_silent_zero_length() {
        for path in [
            json!([]),
            json!([{"length_um":0,"plate_um":15,"bore_um":150}]),
        ] {
            assert!(bars(&json!({"amps":1.,"bars":[path]})).is_err())
        }
    }
    #[test]
    fn boolean_difference_does_not_add_back_void() {
        let outer = ring(Shape::rect(Pt(0, 0), Pt(5000, 2000)));
        let inner = ring(Shape::rect(Pt(0, 0), Pt(2000, 800)));
        let copper = combine(&vec![outer], &vec![inner.clone()], OverlayRule::Difference);
        assert_eq!(copper.len(), 2);
        assert!(combine(&copper, &vec![inner], OverlayRule::Intersect).is_empty());
    }
}
