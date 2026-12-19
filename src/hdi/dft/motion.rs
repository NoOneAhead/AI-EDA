//! A translated part must still clear the fixed probe and its positioning
//! uncertainty. The moved package includes its courtyard and placement
//! tolerance. The opening on that face also includes mask registration.
use super::*;

pub(in crate::hdi) fn conflict(
    b: &Board,
    runs: &[Run],
    moved: &Set<&str>,
    fixture: &Value,
) -> Res<Option<Value>> {
    let f: Fixture = parse(fixture)?;
    f.validate(b.n())?;
    let mut worst = None;
    let mut margin = 0.0;
    for r in runs {
        let Some((at, layer)) = r.probe else { continue };
        let cone = f.envelope(at);
        let mut check = |part: &str, feature: &str, shape: Shape, reserve: i32| {
            if !shape.too_close(cone, reserve) {
                return;
            }
            let gap = shape.clearance(cone) - f64::from(reserve);
            if gap < margin {
                margin = gap;
                worst = Some(json!({"net":r.net,"part":part,"feature":feature,
                    "at_um":at,"layer":layer,"margin_um":gap,
                    "radius_um":f.keepout_radius_um,"position_um":f.position_um,
                    "registration_um":reserve-f.position_um}));
            }
        };
        for (p, &(body, l)) in b.d.parts.iter().zip(&b.bodies) {
            if l == layer && moved.contains(p.id.as_str()) {
                check(&p.id, "courtyard", body, f.position_um);
            }
        }
        for pin in &b.pins {
            if let Some((part, _)) = pin.id.rsplit_once('.')
                && moved.contains(part)
                && let Some(land) = &pin.land
                && (pin.l == layer || land.pth_um.is_some())
            {
                check(
                    part,
                    &pin.id,
                    land.shape(pin.at, land.mask),
                    f.position_um + b.proc.registration,
                );
            }
        }
    }
    Ok(worst)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn moving_package_keeps_probe_position_reserve() {
        let design = |path: &str| -> Value {
            let base = "output/composition-modules/probe-motion/dual_52_38";
            serde_json::from_slice(&fs::read(format!("{base}/{path}/design.json")).unwrap())
                .unwrap()
        };
        let check = |d: &Value, delta: i32| {
            let mut deck: Deck = parse(&d["board"]).unwrap();
            let moved = deck.parts.iter_mut().find(|p| p.id == "Rtest").unwrap();
            moved.at.0 += delta;
            let b = Board::compile(deck, &library().unwrap()).unwrap();
            let runs: Vec<Run> = parse(&d["routes"]).unwrap();
            conflict(&b, &runs, &Set::from(["Rtest"]), &d["fixture"]).unwrap()
        };
        let old = design("package");
        assert!(check(&old, 0).is_none());
        let bad = design("frozen_4/cold");
        let report = check(&bad, 0).unwrap();
        assert_eq!(report["net"], "GND");
        assert_eq!(report["margin_um"], -25.0);
        assert_eq!(report["feature"], "courtyard");
        assert!(check(&bad, -25).is_none());
        assert_eq!(check(&bad, -24).unwrap()["margin_um"], -1.0);
    }
}
