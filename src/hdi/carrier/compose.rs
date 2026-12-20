//! Placement of a carrier and a second module in one geometry solve.
//! Temporary spatial and routing heuristics never replace the input constraints.
use super::*;
pub(in crate::hdi) mod process;
mod repair;
mod revalue;
pub(super) use revalue::reuse_routes;
type Link = (String, String, i32, i32);
type Near = (String, String, i32);
fn owner(pin: &str) -> &str {
    pin.rsplit_once('.').map_or(pin, |x| x.0)
}

pub(in crate::hdi) fn source(plan: &Value) -> Res<Deck> {
    let mut raw = plan["board"].clone();
    let parts = raw["parts"].as_array_mut().ok_or("E_COMPOSE parts")?;
    require(
        !parts.is_empty() && parts.len() <= 128 && plan.get("routes").is_none(),
        "compose needs an unplaced board",
    )?;
    for p in parts {
        require(
            p.is_object() && p.get("at").is_none(),
            "compose expects no coordinates",
        )?;
        p["at"] = json!([0, 0]);
    }
    let mut d: Deck = parse(&raw)?;
    let settings = &plan["placement"];
    if let Some(v) = settings.get("near") {
        d.rules.near.extend(parse::<Vec<Near>>(v)?);
    }
    if let Some(v) = settings.get("edge") {
        for (id, opts) in parse::<Map<String, Vec<(String, i32, i32)>>>(v)? {
            require(
                d.rules.edge.insert(id, opts).is_none(),
                "compose duplicate edge",
            )?;
        }
    }
    require(
        d.rules.fixed.is_empty()
            && d.locked.is_empty()
            && d.rules.near.len() <= 2048
            && d.rules.near.iter().all(|x| (0..=1_000_000).contains(&x.2)),
        "compose original constraints",
    )?;
    Ok(d)
}

fn pair(d: &Deck) -> Res<(&Part, &Part)> {
    let mut a: Vec<_> = d
        .parts
        .iter()
        .filter(|p| {
            ["OSCIN", "OSCOUT"]
                .iter()
                .all(|&n| p.bind.values().any(|k| k == n))
        })
        .collect();
    a.sort_by_key(|p| p.bind.len());
    require(
        a.len() == 2 && a[0].bind.len() == 2 && a[1].bind.len() > 2,
        "compose clock owners",
    )?;
    Ok((a[1], a[0]))
}
fn side(d: &Deck, main: &str) -> Res<(Pt, Pt)> {
    let (start, end) = *d
        .rules
        .window
        .get(main)
        .ok_or("E_COMPOSE controller window")?;
    let mut count = Map::new();
    for &(lo, hi) in d.rules.window.values() {
        if lo.1 == 0
            && hi.1 == d.size.1
            && ((lo.0 == 0 && hi.0 <= start.0) || (hi.0 == d.size.0 && lo.0 >= end.0))
        {
            *count.entry((lo, hi)).or_insert(0) += 1;
        }
    }
    count
        .into_iter()
        .max_by_key(|x| x.1)
        .map(|x| x.0)
        .ok_or_else(|| "E_COMPOSE missing adjacent region".into())
}
fn inside(d: &Deck, k: &str, zone: (Pt, Pt)) -> bool {
    d.rules
        .window
        .get(k)
        .is_some_and(|&(a, z)| a.0 >= zone.0.0 && z.0 <= zone.1.0)
}
fn limits(d: &Deck, zone: (Pt, Pt), bypass: &[Link]) -> Vec<Link> {
    d.rules
        .near
        .iter()
        .filter_map(|(a, z, r)| {
            let cap = d.parts.iter().find(|p| p.id == owner(a))?;
            let rail = cap.bind.get(a.rsplit_once('.')?.1)?;
            let power = d.rules.power.as_ref()?["paths"]
                .as_array()?
                .iter()
                .any(|x| x["net"] == *rail);
            (inside(d, &cap.id, zone)
                && power
                && cap.bind.len() == 2
                && cap.bind.values().any(|n| *n == d.ground)
                && !bypass.iter().any(|v| v.0 == *a && v.1 == *z))
            .then(|| (a.clone(), z.clone(), *r, *r * 3 / 2))
        })
        .collect()
}
fn edge_hint(p: &Part, d: &Deck) -> Option<i32> {
    let pkg = p.package.as_ref()?;
    if pkg.sites.is_empty() || !pkg.sites.iter().all(|s| s.1.starts_with("CONTACT")) {
        return None;
    }
    let extent = pkg
        .sites
        .iter()
        .map(|s| {
            i64::from(s.3.1).abs() + i64::from(pkg.lands.get(&s.4).map_or(0, |pad| pad.size.1)) / 2
        })
        .max()?
        .max(i64::from(pkg.body.1) / 2);
    let setback =
        extent + i64::from(d.rules.copper_edge()) + 2 * (i64::from(d.line) + i64::from(d.gap));
    i32::try_from((setback + 99) / 100 * 100).ok()
}

fn surface_policy(d: &Deck) -> bool {
    d.rules
        .power
        .as_ref()
        .is_some_and(|p| p["spread_max_um"].is_number())
}

// A failed placement has no board to query. Keep the exact trial limits
// and component from the geometric solver, separate from any routed state.
fn place_step(q: &Value, stage: &str, stop: &mut Option<Value>) -> V {
    let mut meter = arrange::SearchBudget::default();
    let result = arrange::measured(q, &mut meter, false);
    if result.is_err()
        && let Some(id) = meter.blocked.as_ref().or(meter.budget_part.as_ref())
    {
        let rules = &q["board"]["rules"];
        let mut item = json!({"phase":stage,"part":id,"tested":meter.tried,
            "stop":if meter.blocked.is_some(){"no_candidate"}else{"budget"}});
        for (source, target) in [
            ("window", "window_um"),
            ("edge", "edge_um_deg"),
            ("rotation", "rotation_deg"),
        ] {
            if let Some(limits) = rules[source].get(id) {
                item[target] = limits.clone();
            }
        }
        *stop = Some(item);
    }
    result
}

fn anchors(
    plan: &Value,
    d: &Deck,
    zone: (Pt, Pt),
    xtal: &str,
    hints: &Guidance,
    dam: Option<i32>,
    stop: &mut Option<Value>,
) -> V {
    let spread = hints.spread;
    let mut q = plan.clone();
    let (lo, hi) = zone;
    let primary = if lo.0 == 0 {
        (Pt(hi.0, 0), d.size)
    } else {
        (Pt(0, 0), Pt(lo.0, d.size.1))
    };
    let mut trial = d.rules.clone();
    trial.mask_dam_um = dam;
    trial.rotation.extend(hints.face.clone());
    trial
        .near
        .retain(|(a, b, _)| owner(a) != xtal && owner(b) != xtal);
    let mut blocks: Vec<String> = vec![];
    for p in &d.parts {
        trial.window.entry(p.id.clone()).or_insert(primary);
        if !inside(d, &p.id, zone) {
            continue;
        }
        if spread && p.bind.len() > 3 {
            for other in &blocks {
                trial
                    .distance
                    .push((other.clone(), p.id.clone(), 8500, 150000));
            }
            blocks.push(p.id.clone());
        }
        if let Some(dist) = edge_hint(p, d)
            && !trial.edge.contains_key(&p.id)
        {
            let side = if lo.0 == 0 { "left" } else { "right" };
            trial.edge.insert(
                p.id.clone(),
                vec![(side.into(), dist, 90), (side.into(), dist, 270)],
            );
        }
    }
    q["board"]["rules"] = json!(trial);
    let beam = q["placement"]["beam"].as_u64().unwrap_or(4);
    require((1..=24).contains(&beam), "compose beam")?;
    q["placement"]["beam"] = json!(hints.beam.unwrap_or(beam.min(4)));
    let opt = q["placement"]
        .as_object_mut()
        .ok_or("E_COMPOSE placement")?;
    opt.remove("near");
    opt.remove("edge");
    place_step(&q, "anchors", stop)
}

fn narrow(d: &mut Deck, id: &str, lo: Pt, hi: Pt) -> Res<()> {
    let (x, y) = d
        .rules
        .window
        .entry(id.to_owned())
        .or_insert((Pt(0, 0), d.size));
    *x = Pt(x.0.max(lo.0), x.1.max(lo.1));
    *y = Pt(y.0.min(hi.0), y.1.min(hi.1));
    require(x.0 < y.0 && x.1 < y.1, "compose trial window")
}
/// Use the unrotated local axes and a failed anchor pass to free the pin row.
/// Nothing in this map may override a requested set of orientations.
#[derive(Default)]
struct Guidance {
    face: Map<String, Vec<i32>>,
    spread: bool,
    beam: Option<u64>,
    stopped: Option<Value>,
}

// When anchor placement ran out of trials, keep fewer partial layouts on
// the spread retry, even if this is the first spread pass. New rotations
// and the next lattice still receive the original width.
fn narrower_retry(current: &Guidance, next: &Guidance, error: &str, requested: u64) -> Option<u64> {
    let width = requested.min(4);
    (error.starts_with("E_BUDGET arrange ")
        && width > 1
        && requested <= 24
        && next.spread
        && current.face == next.face)
        .then_some(width / 2)
}

fn inward(cap: Pt, normal: Pt) -> Option<i32> {
    [0, 90, 180, 270].into_iter().find(|&r| {
        let q = cap.rotate(r);
        Pt(q.0.signum(), q.1.signum()) == Pt(-normal.0, -normal.1)
    })
}
fn learn(b: &Board, chip: &Part, normal: Pt, links: &[Link], zone: (Pt, Pt)) -> Guidance {
    let mut hints = Guidance::default();
    let pin = |name: &str| b.pins.iter().find(|p| p.id == name);
    // Where parallel reservoir and bypass pads converge on one supply lead,
    // orient the nearer part radially rather than covering adjacent GPIOs.
    for (start, end, r, _) in links {
        if owner(end) == chip.id
            && links.iter().any(|x| x.1 == *end && x.2 > *r)
            && let Some(lead) = pin(end)
            && let Some(plate) = pin(start)
            && let Some(c) = b.d.parts.iter().find(|p| p.id == owner(start))
            && !b.d.rules.rotation.contains_key(&c.id)
        {
            let x = lead.at.minus(chip.at);
            let outward = if x.0.abs() > x.1.abs() {
                Pt(x.0.signum(), 0)
            } else {
                Pt(0, x.1.signum())
            };
            if outward == normal
                && let Some(angle) =
                    inward(plate.at.minus(c.at).rotate((360 - c.rot) % 360), normal)
            {
                hints.face.insert(c.id.clone(), vec![angle]);
            }
        }
    }
    // Keep two-terminal series parts facing their local controller lead
    // while the second pass relaxes the placement of surrounding parts.
    for p in &b.d.parts {
        if p.bind.len() != 2
            || inside(&b.d, &p.id, zone)
            || b.d.rules.rotation.contains_key(&p.id)
            || p.bind
                .values()
                .any(|n| b.d.rules.width_um.contains_key(n) || b.plane(n).is_some())
        {
            continue;
        }
        let mut matches = p
            .bind
            .iter()
            .filter(|(_, net)| chip.bind.values().any(|v| v == *net));
        if let Some((label, net)) = matches.next()
            && matches.next().is_none()
            && let Some(target) = b
                .pins
                .iter()
                .find(|v| owner(&v.id) == chip.id && v.net == *net)
            && let Some(start) = pin(&format!("{}.{}", p.id, label))
            && start.at.d2(target.at) < p.at.d2(target.at)
        {
            hints.face.insert(p.id.clone(), vec![p.rot]);
        }
    }
    hints
}

struct Job<'a> {
    plan: &'a Value,
    d: Deck,
    links: Vec<Link>,
    zone: (Pt, Pt),
    lib: &'a Value,
}
impl Job<'_> {
    fn spread(&self, b: &Board, missed: &[String]) -> bool {
        missed.iter().any(|key| {
            b.nets.get(key).is_some_and(|g| {
                g.iter()
                    .any(|&i| inside(&self.d, owner(&b.pins[i].id), self.zone))
            })
        })
    }
    fn place(&self, hints: &Guidance, next: &mut Guidance) -> V {
        let spread = hints.spread;
        let (_, xtal) = pair(&self.d)?;
        // Ordinary four-layer manufacturing review checks a 100 um web.
        // Apply the tighter allowance to both placement passes, retaining
        // the original deck rules and any stricter project or process floor.
        let mut dam = self.d.rules.mask_dam_um;
        if surface_policy(&self.d) {
            let stock: i32 = parse(&self.lib["entries"][&self.d.process]["mask_bridge"])?;
            if dam.unwrap_or(stock) < 100 && stock < 100 {
                dam = Some(100);
            }
        }
        let p = anchors(
            self.plan,
            &self.d,
            self.zone,
            &xtal.id,
            hints,
            dam,
            &mut next.stopped,
        )?;
        let mut b = Board::compile(parse(&p["board"])?, self.lib)?;
        let (chip, crystal) = pair(&b.d)?;
        let chip_name = chip.id.as_str();
        let clearance = 6600;
        let ids = |k: &str| b.nets[k].iter().map(|&i| &b.pins[i]).collect::<Vec<_>>();
        let mut xy = vec![];
        let mut terminals = vec![];
        for net in ["OSCIN", "OSCOUT"] {
            let pins = ids(net);
            let get = |s: &str| {
                pins.iter()
                    .find(|p| p.id.split('.').next() == Some(s))
                    .map(|p| p.at)
                    .ok_or("E_CARRIER clock pin")
            };
            xy.push(get(chip_name)?);
            terminals.push(get(&crystal.id)?);
        }
        let tangent = xy[1].minus(xy[0]);
        let direction = |d: Pt| Pt(d.0.signum(), d.1.signum());
        require(
            (tangent.0 == 0) != (tangent.1 == 0),
            "HSE alignment requires a row of pins",
        )?;
        let delta = terminals[1]
            .minus(terminals[0])
            .rotate((360 - crystal.rot) % 360);
        let rot = [0, 90, 180, 270]
            .into_iter()
            .find(|&a| direction(delta.rotate(a)) == direction(tangent))
            .ok_or("E_CARRIER HSE axis")?;
        let mid = xy[0].plus(Pt(tangent.0 / 2, tangent.1 / 2));
        let d = direction(mid.minus(chip.at));
        let normal = if tangent.0 == 0 {
            Pt(d.0, 0)
        } else {
            Pt(0, d.1)
        };
        *next = learn(&b, chip, normal, &self.links, self.zone);
        let center = mid.plus(Pt(normal.0 * clearance, normal.1 * clearance));
        let pkg = crystal
            .package
            .as_ref()
            .ok_or("E_CARRIER no oscillator package")?;
        let sz = pkg.body.rotate(rot);
        let margin = Pt(
            sz.0.abs() / 2 + if normal.0 == 0 { 900 } else { 750 },
            sz.1.abs() / 2 + if normal.1 == 0 { 900 } else { 750 },
        );

        let size = chip
            .package
            .as_ref()
            .ok_or("E_COMPOSE controller body")?
            .body;
        let ring = size.0.max(size.1) * 6 / 5;
        let id = chip.id.clone();
        let xtal = crystal.id.clone();
        let at = chip.at;
        let tight = self.links.iter().map(|x| x.2).min().unwrap_or_default();
        if let Some(allowed) = b.d.rules.rotation.get(&xtal) {
            require(allowed.contains(&rot), "compose clock rotation")?;
        }
        b.d.rules.rotation.insert(xtal.clone(), vec![rot]);
        narrow(&mut b.d, &xtal, center.minus(margin), center.plus(margin))?;
        let mut fixed = Set::new();
        fixed.insert(id.clone());
        for (a, z, r, _) in &self.links {
            if *r <= tight {
                fixed.extend([owner(a).to_owned(), owner(z).to_owned()]);
            } else if owner(z) == id {
                let lead = b
                    .pins
                    .iter()
                    .find(|p| p.id == *z)
                    .ok_or("E_COMPOSE missing lead")?
                    .at;
                let mut lo = Pt(0, 0);
                let mut hi = b.d.size;
                let delta = lead.minus(at);
                if delta.0.abs() > delta.1.abs() {
                    if delta.1 > 0 {
                        lo.1 = lead.1
                    } else if delta.1 < 0 {
                        hi.1 = lead.1
                    }
                } else if delta.0 > 0 {
                    lo.0 = lead.0
                } else if delta.0 < 0 {
                    hi.0 = lead.0
                }
                narrow(&mut b.d, owner(a), lo, hi)?;
            }
        }
        for part in &b.d.parts {
            let header = part
                .package
                .as_ref()
                .is_some_and(|p| p.lands.values().any(|l| l.pth_um.is_some()));
            if inside(&self.d, &part.id, self.zone) || (header && !spread) {
                fixed.insert(part.id.clone());
            }
            let cap = self
                .links
                .iter()
                .any(|v| owner(&v.0) == part.id || owner(&v.1) == part.id)
                || part
                    .package
                    .as_ref()
                    .is_some_and(|p| p.kind.starts_with('C'));
            if !fixed.contains(&part.id) && !header && !cap && part.id != xtal {
                b.d.rules
                    .distance
                    .push((id.clone(), part.id.clone(), ring, 150000));
            }
        }
        b.d.rules.fixed = fixed;
        b.d.rules.near = self.d.rules.near.clone();
        let opts = &self.plan["placement"];
        let mut out = place_step(
            &json!({"op":"arrange","board":b.d,
        "placement":{"beam":hints.beam.unwrap_or(opts["beam"].as_u64().unwrap_or(4).min(4)),"step":opts["step"],"budget":opts["budget"]}}),
            "alignment",
            &mut next.stopped,
        )?;
        out["board"]["rules"] = json!(self.d.rules);
        out["alignment"] = json!({"pair":xy,"crystal":xtal,"rotation":rot,"outward_um":clearance,
        "window":b.d.rules.window[&xtal],"released_after_placement":true,"outside_ring_um":ring,
        "anchors_tried":p["tried"],"alignment_tried":out["tried"],"spread":spread,"edge_seats":b.d.rules.edge,"trial_rotations":hints.face});
        if let Some(beam) = hints.beam {
            out["alignment"]["retry_beam"] = json!(beam);
        }
        Board::compile(parse(&out["board"])?, self.lib)?;
        Ok(out)
    }
}

pub(super) fn analog_links(plan: &Value, bypass: &[Link]) -> Res<Vec<Link>> {
    let d = source(plan)?;
    let (chip, _) = pair(&d)?;
    Ok(limits(&d, side(&d, &chip.id)?, bypass))
}
fn finalize(board: &Board, v: &mut Value, links: &Value, recover: bool) -> Res<()> {
    if v["ok"] == true {
        let mut runs: Vec<Run> = parse(&v["routes"])?;
        require(board.verify(&runs)?.is_empty(), "compose recheck")?;
        if recover && fanout::check_links(board, &runs, links).is_ok() {
            v["surface"] = seams::repair(board, &mut runs, links)?;
            if surface_policy(&board.d) {
                let mut trial = runs.clone();
                match process::apply(board, &mut trial, links) {
                    Ok(report) => {
                        v["process_search"] = report;
                        runs = trial;
                    }
                    Err(reason) => v["process_search"] = json!({"retained":true,"reason":reason}),
                }
            }
            require(board.verify(&runs)?.is_empty(), "compose surface recheck")?;
            v["routes"] = json!(runs);
        }
        match fanout::check_links(board, &runs, links) {
            Ok(check) => v["link_check"] = check,
            Err(e) => {
                v["ok"] = json!(false);
                v["link_error"] = json!(e);
            }
        }
    }
    Ok(())
}

fn account(v: &mut Value, repairs: &[Value]) -> Res<()> {
    let mut counts: Map<String, usize> = parse(&v["counts"])?;
    for trial in repairs {
        for (net, count) in parse::<Map<String, usize>>(&trial["counts"])? {
            *counts.entry(net).or_default() += count;
        }
    }
    v["expanded"] = json!(counts.values().sum::<usize>());
    v["counts"] = json!(counts);
    Ok(())
}

// Give a promising partial board a chance before exhausting every other
// placement and grid. Early negotiations pay from the same budget and
// leave half of it for the existing end-of-search alternatives.
const RECONNECT_BUDGET: usize = 96;
const RESERVE: usize = RECONNECT_BUDGET / 2;

#[derive(Default)]
struct Frontier {
    best: Option<(usize, usize)>,
    tried: Set<(String, String)>,
}

impl Frontier {
    fn key(v: &Value) -> (String, String) {
        (
            v["key"].as_str().unwrap_or_default().to_owned(),
            hash(&v["routes"].to_string()),
        )
    }
    fn improves(&self, open: usize, legs: usize) -> bool {
        self.best.is_none_or(|rank| (open, legs) < rank)
    }
    fn promote(
        &mut self,
        b: &Board,
        trial: &mut Value,
        links: &Value,
        history: &mut Vec<Value>,
        left: &mut usize,
        end: Instant,
    ) -> Res<bool> {
        let Some(mut early) = left.checked_sub(RESERVE).filter(|n| *n > 0) else {
            return Ok(false);
        };
        if b.n() != 4 || Instant::now() >= end {
            return Ok(false);
        }
        let rank = (
            trial["open"].as_array().ok_or("E_CARRIER open")?.len(),
            trial["missed"]
                .as_array()
                .ok_or("E_CARRIER failures")?
                .len(),
        );
        if !self.improves(rank.0, rank.1) {
            return Ok(false);
        }
        let key = Self::key(trial);
        if self.tried.contains(&key) {
            return Ok(false);
        }
        let from = history.len() - 1;
        let credit = early;
        let mut candidate = trial.clone();
        let Some(mut event) = reconnect(b, &mut candidate, links, &mut early, end)? else {
            return Ok(false);
        };
        *left -= credit - early;
        self.best = Some(rank);
        // A connected board with unresolved manufacturing work can still
        // serve as a final fallback. It cannot preempt the normal search.
        let accepted = candidate["ok"] == true
            && candidate["process_search"]["after"] == json!({})
            && candidate["process_search"]["balance"]["after"]["all_within_15"] == true;
        event["source_trial"] = json!(from);
        event["early"] = json!(true);
        event["selected"] = json!(accepted);
        event["remaining"] = json!(*left);
        history.push(event);
        if accepted {
            *trial = candidate;
        } else if candidate["ok"] != true && early > 0 {
            self.tried.insert(key);
        }
        Ok(accepted)
    }
}

fn reconnect(
    board: &Board,
    trial: &mut Value,
    links: &Value,
    remaining: &mut usize,
    end: Instant,
) -> Res<Option<Value>> {
    let mut records = vec![];
    let before = json!({"failed":trial["missed"],"open":trial["open"]});
    fanout::joint::multiple(board, trial, links, &mut records, remaining, end)?;
    if records.is_empty() {
        return Ok(None);
    }
    account(trial, &records)?;
    if trial["ok"] == true {
        finalize(board, trial, links, true)?;
    }
    Ok(Some(
        json!({"stage":"reconnect","board":board.key,"initial":before,"open":trial["open"], "ok":trial["ok"],"connected":trial["connected"],"trials":records}),
    ))
}

pub(in crate::hdi) fn layout(
    plan: &Value,
    bypass: &[(String, String, i32, i32)],
    lib: &Value,
    deadline: Option<Instant>,
) -> V {
    let recover = deadline.is_some();
    let d = source(plan)?;
    let (chip, _) = pair(&d)?;
    let zone = side(&d, &chip.id)?;
    let analog = limits(&d, zone, bypass);
    let mut links = bypass.to_vec();
    links.extend(analog.iter().cloned());
    require(
        !bypass.is_empty() && links.len() <= 256,
        "compose link count",
    )?;
    let mut job = Job {
        plan,
        d,
        zone,
        lib,
        links,
    };
    let mut history = vec![];
    let mut stops = vec![];
    let mut best = None;
    let mut score = usize::MAX;
    let mut hints = Guidance::default();
    let mut trials = RECONNECT_BUDGET;
    let mut frontier = Frontier::default();
    let mut backups: Vec<((usize, usize, usize), Value)> = vec![];
    let mut placed = Set::new();
    // Retry the same legal windows with a different placement lattice.
    // Learned rotations belong only to the placement which produced them.
    let alternates = [job.d.grid * 2, job.d.line * 2].map(|step| {
        let mut candidate = plan.clone();
        candidate["placement"]["step"] = json!(step);
        candidate
    });
    'place: for pass in 0..if recover {
        2 * (1 + alternates.len())
    } else {
        2
    } {
        if deadline.is_some_and(|t| Instant::now() >= t) {
            break;
        }
        if pass > 0 && pass % 2 == 0 {
            job.plan = &alternates[pass / 2 - 1];
            hints = Guidance {
                spread: true,
                ..Guidance::default()
            };
        }
        let mut next = Guidance::default();
        let spread = hints.spread;
        let p = match job.place(&hints, &mut next) {
            Ok(v) => v,
            Err(e) => {
                let mut row = json!({"stage":"placement","pass":pass,"spread":spread,"error":e});
                if next.face.is_empty() {
                    next.spread = true;
                }
                if recover && pass % 2 == 0 {
                    let requested = job.plan["placement"]["beam"].as_u64().unwrap_or(4);
                    next.beam = narrower_retry(&hints, &next, &e, requested);
                    if let Some(beam) = next.beam {
                        row["retry_beam"] = json!(beam);
                    }
                }
                if let Some(mut stop) = next.stopped.take() {
                    stop["pass"] = json!(pass);
                    stops.push(stop);
                }
                history.push(row);
                hints = next;
                continue;
            }
        };
        let board = Board::compile(parse(&p["board"])?, lib)?;
        if recover && !placed.insert(board.key.clone()) {
            history.push(json!({"stage":"placement","pass":pass,"duplicate":board.key}));
            hints = next;
            continue;
        }
        let mut temp = board.d.clone();
        let mut last = vec![];
        let mut failures = Map::<String, i32>::new();
        for attempt in 0..if recover { 12 } else { 4 } {
            if deadline.is_some_and(|t| Instant::now() >= t) {
                break 'place;
            }
            if attempt > 0 && attempt % 4 == 0 {
                temp.rules.priority = board.d.rules.priority.clone();
                last.clear();
                temp.grid = if attempt == 4 {
                    board.d.line
                } else {
                    board.d.line * 2 / 3
                };
                failures.clear();
            }
            let b = Board::compile(temp.clone(), lib)?;
            let narrow = if recover && b.n() == 2 {
                attempt % 2 == 0
            } else {
                attempt % 4 == 3 && attempt >= 4
            };
            let rear = recover && pass >= 2 && attempt >= 8;
            let mut v = match if narrow {
                fanout::route_with(&b, &job.links, rear, &Set::new(), &[], true)
            } else {
                fanout::solve(&b, &job.links, rear)
            } {
                Ok(v) => v,
                Err(e) => {
                    history
                        .push(json!({"stage":"route","spread":spread,"attempt":attempt,"error":e}));
                    break;
                }
            };
            if recover
                && v["ok"] != true
                && trials > 0
                && v["open"].as_array().is_some_and(|s| s.len() <= 2)
            {
                let mut repairs = vec![];
                let original = json!({"failed":v["missed"],"open":v["open"]});
                repair::try_cut(&board, &mut v, &mut repairs, &mut trials)?;
                if board.n() == 2 && v["ok"] != true {
                    fanout::joint::repair(
                        &board,
                        &mut v,
                        &json!(job.links),
                        &mut repairs,
                        &mut trials,
                    )?;
                }
                if !repairs.is_empty() {
                    account(&mut v, &repairs)?;
                    v["initial"] = original;
                    v["repairs"] = json!(repairs);
                }
            }
            let missed: Vec<String> = parse(&v["open"])?;
            next.spread = (recover && next.spread) || job.spread(&b, &missed);
            finalize(&board, &mut v, &json!(job.links), recover)?;
            let repairs_for_pass = v
                .get("repairs")
                .map(|r| json!({"initial":v["initial"],"trials":r}));
            history.push(
                json!({"stage":"route","pass":pass,"alignment":p["alignment"],"attempt":attempt,
                "board":board.key,"connected":v["connected"],"failed":v["missed"],
                "priority":b.d.rules.priority,"open":missed,"expanded":v["expanded"],"ok":v["ok"],
                "link_error":v["link_error"],"clock":v["clock"]}),
            );
            if recover && let Some(v) = history.last_mut() {
                if let Some(repairs) = repairs_for_pass {
                    v["repair"] = repairs;
                }
                v["placement_step_um"] = job.plan["placement"]["step"].clone();
                v["search_grid_um"] = json!(b.d.grid);
                v["narrow_start"] = json!(narrow);
                v["planes_last"] = json!(rear);
            }
            if recover
                && ((b.n() == 2 && (2..=6).contains(&missed.len()))
                    || (b.n() == 4
                        && (1..=6).contains(&missed.len())
                        && missed.iter().all(|k| b.plane(k).is_none())))
                && v["clock"]
                    .as_array()
                    .is_some_and(|rows| rows.iter().all(|r| r["ok"] == true))
                && v["bypass"]
                    .as_array()
                    .is_some_and(|rows| rows.iter().all(|r| r["ok"] == true))
                && let Some(failures) = v["missed"].as_array()
            {
                // A single open supply can represent dozens of stranded
                // terminals. Keep a few alternatives with fewer broken legs
                // for negotiation if the best net count cannot be closed.
                let rank = (failures.len(), missed.len(), history.len() - 1);
                if backups.len() < 4 || backups.last().is_some_and(|(k, _)| rank < *k) {
                    let mut saved = v.clone();
                    saved["board"] = json!(board.d);
                    saved["key"] = json!(board.key);
                    saved["alignment"] = p["alignment"].clone();
                    saved["analog_limits"] = json!(analog);
                    if let Some(end) = deadline
                        && frontier.promote(
                            &board,
                            &mut saved,
                            &json!(job.links),
                            &mut history,
                            &mut trials,
                            end,
                        )?
                    {
                        saved["history"] = json!(history);
                        return Ok(saved);
                    }
                    backups.push((rank, saved));
                    backups.sort_by_key(|row| row.0);
                    backups.truncate(4);
                }
            }
            if missed.len() < score || v["ok"] == true {
                score = missed.len();
                v["board"] = json!(board.d);
                v["key"] = json!(board.key);
                v["alignment"] = p["alignment"].clone();
                v["analog_limits"] = json!(analog);
                if v["ok"] == true {
                    v["history"] = json!(history);
                    return Ok(v);
                }
                best = Some(v);
            }
            if missed.is_empty() || (!recover && missed == last) {
                break;
            }
            for key in &missed {
                *failures.entry(key.clone()).or_default() += 1;
                temp.rules.priority.insert(key.clone(), 5 + attempt);
            }
            if recover && attempt >= 4 {
                // Accumulate pressure across the two directions instead of
                // cycling priority between the last two blocked signals.
                for (net, count) in &failures {
                    temp.rules
                        .priority
                        .insert(net.clone(), 5 + count * 4 + i32::from(missed.contains(net)));
                }
            }
            last = missed;
        }
        hints = next;
    }
    let mut answer =
        best.unwrap_or_else(|| json!({"ok":false,"status":"unplaced","analog_limits":analog}));
    if let Some(end) = deadline {
        let links = json!(job.links);
        let mut choices = vec![(None, answer.clone())];
        for ((_, _, index), v) in backups {
            if v["key"] != answer["key"] || v["routes"] != answer["routes"] {
                choices.push((Some(index), v));
            }
        }
        for (index, mut trial) in choices {
            if trials == 0 || Instant::now() >= end || answer["ok"] == true {
                break;
            }
            let min_open = if trial["board"]["copper"]
                .as_array()
                .is_some_and(|v| v.len() == 4)
            {
                1
            } else {
                2
            };
            if !trial["open"]
                .as_array()
                .is_some_and(|v| (min_open..=6).contains(&v.len()))
                || !trial["board"]["copper"]
                    .as_array()
                    .is_some_and(|v| matches!(v.len(), 2 | 4))
            {
                continue;
            }
            let board = Board::compile(parse(&trial["board"])?, lib)?;
            if !frontier.tried.is_empty() && frontier.tried.contains(&Frontier::key(&trial)) {
                continue;
            }
            if let Some(mut row) = reconnect(&board, &mut trial, &links, &mut trials, end)? {
                if let Some(pos) = index {
                    row["source_trial"] = json!(pos);
                }
                history.push(row);
                if index.is_none() || trial["ok"] == true {
                    answer = trial;
                }
            }
        }
    }
    if answer["status"] == "unplaced" && !stops.is_empty() {
        answer["stopped"] = json!(stops);
    }
    answer["history"] = json!(history);
    Ok(answer)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn interrupted_negotiation_never_publishes_the_partial_copper() {
        let data = std::fs::read("output/composition-modules/dual-spi/initial/eight/blocked.json")
            .unwrap();
        let data: Value = serde_json::from_slice(&data).unwrap();
        let d = &data["design"];
        let mut raw = d["solution"].clone();
        let before = raw.clone();
        let mut b = Board::compile(parse(&raw["board"]).unwrap(), &library().unwrap()).unwrap();
        let mut links = d["bypass"].clone();
        links
            .as_array_mut()
            .unwrap()
            .extend(raw["analog_limits"].as_array().unwrap().iter().cloned());
        let mut records = vec![];
        let mut left = 4;
        let end = Instant::now() + std::time::Duration::from_secs(120);
        b.d.budget = 8;
        fanout::joint::multiple(&b, &mut raw, &links, &mut records, &mut left, end).unwrap();
        assert!(!records.is_empty());
        assert_eq!(left + records.len(), 4);
        assert!(records.iter().all(|r| r["accepted"] == false));
        assert_eq!(raw, before);
        // The same miss on the early path cannot spend the late reserve,
        // change the original routes, or debit a duplicate trial twice.
        let mut frontier = Frontier::default();
        let mut history = vec![json!({"stage":"route"})];
        let mut credit = RESERVE;
        assert!(
            !frontier
                .promote(&b, &mut raw, &links, &mut history, &mut credit, end)
                .unwrap()
        );
        assert_eq!(history.len(), 1);
        credit += 1;
        assert!(
            !frontier
                .promote(
                    &b,
                    &mut raw,
                    &links,
                    &mut history,
                    &mut credit,
                    Instant::now()
                )
                .unwrap()
        );
        assert_eq!(credit, RESERVE + 1);
        assert!(
            !frontier
                .promote(&b, &mut raw, &links, &mut history, &mut credit, end)
                .unwrap()
        );
        assert_eq!(credit, RESERVE);
        assert_eq!(history.len(), 2);
        assert_eq!(history[1]["selected"], false);
        assert_eq!(history[1]["source_trial"], 0);
        assert_eq!(history[1]["remaining"], RESERVE);
        assert_eq!(history[1]["trials"].as_array().unwrap().len(), 1);
        assert!(frontier.tried.is_empty());
        assert_eq!(raw, before);
        let mut frontier = Frontier::default();
        credit = RECONNECT_BUDGET;
        history.truncate(1);
        assert!(
            !frontier
                .promote(&b, &mut raw, &links, &mut history, &mut credit, end)
                .unwrap()
        );
        assert!(frontier.tried.contains(&Frontier::key(&raw)));
        let rest = credit;
        assert!(
            !frontier
                .promote(&b, &mut raw, &links, &mut history, &mut credit, end)
                .unwrap()
        );
        assert_eq!(credit, rest);
        assert_eq!(history.len(), 2);
        assert_eq!(raw, before);
        let done = left;
        b.d.locked.insert(b.d.ground.clone());
        fanout::joint::multiple(&b, &mut raw, &links, &mut records, &mut left, end).unwrap();
        assert_eq!(left, done);
        assert_eq!(raw, before);
    }

    #[test]
    fn narrow_exhausted_anchor_on_first_or_repeated_spread() {
        let a = Guidance {
            spread: true,
            ..Guidance::default()
        };
        let mut b = Guidance::default();
        let e = "E_BUDGET arrange P tested=10001";
        assert_eq!(narrower_retry(&a, &b, e, 8), None);
        b.spread = true;
        assert_eq!(narrower_retry(&Guidance::default(), &b, e, 8), Some(2));
        assert_eq!(narrower_retry(&a, &b, e, 8), Some(2));
        assert_eq!(narrower_retry(&a, &b, e, 2), Some(1));
        assert_eq!(narrower_retry(&a, &b, e, 1), None);
        assert_eq!(narrower_retry(&a, &b, "E_AUTO board check", 8), None);
        b.face.insert("P".to_owned(), vec![90]);
        assert_eq!(narrower_retry(&a, &b, e, 8), None);
    }

    fn plan() -> Value {
        json!({
            "board":{"size":[60000,42000],"grid":150,"line":150,"gap":150,
             "process":"ML23","strategy":"center","copper":[35,35,35,35],
             "dielectric":[180,1100,180],"planes":{"2":"RET"},"ground":"RET",
             "parts":[
                 {"id":"cpu","mpn":"L","bind":{"5":"OSCIN","6":"OSCOUT","7":"G"}},
                 {"id":"time","mpn":"Q","bind":{"a":"OSCOUT","b":"OSCIN"}},
                 {"id":"box","mpn":"A","bind":{"p":"P"}},
                 {"id":"local","mpn":"C","bind":{"1":"P","2":"RET"}}
             ],
             "rules":{"window":{"cpu":[[11000,2000],[30000,40000]],
                                "box":[[40000,0],[60000,42000]],
                                "local":[[40000,0],[60000,42000]]},
                      "power":{"paths":[{"net":"P"}]}}
            },
            "placement":{"near":[["local.1","box.p",3000]]}
        })
    }

    #[test]
    fn right_hand_zone_and_arbitrary_reference_labels() {
        let mut d = source(&plan()).unwrap();
        let (chip, x) = pair(&d).unwrap();
        assert_eq!((chip.id.as_str(), x.id.as_str()), ("cpu", "time"));
        let zone = side(&d, &chip.id).unwrap();
        let links = limits(&d, zone, &[]);
        assert_eq!(links, vec![("local.1".into(), "box.p".into(), 3000, 4500)]);
        assert!(limits(&d, zone, &links).is_empty());
        narrow(&mut d, "box", Pt(32000, 15000), Pt(51000, 56000)).unwrap();
        assert_eq!(d.rules.window["box"], (Pt(40000, 15000), Pt(51000, 42000)));
        assert!(narrow(&mut d, "box", Pt(1000, 1000), Pt(2000, 2000)).is_err());
    }

    #[test]
    fn no_supplied_placement_or_copper() {
        let mut q = plan();
        q["routes"] = json!([]);
        assert!(source(&q).is_err());
        let mut q = plan();
        q["board"]["parts"][1]["at"] = json!([30000, 18000]);
        assert!(source(&q).is_err());
        let mut q = plan();
        q["board"]["rules"]["fixed"] = json!(["time"]);
        assert!(source(&q).is_err());
    }

    #[test]
    fn radial_orientation_uses_site_coordinates() {
        for r in [0, 90, 180, 270] {
            let lead = Pt(0, 900).rotate(r);
            let solved = inward(lead, Pt(1, 0)).unwrap();
            assert_eq!(lead.rotate(solved), Pt(-900, 0));
        }
        assert!(inward(Pt(900, 900), Pt(1, 0)).is_none());
    }
}
