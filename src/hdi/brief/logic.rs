//! Controlled supply, clock, JTAG and grouped parallel interfaces.
use super::*;
use units::{count, exact, measure, normalize, tolerance};

pub(super) fn compile(r: &Brief, size: [u64; 2]) -> Res<(Value, Value, Value)> {
    if r.layers != 4
        || r.core_ma.is_some()
        || r.can_ma.is_some()
        || r.rs485_ma.is_some()
        || r.baud.is_some()
        || r.portfolio.is_some()
    {
        return Err("E_CONFLICT FPGA carrier needs four layers and no unrelated parameters".into());
    }
    let mut facts = json!({});
    let mut ports = vec![];
    let mut source = vec![];
    let mut names = Set::new();
    for raw in r
        .text
        .split(['。', '，', '；', ',', ';', '、', '\n'])
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        let clause = normalize(raw)?;
        source.push(raw);
        let (k, value) = if matches!(clause.as_str(), "FPGA外围板" | "FPGA载板") {
            ("carrier", json!(true))
        } else if let Some(v) = clause.strip_suffix("供电") {
            let (s, t) = tolerance(v, "V")?;
            ("power", json!([s, t]))
        } else if let Some(v) = clause.strip_prefix("外部时钟") {
            (
                "clock_hz",
                json!(exact(measure(v, "Hz", 1.)?, "input rate")?),
            )
        } else if let Some(v) = clause.strip_prefix("JTAG") {
            ("jtag_hz", json!(exact(measure(v, "Hz", 1.)?, "JTAG rate")?))
        } else if matches!(clause.as_str(), "普通去耦" | "重负载去耦") {
            ("high_load", json!(clause == "重负载去耦"))
        } else if let Some((bits, rest)) = clause.split_once("位GPIO组") {
            let (id, bank) = rest
                .split_once("限定Bank")
                .map_or((rest, None), |(n, b)| (n, Some(b)));
            let bits = count(bits)?;
            require(
                !id.is_empty()
                    && id.len() <= 20
                    && id.bytes().all(|x| x.is_ascii_alphanumeric() || x == b'_')
                    && names.insert(id.to_ascii_uppercase())
                    && bits.as_u64().is_some_and(|n| n <= 32)
                    && bank.is_none_or(|s| s.len() == 1 && s.as_bytes()[0].is_ascii_digit()),
                "GPIO name, width or bank",
            )?;
            ports.push(json!({"name":id,"bank":bank,"bits":bits}));
            continue;
        } else {
            return Err(format!("E_UNSUPPORTED FPGA clause {raw}"));
        };
        if facts.get(k).is_some() {
            return Err(format!("E_CONFLICT duplicate FPGA {k}"));
        }
        facts[k] = value;
    }
    fields(&facts, "power clock_hz jtag_hz high_load", "carrier")?;
    if ports.is_empty() {
        return Err("E_MISSING GPIO groups".into());
    }
    facts["ports"] = json!(ports);
    let q = json!({"op":"fpga_carrier","size_um":size,"layers":r.layers,"stage":"design","supply_v":facts["power"][0],
        "input_tolerance":facts["power"][1],"ports":ports,"clock_hz":facts["clock_hz"],"jtag_hz":facts["jtag_hz"],
        "high_load":facts["high_load"]});
    Ok((
        q,
        json!({"facts":facts,"clauses":source}),
        json!({"io_standard":"LVCMOS33","clock":"external_single_ended","jtag_duty":0.5}),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn grouped_io_and_units() {
        let q: Value =
            serde_json::from_str(include_str!("../../../examples/acceptance/fpga-brief.json"))
                .unwrap();
        let text = q["text"].as_str().unwrap();
        let mut input = q.clone();
        input["stage"] = json!("compile");
        let base = run(&input, None).unwrap();
        assert_eq!(base["spec"]["ports"][1]["bank"], "3");
        input["text"] = json!(
            text.replace("12 MHz", "12000 kHz")
                .replace("3.3 V", "3300 mV")
        );
        assert_eq!(base["spec"], run(&input, None).unwrap()["spec"]);
        for invalid in [
            text.replace("JTAG 5 MHz，", ""),
            text.replace("组 B", "组 a"),
            text.replace("12 MHz", "1 2 MHz"),
            format!("{text}隔离。"),
            format!("{text}普通去耦。"),
        ] {
            input["text"] = json!(invalid);
            assert!(run(&input, None).is_err());
        }
    }
}
