//! Conditional static load-line closure, with the same rail and heat matrices
//! throughout the iteration. The user specifies loss locations in real pins.
//! It does not infer semiconductor guarantees or a regulator transfer function.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct DropAt {
    at: String,
    volts: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Diode {
    at: String,
    va: Vec<[f64; 2]>,
}
impl Diode {
    fn point(&self, v: f64, r: f64) -> Res<(f64, f64)> {
        require(
            (2..=512).contains(&self.va.len())
                && self.va.windows(2).all(|w| {
                    let [[a, b], [x, y]] = [w[0], w[1]];
                    a > 0. && a < x && x <= 100. && b >= 0. && b <= y && y <= 10.
                }),
            "monotone diode V,A curve",
        )?;
        for w in self.va.windows(2) {
            let [[a, b], [x, y]] = [w[0], w[1]];
            let lo = a + b * r;
            let hi = x + y * r;
            if lo <= v && v <= hi {
                require(hi > lo, "singular diode segment")?;
                let f = (v - lo) / (hi - lo);
                let (i, d) = (b + f * (y - b), a + f * (x - a));
                require((i * r + d - v).abs() < 1e-10, "diode interpolation")?;
                return Ok((i, d));
            }
        }
        Err("E_RAIL diode operating point outside supplied curve".into())
    }
}

#[derive(Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
enum Mode {
    Device {
        sink: [String; 2],
        at: String,
    },
    Series {
        sink: [String; 2],
        ohm: Map<String, f64>,
        drop: Option<DropAt>,
        diode: Option<Diode>,
    },
    External {
        sink: [String; 2],
        #[serde(default)]
        ohm: Map<String, f64>,
        drop: Option<DropAt>,
    },
    Linear {
        sink: [String; 2],
        output: [String; 2],
        ground_a: f64,
        heat: Vec<String>,
    },
}
impl Mode {
    fn sink(&self) -> &[String; 2] {
        match self {
            Self::Device { sink, .. }
            | Self::Series { sink, .. }
            | Self::External { sink, .. }
            | Self::Linear { sink, .. } => sink,
        }
    }
}

pub(super) struct Network {
    branches: Vec<Mode>,
    outputs: Set<[String; 2]>,
}

pub(super) fn prepare(q: &Value, c: &Case, profile: bool) -> Res<Option<Network>> {
    let Some(value) = q.get("feedback") else {
        return Ok(None);
    };
    require(
        q["op"] == "rail_audit"
            && c.heat_model == HeatModel::Slices
            && c.watts.is_empty()
            && !profile
            && q.get("surface").is_none()
            && q["matrices"] != true,
        "feedback requires slices, empty watts and no extra exports",
    )?;
    let branches: Vec<Mode> = parse(value)?;
    let mut unique = Set::new();
    let mut outputs = Set::new();
    require(branches.len() == c.loads.len(), "incomplete load models")?;
    for (mode, d) in branches.iter().zip(&c.loads) {
        require(
            mode.sink() == &d.sink && unique.insert(&d.sink),
            "ambiguous or reordered sink",
        )?;
        if let Mode::Linear {
            output,
            ground_a,
            heat,
            ..
        } = mode
        {
            require(
                outputs.insert(output.clone())
                    && output[1] == d.sink[1]
                    && output[0] != d.sink[0]
                    && (0.0..=10.).contains(ground_a)
                    && (1..=64).contains(&heat.len())
                    && heat.iter().collect::<Set<_>>().len() == heat.len()
                    && c.loads.iter().any(|v| &v.source == output),
                "linear output, heat split or ground",
            )?;
        }
    }
    for (mode, d) in branches.iter().zip(&c.loads) {
        require(
            !matches!(mode, Mode::Linear { .. }) || !outputs.contains(&d.source),
            "cascaded linear source",
        )?;
    }
    Ok(Some(Network { branches, outputs }))
}

#[derive(Default)]
pub(super) struct Flow {
    watts: Map<String, f64>,
    amps: Vec<f64>,
    targets: Vec<f64>,
    outside: f64,
    input: f64,
    loop_v: f64,
    change: f64,
    energy: f64,
}
impl Flow {
    fn allocate(&mut self, at: &str, w: f64) -> Res<()> {
        let v = self.watts.entry(at.to_owned()).or_default();
        *v += w;
        require(w >= 0. && *v <= 100., "device power outside model")
    }
    fn resolve(&mut self, k: usize, mode: &Mode, v: f64) -> Res<()> {
        require(v.is_finite() && v > 0., "nonpositive sink voltage")?;
        let i = self.amps[k];
        let (ohm, drop) = match mode {
            Mode::Device { at, .. } => return self.allocate(at, v * i),
            Mode::Linear { .. } => return Ok(()),
            Mode::Series { ohm, drop, .. } | Mode::External { ohm, drop, .. } => (ohm, drop),
        };
        require(
            ohm.len() <= 64 && ohm.values().all(|&r| r > 0. && r <= 1e12),
            "series resistance",
        )?;
        let r = ohm.values().sum::<f64>();
        let driver = drop.as_ref().map_or(0., |x| x.volts);
        require(driver >= 0. && driver < v, "driver headroom")?;
        let a = if let Mode::Series { diode, .. } = mode {
            require(r > 0., "series load needs positive resistance")?;
            let (a, vd) = if let Some(d) = diode {
                let (a, vd) = d.point(v - driver, r)?;
                self.allocate(&d.at, vd * a)?;
                (a, vd)
            } else {
                ((v - driver) / r, 0.)
            };
            require(a > 0. && a <= 10., "passive operating current")?;
            self.loop_v = self.loop_v.max((i * r + driver + vd - v).abs());
            self.targets[k] = a;
            a
        } else {
            let out = v - driver - i * r;
            require(out > 0., "external driver headroom")?;
            self.outside += out * i;
            i
        };
        if let Some(d) = drop {
            self.allocate(&d.at, driver * a)?;
        }
        for (pin, r) in ohm {
            self.allocate(pin, a * a * r)?;
        }
        Ok(())
    }
    pub(super) fn closed(&self) -> bool {
        self.loop_v <= 1e-6 && self.change <= 1e-9 && self.energy.abs() <= 1e-8
    }
    pub(super) fn summary(&self) -> Value {
        json!({"input_w":self.input,"external_w":self.outside,"energy_error_w":self.energy,
            "max_change_a":self.change,"max_loop_v":self.loop_v,"balanced":self.closed()})
    }
    pub(super) fn report(&self) -> Value {
        let mut r = self.summary();
        r["amps"] = json!(self.amps);
        r["target_a"] = json!(self.targets);
        r["watts"] = json!(self.watts);
        r
    }
}

impl Network {
    fn update(&self, step: &Step, loads: &[Load]) -> Res<Flow> {
        let mut flow = Flow {
            amps: loads.iter().map(|d| d.amps).collect(),
            ..Default::default()
        };
        flow.targets.clone_from(&flow.amps);
        let volts = |d: &Load| {
            d.voltage_v
                - (step.volts[&d.source[0]] - step.volts[&d.sink[0]])
                - (step.volts[&d.sink[1]] - step.volts[&d.source[1]])
        };
        for (i, (d, mode)) in loads.iter().zip(&self.branches).enumerate() {
            if !self.outputs.contains(&d.source) {
                flow.input += d.voltage_v * d.amps;
            }
            flow.resolve(i, mode, volts(d))?;
        }
        // One level of linear stages. Account for ground current at the
        // input pins and subtract ideal output source power exactly once.
        for (i, mode) in self.branches.iter().enumerate() {
            let Mode::Linear {
                output,
                ground_a,
                heat,
                ..
            } = mode
            else {
                continue;
            };
            let mut input = *ground_a;
            let mut supplied = 0.;
            let vin = volts(&loads[i]);
            for (d, a) in loads.iter().zip(&flow.targets) {
                if &d.source == output {
                    require(d.voltage_v <= vin, "linear regulator headroom")?;
                    input += a;
                    supplied += a * d.voltage_v;
                }
            }
            require(input > 0. && input <= 10., "linear input current")?;
            flow.targets[i] = input;
            let loss = vin * input - supplied;
            for pin in heat {
                flow.allocate(pin, loss / heat.len() as f64)?;
            }
        }
        flow.change = flow
            .amps
            .iter()
            .zip(&flow.targets)
            .map(|(a, b)| (a - b).abs())
            .fold(0., f64::max);
        flow.energy = flow.input - flow.outside - step.loss - flow.watts.values().sum::<f64>();
        require(flow.energy.is_finite(), "nonfinite feedback")?;
        Ok(flow)
    }
    pub(super) fn deposit(
        &self,
        b: &Board,
        m: &Mesh,
        step: &mut Step,
        loads: &[Load],
    ) -> Res<Flow> {
        let f = self.update(step, loads)?;
        let size = m.nx * m.ny;
        for (name, &w) in &f.watts {
            let p = b
                .pins
                .iter()
                .find(|x| x.id == *name)
                .ok_or("E_RAIL missing dissipation pad")?;
            let offset = (p.l - 1) * size;
            super::super::sheet::spread(
                p.shape(),
                m.pitch,
                m.nx,
                &mut step.heat[offset..offset + size],
                w,
            )?;
        }
        let difference = step.heat.iter().sum::<f64>() - step.loss - f.watts.values().sum::<f64>();
        require(difference.abs() <= 1e-7, "heat deposition mismatch")?;
        Ok(f)
    }
}

impl Flow {
    pub(super) fn advance(self, loads: &mut [Load], nets: &mut Map<String, Driven>) -> Res<()> {
        // Rebuild injection only. The sparse graph, heat matrix and warm
        // starts stay valid because endpoints and geometry cannot change.
        for g in nets.values_mut() {
            g.rhs.fill(0.);
        }
        for (load, a) in loads.iter_mut().zip(self.targets) {
            load.amps = a;
            for (j, i) in [a, -a].into_iter().enumerate() {
                let g = nets
                    .values_mut()
                    .find(|g| g.graph.ports.contains_key(&load.source[j]))
                    .ok_or("E_RAIL feedback endpoint")?;
                g.rhs[g.graph.ports[&load.source[j]]] += i;
                g.rhs[g.graph.ports[&load.sink[j]]] -= i;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn load(name: &str, source: &str, amps: f64, v: f64) -> Load {
        Load {
            source: [source.into(), "G0".into()],
            sink: [name.into(), "G".into()],
            amps,
            voltage_v: v,
        }
    }
    fn step() -> Step {
        Step {
            volts: ["A", "B", "V", "G", "G0", "R", "O", "G2"]
                .into_iter()
                .map(|k| (k.into(), 0.))
                .collect(),
            heat: vec![],
            currents: vec![],
            reports: vec![],
            loss: 0.,
        }
    }
    #[test]
    fn regulator_export_and_extra_ground() {
        let q = json!([
            {"kind":"linear","sink":["A","G"],"output":["B","G"],"ground_a":0.001,"heat":["A","B"]},
            {"kind":"external","sink":["O","G2"],"ohm":{"O":1.},"drop":{"at":"B","volts":0.2}},
            {"kind":"series","sink":["R","G2"],"ohm":{"R":300.}}
        ]);
        let n = Network {
            branches: parse(&q).unwrap(),
            outputs: Set::from([["B".into(), "G".into()]]),
        };
        let mut loads = vec![
            load("A", "V", 0.031, 5.),
            load("O", "B", 0.02, 3.),
            load("R", "B", 0.01, 3.),
        ];
        for d in loads.iter_mut().skip(1) {
            d.source[1] = "G".into();
            d.sink[1] = "G2".into();
        }
        let v = n.update(&step(), &loads).unwrap();
        assert!(v.closed());
        assert!((v.input - 0.155).abs() < 1e-14);
        assert!((v.outside - 0.0556).abs() < 1e-14);
        assert!((v.watts["R"] - 0.03).abs() < 1e-14);
        assert!((v.watts["A"] - 0.0325).abs() < 1e-14);
        loads[0].amps = 0.05;
        let invalid = n.update(&step(), &loads).unwrap();
        assert!(!invalid.closed());
        assert!((invalid.targets[0] - 0.031).abs() < 1e-15);
        assert!(invalid.energy > 0.09);
        loads[0].voltage_v = 2.;
        assert!(n.update(&step(), &loads).is_err());
    }

    #[test]
    fn led_branch_requires_bracket() {
        let mut d = Diode {
            at: "X".into(),
            va: vec![[1., 0.], [2., 0.01], [3., 0.02]],
        };
        let (i, v) = d.point(4., 200.).unwrap();
        assert_eq!((i, v), (0.01, 2.));
        assert_eq!(d.point(2.5, 200.).unwrap(), (0.005, 1.5));
        assert!(d.point(0.999, 200.).is_err());
        assert!(d.point(7.001, 200.).is_err());
        d.va.push([3., 0.]);
        assert!(d.point(4., 200.).is_err());
    }

    #[test]
    fn checks_models_before_accounting() {
        let c: Case = parse(&json!({"basis":"synthetic","pitch_um":500,
            "ambient_c":25.,"h_w_m2k":6.,"heat_model":"slices","watts":{},
            "max_rise_c":30.,"max_drop_fraction":0.03,"loads":[load("A","V",0.1,5.)]}))
        .unwrap();
        let mut q =
            json!({"op":"rail_audit","feedback":[{"sink":["A","G"],"kind":"device","at":"A"}]});
        assert!(prepare(&q, &c, false).is_ok());
        assert!(prepare(&q, &c, true).is_err());
        q["feedback"][0]["ohm"] = json!({});
        assert!(prepare(&q, &c, false).is_err());
        for wrong in [
            json!([]),
            json!(null),
            json!([{"kind":"linear","sink":["A","G"],"output":["V","G0"],
                    "heat":["A"],"ground_a":0.}]),
            json!([{"kind":"external","sink":["G","A"]}]),
        ] {
            q["feedback"] = wrong;
            assert!(prepare(&q, &c, false).is_err());
        }
    }
}
