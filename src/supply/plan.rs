use super::*;
use order::{Choice, Offer};
#[derive(Default)]
struct Demand {
    count: u64,
    refs: Vec<String>,
}
struct Line<'a> {
    id: String,
    offers: &'a [Offer<'a>],
    options: Vec<Choice>,
    net: u64,
    qty: u64,
    count: u64,
    book: Option<i128>,
    risk: u64,
    details: Value,
}
struct Basket {
    cash: i128,
    goods: i128,
    stock: Option<i128>,
    material: Option<i128>,
    loss: Option<i128>,
    extra: u64,
    left: i128,
    days: u64,
    score: u64,
    fees: i128,
    orders: BTreeMap<usize, i128>,
    selection: Vec<usize>,
    preference: u64,
    foreign: u64,
}
impl Basket {
    fn evaluate(ctx: &Context, lines: &[Line], selection: &[usize]) -> Option<Self> {
        let mut b = Self {
            cash: 0,
            goods: 0,
            stock: Some(0),
            material: Some(0),
            loss: Some(0),
            extra: 0,
            left: 0,
            days: 0,
            score: 0,
            fees: 0,
            orders: BTreeMap::new(),
            selection: selection.to_vec(),
            preference: 0,
            foreign: 0,
        };
        for (line, i) in lines.iter().zip(selection) {
            let pick = &line.options[*i];
            let remain = pick.pieces - line.net;
            let left = if remain > 0 {
                div(pick.material * i128::from(remain), i128::from(pick.pieces))
            } else {
                0
            };
            b.extra += remain;
            b.left += left;
            b.cash += pick.total;
            b.goods += pick.material;
            b.days = b.days.max(pick.days);
            b.score += line.risk + pick.penalty;
            if let Some(cost) = line.book {
                let applied = cost + pick.material - left;
                let loss = div(
                    applied * i128::from(line.qty - line.count),
                    i128::from(line.qty),
                );
                b.material = b.material.map(|v| v + applied - loss);
                b.loss = b.loss.map(|v| v + loss);
                b.stock = b.stock.map(|v| v + cost);
            } else {
                b.material = None;
                b.loss = None;
                b.stock = None;
            }
            for &(i, qty) in &pick.orders {
                let o = &line.offers[i];
                let vendor = &ctx.vendors[o.vendor];
                let goods = o.price(qty).2;
                *b.orders.entry(o.vendor).or_default() += goods;
                if !vendor.local {
                    b.foreign += qty
                }
                if !vendor.approved {
                    b.preference += qty
                }
            }
        }
        for (i, total) in &b.orders {
            let vendor = &ctx.vendors[*i];
            if *total < vendor.minimum {
                return None;
            }
            b.fees += vendor.shipping;
            b.cash += vendor.shipping;
        }
        Some(b)
    }
    fn rank(&self, objective: &str) -> (i128, i128, u64) {
        let a = match objective {
            "vendors" => self.orders.len() as i128,
            "lead_time" => self.days.into(),
            "risk" => self.score.into(),
            "surplus" => self.extra.into(),
            "approved" => self.preference.into(),
            "local" => self.foreign.into(),
            "material" => self.material.unwrap_or(i128::MAX),
            _ => self.cash,
        };
        (a, self.cash, self.extra)
    }
}
fn demand(ctx: &Context, items: &Value) -> Res<(BTreeMap<String, Demand>, usize)> {
    let mut map = BTreeMap::<String, Demand>::new();
    let mut refs = BTreeSet::new();
    let mut dnp = 0;
    let all = items
        .as_array()
        .filter(|a| !a.is_empty() && a.len() <= 100000)
        .ok_or("E_BOM size")?;
    for item in all {
        let reference = key(item, "ref")?;
        check(refs.insert(reference), "duplicate reference")?;
        let id = key(item, "mpn")?;
        let part = &ctx.data["catalog"][id];
        check(part.is_object(), "unknown BOM part")?;
        for k in [
            "manufacturer",
            "package",
            "value",
            "internal",
            "grade",
            "device",
        ] {
            check(
                item.get(k).is_none_or(|t| *t == part[k]),
                &format!("BOM {k} conflict at {reference}"),
            )?;
        }
        if flag(item, "dnp", false)? {
            dnp += 1;
            continue;
        }
        let amount = n(item, "qty", 1)?;
        let entry = map.entry(id.into()).or_default();
        entry.count += amount * ctx.boards;
        check(
            amount > 0 && entry.count <= MAX,
            "invalid quantity or batch",
        )?;
        entry.refs.push(reference.into());
    }
    Ok((map, dnp))
}
fn risk(
    ctx: &Context,
    part: &Value,
    sources: usize,
    stock: u64,
    need: u64,
    days: Option<u64>,
    offers: &[Offer],
) -> Res<(u64, Vec<&'static str>)> {
    let mut r = 0;
    let mut issues = vec![];
    for (label, weight, hit) in [
        ("one_source", 3, sources == 1),
        (
            "unverified_price",
            2,
            need > 0 && !offers.iter().any(|o| o.state == "known"),
        ),
        (
            "stale_quote",
            3,
            need > 0 && offers.iter().any(|o| o.state == "stale"),
        ),
        (
            "high_price_variation",
            2,
            n(part, "variation_ppm", 0)? > 200000,
        ),
        ("custom_package", 2, flag(part, "exclusive_package", false)?),
        ("redesign_required", 3, flag(part, "redesign", false)?),
        (
            "no_batch_evidence",
            1,
            part.get("internal").is_some() && part.get("validated_batch").is_none(),
        ),
        ("short", 10, stock < need),
        ("no_source", 6, sources == 0 && need > 0),
        (
            "lifecycle_unknown",
            2,
            part["lifecycle"] == "unknown" || part["lifecycle"].is_null(),
        ),
        (
            "lifecycle_warning",
            5,
            matches!(
                part["lifecycle"].as_str(),
                Some("NRND" | "EOL" | "obsolete" | "last_time_buy")
            ),
        ),
        ("long_lead", 3, days.is_some_and(|x| x > 30)),
        ("unknown_lead", 1, days.is_none() && need > 0),
        (
            "no_verified_alternative",
            2,
            part["verified_alternatives"]
                .as_array()
                .is_none_or(Vec::is_empty),
        ),
    ] {
        if hit {
            issues.push(label);
            r += n(&ctx.rules["risk_weights"], label, weight)?.min(10000);
        }
    }
    Ok((r, issues))
}
fn optional(v: Option<i128>) -> Value {
    v.map_or(Value::Null, |x| json!(fmt(x)))
}
fn summary(v: &Basket, ctx: &Context) -> Value {
    json!({"cash":fmt(v.cash),"cash_per_board":fmt(div(v.cash,i128::from(ctx.boards))),
          "theoretical_per_board":optional(v.material.map(|m|div(m,i128::from(ctx.boards)))),
          "material_cost":optional(v.material),"inventory_cost":optional(v.stock),"loss_cost":optional(v.loss),
          "goods":fmt(v.goods),"shipping":fmt(v.fees),"tax_duty_pack":fmt(v.cash-v.goods-v.fees),
          "surplus_units":v.extra,"surplus_value":fmt(v.left),"suppliers":v.orders.len(),
          "days":(v.days<=MAX).then_some(v.days),"risk_score":v.score,"non_avl_units":v.preference,"foreign_units":v.foreign})
}

pub(super) fn solve(ctx: &Context, items: &Value, detail: bool) -> Res<Value> {
    let (bom, dnp) = demand(ctx, items)?;
    let policy = ctx.rules;
    let loss = n(policy, "loss_ppm", 0)?;
    check(loss <= 1_000_000, "loss ppm")?;
    let objective = policy["objective"].as_str().unwrap_or("cash");
    check(
        [
            "cash",
            "vendors",
            "lead_time",
            "risk",
            "surplus",
            "approved",
            "local",
            "material",
            "inventory",
        ]
        .contains(&objective),
        "objective",
    )?;
    let mut exact = objective != "material" && policy.get("max_unit").is_none();
    let mut line_nodes = 0;
    let mut problems = vec![];
    let mut lines = vec![];
    let mut gaps = vec![];
    let mut pricing = 0;
    let mut fully = 0;
    let mut total_needed = 0;
    let mut covered = 0;
    let mut estimates = 0;
    let mut warnings = vec![];
    let mut used = 0;
    let mut indications = Some(0_i128);
    let mut known_subtotal = 0_i128;
    let mut partial = 0;
    let mut priced_units = 0;
    let mut fitted = 0;
    if bom.len() as u64 > n(policy, "max_unique", MAX)? {
        problems.push("max_unique")
    }
    for (id, d) in bom {
        let part = &ctx.data["catalog"][&id];
        let qty = d.count
            + (d.count * loss).div_ceil(1_000_000)
            + n(policy, "feeder", 0)?
            + n(policy, "spare", 0)?;
        check(qty <= MAX, "loss quantity")?;
        let mut need = qty;
        let mut reservation = vec![];
        let mut book = Some(0);
        let life = part["lifecycle"].as_str().unwrap_or("unknown");
        let mut reason = None;
        if matches!(
            part["status"].as_str(),
            Some("blocked" | "obsolete" | "restricted" | "experimental")
        ) || list(policy, "blocked")?.iter().any(|a| a == &id)
        {
            reason = Some("enterprise_block")
        }
        if !allowed(policy, "lifecycle", life)? {
            reason = Some("lifecycle")
        }
        if flag(policy, "inventory", true)? && reason.is_none() {
            for lot in ctx.lots.get(id.as_str()).into_iter().flatten() {
                if !matches!(lot["status"].as_str(), Some("approved" | "preferred")) {
                    continue;
                }
                let free = n(lot, "on_hand", 0)?.saturating_sub(
                    n(lot, "reserved", 0)? + n(lot, "safety", 0)?.max(n(lot, "minimum", 0)?),
                );
                let take = free.min(need);
                if take > 0 {
                    book = if let Some(unit) = lot.get("unit") {
                        let u = money(unit)?;
                        book.map(|v| v + u * i128::from(take))
                    } else {
                        None
                    };
                    reservation
                        .push(json!({"lot":lot["lot"],"quantity":take,"free_after":free-take}));
                    need -= take;
                }
            }
        }
        total_needed += qty;
        used += qty - need;
        fitted += d.count;
        let offers = ctx
            .by
            .get(id.as_str())
            .map(Vec::as_slice)
            .unwrap_or_default();
        let mut ids = vec![];
        let mut pools = BTreeMap::new();
        let mut sellers = BTreeSet::new();
        let mut excluded = vec![];
        let mut lead = None;
        let mut indicator = None;
        for (i, o) in offers.iter().enumerate() {
            if !o.tiers.is_empty() {
                let q = o.aligned(d.count);
                let (_, _, goods, _, _, _) = o.price(q);
                let cost = div(goods * i128::from(d.count), i128::from(q));
                indicator = Some(indicator.map_or(cost, |x: i128| x.min(cost)));
            }
            if let Some(why) = o.block(ctx)? {
                excluded.push(json!([o.v["sku"], why]));
                continue;
            }
            if o.aligned(1) > o.stock {
                excluded.push(json!([o.v["sku"], "below_moq"]));
                continue;
            }
            let cap = o.stock / o.multiple * o.multiple;
            let pool = (o.pool.is_some(), o.pool.unwrap_or(key(o.v, "sku")?));
            let max = pools.entry((o.vendor, pool)).or_insert(0_u64);
            *max = (*max).max(cap);
            sellers.insert(o.vendor);
            ids.push(i);
            if let Some(t) = o.days {
                lead = Some(lead.map_or(t, |x: u64| x.min(t)))
            }
        }
        if let Some(t) = indicator {
            priced_units += d.count;
            pricing += 1;
            known_subtotal += t;
            indications = indications.map(|v| v + t)
        } else {
            indications = None
        }
        let stock = pools.values().sum::<u64>();
        let (points, issues) = risk(ctx, part, sellers.len(), stock, need, lead, offers)?;
        if points > 0 {
            warnings.push((points, id.clone(), issues.clone()))
        }
        if sellers.len() < (n(policy, "min_sources", 0)? as usize) && need > 0 {
            reason = Some("min_sources")
        }
        if stock < need {
            reason = reason.or(Some("shortage"))
        }
        if reason.is_none() {
            covered += qty
        } else if reason == Some("shortage") {
            covered += qty - need + stock
        }
        let mut options = if reason.is_none() {
            order::options(ctx, offers, ids, need)?
        } else {
            order::Options {
                picks: vec![],
                nodes: 0,
                complete: true,
            }
        };
        line_nodes += options.nodes;
        check(line_nodes <= 1_000_000, "aggregate line search budget")?;
        exact &= options.complete;
        if options.picks.is_empty() {
            let why = reason.unwrap_or(if options.complete {
                "order multiples"
            } else {
                "search budget"
            });
            reason = Some(why);
            gaps.push(json!([id, why, need.saturating_sub(stock)]));
        } else {
            fully += 1;
            partial += options.picks[0].total;
            // A single vendor, no threshold and a cash objective make all larger cash choices redundant.
            if (sellers.len() == 1 && ctx.vendors[*sellers.first().unwrap()].minimum == 0
                || ctx
                    .vendors
                    .iter()
                    .all(|v| v.shipping == 0 && v.minimum == 0)
                    && policy.get("max_suppliers").is_none())
                && policy.get("max_unit").is_none()
                && objective == "cash"
            {
                options.picks.truncate(1);
            }
        }
        let info = if detail {
            json!({"mpn":id,"refs":d.refs,"demand":qty,"mounted":d.count,"loss":qty-d.count,
            "used":qty-need,"inventory":reservation,"net":need,"stock":stock,"sources":sellers.len(),"manufacturers":1,
            "indicator":optional(indicator),"lifecycle":life,"risks":issues,"excluded":excluded,"reason":reason,
            "manufacturer":part["manufacturer"],"package":part["package"],"value":part["value"],"internal":part["internal"],"alternatives":part["verified_alternatives"]})
        } else {
            Value::Null
        };
        lines.push(Line {
            id,
            offers,
            options: options.picks,
            net: need,
            qty,
            count: d.count,
            book,
            risk: points,
            details: info,
        });
    }
    let max_cash = policy.get("max_cash").map(money).transpose()?;
    let max_unit = policy.get("max_unit").map(money).transpose()?;
    let max_suppliers = n(policy, "max_suppliers", 128)? as usize;
    if policy.get("nodes").is_some() {
        check(n(policy, "nodes", 0)? > 0, "search nodes")?;
    }
    let budget = n(policy, "nodes", 10000)?
        .min(200000)
        .min(5_000_000 / (lines.len() as u64).max(1));
    let mut selection = vec![0; lines.len()];
    let mut best: Option<Basket> = None;
    let mut feasible = 0;
    let mut nodes = 0;
    let mut lower = if exact && gaps.is_empty() { partial } else { 0 };
    if gaps.is_empty() && problems.is_empty() {
        loop {
            nodes += 1;
            if let Some(b) = Basket::evaluate(ctx, &lines, &selection)
                && b.orders.len() <= max_suppliers
                && max_cash.is_none_or(|m| b.cash <= m)
                && max_unit
                    .is_none_or(|m| b.material.is_some_and(|c| c <= m * i128::from(ctx.boards)))
                && (objective != "material" || b.material.is_some())
            {
                feasible += 1;
                if best
                    .as_ref()
                    .is_none_or(|v| b.rank(objective) < v.rank(objective))
                {
                    best = Some(b)
                }
            }
            let mut idx = 0;
            while idx < selection.len() && selection[idx] + 1 >= lines[idx].options.len() {
                selection[idx] = 0;
                idx += 1
            }
            if idx == selection.len() {
                break;
            }
            if nodes >= budget {
                exact = false;
                break;
            }
            selection[idx] += 1;
        }
        if best.is_none() {
            problems.push("order_minimum_or_policy_or_budget")
        }
    }
    let mut orders = vec![];
    let mut contributions = vec![];
    if let Some(b) = &best {
        if exact && objective == "cash" {
            lower = b.cash
        }
        for (line, i) in lines.iter_mut().zip(&b.selection) {
            let pick = &line.options[*i];
            if detail {
                line.details["order_qty"] = json!(pick.pieces);
                line.details["remaining"] = json!(pick.pieces - line.net);
                line.details["purchase"] = json!(fmt(pick.total));
            }
            contributions.push((pick.total, line.id.clone()));
            for &(idx, q) in &pick.orders {
                let o = &line.offers[idx];
                if o.state != "known" {
                    estimates += 1;
                }
                let (at, unit, goods, pack, duty, tax) = o.price(q);
                orders.push(json!({"supplier":ctx.vendors[o.vendor].id,"sku":o.v["sku"],"mpn":line.id,"qty":q,"packing":o.v["packing"],"at":at,
                    "unit":fmt(unit),"currency":o.v["currency"],"goods":fmt(goods),"pack":fmt(pack),"duty":fmt(duty),"tax":fmt(tax),
                    "landed":fmt(goods+pack+tax+duty),"state":o.state,"quoted":o.v["quoted"],"region":o.v["region"],"days":o.days,"source":o.v["source"]}));
            }
        }
    }
    // A proven material or policy deficit dominates any unrelated truncated search.
    if gaps.iter().any(|v| v[1] != "search budget") || problems.contains(&"max_unique") {
        exact = true;
    }
    let status = if best.is_none() {
        if !exact { "budget" } else { "blocked" }
    } else if estimates > 0 {
        "estimate"
    } else {
        "planned"
    };
    let optimality = match (exact, best.is_some()) {
        (true, true) => "optimal",
        (false, true) => "best_found",
        (true, false) => "no_admissible_plan",
        _ => "unresolved",
    };
    warnings.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    contributions.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    let count = lines.len();
    let mut out = json!({"status":status,"optimality":optimality,"snapshot":ctx.sha,"currency":ctx.data["currency"],
        "boards":ctx.boards,"dnp":dnp,"as_of":ctx.when,"objective":objective,"coverage":{"items":count,"quoted":pricing,"sourced":fully,
        "units":fitted,"priced_units":priced_units,"needed":total_needed,"eligible_stock_units":covered,"used":used},
        "order_lines":orders.len(),"estimated_lines":estimates,
        "cost":best.as_ref().map(|b|summary(b,ctx)),"indicative_per_board":optional(indications.map(|v|div(v,i128::from(ctx.boards)))),
        "indicative_subtotal":fmt(known_subtotal),"partial_order_subtotal":fmt(partial),
        "search":{"line_nodes":line_nodes,"combinations":nodes,"budget":budget,"feasible":feasible,"cash_lower_bound":fmt(lower),"cash_upper_bound":best.as_ref().map(|v|fmt(v.cash))},
        "issues":problems,"blocked":gaps.len(),"shortages":gaps.iter().take(if detail{usize::MAX}else{4}).collect::<Vec<_>>(),
        "top":contributions.iter().take(3).map(|v|(&v.1,fmt(v.0))).collect::<Vec<_>>(),"risks":warnings.iter().take(3).collect::<Vec<_>>(),
        "next":if best.is_none(){"resolve missing offers or order constraints"}else{"candidate only, confirm quote and availability"},
        "scope":"indicative pricing ignores stock and validity; no ERP writes"});
    if detail {
        out["orders"] = json!(orders);

        if let Some(b) = &best {
            let mut totals = BTreeMap::<usize, i128>::new();
            for (line, idx) in lines.iter().zip(&b.selection) {
                for &(i, qty) in &line.options[*idx].orders {
                    let offer = &line.offers[i];
                    let (_, _, goods, pack, duty, tax) = offer.price(qty);
                    *totals.entry(offer.vendor).or_default() += goods + pack + duty + tax;
                }
            }
            out["supplier_totals"]=json!(totals.iter().map(|(i,total)|{
                let vendor=&ctx.vendors[*i];
                json!({"supplier":vendor.id,"goods":fmt(b.orders[i]),"shipping":fmt(vendor.shipping),
                    "pack_tax_duty":fmt(*total-b.orders[i]),"total":fmt(total+vendor.shipping)})
            }).collect::<Vec<_>>());
        } else {
            out["supplier_totals"] = Value::Null;
        }
        out["lines"] = json!(lines.into_iter().map(|v| v.details).collect::<Vec<_>>());
    }
    Ok(out)
}
