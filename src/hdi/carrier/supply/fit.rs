//! Explore topology changes on a verified source snapshot. Never mutate the
//! source or let scalar power solvers silently choose one pad in a pin bank.
use super::*;
mod layout;
mod position;
type Strings = Map<String, String>;
type Nets = Map<String, Vec<String>>;
type Bypass = (String, String, i32, i32);
type Near = (String, String, i32);
const REVIEW: &str = include_str!("../../../../library/mcu_fit56/parts.sha256");

fn verified_book() -> Res<Book> {
    let library = crate::catalog::root()?.join("mcu_fit56");
    let body =
        fs::read_to_string(library.join("parts.json")).map_err(|e| format!("E_FIT book: {e}"))?;
    require(hash(&body) == REVIEW.trim(), "fit unreviewed revision")?;
    let book = Book::read("mcu_fit56", "MCUSupplyFit/1")?;
    for r in book.parts.values() {
        r.screen(150, 80, 250)?;
    }
    Ok(book)
}

fn check_partition(
    bom: &Strings,
    nets: &Nets,
    nc: &[String],
    parts: &[Value],
    roles: &Strings,
    aliases: &Strings,
) -> Res<()> {
    let mut terminals = Strings::new();
    for (net, pads) in nets {
        require(!net.is_empty() && !pads.is_empty(), "empty rail")?;
        for pad in pads {
            require(
                terminals.insert(pad.clone(), net.clone()).is_none(),
                "repeated pad",
            )?;
        }
    }
    for pad in nc {
        require(
            terminals.insert(pad.clone(), String::new()).is_none(),
            "tied NC",
        )?;
    }
    let mut seen = Set::new();
    let mut owners = Set::new();
    for p in parts {
        let id = text(p, "id")?;
        require(
            owners.insert(id) && bom.get(id).is_some_and(|m| p["mpn"] == *m),
            "fit component identity",
        )?;
        let mut bound = 0;
        for site in p["package"]["sites"].as_array().ok_or("E_FIT sites")? {
            let key = site[0].as_str().ok_or("E_FIT site")?;
            let pad = format!("{id}.{key}");
            let net = terminals.get(&pad).ok_or("E_FIT terminal")?;
            require(
                roles.contains_key(&pad) && aliases.get(&pad) == Some(&pad) && seen.insert(pad),
                "fit terminal coverage",
            )?;
            if net.is_empty() {
                require(p["bind"].get(key).is_none(), "NC bound")?;
            } else {
                require(p["bind"][key] == *net, "fit net mismatch")?;
                bound += 1;
            }
        }
        require(
            p["bind"].as_object().is_some_and(|v| v.len() == bound),
            "unknown pin",
        )?;
    }
    require(
        seen.len() == roles.len()
            && terminals.len() == seen.len()
            && owners.len() == bom.len()
            && aliases.values().all(|v| seen.contains(v)),
        "fit partition",
    )
}
fn id_of(pad: &str) -> &str {
    pad.split_once('.').map_or("", |x| x.0)
}
fn one(rows: &[Bypass], pin: &str) -> Res<String> {
    let mut a = rows.iter().filter(|r| r.1 == pin);
    let lead = a.next().ok_or("E_FIT missing bypass")?;
    let id = id_of(&lead.0);
    require(
        a.next().is_none()
            && !id.is_empty()
            && lead.0 == format!("{id}.1")
            && lead.2 > 0
            && lead.3 >= lead.2,
        "fit bypass attribution",
    )?;
    Ok(id.into())
}
struct Stage {
    id: String,
    net: String,
    cin: String,
    cout: String,
    pressure: f64,
    preload: f64,
    open_branches: Vec<String>,
}
struct Old {
    bom: Strings,
    nets: Nets,
    nc: Vec<String>,
    parts: Vec<Value>,
    roles: Strings,
    map: Strings,
    bypass: Vec<Bypass>,
    near: Vec<Near>,
    rules: Value,
    stages: Vec<Stage>,
    input: [f64; 2],
    out: [f64; 2],
}
impl Old {
    fn read(src: &Value, book: &Book) -> Res<Self> {
        let pcb = &src["board"];
        let audit = &src["supply_audit"];
        let schem = &src["schematic"];
        let bom: Strings = parse(&schem["bom"])?;
        let parts: Vec<Value> = parse(&pcb["parts"])?;
        let roles: Strings = parse(&src["roles"])?;
        let map: Strings = parse(&src["terminal_map"])?;
        let nets: Nets = parse(&schem["nets"])?;
        let nc: Vec<String> = parse(&schem["nc"])?;
        check_partition(&bom, &nets, &nc, &parts, &roles, &map)?;
        let rules = pcb["rules"].clone();
        require(
            pcb["gap"] == 150
                && pcb["ground"] == "GND"
                && pcb["locked"] == json!([])
                && rules["fixed"] == json!([])
                && rules["heat"] == json!({})
                && rules["attract"] == json!([]),
            "fit process, fixed or derived constraint present",
        )?;
        let near: Vec<Near> = parse(&rules["near"])?;
        let bypass: Vec<Bypass> = parse(&src["bypass"])?;
        let mut covered = Set::new();
        for (cap, pin, max, _) in &bypass {
            require(
                covered.insert(cap)
                    && nets.values().any(|v| v.contains(cap) && v.contains(pin))
                    && near.contains(&(cap.clone(), pin.clone(), *max)),
                "fit bypass link",
            )?;
        }
        require(
            nets.contains_key("VIN") && nets.contains_key("GND"),
            "fit rail names",
        )?;
        let input: [f64; 2] = parse(&audit["input_connector_v"])?;
        let out: [f64; 2] = parse(&audit["output_spec_v"])?;
        require(
            input[0] > 0. && input[0] <= input[1] && out[0] > 0. && out[0] < out[1],
            "fit requested rails",
        )?;
        let cfg = &book.interfaces["from"];
        let old = text(cfg, "mpn")?;
        let mut stages = vec![];
        let mut distinct = Set::new();
        for (id, m) in &bom {
            if m != old {
                continue;
            }
            let q = parts
                .iter()
                .find(|p| p["id"] == *id)
                .ok_or("E_FIT regulator")?;
            let net = text(&q["bind"], "5")?;
            require(
                distinct.insert(net)
                    && net != "VIN"
                    && net != "GND"
                    && q["bottom"] == false
                    && q["bind"] == json!({"1":"VIN","2":"GND","3":"VIN","5":net})
                    && nc.contains(&format!("{id}.4")),
                "fit DBV assignment",
            )?;
            for (leg, tag, role) in [
                (1, "IN", "power_in"),
                (2, "GND", "ground_in"),
                (3, "EN", "input"),
                (4, "NC", "nc"),
                (5, "OUT", "source(3.3V)"),
            ] {
                let pin = format!("{id}.{leg}");
                require(
                    map.get(&format!("{id}.{tag}")) == Some(&pin)
                        && roles.get(&pin).is_some_and(|r| r == role),
                    "fit DBV function",
                )?;
            }
            let cin = one(&bypass, &format!("{id}.1"))?;
            let cout = one(&bypass, &format!("{id}.5"))?;
            let bulk = text(cfg, "local_bulk")?;
            for (key, rail) in [(&cin, "VIN"), (&cout, net)] {
                require(
                    bom.get(key).is_some_and(|m| m == bulk)
                        && nets[rail].contains(&format!("{key}.1"))
                        && nets["GND"].contains(&format!("{key}.2")),
                    "fit old bypass polarity",
                )?;
            }
            let demand = &audit["demand"]["rails"][net];
            let pressure = number(demand, "pressure_ma")?;
            let total: f64 = audit["domains"]
                .as_array()
                .ok_or("E_FIT rails")?
                .iter()
                .filter(|v| v["net"] == net)
                .map(|d| {
                    let a = number(d, "current_a")?;
                    require(
                        d["source"] == json!([format!("{id}.5"), format!("{id}.2")]) && a >= 0.,
                        "fit old rail source",
                    )?;
                    Ok::<_, String>(1000. * a)
                })
                .collect::<Res<Vec<_>>>()?
                .iter()
                .sum();
            require(
                pressure > 0. && (pressure - total).abs() < 1e-9,
                "fit current",
            )?;
            let pre_id = if audit["split"]["reg"] == *id {
                text(&audit["split"], "preload")?
            } else {
                text(&audit["preload"], "id")?
            };
            let pre = &demand["branches"][format!("{pre_id}.1")];
            let ohms: [f64; 2] = parse(&pre["evidence"]["ohm"])?;
            require(
                ohms[1] >= ohms[0]
                    && ohms[0] > 0.
                    && pre["scope"] == "series_resistance"
                    && pre["mpn"] == bom.get(pre_id).ok_or("E_FIT preload")?.as_str()
                    && nets[net].contains(&format!("{pre_id}.1"))
                    && nets["GND"].contains(&format!("{pre_id}.2")),
                "fit preload assignment",
            )?;
            let open_branches: Vec<String> = parse(&demand["missing"])?;
            let actual = demand["branches"]
                .as_object()
                .ok_or("E_FIT demand")?
                .iter()
                .filter_map(|(k, b)| b["max_ma"].is_null().then_some(k))
                .collect::<Set<_>>();
            require(
                demand["upper_ma"].is_null()
                    && open_branches.iter().collect::<Set<_>>() == actual
                    && actual.len() == open_branches.len()
                    && actual.contains(&format!("{cout}.1")),
                "fit missing branches",
            )?;
            stages.push(Stage {
                id: id.clone(),
                net: net.into(),
                cin,
                cout,
                pressure,
                preload: out[0] * 1000. / ohms[1],
                open_branches,
            });
        }
        require(!stages.is_empty() && stages.len() <= 2, "fit power trees")?;
        Ok(Self {
            bom,
            nets,
            nc,
            parts,
            roles,
            map,
            bypass,
            near,
            rules,
            stages,
            input,
            out,
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Choice {
    regulator: String,
    output_options: Vec<Option<String>>,
}

fn assignment(rec: &Value, rail: &str) -> Res<(Vec<String>, Vec<String>)> {
    let groups = &rec["terminal_groups"];
    let mut names = vec![String::new(); 9];
    let mut roles = names.clone();
    for (group, net, role) in [
        ("open", "", "unused"),
        ("input", "VIN", "power_in"),
        ("enable", "VIN", "input"),
        ("ground", "GND", "ground_in"),
        ("output", rail, "source(3.3V)"),
    ] {
        for pin in parse::<Vec<usize>>(&groups[group])? {
            require(
                (1..=9).contains(&pin) && roles[pin - 1].is_empty(),
                "fit pin group",
            )?;
            names[pin - 1] = net.into();
            roles[pin - 1] = role.into();
        }
    }
    require(roles.iter().all(|x| !x.is_empty()), "incomplete pin group")?;
    Ok((names, roles))
}

fn stage_ports(s: &Stage, limits: &Value) -> Res<Map<String, Vec<String>>> {
    let mut banks = Map::new();
    for key in ["input", "enable", "output", "ground", "open"] {
        let pads = parse::<Vec<usize>>(&limits["terminal_groups"][key])?
            .iter()
            .map(|i| format!("{}.{i}", s.id))
            .collect::<Vec<_>>();
        require(!pads.is_empty(), "empty bank")?;
        banks.insert(key.into(), pads);
    }
    Ok(banks)
}

fn propose(book: &Book, old: &Old, choice: &Choice, which: &[Option<String>]) -> V {
    let mut delta = Assembly::default();
    let reg = book.get(&choice.regulator)?;
    let specs = &reg.limits;
    let vin: [f64; 2] = parse(&specs["tolerance_input_v"])?;
    let load: [f64; 2] = parse(&specs["tolerance_load_ma"])?;
    let volts: [f64; 2] = parse(&specs["output_v"])?;
    let mut role_patch = Strings::new();
    let mut banks = Map::<String, Value>::new();
    let mut shift = Map::<String, Vec<String>>::new();
    let mut checks = vec![];
    let mut holds = vec![];
    let mut fail = vec![];
    for (s, option) in old.stages.iter().zip(which) {
        let (assign, roles) = assignment(specs, &s.net)?;
        delta.add(
            book,
            &s.id,
            &choice.regulator,
            Assignment::ordered(&assign.iter().map(String::as_str).collect::<Vec<_>>()),
        )?;
        for (k, r) in roles.into_iter().enumerate() {
            role_patch.insert(format!("{}.{}", s.id, k + 1), r);
        }
        let ports = stage_ports(s, specs)?;
        for (leg, bank) in [(1, "input"), (2, "ground"), (3, "enable"), (5, "output")] {
            shift.insert(format!("{}.{leg}", s.id), ports[bank].clone());
        }
        let old_cap = old.bom.get(&s.cout).ok_or("E_FIT cap")?;
        // Conditional high-input Iout loss only. IGND / ISHDN upper bounds unavailable.
        let iout_w = (old.input[1] - volts[0]) * s.pressure / 1000.;
        let mut tests = Value::Null;
        if let Some(mpn) = option {
            let cap = book.get(mpn)?;
            require(
                cap.parameters["polarity_positive"] == 1 && cap.functions.len() == 2,
                "fit capacitor terminals",
            )?;
            delta.add(book, &s.cout, mpn, Assignment::ordered(&[&s.net, "GND"]))?;
            for i in 1..=2 {
                role_patch.insert(format!("{}.{i}", s.cout), "passive".into());
            }
            let c = &cap.limits;
            let low = number(&cap.parameters, "capacitance_uf")?
                * (1. - number(c, "tolerance_pct")? / 100.)
                * (1. + number(c, "c_change_min_pct_minus55c_15min")? / 100.);
            let esr =
                number(c, "esr_max_mohm_100khz_25c")? * number(c, "esr_multiplier_minus55c_15min")?;
            let rating = number(c, "rated_v")?;
            tests = json!({"minus55c_15min_uf_screen":low,"minus55c_15min_mohm_screen":esr,
                "plus85c_15min_ua":number(c,"dcl_max_ua_25c")?*number(c,"dcl_multiplier_85c_15min")?,
                "nominal_dedicated_voltage_margin_v":rating-old.out[1],"operating_esr_max_mohm":c["esr_operating_max_mohm"],
                "operating_min_uf":c["effective_min_uf"],"operating_leakage_max_ua":c["leakage_operating_max_ua"]});
            if rating < old.out[1]
                || low < number(specs, "c_out_effective_min_uf")?
                || esr > number(specs, "c_out_esr_max_mohm")?
            {
                fail.push(json!({"rail":s.net,"code":"CAP_POINT_OUTSIDE"}));
            }
            if c["surge_verified"] != true {
                holds.push(json!({"rail":s.net,"code":"POLAR_SURGE_REVERSE","id":s.cout}));
            }
        }
        let before_copper = [
            (volts[0] - old.out[0]) * 1000.,
            (old.out[1] - volts[1]) * 1000.,
        ];
        let inside = [
            old.input[0] > vin[0] && old.input[1] < vin[1],
            s.pressure > load[0] && s.pressure < load[1],
            s.preload > load[0],
            before_copper.iter().all(|x| *x > 0.),
        ];
        for (k, name) in ["INPUT", "PRESSURE", "PRELOAD", "SOURCE_BUDGET"]
            .iter()
            .enumerate()
        {
            if !inside[k] {
                fail.push(json!({"rail":s.net,"code":name}));
            }
        }
        checks.push(json!({"rail":s.net,"connector_inside":inside[0],"old_pressure_ma":s.pressure,"pressure_inside":inside[1],
           "preload_conditional_min_ma":s.preload,"preload_inside":inside[2],"source_window_v":volts,"load_term_pressure_w":iout_w,"ground_term_w":null,
           "before_copper_margin_mv":before_copper,"output_part":option.as_ref().unwrap_or(old_cap),"output_points_only":tests}));
        for (key, absent) in [
            ("ACTIVE_CURRENT", !s.open_branches.is_empty()),
            (
                "GROUND_SHDN_OPERATING",
                specs["loaded_ground_max_ua"].is_null() || specs["shdn_work_upper_ua"].is_null(),
            ),
            ("LIMIT_FOLDBACK", specs["foldback_verified"] != true),
            (
                "CONTINUOUS_JUNCTION",
                specs["continuous_junction_verified"] != true,
            ),
            (
                "OUTPUT_C_ESR_OPERATING",
                tests["operating_min_uf"].is_null() || tests["operating_esr_max_mohm"].is_null(),
            ),
            (
                "OUTPUT_DC_LEAKAGE",
                tests["operating_leakage_max_ua"].is_null(),
            ),
        ] {
            if absent {
                holds.push(json!({"rail":s.net,"code":key}));
            }
        }
        // Positive/return groups are constraints, not multiple independent
        // supplies. One input and one transfer per regulator, no equal split.
        banks.insert(
            s.net.clone(),
            json!({"id":s.id,"mpn":choice.regulator,"ports":ports,
            "cin":s.cin,"cout":s.cout,"old_unresolved_contacts":s.open_branches,
            "pressure_only_ma":s.pressure,"operating_max_ma":null,
            "transfer_count":1,"current_allocation":"unresolved","source_v":volts}),
        );
    }
    let swapped = |pin: &str| delta.bom.contains_key(id_of(pin));
    let mut bom = old.bom.clone();
    let mut nc = old
        .nc
        .iter()
        .filter(|p| !swapped(p))
        .cloned()
        .collect::<Vec<_>>();
    let mut map = old.map.clone();
    map.retain(|k, v| !swapped(k) && !swapped(v));
    let mut roles = old.roles.clone();
    roles.retain(|k, _| !swapped(k));
    let mut nets = old.nets.clone();
    for (net, pins) in &mut nets {
        pins.retain(|p| !swapped(p));
        pins.extend(delta.nets.get(net).into_iter().flatten().cloned());
        pins.sort();
    }
    nc.extend_from_slice(&delta.nc);
    nc.sort();
    roles.extend(role_patch);
    bom.extend(delta.bom.clone());
    let mut parts = vec![];
    for p in &old.parts {
        let id = text(p, "id")?;
        if !delta.bom.contains_key(id) {
            parts.push(json!({"id":id,"mpn":p["mpn"],"package":p["package"],"bottom":p["bottom"],"bind":p["bind"]}));
            continue;
        }
        let mut new = delta
            .parts
            .iter()
            .find(|q| q["id"] == id)
            .ok_or("E_FIT replacement")?
            .clone();
        new["bottom"] = json!(false);
        new["package"]["court"] = json!(
            p["package"]["court"]
                .as_u64()
                .ok_or("E_FIT courtyard")?
                .max(200)
        );
        for (i, label) in book.get(text(&new, "mpn")?)?.functions.iter().enumerate() {
            let pin = format!("{id}.{}", i + 1);
            require(
                map.insert(pin.clone(), pin.clone()).is_none()
                    && map.insert(format!("{id}.{label}"), pin).is_none(),
                "fit alias",
            )?;
        }
        parts.push(new);
    }
    check_partition(&bom, &nets, &nc, &parts, &roles, &map)?;
    let translate = |pin: &str| -> Res<Vec<String>> {
        if let Some(v) = shift.get(pin) {
            return Ok(v.clone());
        }
        require(
            !old.stages.iter().any(|s| s.id == id_of(pin)) && roles.contains_key(pin),
            "fit stale target",
        )?;
        Ok(vec![pin.to_owned()])
    };
    let mut near = vec![];
    for (p, q, d) in &old.near {
        for x in translate(p)? {
            for y in translate(q)? {
                near.push((x.clone(), y, *d));
            }
        }
    }
    let mut bypass = vec![];
    for (p, q, d, l) in &old.bypass {
        let targets = translate(q)?;
        require(
            nets.values()
                .any(|pins| pins.contains(p) && targets.iter().all(|k| pins.contains(k))),
            "fit bypass net",
        )?;
        bypass.push(json!({"capacitor":p,"supply_contacts":targets,"near_um":d,"max_route_um":l}));
    }
    let mut rules = old.rules.clone();
    rules["near"] = json!(near);
    let mut path_names = Set::new();
    for path in rules["power"]["paths"]
        .as_array_mut()
        .ok_or("E_FIT paths")?
    {
        let n = text(path, "net")?.to_owned();
        let mut given: Vec<String> = parse(&path["terminals"])?;
        given.sort();
        let mut before = old.nets.get(&n).ok_or("E_FIT net")?.clone();
        before.sort();
        require(
            given == before && path_names.insert(n.clone()),
            "fit partial or stale power rule",
        )?;
        path["terminals"] = json!(nets[&n]);
    }
    require(
        ["VIN", "GND"].iter().all(|n| path_names.contains(*n))
            && banks.keys().all(|n| path_names.contains(n)),
        "fit missing rail rule",
    )?;
    // These are invalidations intrinsic to a changed connection graph. Only
    // the parent pipeline can replace them with a fresh solved certificate.
    let mut invalidated = Vec::new();
    if old.nets.get("VIN") != nets.get("VIN") {
        invalidated.push("INPUT_PATH_AND_FILTER");
    }
    if banks.values().any(|stage| {
        stage["ports"]["output"]
            .as_array()
            .is_some_and(|pins| pins.len() > 1)
    }) {
        invalidated.push("MULTIPIN_PACKAGE_SHARING");
    }
    if parts.iter().any(|p| {
        p["package"]["lands"].as_object().is_some_and(|lands| {
            lands.values().any(|land| {
                land["paste_offsets"]
                    .as_array()
                    .is_some_and(|w| w.len() > 1)
            })
        })
    }) {
        invalidated.push("EP_THERMAL_STENCIL");
    }
    if old.bom != bom || old.nets != nets || old.roles != roles || old.rules != rules {
        invalidated.extend([
            "FRESH_LAYOUT_AND_CAM",
            "FRESH_DC_THERMAL_AND_SEQUENCE",
            "FRESH_BOM_AND_ERC",
        ]);
    }
    let ready = fail.is_empty() && holds.is_empty() && invalidated.is_empty();
    let status = if !fail.is_empty() {
        "FAIL"
    } else if !holds.is_empty() || !invalidated.is_empty() {
        "UNKNOWN"
    } else {
        "PENDING"
    };
    Ok(
        json!({"verified_geometry":{"record_screen":true,"terminal_partition":true,"expanded_power_paths":path_names},
        "conditions":checks,"violations":fail,"unverified":holds,"invalidated":invalidated,"status":status,
        "eligible_for_board":ready,"substitutions":delta.bom,"power_banks":banks,
        "schematic":{"bom":bom,"nc":nc,"nets":nets},"terminal_map":map,"roles":roles,"parts":parts,
        "rules":rules,"bypass_banks":bypass}),
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TrialQuery {
    op: String,
    source_json: String,
    #[serde(default)]
    place_and_route: bool,
    #[serde(default)]
    detail: bool,
}

pub(in crate::hdi) fn request(q: &Value) -> V {
    let job: TrialQuery = parse(q)?;
    require(
        job.source_json.len() <= 8 * 1024 * 1024,
        "oversized fit source",
    )?;
    let src = &serde_json::from_str::<Value>(&job.source_json)
        .map_err(|e| format!("E_FIT source: {e}"))?;
    require(job.op == "mcu_supply_trials", "operation")?;
    let b = Board::compile(parse(&src["board"])?, &crate::hdi::library()?)?;
    let routes: Vec<Run> = parse(&src["routes"])?;
    require(
        src["key"] == b.key
            && b.verify(&routes)?.is_empty()
            && src["timing"]["routes_sha256"] == hash(&src["routes"].to_string()),
        "stale topology input",
    )?;
    let mut report = explore(src)?;
    report["source_sha256"] = json!(hash(&job.source_json));
    report["parsed_sha256"] = json!(hash(&src.to_string()));
    if job.place_and_route {
        let rows=report["alternatives"].as_array().ok_or("E_FIT alternatives")?.iter().map(|trial|{
            let row=layout::review(src,trial);
            if job.detail {row} else {
                json!({"status":row["status"],"connected":row["fanout"]["connected"],"error":row["error"]})
            }
        }).collect::<Vec<_>>();
        report["layout"] = json!(rows);
    }
    report["routes_sha256"] = src["timing"]["routes_sha256"].clone();
    report["eligible_count"] = json!(
        report["alternatives"]
            .as_array()
            .ok_or("E_FIT alternatives")?
            .iter()
            .filter(|v| v["eligible_for_board"] == true)
            .count()
    );
    if !job.detail {
        for item in report["alternatives"]
            .as_array_mut()
            .ok_or("E_FIT alternatives")?
        {
            let id = hash(&item.to_string());
            *item = json!({"id":id,"status":item["status"],"substitutions":item["substitutions"],
                "eligible_for_board":item["eligible_for_board"],
                "violations":item["violations"].as_array().map(Vec::len),
                "unverified":item["unverified"].as_array().map(Vec::len),
                "invalidated":item["invalidated"].as_array().map(Vec::len)});
        }
    }
    Ok(report)
}

fn explore(src: &Value) -> V {
    let book = verified_book()?;
    let old = Old::read(src, &book)?;
    let mut alternatives = vec![];
    for choice in parse::<Vec<Choice>>(&book.interfaces["candidates"])? {
        let opts = &choice.output_options;
        require(!opts.is_empty() && opts.len() <= 4, "fit option count")?;
        for mut i in 0..opts.len().pow(old.stages.len() as u32) {
            let selected = old
                .stages
                .iter()
                .map(|_| {
                    let cap = opts[i % opts.len()].clone();
                    i /= opts.len();
                    cap
                })
                .collect::<Vec<_>>();
            alternatives.push(propose(&book, &old, &choice, &selected)?);
        }
    }
    require(!alternatives.is_empty(), "fit alternatives")?;
    Ok(
        json!({"schema":"MCUSupplyTrials/1","reviewed_book":REVIEW.trim(),"baseline":text(src,"key")?,
       "scope":"Fresh topology proposals only. No scalar regulator alias, retained route or converted qualification.",
       "alternatives":alternatives}),
    )
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_overlap() {
        let mut spec = json!({"terminal_groups":{"input":[5,6],"enable":[7],"ground":[8,9],"output":[3,4],"open":[1,2]}});
        let (a, _) = assignment(&spec, "AUX").unwrap();
        assert_eq!(a, ["", "", "AUX", "AUX", "VIN", "VIN", "VIN", "GND", "GND"]);
        spec["terminal_groups"]["ground"] = json!([8, 3]);
        assert!(assignment(&spec, "AUX").is_err());
    }
    #[test]
    fn rejects_mask_or_copper_violation() {
        let b = verified_book().unwrap();
        let r = b
            .get(text(&b.interfaces["candidates"][0], "regulator").unwrap())
            .unwrap();
        r.screen(150, 80, 250).unwrap();
        assert!(r.screen(201, 80, 250).is_err());
        assert!(r.screen(150, 101, 250).is_err());
    }
}
