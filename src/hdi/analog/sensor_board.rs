//! Board sensitivity at full-scale external stimulation. Subtract potentials
//! within one copper net before combining terms from independent networks.
use super::*;

fn series_ohm(b: &Board, run: &Run, temp: f64) -> f64 {
    let mut squares = 0.;
    for (i, &(a, z, l)) in run.lines.iter().enumerate() {
        squares +=
            (a.d2(z) as f64).sqrt() / (b.trace_width(run, i) as f64 * b.d.copper[l - 1] as f64);
    }
    for via in &run.vias {
        let wall = std::f64::consts::PI
            * 0.25
            * ((via.tool as f64).powi(2) - (via.finished as f64).powi(2));
        squares += b.depth(via) as f64 / wall;
    }
    0.01724 * (1. + 0.00393 * (temp - 20.)) * squares
}

impl Selection {
    pub(in crate::hdi::analog::precision) fn audit(
        &self,
        result: &mut Value,
        b: &Board,
        runs: &[Run],
        conditions: &Value,
        review: &Value,
        detail: bool,
    ) {
        let screen=self.board_screen(b,runs,conditions,review,detail).unwrap_or_else(|reason|
            json!({"ok":false,"status":"unresolved","reason":reason,"qualified":false}));
        let ok = screen["ok"] == true;
        result["ok"] = json!(ok);
        result["status"] = json!(if ok {
            "conditional_board_screen"
        } else {
            "sensor_board_blocked"
        });
        result["power_status"] = screen["status"].clone();
        result["board_screen"] = screen;
    }

    fn board_screen(
        &self,
        b: &Board,
        runs: &[Run],
        conditions: &Value,
        e: &Value,
        detail: bool,
    ) -> V {
        require(
            conditions["pitch_um"].is_i64(),
            "sensor no exact thermal grid within budget",
        )?;
        let model = physics::rail::audit(b, runs, &json!({"conditions":conditions,"detail":true}))?;
        if model["converged"] != true {
            return Ok(
                json!({"ok":false,"status":model["status"],"converged":false,"qualified":false}),
            );
        }
        let volts = &model["port_volts"];
        let ground = ["UR.3", "UR.4", "UR.5", "UR.8"]
            .iter()
            .try_fold(0., |s, p| Ok::<f64, String>(s + number(volts, p)? * 0.25))?;
        let ref_delta =
            (number(volts, "U1.30")? - number(volts, "UR.6")?) - (number(volts, "U1.29")? - ground);
        let common = number(volts, "U1.1")?;
        let reference = &e["reference"];
        let nominal = number(reference, "v")?;
        let delta = number(reference, "static_ppm")? * 1e-6
            + number(reference, "required_mv_pp")? * 0.001 / nominal;
        let gain = number(&e["converter"], "gain_fraction")?;
        let extra = ref_delta.abs() / nominal;
        let temp = parse::<f64>(&e["temperature_c"][1])?;
        require(delta + extra < 1., "reference collapse")?;
        let mut worst = 0f64;
        let mut pass = model["ok"] == true;
        let mut rows = vec![];
        for (i, item) in self.rows.iter().enumerate() {
            let n = i + 1;
            let t = &item["selected"];
            let port = |owner: &str, p: usize| number(volts, &format!("{owner}{n}.{p}"));
            let loop_input = t["kind"] == "loop_4_20ma";
            let (top, bot) = if loop_input {
                ("XS", "XS")
            } else {
                ("XT", "XB")
            };
            let feed = port("J", 1)? - port(top, 1)?;
            let ret = port(bot, 2)? - port("J", 2)?;
            let offset = port(bot, 2)? - common;
            let potential = feed.abs() + ret.abs();
            let margin = if loop_input {
                Some(number(t, "burden_margin_v_before_copper")? - potential)
            } else {
                None
            };
            let mut middle = 0.;
            let extra_input = if loop_input {
                // The current sets the shunt voltage. Cable/trace compliance
                // and the pickup point error are distinct quantities.
                offset.abs() + (port("R", 1)? - port("XS", 1)?).abs()
            } else {
                // The middle divider net has no independent voltage source.
                // Conservatively charge the entire trace and barrel inventory
                // once for extra divider resistance and once for pickup.
                let net = format!("IN{n}");
                let route = runs
                    .iter()
                    .find(|r| r.net == net)
                    .ok_or("E_SENSOR divider trace")?;
                middle = series_ohm(b, route, temp) * number(t, "stimulus_a")?;
                offset.abs() + parse::<f64>(&t["gain_range"][1])? * potential + 2. * middle
            };
            let adc_v = number(t, "adc_error_mv")? * 0.001;
            let hi = parse::<f64>(&t["first_stage_v"][1])?;
            let charged = (adc_v * (1. - delta) + hi * extra + extra_input * (1. + gain))
                / (1. - delta - extra);
            let span = parse::<f64>(&t["range"][1])? - parse::<f64>(&t["range"][0])?;
            let error = (charged + number(t, "frontend_error_mv")? * 0.001)
                / (span * number(t, "nominal_v_per_unit")?);
            let ok = error <= self.limit && margin.is_none_or(|x| x >= 0.);
            worst = worst.max(error);
            pass &= ok;
            rows.push(
                json!({"index":n,"ok":ok,"error_fraction":error,"burden_remaining_v":margin,
                "pickup_error_uv":extra_input*1e6,"feed_uv":feed*1e6,"return_uv":ret*1e6,
                "divider_inventory_uv":middle*1e6,"local_ground_offset_uv":offset*1e6}),
            );
        }
        let mut z = json!({"ok":pass,"qualified":false,"measured":false,"status":model["status"],
           "converged":true,"rail_ok":model["ok"],"pitch_um":model["pitch_um"],"iterations":model["iterations"],
           "max_rise_k":model["max_rise_k"],"ref_offset_uv":1e6*ref_delta,"worst_fraction":worst,
           "error_margin_fraction":self.limit-worst,"mesh_qualified":false});
        if detail {
            z["channels"] = json!(rows);
            z["port_volts"] = volts.clone();
            z["terminals"] = model["terminals"].clone();
            z["scope"] = json!(
                "One simultaneous full-scale, fixed-current operating corner. Centre lines, point heat at terminals. Shunt and divider heat added once outside the circuit supply. No film or junction limit, simultaneous dynamic proof, leakage or measurement."
            );
        }
        Ok(z)
    }
}
