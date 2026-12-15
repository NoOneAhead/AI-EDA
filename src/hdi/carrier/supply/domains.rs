//! Produce a rail_envelope input with all DC banks, distinct from the
//! sampled equal-split power cases. Currents can split independently.
use super::*;

pub(super) fn build(c: &Circuit, old: &Value, x: &Value, control_ma: f64, iq_ua: f64) -> V {
    let (reg, mcu) = owners(c, old)?;
    let t = &old["design"]["trace"];
    let source = |name: &str| c.ordinal(&format!("{reg}.{name}")).map(str::to_owned);
    let main = [source("OUT")?, source("GND")?];
    let input = &old["power"]["endpoints"][0]["request"]["rails"][0];
    let upstream = [
        c.ordinal(text(input, "source")?)?,
        c.ordinal(text(input, "return")?)?,
    ];
    let rail = number(&old["intent"], "rail_v")?;
    let v_in = number(&old["intent"], "supply_v")?;
    let mut domains = vec![];
    let mut total = 0.;
    let mut add =
        |name: &str, feed: Vec<String>, returns: Vec<String>, ma: f64, basis: &str| -> Res<()> {
            require(
                ma > 0. && !feed.is_empty() && !returns.is_empty(),
                "empty load domain",
            )?;
            for pin in &feed {
                require(c.symbol_net(pin)? == "VCC", "domain supply")?;
            }
            for pin in &returns {
                require(c.symbol_net(pin)? == "GND", "domain return")?;
            }
            total += ma;
            domains.push(
                json!({"name":name,"net":"VCC","source":main,"feed":feed,"returns":returns,
 "current_a":ma*1e-3,"nominal_v":rail,"basis":basis}),
            );
            Ok(())
        };
    let chip = |keys: &[&str]| {
        keys.iter()
            .map(|k| c.ordinal(&format!("{mcu}.{k}")).map(str::to_owned))
            .collect::<Res<Vec<_>>>()
    };
    let ground = chip(&["VSSA", "VSS_1", "VSS_2", "VSS_3"])?;
    let groups = &x["supply_groups"];
    let pins = [
        "VDDA",
        "VDD_1",
        "VDD_2",
        if groups.is_object() {
            "VDDIO2"
        } else {
            "VDD_3"
        },
    ];
    let mut controller_return = ground.clone();
    let basis = if groups.is_object() {
        for row in groups["outputs"].as_array().ok_or("E_SUPPLY outputs")? {
            let p = text(row, "return")?.to_owned();
            if !controller_return.contains(&p) {
                controller_return.push(p);
            }
        }
        "IVDD stress or declared demand shared across VDDA, VDD and VDDIO2. Relaxed envelope includes header returns for sourced IO without double-counting current. Individual pad and IO stress limits do not authorize these extreme splits. Backup standby, leakage and sequencing separate."
    } else {
        "IVDD stress or declared demand shared across the main supply pads. No package shorts. Backup domain fed internally with VDD present."
    };
    add(
        "controller",
        chip(&pins)?,
        controller_return,
        control_ma,
        basis,
    )?;
    let mut ext = vec![];
    let mut ret = vec![];
    let headers = c.interface.get("headers_override").unwrap_or(&t["headers"]);
    for h in headers.as_object().ok_or("E_SUPPLY headers")?.values() {
        let id = text(h, "id")?;
        for (i, net) in h["pins"]
            .as_array()
            .ok_or("E_SUPPLY header")?
            .iter()
            .enumerate()
        {
            let p = format!("{id}.{}", i + 1);
            if net == "VCC" {
                ext.push(p);
            } else if net == "GND" && p != upstream[1] {
                ret.push(p);
            }
        }
    }
    let budget = &x["current"];
    let dual = &c.interface["split"];
    if dual.is_object() {
        ext.retain(|p| p.as_str() != dual["port"][0].as_str().unwrap_or(""));
        ret.retain(|p| p.as_str() != dual["port"][1].as_str().unwrap_or(""));
    } else {
        add(
            "external",
            ext.clone(),
            ret.clone(),
            number(budget, "external_ma")?,
            "Total specified external load, arbitrary split across header power and return contacts. No externally driven VCC.",
        )?;
    }
    let sink = |net: &str, by: &dyn Fn(&str) -> bool| -> Res<Vec<String>> {
        c.a.nets
            .get(net)
            .ok_or("E_SUPPLY rail")?
            .iter()
            .map(|pin| pin.split_once('.').map(|t| t.0).ok_or("E_SUPPLY ref"))
            .collect::<Result<Set<_>, _>>()?
            .into_iter()
            .filter(|&id| by(id))
            .map(|id| {
                c.a.nets["VCC"]
                    .iter()
                    .find(|t| t.split_once('.').is_some_and(|pair| pair.0 == id))
                    .cloned()
                    .ok_or_else(|| "E_SUPPLY feed".into())
            })
            .collect()
    };
    let held = c.interface["preload_id"].as_str();
    let is_r = |id: &str| c.a.bom[id].starts_with("CRCW");
    let reset = sink("NRST", &|id| {
        is_r(id)
            && c.a.nets["VCC"]
                .iter()
                .any(|p| p.split_once('.').is_some_and(|k| k.0 == id))
    })?;
    let switched = c.interface["contact_legs"].is_array();
    let boot = sink(if switched { "BOOT0_SW" } else { "BOOT0" }, &|id| {
        c.a.bom[id].starts_with("B3U")
    })?;
    let top = c.interface["boot_divider"]["top"].as_str();
    let loads = sink("VCC", &|id| is_r(id) && Some(id) != held && Some(id) != top)?
        .into_iter()
        .filter(|pin| !reset.contains(pin))
        .collect::<Vec<_>>();
    require(
        loads.len() == 3 && reset.len() == 1 && boot.len() == 1,
        "auxiliary loads",
    )?;
    add(
        "indicator_pulls",
        loads,
        ground,
        number(budget, "indicator_pulls_ma")?,
        "DC peak sum, relaxed split, indicator and both I2C pulls sinking at controller grounds.",
    )?;
    let returns = ["BOOT0", if switched { "NRST_SW" } else { "NRST" }]
        .iter()
        .map(|net| {
            c.a.nets[*net]
                .iter()
                .find_map(|t| {
                    let id = t.split_once('.')?.0;
                    c.a.nets["GND"]
                        .iter()
                        .find(|p| p.split_once('.').is_some_and(|x| x.0 == id) && id != mcu)
                        .filter(|_| is_r(id) || c.a.bom[id].starts_with("B3U"))
                        .cloned()
                })
                .ok_or_else(|| "E_SUPPLY button".to_string())
        })
        .collect::<Res<Vec<_>>>()?;
    let mut feeds = [boot, reset].concat();
    if let Some(id) = top {
        feeds.push(format!("{id}.1"));
    }
    if switched {
        feeds.extend(chip(&pins)?);
    }
    add(
        "buttons",
        feeds,
        returns,
        number(budget, "boot_reset_extra_ma")?,
        if switched {
            "Both contacts and NRST pull-up as steady DC pressure. Arbitrary split between external bias and controller feeds, no discharge impulse."
        } else {
            "Both 10k switch closures as steady contact pressure. Does not include NRST capacitor discharge."
        },
    )?;
    if let Some(id) = held {
        add(
            "preload",
            vec![format!("{id}.1")],
            vec![format!("{id}.2")],
            number(&x["preload"], "max_ma")?,
            "Fixed minimum-load resistor at maximum rail and minimum resistance.",
        )?;
    }
    domains.push(json!({"name":"input","net":"VIN","source":upstream,"feed":[source("IN")?],"returns":[source("GND")?],
 "nominal_v":v_in,"current_a":total*1e-3+iq_ua*1e-6,"basis":"Series LDO current plus ground-current pressure. EN leakage lumped at IN."}));

    if dual.is_object() {
        let id = text(dual, "reg")?;
        let pre = text(dual, "preload")?;
        let aux = [format!("{id}.5"), format!("{id}.2")];
        let current = number(budget, "external_ma")? * 1e-3;
        let bias = number(&x["preload"], "max_ma")? * 1e-3;
        domains.push(json!({"name":"reference","net":"VCC","source":main,"feed":ext,"returns":ret,"nominal_v":rail,"current_a":0.0,"basis":"Unloaded logic reference monitor banks. VEXT is the only external source."}));
        domains.push(json!({"name":"external","net":"VEXT","source":aux,"feed":[dual["port"][0]],"returns":[dual["port"][1]],"nominal_v":rail,"current_a":current,"basis":"Single designated load pair."}));
        domains.push(json!({"name":"external_bias","net":"VEXT","source":aux,"feed":[format!("{pre}.1")],"returns":[format!("{pre}.2")],"nominal_v":rail,"current_a":bias,"basis":"Minimum-load bias."}));
        domains.push(json!({"name":"input_external","net":"VIN","source":upstream,"feed":[format!("{id}.1")],"returns":[format!("{id}.2")],"nominal_v":v_in,"current_a":current+bias+iq_ua*1e-6,"basis":"External LDO input plus ground-pressure allowance."}));
    }
    Ok(json!(domains))
}
