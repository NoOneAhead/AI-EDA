//! Optional independent fixture/boring allowance. No change to drill dimensions.
use super::*;

#[derive(Clone, Copy, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Pressure {
    xy_each_um: u32,
    tool_plus_um: u32,
}

// Only omission selects legacy behaviour. A supplied null must not drop a constraint.
pub(super) fn explicit<'de, D: serde::Deserializer<'de>>(
    d: D,
) -> Result<Option<Pressure>, D::Error> {
    let value = Value::deserialize(d)?;
    if !value.is_object() {
        return Err(serde::de::Error::custom("drill_pressure object required"));
    }
    Pressure::deserialize(value)
        .map(Some)
        .map_err(serde::de::Error::custom)
}

fn tools<'a>(
    b: &'a Board,
    runs: &'a [Run],
    layer: usize,
) -> impl Iterator<Item = (Pt, i32, Option<&'a str>)> + 'a {
    // Includes the component-owned barrels. Bare holes penetrate every layer.
    b.barrels(runs)
        .filter(move |(_, v)| v.layers().contains(&layer))
        .map(|(net, v)| (v.at, v.tool, Some(net)))
        .chain(b.holes.iter().map(|&(at, diameter)| (at, diameter, None)))
}

impl Fixture {
    pub(super) fn drill_clear(&self, b: &Board, runs: &[Run], at: Pt, layer: usize) -> bool {
        self.drill_pressure.is_none_or(|pressure| {
            tools(b, runs, layer).all(|(hole, diameter, _)| {
                pressure.accepts(self, b.proc.registration, at.d2(hole), diameter)
            })
        })
    }
}

impl Pressure {
    fn accepts(self, f: &Fixture, registration: i32, d2: i64, diameter: i32) -> bool {
        // Use doubled lengths to preserve odd increases in tool diameter.
        // 2d >= a + sqrt(s) iff t = 4d²-a²-s >= 0 and t² >= 4a²s.
        // Short circuit before multiplying: for t >= 0 all three terms are
        // bounded by 4d², including when the input allowance is very large.
        let nominal = i128::from(2 * (f.keepout_radius_um + f.position_um) + diameter);
        let distance = 4 * i128::from(d2);
        if distance < (nominal + 2 * i128::from(registration)).pow(2) {
            return false;
        }
        let a = nominal + i128::from(self.tool_plus_um);
        let s = 8 * i128::from(self.xy_each_um).pow(2);
        let t = distance - a * a - s;
        t >= 0 && t * t >= 4 * a * a * s
    }

    pub(super) fn report(
        self,
        f: &Fixture,
        b: &Board,
        runs: &[Run],
        points: &[Point],
        wanted: &Set<String>,
    ) -> Value {
        let selected = points.iter().map(|p| (&p.net, p.at, p.layer, true));
        // Include inaccessible retained probes so a failed replay still
        // exposes the limiting physical hole instead of reporting no issue.
        let retained = runs.iter().filter_map(|r| {
            let (at, layer) = r.probe?;
            (wanted.contains(&r.net) && !points.iter().any(|p| p.net == r.net))
                .then_some((&r.net, at, layer, false))
        });
        let shift = f64::from(self.xy_each_um) * 2.0_f64.sqrt();
        let mut worst = Value::Null;
        let mut minimum = f64::INFINITY;
        for (net, at, layer, chosen) in selected.chain(retained) {
            for (hole, tool, owner) in tools(b, runs, layer) {
                let d2 = at.d2(hole);
                let free = (d2 as f64).sqrt()
                    - f64::from(f.keepout_radius_um + f.position_um)
                    - f64::from(tool) / 2.0;
                let nominal = free - f64::from(b.proc.registration);
                let stress = free - shift - f64::from(self.tool_plus_um) / 2.0;
                if nominal.min(stress) < minimum {
                    minimum = nominal.min(stress);
                    // An isolated component pin still owns a plated
                    // drill. Use its manufacturing identifier only in the
                    // witness. A bare mounting hole keeps its null owner.
                    let isolated = (owner == Some(""))
                        .then(|| {
                            b.fixed_barrels()
                                .iter()
                                .find(|(_, v)| v.at == hole)
                                .map(|(i, _)| format!("!{}", b.pins[*i].id))
                        })
                        .flatten();
                    let owner = isolated.as_deref().or(owner);
                    worst = json!({
                        "net":net,"at":at,"layer":layer,"selected":chosen,
                        "hole_at":hole,"hole_net":owner,"tool_um":tool,
                        "distance_squared_um2":d2,"nominal_margin_um":nominal,
                        "pressure_margin_um":stress,
                        "clear":self.accepts(f, b.proc.registration, d2, tool)
                    });
                }
            }
        }
        json!({"policy":self,"worst":worst,"targets":wanted.len(),"selected":points.len()})
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn unconnected_plated_pin_has_a_unique_drill_witness_without_a_logical_net() {
        let report: Value = serde_json::from_slice(
            &std::fs::read("output/composition-modules/bands/pins/PA1_60/blocked.json").unwrap(),
        )
        .unwrap();
        let d = &report["design"];
        let b = Board::compile(parse(&d["board"]).unwrap(), &library().unwrap()).unwrap();
        let (idx, hole) = b
            .fixed_barrels()
            .iter()
            .find(|(i, _)| b.pins[*i].net.is_empty())
            .unwrap();
        let f = Fixture::default();
        let pressure = Pressure {
            xy_each_um: 50,
            tool_plus_um: 75,
        };
        // A retained point directly over a hole must fail the clearance
        // check even when the hole is not part of any electrical net.
        let r = Run {
            net: b.d.ground.clone(),
            probe: Some((hole.at, 1)),
            ..Run::default()
        };
        let wanted = Set::from([r.net.clone()]);
        let evidence = pressure.report(&f, &b, &[r], &[], &wanted);
        let w = &evidence["worst"];
        let isolated = format!("!{}", b.pins[*idx].id);
        assert_eq!(w["hole_net"], isolated);
        assert_eq!(w["selected"], false);
        assert_eq!(w["clear"], false);
        assert_eq!(w["distance_squared_um2"], 0);
        assert!(!b.nets.contains_key(&isolated));
    }

    #[test]
    fn drill_pressure_distinguishes_half_diameters_and_bounds() {
        let f = Fixture::default();
        let policy = Pressure {
            xy_each_um: 50,
            tool_plus_um: 75,
        };
        // 810 + (340 + 75)/2 + sqrt(50² + 50²) = 1088.210678...
        assert!(!policy.accepts(&f, 20, 1088 * 1088, 340));
        assert!(policy.accepts(&f, 20, 1089 * 1089, 340));
        // A diagonal centre separation with non-integer length still passes.
        assert!(policy.accepts(&f, 20, 1088 * 1088 + 22 * 22, 340));
        let zero = Pressure {
            xy_each_um: 0,
            tool_plus_um: 0,
        };
        assert!(!zero.accepts(&f, 20, 999 * 999, 340));
        assert!(zero.accepts(&f, 20, 1000 * 1000, 340));
        let huge = Pressure {
            xy_each_um: u32::MAX,
            tool_plus_um: u32::MAX,
        };
        assert!(!huge.accepts(&f, 20, 1_000_000_000_000, 340));
    }
}
