//! Offline purchasing only. Money is integral millionths of the settlement currency.
//! A snapshot is untrusted input. No paths, HTTP or ERP operations in this module.
mod order;
mod plan;
use crate::{fab::hash, model::Res};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

const SCALE: i128 = 1_000_000;
const MAX: u64 = 100_000_000;
fn check(ok: bool, s: &str) -> Res<()> {
    if ok {
        Ok(())
    } else {
        Err(format!("E_SUPPLY {s}"))
    }
}
fn key<'a>(x: &'a Value, k: &str) -> Res<&'a str> {
    x[k].as_str()
        .filter(|v| {
            !v.is_empty() && v.len() <= 512 && v.trim() == *v && !v.chars().any(char::is_control)
        })
        .ok_or_else(|| format!("E_SUPPLY missing or invalid {k}"))
}
fn list<'a>(x: &'a Value, k: &str) -> Res<&'a [Value]> {
    match x.get(k) {
        None => Ok(&[]),
        Some(v) => v
            .as_array()
            .map(Vec::as_slice)
            .ok_or_else(|| format!("E_SUPPLY expected array {k}")),
    }
}
fn n(x: &Value, k: &str, default: u64) -> Res<u64> {
    x.get(k).map_or(Ok(default), |v| {
        v.as_u64()
            .filter(|&a| a <= MAX)
            .ok_or_else(|| format!("E_SUPPLY invalid {k}"))
    })
}
fn money(x: &Value) -> Res<i128> {
    let s = x.as_str().ok_or("E_MONEY decimal string required")?;
    let (a, b) = s.split_once('.').unwrap_or((s, ""));
    check(
        !a.is_empty()
            && a.len() <= 8
            && b.len() <= 6
            && !s.ends_with('.')
            && a.bytes().chain(b.bytes()).all(|c| c.is_ascii_digit()),
        "expected nonnegative decimal, up to 6 places",
    )?;
    Ok(a.parse::<i128>().unwrap() * SCALE
        + b.parse::<i128>().unwrap_or(0) * 10_i128.pow(6 - b.len() as u32))
}
fn amt(x: &Value, k: &str) -> Res<i128> {
    x.get(k).map_or(Ok(0), money)
}
fn fmt(v: i128) -> String {
    format!("{}.{:06}", v / SCALE, v % SCALE)
}
fn div(a: i128, b: i128) -> i128 {
    (a + b / 2) / b
}
fn flag(x: &Value, k: &str, default: bool) -> Res<bool> {
    x.get(k).map_or(Ok(default), |v| {
        v.as_bool().ok_or_else(|| format!("E_SUPPLY bool {k}"))
    })
}
fn allowed(x: &Value, k: &str, s: &str) -> Res<bool> {
    Ok(x.get(k).is_none() || list(x, k)?.iter().any(|a| a == s))
}
pub struct Context<'a> {
    data: &'a Value,
    rules: &'a Value,
    sha: &'a str,
    when: u64,
    boards: u64,
    vendors: Vec<order::Vendor<'a>>,
    by: BTreeMap<&'a str, Vec<order::Offer<'a>>>,
    lots: BTreeMap<&'a str, Vec<&'a Value>>,
}
impl<'a> Context<'a> {
    pub fn parse(q: &'a Value) -> Res<Self> {
        let lock = &q["snapshot"];
        let data = &lock["data"];
        let sha = key(lock, "sha256")?;
        check(
            data["schema"] == 1 && hash(&data.to_string()) == sha,
            "snapshot digest or schema",
        )?;
        let when = q["as_of"]
            .as_u64()
            .filter(|n| *n > 0)
            .ok_or("E_SUPPLY explicit as_of epoch seconds required")?;
        let boards = n(q, "boards", 1)?;
        check(boards > 0, "board count")?;
        let policy = &q["policy"];
        check(q.get("expected").is_none_or(|v| v == sha), "snapshot pin")?;
        for (id, c) in data["catalog"].as_object().ok_or("E_SUPPLY catalog")? {
            check(
                !id.is_empty() && id.len() <= 120 && c.is_object(),
                "invalid item",
            )?;
            for k in ["manufacturer", "package"] {
                key(c, k)?;
            }
            if c.get("status").is_some() {
                check(
                    matches!(
                        key(c, "status")?,
                        "unknown"
                            | "preferred"
                            | "approved"
                            | "restricted"
                            | "obsolete"
                            | "experimental"
                            | "blocked"
                    ),
                    "enterprise status",
                )?;
            }
            if c.get("lifecycle").is_some_and(|s| s != "unknown") {
                check(
                    matches!(
                        key(c, "lifecycle")?,
                        "NRND" | "EOL" | "obsolete" | "active" | "last_time_buy"
                    ),
                    "lifecycle state",
                )?;
                key(c, "life_source")?;
                check(
                    c["life_at"].as_u64().is_some_and(|t| t <= when && t > 0),
                    "lifecycle time",
                )?;
            }
        }
        let currency = key(data, "currency")?;
        check(
            currency.len() == 3 && currency.bytes().all(|x| x.is_ascii_uppercase()),
            "settlement currency",
        )?;
        if let Some(p) = q.get("policy") {
            for k in ["vendors", "lifecycle", "blocked"] {
                for a in list(p, k)? {
                    check(a.is_string(), "list policy")?
                }
            }
            if p.get("objective").is_some() {
                key(p, "objective")?;
            }
            if p.get("region").is_some() {
                key(p, "region")?;
            }
            for k in p.as_object().ok_or("E_SUPPLY policy")?.keys() {
                check("allow_estimates allow_stale vendors approved_only region max_days lifecycle min_sources inventory loss_ppm feeder spare max_unique max_cash max_unit max_suppliers objective nodes line_budget blocked risk_weights".split_whitespace().any(|s|s==k),&format!("unknown constraint {k}"))?;
            }
        }
        for k in [
            "allow_estimates",
            "allow_stale",
            "inventory",
            "approved_only",
        ] {
            flag(policy, k, false)?;
        }
        for k in [
            "line_budget",
            "nodes",
            "max_days",
            "min_sources",
            "loss_ppm",
            "feeder",
            "spare",
            "max_suppliers",
            "max_unique",
        ] {
            n(policy, k, 0)?;
        }
        if !policy["risk_weights"].is_null() {
            check(policy["risk_weights"].is_object(), "weights")?;
        }
        let mut vendors = vec![];
        for (id, v) in data["suppliers"].as_object().ok_or("E_SUPPLY suppliers")? {
            vendors.push(order::Vendor::new(id, v)?);
        }
        check(vendors.len() <= 128, "supplier limit")?;
        let mut ids = BTreeSet::new();
        let mut by: BTreeMap<_, Vec<_>> = BTreeMap::new();
        let catalog = data["catalog"].as_object().ok_or("E_SUPPLY catalog")?;
        let mut pools = BTreeMap::new();
        for v in list(data, "offers")? {
            let id = key(v, "mpn")?;
            let brand = key(v, "manufacturer")?;
            let c = catalog.get(id).ok_or("E_SUPPLY unknown MPN")?;
            check(
                key(c, "manufacturer")? == brand && v["package"] == c["package"] && v["mpn"] == id,
                "MPN manufacturer or package mismatch",
            )?;
            let seller = key(v, "supplier")?;
            let index = vendors
                .iter()
                .position(|r| r.id == seller)
                .ok_or("E_SUPPLY unregistered supplier")?;
            let sku = key(v, "sku")?;
            check(ids.insert((seller, sku)), "SKU collision")?;
            let o = order::Offer::new(v, index, data, when)?;
            if let Some(pool) = o.pool {
                check(
                    pools
                        .insert((seller, pool), (id, o.stock))
                        .is_none_or(|old| old == (id, o.stock)),
                    "inconsistent stock pool",
                )?;
            }
            let offers = by.entry(id).or_default();
            check(offers.len() < 40, "limit quotes per item")?;
            offers.push(o);
        }
        let mut lots: BTreeMap<_, Vec<_>> = BTreeMap::new();
        let mut seen = BTreeSet::new();
        for v in list(data, "inventory")? {
            let id = key(v, "mpn")?;
            let c = catalog.get(id).ok_or("E_SUPPLY inventory MPN")?;
            check(
                v["manufacturer"] == c["manufacturer"]
                    && v["package"] == c["package"]
                    && seen.insert(key(v, "lot")?),
                "lot identity or duplicate batch",
            )?;
            check(
                n(v, "reserved", 0)? <= n(v, "on_hand", 0)?,
                "inventory reserved",
            )?;
            for k in ["safety", "minimum", "in_transit"] {
                n(v, k, 0)?;
            }
            key(v, "status")?;
            if v.get("unit").is_some() {
                money(&v["unit"])?;
                check(v["currency"] == currency, "inventory currency")?;
            }
            lots.entry(id).or_default().push(v);
        }
        Ok(Self {
            data,
            rules: policy,
            sha,
            when,
            boards,
            vendors,
            by,
            lots,
        })
    }

    pub fn plan(&self, items: &Value, detail: bool) -> Res<Value> {
        plan::solve(self, items, detail)
    }
    pub fn eligible(&self, id: &str) -> Res<bool> {
        let part = &self.data["catalog"][id];
        if !part.is_object()
            || matches!(
                part["status"].as_str(),
                Some("blocked" | "obsolete" | "restricted" | "experimental")
            )
            || list(self.rules, "blocked")?.iter().any(|a| a == id)
            || !allowed(
                self.rules,
                "lifecycle",
                part["lifecycle"].as_str().unwrap_or("unknown"),
            )?
        {
            return Ok(false);
        }
        if flag(self.rules, "inventory", true)? && self.lots.contains_key(id) {
            return Ok(true);
        }
        let mut max = 0;
        for offer in self.by.get(id).into_iter().flatten() {
            if offer.block(self)?.is_none() {
                max += offer.stock;
            }
        }
        Ok(max >= self.boards)
    }
    pub fn design(&self, parts: &Value) -> Res<Value> {
        let mut items = vec![];
        for (id, v) in parts.as_object().ok_or("E_SUPPLY bindings")? {
            let mpn = key(v, "mpn")?;
            let d = crate::catalog::load(mpn, false)?;
            let cat = &self.data["catalog"][mpn];
            check(
                key(cat, "manufacturer")? == d.raw["manufacturer"]
                    && cat["package"] == d.package
                    && cat["device"] == d.digest,
                "design part binding mismatch",
            )?;
            items.push(json!({"ref":id,"mpn":mpn}));
        }
        self.plan(&Value::Array(items), true)
    }
}
pub fn resolve(q: &mut Value) -> Res<()> {
    if let Some(name) = q.get("snapshot").and_then(Value::as_str) {
        check(
            name == "market",
            "only packaged snapshot can be requested by name",
        )?;
        let path = crate::catalog::root()?.join("supply/market.json");
        let v: Value = serde_json::from_slice(
            &std::fs::read(path).map_err(|_| "E_SUPPLY packaged snapshot missing")?,
        )
        .map_err(|_| "E_SUPPLY snapshot JSON")?;
        check(
            q.get("expected").is_none_or(|s| *s == v["sha256"]),
            "pinned version mismatch",
        )?;
        q["snapshot"] = v
    }
    Ok(())
}
pub fn query(q: &Value) -> Res<Value> {
    if q["snapshot"].is_string() {
        let mut a = q.clone();
        resolve(&mut a)?;
        return query(&a);
    }
    let ctx = Context::parse(q)?;
    let detail = flag(q, "detail", false)?;
    match q["op"].as_str().unwrap_or("procurement") {
        "bom_cost" | "procurement" | "supply_risk" | "bom" => ctx.plan(&q["items"], detail),
        "price_lookup" | "stock_check" | "offer_search" => {
            let id = key(q, "mpn")?;
            let offers = ctx.by.get(id).map(Vec::as_slice).unwrap_or_default();
            let mut result = vec![];
            for o in offers {
                let reason = o.block(&ctx)?;
                let v = if detail {
                    o.v.clone()
                } else {
                    json!({"supplier":ctx.vendors[o.vendor].id,"sku":o.v["sku"],"first_break":o.v["breaks"][0],"stock":o.v["stock"],"price_state":o.state})
                };
                result.push(json!({"offer":v,"excluded":reason}));
            }
            Ok(json!({"mpn":id,"snapshot":ctx.sha,"count":result.len(),"offers":result}))
        }
        _ => Err("E_SUPPLY operation".into()),
    }
}
