//! Static signal budgets. Keep absolute operating/extrapolation ranges
//! separate from guaranteed high/low thresholds and pin load capacity.
use super::*;

pub(super) fn bound(data: &Value, field: &str, range: [f64; 2], minimum: bool) -> Res<f64> {
    let [k, b]: [f64; 2] = parse(&data[field])?;
    let [lo, hi] = range.map(|v| k * v + b);
    Ok(if minimum { lo.min(hi) } else { lo.max(hi) })
}

pub(super) struct Level {
    nominal: [f64; 2],
    hi: f64,
    lo: f64,
    voltage: f64,
    test: f64,
    resistance: f64,
    pub current: f64,
}
impl Level {
    pub(super) fn measure(
        inv: &Inventory,
        d: &Card,
        r: &Card,
        src: &Terminal,
        sink: &Terminal,
        ohm: f64,
    ) -> Res<Self> {
        let tx = &inv.record["logic"][&src.mpn];
        let rx = &inv.record["logic"][&sink.mpn];
        let dr = d.logic.range_v;
        let rr = r.logic.range_v;
        require(
            spans(parse(&tx["supply_v"])?, dr) && spans(parse(&rx["supply_v"])?, rr),
            "logic supply outside range",
        )?;
        let current =
            src.bias_a + sink.bias_a + number(rx, "input_leak_ua")? * 1e-6 * sink.inputs as f64;
        let test = number(tx, "test_ma")? * 0.001 - current;
        let resistance = ohm + src.series + sink.series;
        let hi = bound(tx, "voh", dr, true)? - bound(rx, "vih", rr, false)?;
        let lo = bound(rx, "vil", rr, true)? - bound(tx, "vol", dr, false)?;
        let voltage = (bound(rx, "input_ceiling", rr, true)? - dr[1]).min(-bound(
            rx,
            "input_floor",
            rr,
            false,
        )?);
        let same = [number(&inv.record["policy"], "nominal_logic_v")?; 2];
        let nominal = [
            bound(tx, "voh", same, true)? - bound(rx, "vih", same, false)?,
            bound(rx, "vil", same, true)? - bound(tx, "vol", same, false)?,
        ];
        Ok(Self {
            hi,
            lo,
            voltage,
            test,
            current,
            resistance,
            nominal,
        })
    }

    pub(super) fn screen(&self, return_v: f64, signal: &str, holds: &mut Vec<String>) -> Value {
        let drop = self.resistance * self.current + return_v;
        let high = self.hi - drop;
        let low = self.lo - drop;
        for (margin, name) in [
            (self.test, "driver_load"),
            (high, "high_margin"),
            (low, "low_margin"),
            (self.voltage, "input_range"),
        ] {
            if margin < 0. {
                holds.push(format!("{signal}.{name}"));
            }
        }
        json!({"high_margin_v":high,"low_margin_v":low,"input_domain_margin_v":self.voltage,
         "nominal_high_margin_v":self.nominal[0]-drop,"nominal_low_margin_v":self.nominal[1]-drop,
         "load_ma":self.current*1e3,"drive_margin_ma":self.test*1e3,"series_and_wire_ohm":self.resistance,
         "drop_v":drop,"return_allowance_v":return_v})
    }
}

pub(super) fn timing(
    inv: &Inventory,
    link: &Link,
    host: &Card,
    device: &Card,
    port: &Port,
    h: &Choices,
    d: &Choices,
) -> V {
    let rate = link.rate_hz as f64;
    if link.protocol == "uart" {
        require(
            rate <= number(&device.design["rate_bps"], "rs485")?,
            "RS485 data rate",
        )?;
        return Ok(json!({"requested_bps":rate,"baud_error_verified":false,
        "direction":"DIR high transmit, low receive. RX valid only in receive. No turnaround or startup proof."}));
    }
    let s = &host.design["selected"];
    let adc = &device.design["electrical"]["schedule"];
    let source = &h["SCLK"][0];
    let tx = &inv.record["logic"][&source.mpn];
    let rx = &inv.record["logic"][&d["SCLK"][0].mpn];
    let [lo, hi]: [f64; 2] = parse(&tx["hsi_fraction"])?;
    let slow = rate * (1. + lo);
    let fast = rate * (1. + hi);
    let (i, domain) = match source.group.as_str() {
        "SPI1" => (0, "apb2"),
        "SPI2" => (1, "apb1"),
        _ => return Err("E_CABLE clock source".into()),
    };
    let clk = &s["clock"];
    let c = &inv.books["bga"].interfaces;
    let base = number(s, "nominal_hz")? / number(clk, domain)?;
    let old = parse::<f64>(&s["spi_hz"][i])?;
    let divider = base / rate;
    require(
        clk == &c["clock"]
            && s["mpn"] == source.mpn
            && (base
                * number(clk, "m")?
                * number(clk, "p")?
                * number(clk, "ahb")?
                * number(clk, domain)?
                - number(clk, "source_hz")? * number(clk, "n")?)
            .abs()
                < 1e-5
            && old == base / number(clk, &format!("spi{}_div", i + 1))?
            && (old == rate || port.allow_prescaler)
            && parse::<Vec<f64>>(&tx["spi_dividers"])?.contains(&divider),
        "controller SPI plan",
    )?;
    require(
        number(adc, "sclk_hz")? == rate && rx["spi_mode"] == device.design["mode"]["spi_mode"],
        "mismatched peripheral schedule or SPI mode",
    )?;
    let limit = number(rx, "spi_sclk_max_hz")?
        .min(number(&c["spi"]["max_hz_by_controller"], &source.group)?);
    let margin_ns = 0.5e9 / fast - number(rx, "spi_half_min_ns")?;
    let extra_us = number(adc, "serial_clocks")? * (1. / slow - 1. / rate) * 1e6;
    let remaining = number(adc, "remaining_host_us")? - extra_us;
    require(
        slow > 0. && lo <= 0. && hi >= 0. && fast <= limit && margin_ns >= 0. && remaining >= 0.,
        "SPI clock or sample throughput",
    )?;
    Ok(
        json!({"parent_hz":base,"old_hz":old,"prescaler":divider,"nominal_hz":rate,"changed":rate!=old,
       "mode":rx["spi_mode"],"sensitivity_hz":[slow,fast],"half_margin_ns":margin_ns,"slot_remaining_us":remaining,
       "scope":"Clock plan only. HSI range propagated to PLL as a sensitivity. No cable delay, setup/hold or software."}),
    )
}
