use super::*;
// Search AFIO variants jointly with ADC and GPIO. Additional reservations model
// coexisting firmware owners, they do not imply extra external circuits.
pub fn allocate(p: &V, n: usize) -> Res<V> {
    let file = catalog::root()?.join("mux/STM32F103C8T6.json");
    let mux: V = serde_json::from_str(&fs::read_to_string(file).map_err(err)?).map_err(err)?;
    let g = &mux["groups"];
    let mut base = Set::from(["PB2", "PA13", "PA14", "PA15", "PB3", "PB4"]);
    let mut exclusions = vec![];
    let mut claims = Set::from([1u64]);
    let mut units = Set::from(["ADC1", "TIM3", "SWD"]);
    ensure(p.get("reserve").is_none_or(V::is_array), "reserve list")?;
    let available = catalog::load("STM32F103C8T6", false)?;
    let mut owners = json!({});
    for r in list(&p["reserve"]) {
        ensure(
            r.is_object()
                && r.get("pins").is_none_or(V::is_array)
                && r.get("dma1").is_none_or(V::is_array),
            "reserve object",
        )?;
        if let Some(unit) = r.get("unit") {
            let name = s(unit);
            ensure(units.insert(name), "peripheral already reserved")?;
            let pins = if name == "CAN1" {
                json!(["PA11", "PA12"])
            } else {
                let row = ["uart", "spi", "i2c", "pwm", "irq", "debug"]
                    .iter()
                    .flat_map(|k| list(&g[*k]))
                    .find(|row| {
                        row["unit"] == *unit && r.get("config").is_none_or(|z| *z == row["config"])
                    })
                    .ok_or("E_SYSTEM unknown peripheral mapping")?;
                row["pins"].clone()
            };
            for pin in list(&pins) {
                let pad = available
                    .pins
                    .iter()
                    .find(|v| v.0 == s(pin))
                    .ok_or("E_SYSTEM unavailable port")?;
                ensure(base.insert(&pad.0), "alternate function conflict")?;
            }
            owners[name] = pins;
        }
        ensure(
            r.get("unit").is_some() || r.get("pins").is_some() || r.get("dma1").is_some(),
            "empty reservation",
        )?;
        for pin in list(&r["pins"]) {
            ensure(
                s(pin).starts_with('P')
                    && available.pins.iter().any(|v| v.0 == s(pin))
                    && base.insert(s(pin)),
                "pin reservation conflict",
            )?
        }
        for d in list(&r["dma1"]) {
            ensure(
                claims.insert(
                    d.as_u64()
                        .filter(|k| (1..=7).contains(k))
                        .ok_or("E_SYSTEM DMA1")?,
                ),
                "DMA1 conflict",
            )?
        }
    }
    for u in list(&g["uart"]) {
        let (tx, rx) = if u["unit"] == "USART1" {
            (4, 5)
        } else {
            (7, 6)
        };
        let mut taken = base.clone();
        let mut map = json!({"SWDIO":"PA13","SWCLK":"PA14","BOOT1":"PB2","TX":u["pins"][0],"RX":u["pins"][1]});
        if units.contains(s(&u["unit"]))
            || [tx, rx].iter().any(|i| claims.contains(i))
            || !list(&u["pins"]).iter().all(|v| taken.insert(s(v)))
        {
            exclusions.push(json!([u["unit"], u["config"], "pin or DMA"]));
            continue;
        }
        let mut scan = vec![];
        for a in list(&g["adc"]) {
            let pin = s(&a["pins"][0]);
            if taken.insert(pin) {
                let net = format!("ADC{}", scan.len());
                map[&net] = json!(pin);
                scan.push(json!({"pin":pin,"net":net,"channel":s(&a["unit"]).trim_start_matches("AIN").parse::<u8>().map_err(err)?}));
                if scan.len() == n {
                    break;
                }
            }
        }
        if scan.len() != n {
            exclusions.push(json!([u["unit"], "ADC unavailable"]));
            continue;
        }
        let gpio = [
            "PB0", "PB1", "PB5", "PB8", "PB9", "PB10", "PB11", "PB12", "PB13", "PB14", "PB15",
            "PA8",
        ];
        let mut free = gpio.into_iter().filter(|pin| !taken.contains(pin));
        for net in ["RUN", "DIR"] {
            map[net] = json!(free.next().ok_or("E_SYSTEM GPIO")?)
        }
        return Ok(
            json!({"pins":map,"adc":scan,"uart":u,"dma1":{"ADC1":1,"TX":tx,"RX":rx},"spare":free.collect::<Vec<_>>(),"excluded":exclusions,"owners":owners,"resources":{"EXTI":"reserve by unit and pad","bus":"reserved pin functions only, no attached loads implied","timers":["TIM3"],"debug":"SWD","boot":["BOOT0","PB2"],"reset":"NRST"},"reserved":p["reserve"],"source":mux["source"],
 "clock":{"sys":"HSI","pclk1_hz":8000000,"pclk2_hz":8000000,"adc_hz":4000000,"trigger":"TIM3.TRGO update","extsel":4,"psc":0},
 "init":["HSI ready","GPIO DIR low, SWD active","RCC ADC predivider /2","ADC stabilize, reset and calibrate","ADC1 scan + DMA1 circular","USART 8N1 DMA","TIM3 update last"],
 "direction":"DIR=1 transmit after enable guard, wait for USART TC before DIR=0 receive",
 "pending":["oscillator tolerance, baud drift","DMA interrupt latency","ADC calibration and phase","firmware not executed"]}),
        );
    }
    Err(format!("E_SYSTEM no joint allocation {exclusions:?}"))
}

// Verify allocated hardware resources against the physical package, including
// domain renaming and inactive inputs on a common PCB.
pub(super) fn contract(b: &crate::model::Board, fw: &V) -> Res<V> {
    fn node(b: &crate::model::Board, fw: &V, id: &str, nets: &V) -> Res<V> {
        let mut used = Set::new();
        let mut pins = json!({});
        let mcu = format!("{id}U1");
        let mpn = b
            .electrical
            .devices
            .get(&mcu)
            .ok_or("E_SYSTEM controller package")?;
        let device = &b.electrical.models[mpn];
        let map = fw["pins"].as_object().ok_or("E_SYSTEM pins")?;
        for (net, name) in map {
            let p = s(name);
            let physical = b.electrical.resolve(&format!("{mcu}.{p}"));
            let pad = b.pad(&physical)?;
            let target = nets[net].as_str().unwrap_or(net);
            ensure(
                pad.net == target && used.insert(p),
                "pin mux conflicts with routed terminal",
            )?;
            pins[net] = json!({"pin":name,"terminal":physical,"net":pad.net});
        }
        for pin in list(&fw["inactive"]) {
            let p = s(&pin["pad"]);
            ensure(
                used.insert(p)
                    && b.pad(&b.electrical.resolve(&format!("{mcu}.{p}")))?.net == pin["net"],
                "inactive input conflicts with active allocation",
            )?
        }
        let order = list(&fw["sampling"]["order"]);
        let adc = list(&fw["adc"]);
        ensure(order.len() == adc.len() && !order.is_empty(), "scan count")?;
        let mut channels = Set::new();
        let mut slots = vec![];
        for (rank, j) in order.iter().enumerate() {
            let logical = j
                .as_u64()
                .filter(|&k| k < adc.len() as u64)
                .ok_or("E_SYSTEM rank")? as usize;
            let c = &adc[logical];
            let ch = c["channel"].as_u64().ok_or("E_SYSTEM channel")?;
            let n = format!("ADC{logical}");
            ensure(
                channels.insert(ch)
                    && c["net"] == n
                    && c["pin"] == fw["pins"][&n]
                    && pins[&n].is_object(),
                "ADC rank, mux or logical net mismatch",
            )?;
            slots.push(json!({"rank":rank,"logical":logical,"physical":ch,"terminal":pins[&n]["terminal"],"net":pins[&n]["net"]}))
        }
        let mut dma = Set::new();
        for k in ["ADC1", "TX", "RX"] {
            ensure(
                fw["dma1"][k]
                    .as_u64()
                    .is_some_and(|n| (1..=7).contains(&n) && dma.insert(n)),
                "DMA resource collision",
            )?
        }
        ensure(
            fw["pins"]["SWDIO"] == "PA13"
                && fw["pins"]["SWCLK"] == "PA14"
                && fw["pins"]["TX"] == fw["uart"]["pins"][0]
                && fw["pins"]["RX"] == fw["uart"]["pins"][1],
            "debug or UART mux mismatch",
        )?;
        Ok(
            json!({"controller":mcu,"mpn":mpn,"device_sha256":device.digest,"pins":pins,"adc":slots,"inactive":fw["inactive"],"dma1":fw["dma1"],"clock":fw["clock"],"sampling":fw["sampling"],"link":fw["communication"],"source":fw["source"]}),
        )
    }
    let mut domains = vec![];
    if fw["adc"].is_array() {
        domains.push(node(b, fw, "", &V::Null)?)
    }
    for item in list(&fw["domains"]) {
        if item["fw"]["adc"].is_array() {
            domains.push(node(b, &item["fw"], s(&item["id"]), &item["nodes"])?)
        }
    }
    Ok(
        json!({"schema":"hardware-interface/1","domains":domains,"scope":"routed scanner interfaces and declared hardware resources","hardware_verified":false}),
    )
}
