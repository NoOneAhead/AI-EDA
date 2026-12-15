//! Assemble a host-facing RMII interface using the same PHY, magnetics and
//! device constraints as the controller. All copper is solved after placement.
use super::*;
mod bypass;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Port {
    op: String,
    size_mm: [f64; 2],
    layers: usize,
    supply_v: [f64; 2],
    speed_mbps: u32,
    clock: String,
    diff_ohm: [f64; 2],
    skew_ps: f64,
    stage: String,
    #[serde(default)]
    detail: bool,
}
impl Port {
    fn check(&self) -> Res<()> {
        let [lo, hi] = self.supply_v;
        let [a, b] = self.diff_ohm;
        require(
            self.op == "rmii_port"
                && matches!(self.layers, 4 | 6)
                && self.size_mm.iter().all(|v| {
                    (20.0..=300.0).contains(v) && (v * 1000. - (v * 1000.).round()).abs() < 1e-6
                })
                && matches!(self.speed_mbps, 10 | 100)
                && matches!(self.clock.as_str(), "on_board" | "external")
                && lo > 0.
                && lo <= hi
                && hi <= 5.5
                && (40.0..=150.).contains(&a)
                && a < b
                && b <= 160.
                && (1.0..=500.).contains(&self.skew_ps)
                && matches!(self.stage.as_str(), "netlist" | "place" | "review"),
            "RMII interface constraints",
        )?;
        Ok(())
    }
}

fn populate(s: &mut System, q: &Port) -> Res<()> {
    modules::ethernet(s)?;
    if q.clock == "on_board" {
        s.add(
            "XR",
            text(&s.i["clocks"], "rmii")?,
            &["V33", "GND", "REF50_DRV", "V33"],
        )?;
        s.smd("CXR", "c100n", "V33", "GND")?;
        s.group("XR", "bypass", Some("XR.4"), &["CXR"]);
        s.smd("RMC", "r33", "REF50_DRV", "REF50")?;
        s.smd("RPH", "r33", "REF50_DRV", "REF50_PHY")?;
        s.group("XR", "clock", Some("XR.3"), &["RMC", "RPH"]);
        s.near.push(json!(["XR.4", "CXR", 4500]));
    }
    s.header("JPWR", "two", &[("V33", "source"), ("GND", "source")])?;
    s.header(
        "JTX",
        "five",
        &[
            ("GND", "ground"),
            ("TXD0", "signal"),
            ("TXD1", "signal"),
            ("TXEN", "signal"),
            ("GND", "ground"),
        ],
    )?;
    let name = if q.clock == "on_board" {
        "REF50"
    } else {
        "REF50_PHY"
    };
    s.header(
        "JRX",
        "five",
        &[
            ("GND", "ground"),
            ("RXD0", "signal"),
            ("RXD1", "signal"),
            ("CRS_DV", "signal"),
            (name, "signal"),
        ],
    )?;
    s.header(
        "JCTL",
        "five",
        &[
            ("GND", "ground"),
            ("PHY_RST", "signal"),
            ("PHY_INT", "signal"),
            ("MDC", "signal"),
            ("MDIO", "signal"),
        ],
    )?;
    for i in 1..=5 {
        s.near.push(json!(["UPHY", format!("CE{i}"), 7500]));
    }
    for i in 0..4 {
        s.near.push(json!(["UPHY", format!("RT{i}"), 8000]));
    }
    Ok(())
}

fn request(q: &Port, s: &System, lib: &Value) -> V {
    let parts = assembly::mapped_parts(&s.a, lib)?;
    let pkg =
        &s.a.parts
            .iter()
            .find(|p| p["id"] == "JETH")
            .ok_or("E_BOOK jack")?["package"];
    let ext = parse::<i32>(&pkg["body"][1])? / 2 - parse::<i32>(&pkg["body_offset"][1])?;
    require((0..=4500).contains(&ext), "connector overhang")?;
    let over = ext + parse::<i32>(&pkg["court"])? + parse::<i32>(&pkg["tolerance"])?;
    let pair = |nets: [&str; 2], pins: [[&str; 2]; 2]| json!({"nets":nets,"pins":pins,"pitch":300,"skew":500,"free":10000,"reference":2,"stitch":2400,"max_stub_um":4000,"via_pitch_um":950,"transitions":2});
    let coupled = [
        pair(
            ["TX_P", "TX_N"],
            [["UPHY.21", "UPHY.20"], ["JETH.1", "JETH.2"]],
        ),
        pair(
            ["RX_P", "RX_N"],
            [["UPHY.23", "UPHY.22"], ["JETH.3", "JETH.6"]],
        ),
    ];
    let (cu, diel, planes) = if q.layers == 4 {
        (
            vec![18, 35, 35, 18],
            vec![100, 1200, 100],
            json!({"2":"GND","3":"GND"}),
        )
    } else {
        (
            vec![18; 6],
            vec![100, 160, 840, 160, 100],
            json!({"2":"GND","4":"V33","5":"GND"}),
        )
    };
    let board = json!({"size":q.size_mm.map(|v|(v*1000.).round() as i32),"process":"ML","line":150,"gap":150,"grid":100,
    "copper":cu,"dielectric":diel,"planes":planes,"ground":"GND","through_um":[300,250,550],"min_finished_um":250,"budget":30000,
    "strategy":"center","overhang":{"JETH":["top",over]},"parts":parts,"pairs":[],"coupled":coupled,"rules":{}});
    let mut placement = json!({"step":600,"beam":2,"budget":1600000,"corridor":8500,"npth":s.a.mounts,
     "edge":{"JETH":[["top",0,0]]},"near":s.near});
    for id in ["JTX", "JRX", "JCTL", "JPWR"] {
        placement["edge"][id] = json!([
            ["bottom", 5000, 0],
            ["left", 5000, 90],
            ["right", 5000, 270]
        ]);
    }
    Ok(json!({"op":"arrange","board":board,"placement":placement,"groups":s.groups}))
}

// Project a pair of differential terminal banks onto the board edge. Search
// short placement offsets about the mean mismatch of the two pair centres.
// The original pin coordinates and diameters come from the compiled board.
fn variants(req: &Value, b: &Board) -> Res<Vec<Value>> {
    let coord = |s: &str| {
        b.pins
            .iter()
            .find(|p| p.id == s)
            .map(|p| p.at.0)
            .ok_or_else(|| format!("E_BANK {s}"))
    };
    let mut total = 0_i64;
    let mut n = 0_i64;
    for c in &b.d.coupled {
        for i in 0..2 {
            total += i64::from(coord(&c.pins[1][i])? - coord(&c.pins[0][i])?);
            n += 1;
        }
    }
    require(n > 0, "missing pairs")?;
    let step = parse::<i32>(&req["placement"]["step"])?;
    let bias = (total as f64 / n as f64 / f64::from(step)).round() as i32;
    let sign = if bias == 0 { 1 } else { bias.signum() };
    let u =
        b.d.parts
            .iter()
            .find(|p| p.id == "UPHY")
            .ok_or("E_BANK PHY")?;
    let p = req["board"]["parts"]
        .as_array()
        .and_then(|v| v.iter().find(|p| p["id"] == "UPHY"))
        .ok_or("E_BANK package")?;
    let [w, h]: [i32; 2] = parse(&p["package"]["body"])?;
    let a = w / 2 + 2 * b.d.grid * 2;
    let k = h / 2 + 3 * step - b.d.grid / 2;
    let mut seen = Set::from([0]);
    let mut out = vec![];
    for slot in [
        bias,
        bias + sign,
        bias - sign,
        bias + 2 * sign,
        bias - 2 * sign,
    ] {
        if !seen.insert(slot) {
            continue;
        }
        let x = u.at.0 + slot * step;
        let y = u.at.1;
        if x < a || x + a > b.d.size.0 || y < k || y + k > b.d.size.1 {
            continue;
        }
        let mut attempt = req.clone();
        attempt["board"]["rules"]["window"]["UPHY"] = json!([[x - a, y - k], [x + a, y + k]]);
        out.push(attempt);
    }
    Ok(out)
}

fn scope(q: &Port) -> Value {
    json!({"full_trunk":true,"basis":"Correlated dielectric and etch perturbations. No external channel model.",
 "corners":[{"er":4.1,"dielectric_scale":1.0,"etch_um":0,"mesh_um":3.25},
            {"er":4.25,"dielectric_scale":0.96,"etch_um":-1,"mesh_um":3.25},
            {"er":3.95,"dielectric_scale":1.04,"etch_um":1,"mesh_um":3.25}],
 "min_ohm":q.diff_ohm[0],"max_ohm":q.diff_ohm[1],"max_delay_ps":1000,
 "max_skew_ps":q.skew_ps,"pair_ohm":{"TX_P":q.diff_ohm,"RX_P":q.diff_ohm}})
}

fn stack(q: &Port, solution: &Value) -> V {
    let mut board = solution["board"].clone();
    let link = scope(q);
    let dielectric: Vec<i32> = parse(&board["dielectric"])?;
    let end = dielectric.len() - 1;
    let mut best = None;
    let mut history = vec![];
    let (mut lo, mut hi) = (80, 120);
    let mut h = dielectric[0];
    for _ in 0..7 {
        board["dielectric"][0] = json!(h);
        board["dielectric"][end] = json!(h);
        board["dielectric"][end / 2] = json!(dielectric[end / 2] + 2 * (dielectric[0] - h));
        let check = query(
            &json!({"op":"check","board":board,"routes":solution["routes"],"link":link,"detail":true}),
            None,
        )?;
        require(
            check["geometry_drc"] == true && check["open"] == json!([]),
            "PHY copper changed",
        )?;
        let ([under, over], ranges) = screen::bounds(&check["link"])?;
        let ok = check["ok"] == true;
        let error = under.max(over);
        let row = json!({"outer_um":h,"ok":ok,"pairs":ranges,"error_fraction":error});
        history.push(row.clone());
        let rank = (!ok, error);
        if best.as_ref().is_none_or(|(old, _)| rank < *old) {
            best = Some((
                rank,
                json!({"key":check["link"]["board_key"],"board":board,"routes":solution["routes"],"open":[],"link":link,
               "ok":ok,"link_report":check["link"],"selected":row,"geometry_drc":true}),
            ));
        }
        if ok || error == 0. {
            break;
        }
        if under > over {
            lo = h + 1
        } else {
            hi = h - 1
        }
        if lo > hi {
            break;
        }
        h = (lo + hi) / 2;
    }
    let (_, mut v) = best.ok_or("E_LINK empty stack")?;
    v["stacks"] = json!(history);
    Ok(v)
}

fn screen_port(s: &System, q: &Port) -> V {
    let phy = s.book.get(text(&s.i["phy"], "mpn")?)?;
    let [low, high]: [f64; 2] = parse(&phy.limits["analog_v"])?;
    let [a, b] = q.supply_v;
    let clock = s.book.get(text(&s.i["clocks"], "rmii")?)?;
    let f = number(&clock.parameters, "frequency_hz")?;
    let ppm = number(&clock.parameters, "stability_ppm")?;
    let ma = number(&phy.limits, &format!("traffic_{}_typ_ma", q.speed_mbps))?;
    require(
        f == 50e6 && (0.0..=50.).contains(&ppm),
        "RMII frequency and stability",
    )?;
    let local = q.clock == "on_board";
    Ok(
        json!({"ok":a>=low && b<=high,"limits_v":[low,high],"headroom_v":[a-low,high-b],
    "typical_phy_and_magnetics_ma":ma,"max_ma":phy.limits["max_ma"],"clock":{"source":q.clock,
    "required_hz":f,"local_ppm":local.then_some(ppm),"direction_at_JRX_5":if local{"to_host"}else{"from_host"}},
    "scope":"Connector range only. Does not bound bead drop, line loss, receiver levels, strap timing or output loading."}),
    )
}

fn design(s: &System, q: &Port, lib: &Value, req: &Value) -> V {
    // Placement may first score V33 as an ideal sheet. The actual stack
    // is fixed before compiling, routing and checking each proposal.
    let mut seeds = vec![];
    if q.stage == "review" {
        let mut close = req.clone();
        close["placement"]["near"]
            .as_array_mut()
            .ok_or("E_BANK near")?
            .push(json!(["UPHY.6", "CE5.1", 3000]));
        if q.layers == 4 {
            close["board"]["planes"]["3"] = json!("V33");
        }
        seeds.push(close);
    }
    seeds.push(req.clone());
    let mut attempts = vec![];
    for seed in seeds {
        if q.stage == "review"
            && let Ok(placed) = arrange::arrange(&seed)
        {
            let b = Board::compile(parse(&placed["board"])?, lib)?;
            attempts.extend(variants(&seed, &b)?);
        }
        attempts.push(seed);
    }
    let mut seen = Set::new();
    let mut history = vec![];
    let mut best = None;
    let mut score = 0;
    let mut i = 0;
    while i < attempts.len() {
        let trial = attempts[i].clone();
        i += 1;
        let mut placed = match arrange::arrange(&trial) {
            Ok(v) => v,
            Err(e) => {
                history.push(json!({"stage":"placement","failure":e}));
                continue;
            }
        };
        placed["board"]["planes"] = req["board"]["planes"].clone();
        let b = Board::compile(parse(&placed["board"])?, lib)?;
        if !seen.insert(b.key.clone()) {
            continue;
        }
        assembly::verify_ports(&b, &s.a)?;
        if q.stage == "place" {
            return Ok(
                json!({"ok":true,"status":"placed","board":b.d,"key":b.key,"history":history}),
            );
        }
        let mut b = b;
        for round in 0..2 {
            let mode = "reserve";
            let job = json!({"op":"solve","board":b.d,"solver":"mixed","bus_access":mode,"bus_prune":true,"detail":true});
            let mut v = query(&job, None)?;
            let count = parse::<usize>(&v["connected"])?;
            history.push(json!({"placement":i-1,"key":b.key,"mode":mode,"budget":b.d.budget,"connected":count,"open":v["open"],"expanded":v["expanded"],
       "capture":v["diagnostic"]["capture"]}));
            if best.is_none() || count > score {
                score = count;
                best = Some(
                    json!({"ok":false,"board":b.d,"key":b.key,"open":v["open"],"routes":v["routes"],"status":"partial","placement_seed":trial}),
                );
            }
            if v["ok"] == true {
                let bypass = bypass::shorten(&b, &mut v, "UPHY.6", "CE5.1")?;
                let mut a = stack(q, &v)?;
                a["bypass"] = bypass;
                a["placement_seed"] = trial.clone();
                a["status"] = if a["ok"] == true {
                    json!("conditional")
                } else {
                    json!("link_failed")
                };
                a["history"] = json!(history);
                a["connected"] = json!(count);
                a["paired_routes"] = v["coupled"].clone();
                return Ok(a);
            }
            let Some([net]) = v["open"].as_array().map(Vec::as_slice) else {
                break;
            };
            let work = v["diagnostic"]["work"][net.as_str().ok_or("E_PHY open")?]
                .as_u64()
                .unwrap_or(0);
            if round != 0 || work * 10 < b.d.budget as u64 * 9 {
                break;
            }
            // One bounded retry only for a saturated last net. Keep both
            // budgets visible. No changes to stack, geometry or rules.
            placed["board"]["budget"] = json!(b.d.budget * 2);
            b = Board::compile(parse(&placed["board"])?, lib)?;
        }
    }
    let mut a = best.unwrap_or_else(|| json!({"ok":false,"status":"placement_failed"}));
    a["history"] = json!(history);
    a["connected"] = json!(score);
    Ok(a)
}

pub(in crate::hdi) fn validate(v: &Value) -> Res<()> {
    parse::<Port>(v)?.check()
}
pub(in crate::hdi) fn run(input: &Value) -> V {
    let q: Port = parse(input)?;
    q.check()?;
    let book = load()?;
    let lib = library()?;
    let mut s = System {
        book: &book,
        a: Assembly::default(),
        i: &book.interfaces,
        near: vec![],
        groups: vec![],
        keepout: json!({}),
    };
    populate(&mut s, &q)?;
    let req = request(&q, &s, &lib)?;
    review::binding(
        &s,
        &req,
        &lib,
        q.layers,
        &[("V33", "JPWR.1"), ("GND", "JPWR.2"), ("E33", "FE.2")],
    )?;
    let limits = screen_port(&s, &q)?;
    let mut v = if limits["ok"] != true {
        json!({"status":"supply_range","ok":false})
    } else if q.stage == "netlist" {
        json!({"status":"netlist","ok":true})
    } else {
        design(&s, &q, &lib, &req)?
    };
    v["parts"] = json!(s.a.bom.len());
    v["nets"] = json!(s.a.nets.len());
    v["nc"] = json!(s.a.nc.len());
    v["electrical"] = limits;
    v["qualified"] = json!(false);
    v["measured"] = json!(false);
    v["production"] = json!(false);
    v["unknown"] = json!([
        "external_clock_and_io_loading",
        "source_current_and_dc_thermal",
        "isolation_and_emc",
        "reset_straps_and_partner",
        "bypass_effective_capacitance",
        "production"
    ]);
    if q.detail {
        v["request"] = req;
        v["schematic"] = json!({"bom":s.a.bom,"nets":s.a.nets,"nc":s.a.nc});
        v["source"] = input.clone();
    } else {
        v["attempts"] = json!(v["history"].as_array().map_or(0, Vec::len));
        let fields = v.as_object_mut().ok_or("E_PHY invalid response")?;
        for k in [
            "board",
            "routes",
            "link",
            "link_report",
            "history",
            "placement_seed",
            "stacks",
            "paired_routes",
        ] {
            fields.remove(k);
        }
    }
    Ok(v)
}
#[cfg(test)]
mod tests {
    use super::*;
    fn request() -> Value {
        serde_json::from_str(include_str!("../../../examples/acceptance/rmii-port.json")).unwrap()
    }
    fn brief() -> Value {
        serde_json::from_str(include_str!("../../../examples/acceptance/rmii-brief.json")).unwrap()
    }
    #[test]
    fn requirements_are_structured_and_fail_closed() {
        let mut b = brief();
        b["stage"] = json!("compile");
        let ans = brief::run(&b, None).unwrap();
        let spec = &ans["spec"];
        assert_eq!(spec["op"], "rmii_port");
        assert_eq!(spec["clock"], "on_board");
        assert_eq!(spec["speed_mbps"], 100);
        assert_eq!(spec["skew_ps"], 50.0);
        let origin = b["text"].as_str().unwrap().to_string();
        for txt in [
            origin.replace("100 Mbit/s", "1 Gbit/s"),
            origin.replace("50 MHz", "25 MHz"),
            origin.replace("板载时钟", ""),
            origin.replace("±5%", "±5000%"),
            format!("{origin}外部时钟50MHz。"),
            format!("{origin}输出100V。"),
        ] {
            b["text"] = json!(txt);
            assert!(brief::run(&b, None).is_err());
        }
    }
    #[test]
    fn supply_outside_analogue_limits_stays_blocked() {
        let mut q = request();
        q["supply_v"] = json!([2.9, 3.6]);
        let reply = run(&q).unwrap();
        assert_eq!(reply["ok"], false);
        assert_eq!(reply["status"], "supply_range");
        assert!(reply.get("routes").is_none());
        q["routes"] = json!([]);
        assert!(run(&q).is_err());
    }
    #[test]
    fn independent_clock_sources_do_not_share_stale_terminals() {
        let mut q = request();
        q["stage"] = json!("netlist");
        let local = run(&q).unwrap();
        assert!(local["schematic"]["bom"]["XR"].is_string());
        assert_eq!(
            local["electrical"]["clock"]["direction_at_JRX_5"],
            "to_host"
        );
        q["clock"] = json!("external");
        let ext = run(&q).unwrap();
        assert!(ext["schematic"]["bom"].get("XR").is_none());
        assert!(ext["schematic"]["nets"].get("REF50_DRV").is_none());
        assert_eq!(
            ext["electrical"]["clock"]["direction_at_JRX_5"],
            "from_host"
        );
        let pins: Vec<String> = parse(&ext["schematic"]["nets"]["REF50_PHY"]).unwrap();
        assert!(
            pins.len() == 2
                && pins.iter().any(|s| s == "JRX.5")
                && pins.iter().any(|s| s == "UPHY.5")
        );
    }
}
