use super::*;
pub(super) struct Vendor<'a> {
    pub id: &'a str,
    pub minimum: i128,
    pub shipping: i128,
    pub approved: bool,
    pub local: bool,
}
impl<'a> Vendor<'a> {
    pub fn new(id: &'a str, v: &'a Value) -> Res<Self> {
        check(
            !id.is_empty()
                && v.is_object()
                && v.get("shipping").is_some()
                && v.get("minimum").is_some(),
            "vendor shipping and minimum required",
        )?;
        Ok(Self {
            id,
            minimum: amt(v, "minimum")?,
            shipping: amt(v, "shipping")?,
            approved: flag(v, "approved", false)?,
            local: flag(v, "local", false)?,
        })
    }
}
pub(super) struct Offer<'a> {
    pub v: &'a Value,
    pub vendor: usize,
    pub stock: u64,
    pub pool: Option<&'a str>,
    pub state: &'a str,
    pub days: Option<u64>,
    pub moq: u64,
    pub multiple: u64,
    pub tiers: Vec<(u64, i128)>,
    rate: i128,
    tax: i128,
    duty: i128,
    pack: i128,
}
#[derive(Clone, Default)]
pub(super) struct Choice {
    pub orders: Vec<(usize, u64)>,
    pub total: i128,
    pub material: i128,
    pub pieces: u64,
    pub days: u64,
    pub penalty: u64,
}
impl<'a> Offer<'a> {
    pub fn new(v: &'a Value, vendor: usize, data: &Value, now: u64) -> Res<Self> {
        for k in [
            "package",
            "packing",
            "region",
            "source",
            "currency",
            "verification",
            "availability",
        ] {
            key(v, k)?;
        }
        let currency = key(v, "currency")?;
        check(
            currency.len() == 3 && currency.bytes().all(|x| x.is_ascii_uppercase()),
            "offer currency",
        )?;
        check(
            v["valid_until"].is_null() || v["valid_until"].is_u64(),
            "validity format",
        )?;
        let rate = if data["currency"] == currency {
            SCALE
        } else {
            let fx = &data["fx"][currency];
            key(fx, "source")?;
            check(
                fx["as_of"].as_u64().is_some_and(|x| x <= now)
                    && fx["valid_until"].as_u64().is_some_and(|x| x >= now),
                "missing or stale FX",
            )?;
            money(&fx["rate"])?
        };
        let moq = n(v, "moq", 0)?;
        let multiple = n(v, "multiple", 0)?;
        check(
            rate > 0 && rate <= 100000 * SCALE && moq > 0 && multiple > 0,
            "currency rate or lot",
        )?;
        let mut tiers = vec![];
        for t in list(v, "breaks")? {
            let at = t[0].as_u64().ok_or("E_SUPPLY tier quantity")?;
            let price = money(&t[1])?;
            check(
                at <= MAX
                    && price > 0
                    && at > tiers.last().map_or(0, |(q, _)| *q)
                    && t.as_array().is_some_and(|l| l.len() == 2),
                "tier order or nonpositive price",
            )?;
            tiers.push((at, price));
        }
        check(
            tiers.len() <= 64 && tiers.first().is_none_or(|x| x.0 <= moq),
            "price gap at MOQ",
        )?;
        let mut state = key(v, "price_state")?;
        check(
            matches!(
                state,
                "known" | "estimated" | "unknown" | "stale" | "unavailable"
            ),
            "price state",
        )?;
        check(
            matches!(v["tax"].as_str(), Some("included" | "excluded" | "unknown")),
            "tax basis",
        )?;
        let stock = if v["stock"].is_null() {
            0
        } else {
            n(v, "stock", 0)?
        };
        let when = v["quoted"]
            .as_u64()
            .ok_or("E_SUPPLY observation timestamp")?;
        check(when > 0 && when <= now, "future offer")?;
        if tiers.is_empty() {
            state = "unknown"
        }
        if v["availability"] != "available" || stock == 0 {
            state = "unavailable"
        }
        if let Some(end) = v["valid_until"].as_u64() {
            check(end >= when, "invalid validity")?;
            if now > end && matches!(state, "known" | "estimated") {
                state = "stale"
            }
        } else if state == "known" {
            state = "estimated"
        }
        if state == "known" && (v["tax"] == "unknown" || v["verification"] != "verified") {
            state = "estimated"
        }
        let tax = n(v, "tax_ppm", 0)?;
        let duty = n(v, "duty_ppm", 0)?;
        check(
            tax <= 1_000_000 && duty <= 1_000_000 && (tax == 0 || v["tax"] == "excluded"),
            "tax already included or unspecified",
        )?;
        let pool = if v.get("pool").is_some() {
            Some(key(v, "pool")?)
        } else {
            None
        };
        Ok(Self {
            v,
            vendor,
            stock,
            pool,
            state,
            days: if v["days"].is_null() {
                None
            } else {
                Some(n(v, "days", 0)?)
            },
            moq,
            multiple,
            tiers,
            rate,
            tax: tax as i128,
            duty: duty as i128,
            pack: amt(v, "pack_fee")?,
        })
    }
    pub fn block(&self, ctx: &Context) -> Res<Option<&'static str>> {
        let p = ctx.rules;
        let supplier = &ctx.vendors[self.vendor];
        Ok(
            if !allowed(p, "vendors", supplier.id)?
                || (flag(p, "approved_only", false)? && !supplier.approved)
            {
                Some("vendor")
            } else if p.get("region").is_some_and(|r| *r != self.v["region"]) {
                Some("region")
            } else if p.get("max_days").is_some()
                && self.days.unwrap_or(u64::MAX) > n(p, "max_days", 0)?
            {
                Some("lead_time")
            } else if self.state == "known"
                || self.state == "estimated" && flag(p, "allow_estimates", false)?
                || self.state == "stale" && flag(p, "allow_stale", false)?
            {
                None
            } else {
                Some(match self.state {
                    "stale" => "stale",
                    "estimated" => "estimate disabled",
                    "unavailable" => "unavailable",
                    _ => "unknown price",
                })
            },
        )
    }
    pub fn aligned(&self, q: u64) -> u64 {
        q.max(self.moq).div_ceil(self.multiple) * self.multiple
    }
    pub fn price(&self, qty: u64) -> (u64, i128, i128, i128, i128, i128) {
        let &(at, unit) = self
            .tiers
            .iter()
            .rev()
            .find(|t| t.0 <= qty)
            .expect("MOQ covered");
        let goods = div(unit * i128::from(qty) * self.rate, SCALE);
        let pack = div(self.pack * self.rate, SCALE);
        let duty = div(goods * self.duty, SCALE);
        let tax = div((goods + pack + duty) * self.tax, SCALE);
        (at, unit, goods, pack, duty, tax)
    }
}
pub(super) struct Options {
    pub picks: Vec<Choice>,
    pub complete: bool,
    pub nodes: u64,
}
struct Builder<'a, 'b> {
    ctx: &'b Context<'a>,
    offers: &'b [Offer<'a>],
    ids: Vec<usize>,
    need: u64,
    limit: u64,
    out: Options,
}
impl Builder<'_, '_> {
    fn extend(&mut self, from: usize, c: &Choice) {
        if c.pieces >= self.need {
            self.out.picks.push(c.clone());
            if self.need == 0 || self.ctx.vendors.iter().all(|s| s.minimum == 0) {
                return;
            }
        }
        for j in from..self.ids.len() {
            if self.out.nodes >= self.limit {
                self.out.complete = false;
                return;
            }
            let i = self.ids[j];
            let o = &self.offers[i];
            let vendor = &self.ctx.vendors[o.vendor];
            let pool_used = c
                .orders
                .iter()
                .filter(|(k, _)| {
                    o.pool.is_some()
                        && self.offers[*k].vendor == o.vendor
                        && self.offers[*k].pool == o.pool
                })
                .map(|t| t.1)
                .sum::<u64>();
            let cap = (o.stock - pool_used) / o.multiple * o.multiple;
            if cap < o.moq {
                continue;
            }
            let want = o.aligned(self.need.saturating_sub(c.pieces)).min(cap);
            let mut ns = BTreeSet::from([want, o.aligned(1)]);
            // Without order minima a quantity above residual demand is dominated
            // by the first valid quantity on the same tier.
            for &(at, price) in &o.tiers {
                ns.insert(o.aligned(at));
                if vendor.minimum > 0 {
                    let at_min = (vendor.minimum * SCALE + price * o.rate - 1) / (price * o.rate);
                    if at_min <= i128::from(cap) {
                        ns.insert(o.aligned(at_min as u64));
                    }
                }
            }
            let max = if vendor.minimum > 0 { cap } else { want };
            if self.ids.len() > 1 || vendor.minimum > 0 {
                if max / o.multiple <= 64 {
                    for q in 1..=max / o.multiple {
                        ns.insert(q * o.multiple);
                    }
                } else {
                    self.out.complete = false;
                    ns.insert(cap);
                    for k in self.ids.iter().skip(j + 1) {
                        let next = &self.offers[*k];
                        for rem in std::iter::once(next.stock).chain(next.tiers.iter().map(|t| t.0))
                        {
                            ns.insert(o.aligned(self.need.saturating_sub(c.pieces + rem)));
                        }
                    }
                }
            }
            let mut values: Vec<_> = ns.into_iter().filter(|&q| q <= cap && q >= o.moq).collect();
            values.sort_by_key(|&q| q.abs_diff(want));
            for qty in values {
                if self.out.nodes >= self.limit {
                    self.out.complete = false;
                    return;
                }
                self.out.nodes += 1;
                let (_, _, goods, pack, duty, tax) = o.price(qty);
                let mut v = c.clone();
                v.orders.push((i, qty));
                v.total += goods + pack + duty + tax;
                v.material += goods;
                v.pieces += qty;
                v.days = v.days.max(o.days.unwrap_or(MAX + 1));
                v.penalty += u64::from(!vendor.approved)
                    + u64::from(!vendor.local)
                    + u64::from(o.state != "known");
                self.extend(j + 1, &v);
            }
        }
    }
}
pub(super) fn options(ctx: &Context, offers: &[Offer], ids: Vec<usize>, need: u64) -> Res<Options> {
    let limit = n(ctx.rules, "line_budget", 4096)?.clamp(1, 100000);
    let mut b = Builder {
        ctx,
        offers,
        ids,
        need,
        limit,
        out: Options {
            picks: vec![],
            complete: true,
            nodes: 0,
        },
    };
    b.extend(0, &Choice::default());
    b.out
        .picks
        .sort_by_key(|c| (c.total, c.pieces, c.penalty, c.days));
    Ok(b.out)
}
