//! Rebind real packages before placement. No current or regulator corner
//! from a prior solve is taken as evidence for a replacement.
use super::*;
mod accuracy;
mod bounds;
mod contacts;
mod demand;
mod divider;
mod domains;
mod dual;
pub(in crate::hdi) mod fit;
mod header_load;
mod profile;
#[cfg(test)]
mod profile_tests;
mod samples;

fn library(c: &Circuit, old: &Value) -> Res<Book> {
    let mut b = Book::read("mcu_supply", "MCUSupplyParts/1")?;
    for (k, list) in b.interfaces["imports"]
        .as_object()
        .ok_or("E_SUPPLY imports")?
    {
        let schema = match k.as_str() {
            "can485" => "Can485Parts/1",
            "ddr" => "DdrParts/1",
            _ => return Err("E_SUPPLY import".into()),
        };
        let mut src = Book::read(k, schema)?;
        for m in parse::<Vec<String>>(list)? {
            let p = src.parts.remove(&m).ok_or("E_SUPPLY imported part")?;
            require(b.parts.insert(m, p).is_none(), "supply shadow")?;
        }
    }
    profile::select(&mut b, c, old)?;
    Ok(b)
}

fn copy(c: &Circuit) -> Circuit {
    Circuit {
        a: Assembly {
            parts: c.a.parts.clone(),
            bom: c.a.bom.clone(),
            nets: c.a.nets.clone(),
            nc: c.a.nc.clone(),
            mounts: c.a.mounts.clone(),
        },
        map: c.map.clone(),
        roles: c.roles.clone(),
        moves: c.moves.clone(),
        bypass: c.bypass.clone(),
        interface: c.interface.clone(),
    }
}

fn owners<'a>(c: &'a Circuit, old: &'a Value) -> Res<(&'a str, &'a str)> {
    let rails = &old["power"]["endpoints"][0]["request"]["rails"];
    let id = c
        .ordinal(text(&rails[1], "source")?)?
        .split_once('.')
        .ok_or("E_SUPPLY source")?
        .0;
    let controller = text(&old["design"]["trace"]["mux"], "controller")?;
    for (n, net) in [("IN", "VIN"), ("EN", "VIN"), ("OUT", "VCC"), ("GND", "GND")] {
        require(
            c.symbol_net(&format!("{id}.{n}"))? == net,
            "regulator pin net",
        )?;
    }
    require(
        c.a.nc.iter().any(|t| t == &format!("{id}.4")),
        "regulator NC",
    )?;
    Ok((id, controller))
}

// Generate both the mechanical projection and ratings from one book record.
// Rebinding checks every pin and preserves the original courtyard.
fn install(c: &mut Circuit, b: &Book, id: &str, mpn: &str, nets: &[&str]) -> Res<()> {
    let r = b.get(mpn)?;
    r.screen(150, 80, 250)?;
    let mut tmp = Assembly::default();
    tmp.add(b, id, mpn, Assignment::ordered(nets))?;
    let mut part = tmp.parts.pop().ok_or("E_SUPPLY missing package")?;
    let old = c.a.bom.insert(id.into(), mpn.into());
    if let Some(prior) = &old {
        let p =
            c.a.parts
                .iter_mut()
                .find(|p| p["id"] == id)
                .ok_or("E_SUPPLY substitution")?;
        require(
            p["mpn"] == *prior && p["bind"] == part["bind"],
            "substitute assignment",
        )?;
        for (i, f) in r.functions.iter().enumerate() {
            let k = (i + 1).to_string();
            let pad = format!("{id}.{k}");
            require(
                c.map.get(&format!("{id}.{f}")) == Some(&pad)
                    && p["package"]["sites"][i][2] == part["package"]["sites"][i][2],
                "substitute pin or role",
            )?;
        }
        if let Some(v) = p["package"]["court"].as_i64() {
            part["package"]["court"] = json!(v.max(200));
        }
        *p = part;
    } else {
        require(tmp.nc.is_empty() && tmp.mounts.is_empty(), "preload type")?;
        for (n, terminals) in tmp.nets {
            c.a.nets
                .get_mut(&n)
                .ok_or("E_SUPPLY preload net")?
                .extend(terminals);
        }
        for (i, f) in r.functions.iter().enumerate() {
            let pin = format!("{id}.{}", i + 1);
            require(
                c.map.insert(pin.clone(), pin.clone()).is_none()
                    && c.map.insert(format!("{id}.{f}"), pin.clone()).is_none()
                    && c.roles.insert(pin, "passive".into()).is_none(),
                "preload collision",
            )?;
        }
        c.a.parts.push(part);
    }
    c.interface["ratings"][id] =
        json!({"mpn":mpn,"parameters":r.parameters,"limits":r.limits,"source":r.source});
    c.moves.push(json!({"id":id,"old":old,"new":mpn}));
    Ok(())
}

fn decouple(
    c: &mut Circuit,
    b: &Book,
    controller: &str,
    key: &str,
    target: &str,
    old_uf: f64,
) -> Res<()> {
    let supply = c.ordinal(&format!("{controller}.{target}"))?.to_owned();
    let cfg = &b.interfaces;
    let indices = c
        .bypass
        .iter()
        .enumerate()
        .filter_map(|(i, (cap, lead, _, _))| {
            let owner = lead.split_once('.')?.0;
            let id = cap.split_once('.')?.0;
            let m = c.a.bom.get(id)?;
            if owner == controller
                && (target != "VDDA" || lead == &supply)
                && cfg["rail_uf"][m].as_f64() == Some(old_uf)
            {
                Some((i, id.to_owned()))
            } else {
                None
            }
        })
        .collect::<Vec<_>>();
    require(indices.len() == 1, "ambiguous bypass assignment")?;
    let (i, id) = &indices[0];
    install(c, b, id, text(cfg, key)?, &["VCC", "GND"])?;
    if key == "analog_bypass" {
        c.interface["analog_hf_id"] = json!(id);
    }
    let lead = &mut c.bypass[*i].1;
    if lead != &supply {
        let m = c.moves.last_mut().ok_or("E_SUPPLY movement")?;
        m["previous_pin"] = json!(lead);
        m["required_pin"] = json!(supply);
        *lead = supply;
    }
    Ok(())
}

pub(super) fn options(c: &Circuit, old: &Value) -> Res<Vec<Circuit>> {
    let b = library(c, old)?;
    let cfg = &b.interfaces;
    let (id, mcu) = owners(c, old)?;
    require(
        c.a.bom[id] == text(cfg, "base")? && c.a.bom[mcu] == text(&cfg["controller"], "mpn")?,
        "unsupported supply family",
    )?;
    let mut reg = copy(c);
    let replacement = text(cfg, "candidate")?;
    install(
        &mut reg,
        &b,
        id,
        replacement,
        &["VIN", "GND", "VIN", "", "VCC"],
    )?;
    if let Some(revisions) = reg.interface["package_revisions"].as_object_mut() {
        revisions.remove(&c.a.bom[id]);
    }
    let mut local = copy(&reg);
    let separate = profile::separate(&cfg["controller"]);
    if separate {
        local.interface["analog_hf_id"] = json!(profile::analog(c, cfg, mcu)?);
    } else {
        decouple(&mut local, &b, mcu, "bulk", "VDD_3", 10.)?;
        decouple(&mut local, &b, mcu, "analog_bypass", "VDDA", 0.1)?;
    }
    let mut biased = copy(&local);
    let preload = (1..=128)
        .map(|i| format!("R{i}"))
        .find(|k| !c.a.bom.contains_key(k))
        .ok_or("E_SUPPLY preload reference")?;
    install(
        &mut biased,
        &b,
        &preload,
        text(cfg, "preload")?,
        &["VCC", "GND"],
    )?;
    biased.interface["preload_id"] = json!(preload);
    let dual = dual::split(&biased, old, &b)?;
    let tighter = dual::pull(&dual, old)?;
    let guarded = contacts::build(&tighter, old, &b)?;
    if separate {
        // Already populated from the part's bypass list. Do not rank the
        // same regulator and capacitor configuration twice.
        let mut options = vec![copy(c), local, biased];
        if cfg["contacts"]["divider_option"].is_object() {
            let divider = divider::choose(&guarded, old, &b)?;
            if let Some(var) = header_load::signal_only(&divider, old)? {
                options.push(var);
            }
            options.push(divider);
        }
        options.extend([guarded, tighter, dual]);
        Ok(options)
    } else {
        Ok(vec![copy(c), reg, local, biased, guarded, tighter, dual])
    }
}

/// Preserve the existing input, controller rail and regulator selection.
pub(super) fn external_output(c: &Circuit, old: &Value) -> Res<Circuit> {
    dual::split(c, old, &library(c, old)?)
}

pub(super) fn host_loads(c: &Circuit, old: &Value, corner: usize) -> V {
    let r = &old["intent"];
    let core = number(r, "core_ma")?;
    let split = &c.interface["split"];
    if split.is_null() {
        return electrical::condition(c, old, corner, true, core);
    }
    let mut cond = electrical::condition(c, &dual::local_request(old, split)?, corner, true, core)?;
    let ratings = &c.interface["ratings"];
    let data = &ratings[text(split, "preload")?]["parameters"];
    let [lo, hi]: [f64; 2] = parse(&r["ambient_c"])?;
    let dt = (lo - 20.)
        .abs()
        .max((hi + number(r, "max_rise_c")? - 20.).abs())
        * number(data, "tcr_ppm_per_k")?
        * 1e-6;
    let (min_r, _) = bounds::resistance(
        number(data, "r_ohm")?,
        number(data, "tolerance_pct")? / 100.,
        dt,
    )?;
    let bias_ma = number(r, "rail_v")? * (1. + number(r, "output_tolerance")?) * 1e3 / min_r;
    let iq = number(
        &ratings[text(split, "reg")?]["limits"],
        "idle_ground_max_ua",
    )? * 1e-6;
    let mut loads = parse(&cond["loads"])?;
    dual::distribute(c, r, &mut cond["watts"], &mut loads, bias_ma, iq)?;
    cond["loads"] = json!(loads);
    cond["basis"] = json!(format!(
        "{}. Separate external regulator with worst-case preload and idle ground current assumption.",
        text(&cond, "basis")?
    ));
    Ok(cond)
}

pub(super) fn plan(t: &Value, c: &Circuit, intent: &Value) -> V {
    let mut q = if c.interface["preload_id"].is_string() || c.interface["split"].is_object() {
        let mut edited = t.clone();
        if let Some(id) = c.interface["preload_id"].as_str() {
            require(t["placement"].get(id).is_none(), "preload collision")?;
            edited["placement"][id] = json!(["auto()", "regulator minimum load"]);
        }
        if let Some(items) = c.interface["split"]["new"].as_array() {
            for v in items {
                let k = v.as_str().ok_or("E_SUPPLY generated")?;
                require(edited["placement"].get(k).is_none(), "placement collision")?;
                edited["placement"][k] = json!(["auto()", "external supply"]);
            }
        }
        if let Some(items) = c.interface["contact_legs"].as_array() {
            for v in items {
                let id = text(v, "series")?;
                require(edited["placement"].get(id).is_none(), "placement collision")?;
                edited["placement"][id] = json!(["auto()", "control series"]);
            }
        }
        if let Some(id) = c.interface["boot_divider"]["top"].as_str() {
            require(edited["placement"].get(id).is_none(), "divider collision")?;
            edited["placement"][id] = json!(["auto()", "boot input bias"]);
        }
        physical::plan(&edited, c, intent)?
    } else {
        physical::plan(t, c, intent)?
    };
    // Keep the local return next to VSSA too. This also places the small
    // high-frequency capacitor before larger members of the same cluster.
    if let Some(id) = c.interface["analog_hf_id"].as_str() {
        let mcu = text(&t["mux"], "controller")?;
        let vssa = c.ordinal(&format!("{mcu}.VSSA"))?;
        let pin = format!("{id}.2");
        let positive = format!("{id}.1");
        let limit = c
            .bypass
            .iter()
            .find(|(k, _, _, _)| k == &positive)
            .ok_or("E_SUPPLY HF link")?
            .2;
        require(
            c.symbol_net(&pin)? == "GND" && c.symbol_net(vssa)? == "GND",
            "analog return",
        )?;
        q["placement"]["near"]
            .as_array_mut()
            .ok_or("E_SUPPLY HF near")?
            .push(json!([pin, vssa, limit]));
    }
    dual::assign(&mut q, c)?;

    Ok(q)
}

fn at_load(
    c: &Circuit,
    old: &Value,
    trial: &samples::Trial,
    groups: &Value,
    bias: &Value,
    ground_ua: f64,
    preload_ma: f64,
) -> V {
    let tag = &trial.tag;
    let idx = trial.idx;
    let core_ma = trial.core_ma;
    let split = &c.interface["split"];
    let mut q = if split.is_object() {
        electrical::condition(c, &dual::local_request(old, split)?, idx, true, core_ma)?
    } else {
        electrical::condition(c, old, idx, true, core_ma)?
    };
    let mut loads: Vec<Value> = parse(&q["loads"])?;
    require(
        loads.len() > 1 && core_ma > 0. && ground_ua > 0.,
        "invalid supply case",
    )?;
    let source = loads[1]["source"].clone();
    let rail = number(&loads[1], "voltage_v")?;
    let vin = number(&loads[0], "voltage_v")?;
    if groups.is_object() {
        let (reg, _) = owners(c, old)?;
        let vmax = number(&old["intent"], "rail_v")?
            * (1. + number(&c.interface["ratings"][reg]["limits"], "output_tolerance")?);
        samples::assign(trial, groups, &mut q, &mut loads, vmax)?;
    }
    if let Some(id) = c.interface["preload_id"].as_str() {
        let v =
            number(&old["intent"], "rail_v")? * (1. + number(&old["intent"], "output_tolerance")?);
        let pin = format!("{id}.1");
        loads.push(json!({"source":source,"sink":[pin,format!("{id}.2")],"amps":preload_ma*1e-3,"voltage_v":rail}));
        q["watts"][&pin] = json!(v * preload_ma * 1e-3);
    }
    if bias.is_object() {
        divider::idle(bias, &mut loads, &mut q["watts"])?;
    }
    let mut load = 0.;
    for l in &loads[1..] {
        let amps = number(l, "amps")?;
        require(
            l["source"] == source && amps > 0. && number(l, "voltage_v")? == rail,
            "load source",
        )?;
        load += amps;
    }
    let iq = ground_ua * 1e-6;
    let power = (vin - rail) * load + vin * iq;
    require(power.is_finite() && power > 0., "dissipation")?;
    loads[0]["amps"] = json!(load + iq);
    for pin in [&loads[0]["sink"][0], &source[0], &source[1]] {
        q["watts"][pin.as_str().ok_or("E_SUPPLY power terminal")?] = json!(power / 3.);
    }
    let (aux, extra) = if split.is_object() {
        dual::distribute(
            c,
            &old["intent"],
            &mut q["watts"],
            &mut loads,
            preload_ma,
            iq,
        )?
    } else {
        (0., 0.)
    };
    q["loads"] = json!(loads);
    q["basis"] = if groups.is_object() {
        json!(samples::basis(trial, ground_ua))
    } else {
        json!(format!(
            "Pressure {tag}: core {core_ma}mA on five legacy supply contacts equally, ground {ground_ua}uA sensitivity. High load power and low rail for DC are distinct envelopes. No guarantee of actual current, single-point energy balance or transient behavior."
        ))
    };
    Ok(
        json!({"id":tag,"conditions":q,"load_ma":(load+aux)*1e3,"regulator_w":power+extra,"local_w":power,"external_w":extra,"local_ma":load*1e3,"external_with_preload_ma":aux*1e3,"core_ma":core_ma,"ground_stress_ua":ground_ua}),
    )
}

pub(super) fn cases(c: &Circuit, old: &Value) -> V {
    let new;
    let setting = &c.interface["pull_override"];
    let old = if setting.is_object() {
        new = dual::current_request(c, old, setting)?;
        &new
    } else {
        old
    };
    let b = library(c, old)?;
    let (id, mcu) = owners(c, old)?;
    let cfg = &b.interfaces;
    let part = c.a.bom.get(id).ok_or("E_SUPPLY regulator")?;
    let spec = &cfg["regulation"][part];
    let rated = &c.interface["ratings"][id];
    let lim = &rated["limits"];
    let r = &old["intent"];
    let rec = b.get(part)?;
    require(
        rated["mpn"] == *part
            && rated["source"] == rec.source
            && lim == &rec.limits
            && number(&rec.parameters, "output_v")? == number(r, "rail_v")?,
        "supply evidence",
    )?;
    let regulator =
        json!({"rail_v":r["rail_v"],"output_tolerance":r["output_tolerance"],"limits":lim});
    let mut x = bounds::evaluate(c, old, cfg, spec, lim, id, mcu)?;
    if profile::separate(&cfg["controller"]) {
        x["supply_groups"] = profile::groups(c, old, &cfg["controller"])?;
    }
    if c.interface["contact_legs"].is_array() {
        let buttons = contacts::screen(c, old, &b)?;
        if buttons["resistive_screen"] != true {
            x["preferred_ratings"] = json!(false);
        }
        let previous = number(&x["current"], "boot_reset_extra_ma")?;
        let current = number(&buttons, "capacity_ma")?;
        let total = number(&x["current"], "absolute_hull_plus_external_ma")? - previous + current;
        let spare = number(lim, "rated_ma")? - total;
        x["current"]["absolute_hull_plus_external_ma"] = json!(total);
        x["current"]["remaining_to_rated_ma"] = json!(spare);
        x["current"]["boot_reset_extra_ma"] = json!(current);
        x["current"]["scope"] = json!(
            "Switch pressure includes the external bias currents at zero switch resistance and a separate pull-up current allowance. No conversion of absolute limits to operational guarantees."
        );
        x["contacts"] = buttons;
        x["holds"].as_array_mut().ok_or("E_CONTACT holds")?.push(json!("Resistive contact limits alone do not qualify reset pulses, startup, capacitive discharge, temperature or lifetime."));
        x["checks"]["regulator_capacity"] = json!(spare >= 0.);
        x["checks"]["contact_resistive"] = x["contacts"]["resistive_screen"].clone();
        if spare < 0. {
            x["checks"]["loaded"] = json!(false);
            x["preferred_ratings"] = json!(false);
        }
    }
    let core = number(r, "core_ma")?;
    let ground = number(spec, "ground_stress_ua")?;
    let preload = number(&x["preload"], "max_ma")?;
    let mut cases = vec![];
    for trial in samples::trials(&cfg["controller"], &x["supply_groups"], core)? {
        let current = trial.core_ma;
        let divider = &x["contacts"]["boot_divider"];
        let q = at_load(
            c,
            old,
            &trial,
            &x["supply_groups"],
            divider,
            ground,
            preload,
        )?;
        let ma = number(&q, "load_ma")?;
        let expected = number(&x["current"], "external_ma")?
            + current
            + divider["idle_ma"].as_f64().unwrap_or(0.)
            + preload
                * if c.interface["split"].is_object() {
                    2.
                } else {
                    1.
                }
            + number(&x["current"], "indicator_pulls_ma")?;
        require(
            (ma - expected).abs() < 1e-7,
            "load evidence or resistor assumptions",
        )?;
        cases.push(q);
    }
    x["cases"] = json!(cases);
    x["domains"] = domains::build(
        c,
        old,
        &x,
        number(&cfg["controller"], "ivdd_absolute_ma")?,
        ground,
    )?;
    x["declared_domains"] = domains::build(c, old, &x, core, ground)?;
    x["regulation"] = regulator;
    x["case_envelope"] = at_load(
        c,
        old,
        &samples::Trial::new(
            "absolute_stress_only",
            1,
            number(&cfg["controller"], "ivdd_absolute_ma")?,
        ),
        &x["supply_groups"],
        &x["contacts"]["boot_divider"],
        ground,
        preload,
    )?;
    if c.interface["split"].is_object() {
        x["split"] = c.interface["split"].clone();
        x["holds"].as_array_mut().ok_or("E_SUPPLY holds")?.push(json!("Independent regulator sequencing, logic-level compatibility and external reverse-drive not guaranteed. Do not tie outputs."));
    }
    x["part"] = json!(part);
    x["pull_override"] = setting.clone();
    x["regulator_id"] = json!(id);
    if x["contacts"].is_object() {
        let held = contacts::held(c, old, &x, x["cases"][1].clone())?;
        x["cases"]
            .as_array_mut()
            .ok_or("E_CONTACT stress")?
            .push(held);
    }
    x["source"] = json!({"regulator":rated["source"],"conditions":spec,"controller":cfg["controller"],"ceramic":cfg["ceramic"]});
    if profile::separate(&cfg["controller"]) {
        demand::annotate(c, &mut x, &b, &old["intent"])?;
    }
    accuracy::annotate(c, &mut x, &b, &old["intent"])?;
    Ok(x)
}
