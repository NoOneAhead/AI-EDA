//! Cold-validated, one-to-one point wiring. A cable joins logic and returns
//! only. A board power input is an external source in its own PCB model.
use super::*;
use assembly::{Book, number, text};
mod evidence;
mod infer;
mod levels;
mod power;
mod recovery;
mod search;
#[cfg(test)]
mod tests;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Input {
    op: String,
    boards: Vec<Card>,
    links: Vec<Link>,
    budget: Option<usize>,
    generation_budget: Option<usize>,
    #[serde(default)]
    detail: bool,
    #[serde(default, skip_serializing_if = "not_requested")]
    recover: bool,
    #[serde(default, skip_serializing_if = "not_requested")]
    power_repair: bool,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Card {
    id: String,
    design: Value,
    supply: Supply,
    logic: Domain,
    ports: Vec<Port>,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Domain {
    pin: String,
    range_v: [f64; 2],
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Supply {
    pins: [String; 2],
    source_v: [f64; 2],
    accepted_v: [f64; 2],
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Port {
    id: String,
    protocol: String,
    role: String,
    rate_hz: [u64; 2],
    signals: Map<String, Vec<String>>,
    #[serde(default)]
    allow_prescaler: bool,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct End {
    board: String,
    ports: Vec<String>,
}
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Link {
    id: String,
    protocol: String,
    rate_hz: u64,
    length_mm: u32,
    a: End,
    b: End,
    #[serde(default)]
    fixed: Vec<[String; 2]>,
}

fn not_requested(v: &bool) -> bool {
    !*v
}
fn spans([lo, hi]: [f64; 2], [a, b]: [f64; 2]) -> bool {
    lo > 0. && hi >= lo && hi <= 60. && a >= lo && b >= a && b <= hi
}
fn id(x: &str) -> bool {
    ident(x) && !x.contains(['.', '/'])
}
struct Inventory {
    record: Value,
    books: Map<String, Book>,
}
impl Inventory {
    fn load() -> Res<Self> {
        let record = Book::read("harness", "HarnessParts/1")?.interfaces;
        let contact = &record["contact"];
        let wire = &record["wire"];
        let insulation: [f64; 2] = parse(&contact["insulation_od_um"])?;
        let od: [f64; 2] = parse(&wire["insulation_od_um"])?;
        let [low, high]: [u32; 2] = parse(&contact["gauge_awg"])?;
        let awg: u32 = parse(&wire["gauge_awg"])?;
        require(
            (low..=high).contains(&awg)
                && parse::<Vec<u32>>(&contact["allowed_awg"])?.contains(&awg)
                && insulation[0] > 0.
                && insulation[0] <= od[0]
                && od[0] <= od[1]
                && od[1] <= insulation[1]
                && number(wire, "dcr_nom_ohm_per_kft")? > 0.
                && !text(wire, "mpn")?.is_empty()
                && !text(contact, "mpn")?.is_empty(),
            "wire and terminal gauge, DCR or insulation",
        )?;
        let mut books = Map::new();
        for (name, schema) in [
            ("analog", "AnalogParts/1"),
            ("can485", "Can485Parts/1"),
            ("bga", "BgaParts/1"),
            ("precision", "PrecisionParts/1"),
            ("thermal_parts", "ThermalParts/1"),
        ] {
            books.insert(name.to_string(), Book::read(name, schema)?);
        }
        Ok(Self { record, books })
    }
}
struct View<'a> {
    card: &'a Card,
    board: Board,
    voltage_net: String,
    ports: Map<String, usize>,
    pins: Map<String, usize>,
    parts: Map<String, usize>,
}

#[derive(Clone)]
struct Terminal {
    jack: String,
    net: String,
    role: String,
    group: String,
    chip: String,
    mpn: String,
    series: f64,
    bias_a: f64,
    inputs: usize,
    summary: Value,
}
type Choices = Map<String, Vec<Terminal>>;

pub(super) fn run(q: &Value, out: Option<&Path>) -> V {
    if q["op"] == "system_brief" {
        require(
            out.is_none(),
            "system review cannot emit manufacturing data",
        )?;
        return infer::compile(q);
    }
    let req: Input = parse(q)?;
    let limit = req.budget.unwrap_or(12000);
    require(
        req.op == "interconnect"
            && out.is_none()
            && (2..=3).contains(&req.boards.len())
            && (1..=4).contains(&req.links.len())
            && (1..=100000).contains(&limit),
        "interconnect scope or budget",
    )?;
    prepare(req, limit, None)
}

fn prepare(mut req: Input, limit: usize, auto: Option<&infer::Inputs>) -> V {
    require(
        !req.power_repair || req.recover,
        "power_repair requires receiver recovery",
    )?;
    let lib = library()?;
    let inv = Inventory::load()?;
    let mut generated = Map::new();
    let mut board_ids = Set::new();
    let mut required_trials = 0;
    let generation_limit = req.generation_budget.unwrap_or(13);
    require(generation_limit <= 13, "nested generation budget")?;
    // Embedded generators are a closed set. Reject recursive requests and
    // partial-stage substitutions before dispatching any design.
    for card in &req.boards {
        require(
            id(&card.id) && board_ids.insert(&card.id),
            "board identifier collision",
        )?;
        if let Some(op) = card.design.get("op") {
            require(
                matches!(
                    op.as_str(),
                    Some("bga_controller" | "can485_design" | "sensor_interface")
                ) && card.design.get("stage").is_none_or(|v| v == "route")
                    && card.design.get("solution").is_none()
                    && card.design.get("portfolio").is_none(),
                "unsupported nested generator or stage",
            )?;
            let bound = match op.as_str() {
                Some("bga_controller") => 1,
                Some("can485_design") => 4,
                _ => 8,
            };
            required_trials += bound;
            generated.insert(
                card.id.clone(),
                json!({"op":op,"trial_upper_bound":bound,
                "request_sha256":hash(&card.design.to_string())}),
            );
        }
    }
    require(
        required_trials <= generation_limit,
        "aggregate nested generation budget",
    )?;
    for card in &mut req.boards {
        if card.design.get("op").is_some() {
            if (req.power_repair || req.detail && req.recover && auto.is_some())
                && let Some(m) = generated.get_mut(&card.id)
            {
                m["request"] = card.design.clone();
            }
            card.design["detail"] = json!(true);
            let response = super::query(&card.design, None);
            card.design = match response {
                Ok(v) if v["solution"]["ok"] == true => v,
                other => {
                    let cause = match other {
                        Err(e) => json!({"error":e}),
                        Ok(v) => {
                            json!({"status":v["status"],"connected":v["connected"],"open":v["open"],
                             "constraints":v["problems"],"trials":if req.detail{v["trials"].clone()}else{Value::Null}})
                        }
                    };
                    return Ok(
                        json!({"ok":false,"status":"generation_failed","wiring_ok":false,
                        "failed_board":card.id,"cause":cause,"generation":generated,"qualified":false,"measured":false,"production":false}),
                    );
                }
            };
            if let Some(e) = generated.get_mut(&card.id) {
                e["status"] = card.design["status"].clone();
                e["attempts"] = card.design["attempts"].clone();
                e["board_key"] = card.design["key"].clone();
            }
        }
    }
    let mut inferred = Value::Null;
    if let Some(x) = auto {
        inferred = infer::discover(x, &mut req, &lib, &inv)?;
    }
    let mut boards = Map::new();
    let mut keyset = Set::new();
    let mut upstream = vec![];
    let mut sources = vec![];
    for card in &req.boards {
        let v = View::new(card, &lib).map_err(|err| format!("E_CABLE {} {err}", card.id))?;
        v.power_contact(&inv)?;
        let s = &card.supply;
        let domain = v.domain(&inv)?;
        if !generated.contains_key(&card.id) {
            upstream.push(json!({"board":card.id,"issue":"upstream_unreplayed"}));
        }
        if card.design["ok"] != true
            || card.design["coupled"]["ok"] == false
            || card.design["board_screen"]["ok"] == false
            || matches!(
                card.design["status"].as_str(),
                Some("screen_failed" | "converter_review_required" | "sensor_board_blocked")
            )
        {
            upstream
                .push(json!({"board":card.id,"issue":"upstream","status":card.design["status"]}));
        }
        sources.push(json!({"id":card.id,"key":v.board.key,"supply_pins":s.pins,"source_v":s.source_v,
            "status":card.design["status"],"power_status":card.design["power_status"],"cold_routes_sha256":hash(&card.design["solution"]["routes"].to_string()),
            "input_limits_v":s.accepted_v,"logic_source":card.logic.pin,"logic_net":v.voltage_net,
            "logic_v":card.logic.range_v,"logic_bound":domain,"cold_geometry":true,"external_only":true}));
        boards.insert(card.id.clone(), v);
    }
    let mut touched = Set::new();
    for link in &req.links {
        require(
            id(&link.id)
                && keyset.insert(&link.id)
                && link.a.board != link.b.board
                && (1..=10000).contains(&link.length_mm)
                && (1..=50000000).contains(&link.rate_hz)
                && link.fixed.len() <= 8,
            "link id or limits",
        )?;
        for end in [&link.a, &link.b] {
            let v = boards.get(&end.board).ok_or("E_CABLE unknown board")?;
            let mut names = Set::new();
            require(
                (1..=8).contains(&end.ports.len())
                    && end
                        .ports
                        .iter()
                        .all(|x| v.ports.contains_key(x) && names.insert(x)),
                "link port references",
            )?;
            touched.insert(&end.board);
        }
    }
    require(touched.len() == boards.len(), "unreferenced board")?;
    let verbose = req.detail;
    req.detail |= req.recover;
    let mut answer = search::solve(&req, &boards, &inv, limit, upstream)?;
    req.detail = verbose;
    if req.recover {
        if answer["wiring_ok"] == true {
            answer["recovery"] = recovery::run(&boards, &inv, &lib, &answer["cables"], verbose)
                    .unwrap_or_else(|e|json!({"ok":false,"status":"candidate_rejected","error":e,"qualified":false}));
        } else {
            answer["recovery"] = json!({"status":"no_wiring","ok":false});
        }
        if req.power_repair {
            answer["power_recovery"]=power::run(&req,&generated,&answer,auto.is_some(),&inv)
                .unwrap_or_else(|e|json!({"ok":false,"qualified":false,"status":"candidate_rejected","reason":e}));
        }
        if !verbose {
            if let Some(a) = answer.as_object_mut() {
                a.remove("score");
                a.remove("cables");
            }
            if let Some(d) = answer["diagnostics"].as_array_mut() {
                d.truncate(2)
            }
        }
    }
    answer["generation_trial_bound"] = json!(required_trials);
    if auto.is_some() {
        answer["discovery"] = inferred;
        if req.detail {
            answer["materialized"] = json!(req);
        }
    }
    if req.detail {
        answer["generation"] = json!(generated);
        answer["boards"] = json!(sources);
        answer["wire"] = inv.record["wire"].clone();
        answer["terminal"] = inv.record["contact"].clone();
        answer["scope"] = json!([
            "Nominal margins use equal 3.3 V supplies for comparison only. Unrelated rail tolerances also screened.",
            "Physical jack pins, occupied cavities, one signal per conductor, grounds joined. No cable power.",
            "Pin 1 on each PCB mates to the housing triangle. Unpolarized housings, no mating or assembly proof.",
            "Logic DC screen assumes established rails, no transient ground shift or internal pulls beyond explicit bias components.",
            "No power sequence, driver state machine, cable SI, timing closure, EMC, pull enable, backfeed or field validation."
        ]);
    }
    Ok(answer)
}
