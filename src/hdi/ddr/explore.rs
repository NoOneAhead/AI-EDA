//! Bounded feedback between the placement, route and SI engines.
//! The budget covers every angle, reroute and failed candidate.
use super::*;
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Search {
    op: String,
    design: Value,
    link: Value,
    attempts: usize,
    board_limit: usize,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    diverse: bool,
    bus_access: Option<String>,
    #[serde(default)]
    bus_recover: bool,
}
fn layouts(first: &Value, diverse: bool) -> Res<Vec<(usize, i32)>> {
    let choices = first["placement"]["options"]
        .as_array()
        .ok_or("E_SEARCH no placements")?;
    let mut out = vec![];
    let mut angles = Set::new();
    let mut deferred = vec![];
    for (i, c) in choices.iter().enumerate() {
        let a: [i32; 2] = parse(&c["angle"])?;
        if !diverse || angles.insert(a) {
            out.push((i, 0));
            if diverse {
                // Test both sides of a grid-aligned escape corridor.
                let step = 2 * parse::<i32>(&first["request"]["board"]["grid"])?;
                out.push((i, step));
                out.push((i, -step));
            }
        } else {
            deferred.push((i, 0));
        }
    }
    out.extend(deferred);
    Ok(out)
}
pub(super) fn byte_lanes(b: &Board, r: &Request) -> Res<Vec<Value>> {
    let mut groups: Map<String, Vec<String>> = Map::new();
    for (net, strobe, _) in &b.d.pairs {
        if b.d.coupled.iter().any(|pair| pair.nets[0] == *strobe) {
            groups.entry(strobe.clone()).or_default().push(net.clone());
        }
    }
    require(!groups.is_empty(), "no declared byte lanes")?;
    let lanes: Vec<_> = groups
        .into_iter()
        .map(
            |(strobe, data)| json!({"data":data,"strobe":strobe,"max_delta_ps":r.max_byte_skew_ps}),
        )
        .collect();
    Ok(lanes)
}

pub(in crate::hdi) fn run(input: &Value) -> V {
    let s: Search = parse(input)?;
    let mut spec = s.design;
    let r: Request = parse(&spec)?;
    require(
        s.op == "ddr_explore"
            && r.stage == "place"
            && r.strict()
            && r.candidate == 0
            && r.trim_um == 0
            && (1..=64).contains(&s.attempts)
            && (1..=5_000_000).contains(&s.board_limit)
            && s.link["full_trunk"] == true,
        "DDR search inputs, bounded budget and full trunk required",
    )?;
    let access = s.bus_access.as_deref().unwrap_or("channel");
    let cluster = matches!(access, "cluster" | "cluster_match");
    require(
        (access == "channel" || (cluster && r.complete())) && (!s.bus_recover || cluster),
        "full DDR cluster access required for plane recovery",
    )?;
    let low = 1. - r.impedance_tolerance;
    let high = 1. + r.impedance_tolerance;
    let z = r.ck_ohm;
    require(
        parse::<f64>(&s.link["min_ohm"])? >= z * low - 1e-9
            && parse::<f64>(&s.link["max_ohm"])? <= z * high + 1e-9,
        "differential target relaxed",
    )?;
    spec["detail"] = json!(true);
    let first = super::run(&spec)?;
    let first_board = &first["request"]["board"];
    let b = Board::compile(parse(first_board)?, &library()?)?;
    pair::link::validate(&s.link, b.proc.etch, b.d.coupled.len())?;
    let lanes = byte_lanes(&b, &r)?;
    let poses = layouts(&first, s.diverse)?;
    let mut first = Some(first);
    let mut history = vec![];
    let mut winner = Value::Null;
    let mut rank = None;
    let mut total = 0u64;
    let mut accepted = false;
    for (candidate, trim) in poses.into_iter().take(s.attempts) {
        spec["candidate"] = json!(candidate);
        spec["trim_um"] = json!(trim);
        let trial = match first.take().map_or_else(|| super::run(&spec), Ok) {
            Ok(v) => v,
            Err(e) => {
                history.push(json!({"candidate":candidate,"trim_um":trim,"placement_error":e}));
                continue;
            }
        };
        let mut req = trial["request"].clone();
        req["board_limit"] = json!(s.board_limit);
        req["bus_access"] = json!(access);
        if cluster {
            req["bus_recover"] = json!(s.bus_recover);
        } else {
            req["bus_prune"] = json!(true);
        }
        let sol = query(&req, None)?;
        let n = parse::<u64>(&sol["expanded"])?;
        require(n <= s.board_limit as u64, "expansion accounting")?;
        total += n;
        let mut audit = Value::Null;
        let mut issues = vec![];
        if sol["ok"] == true {
            let a = json!({"op":"bus_audit","board":req["board"],"routes":sol["routes"],"link":s.link,
                "lanes":lanes,"single_ohm":[r.se_ohm*low,r.se_ohm*high],"detail":true});
            audit = physics::bus::run(&a)?;
            if audit["ok"] != true {
                issues.push("impedance_or_flight_time");
            }
            for lane in &lanes {
                let mut min = f64::INFINITY;
                let mut max = 0f64;
                for row in audit["members"]
                    .as_array()
                    .ok_or("E_SEARCH missing audit")?
                    .iter()
                    .filter(|m| m["strobe"] == lane["strobe"])
                {
                    let length = parse::<f64>(&row["length_um"])?;
                    min = min.min(length);
                    max = max.max(length);
                }
                if max - min > 635. + 1e-8 {
                    issues.push("within_byte_length_spread");
                }
            }
        } else {
            issues.push("open_or_length");
        }
        if trial["ok"] != true {
            issues.push("controller_screen");
        }
        accepted = issues.is_empty();
        let row = json!({"index":history.len(),"candidate":candidate,"trim_um":trim,"chosen":trial["layout"]["chosen"],
            "key":sol["key"],"connected":sol["connected"],"nets":sol["nets"],"expanded":n,"open":sol["open"],
            "max_delta_ps":audit["max_delta_ps"],"failed_signals":audit["failed_signals"],"hard_failures":trial["hard_failures"],
            "issues":issues,"ok":accepted});
        let score = (
            accepted,
            parse::<usize>(&sol["connected"])?,
            std::cmp::Reverse(issues.len()),
            std::cmp::Reverse(n),
        );
        if rank.is_none_or(|v| score > v) {
            rank = Some(score);
            winner = json!({"summary":row,"source":spec});
            if s.detail {
                winner["request"] = req;
                winner["solution"] = sol;
                winner["audit"] = audit;
            }
        }
        history.push(row);
        if accepted {
            break;
        }
    }
    let mut result = json!({"ok":accepted,"status":if accepted{"conditional_only"}else{"search_exhausted"},
        "tried":history.len(),"expanded":total,"attempt_budget":s.attempts,"per_board_limit":s.board_limit,
        "best":winner,"qualified":false,"measured":false,"production":false,
        "scope":r.coupon.as_deref().unwrap_or("controller"),"unverified":["command/address timing","protocol","device loading","complete power and assembly"]});
    if s.detail {
        result["history"] = json!(history)
    }
    Ok(result)
}
