//! Rebind a pair of current-limited manual controls to an unused SWD
//! contact. These circuit hypotheses need routing and load verification.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Leg {
    net: String,
    leg: String,
    switch: String,
    series: String,
    bias: String,
    common: String,
    contact: String,
    rail_pin: String,
}

struct Wiring<'a> {
    board: &'a Board,
    aliases: Map<String, String>,
}

fn part<'a>(d: &'a Deck, id: &str) -> Res<&'a Part> {
    d.parts
        .iter()
        .find(|p| p.id == id)
        .ok_or_else(|| format!("E_STRAP missing {id}"))
}

fn site(p: &Part) -> Res<&Package> {
    p.package
        .as_ref()
        .ok_or_else(|| format!("E_STRAP package {}", p.id))
}

fn node(p: &Part, net: &str) -> Res<String> {
    let mut pins = p.bind.iter().filter(|(_, v)| v.as_str() == net);
    let (pin, _) = pins.next().ok_or("E_STRAP missing connection")?;
    require(pins.next().is_none(), "ambiguous control pin")?;
    Ok(format!("{}.{pin}", p.id))
}

fn pair(p: &Part, a: &str, b: &str) -> Res<()> {
    require(
        a != b
            && p.bind.len() == 2
            && site(p)?.sites.len() == 2
            && site(p)?.sites.iter().all(|x| x.2 == "passive"),
        "strap passive pair",
    )?;
    node(p, a)?;
    node(p, b)?;
    Ok(())
}

fn aliases(parts: &[Part]) -> Res<Map<String, String>> {
    let mut names = Map::new();
    for p in parts {
        for (id, name, _, _, _) in &site(p)?.sites {
            let pin = format!("{}.{id}", p.id);
            for token in [id, name] {
                let key = format!("{}.{token}", p.id);
                require(
                    names.insert(key, pin.clone()).is_none_or(|v| v == pin),
                    "ambiguous terminal alias",
                )?;
            }
        }
    }
    Ok(names)
}

impl<'a> Wiring<'a> {
    fn bind(board: &'a Board, src: &Value) -> Res<Self> {
        let aliases = aliases(&board.d.parts)?;
        require(
            src["terminal_map"] == json!(aliases),
            "unbound terminal aliases",
        )?;
        let w = Self { board, aliases };
        let mut schematic = src["schematic"].clone();
        for pins in schematic["nets"]
            .as_object_mut()
            .ok_or("E_STRAP nets")?
            .values_mut()
        {
            w.normalize(pins)?;
        }
        w.normalize(&mut schematic["nc"])?;
        fabrication::terminals(&schematic, board)?;
        Ok(w)
    }
    fn pin(&self, terminal: &str) -> Res<&str> {
        self.aliases
            .get(terminal)
            .map(String::as_str)
            .ok_or_else(|| format!("E_STRAP unknown terminal {terminal}"))
    }
    fn normalize(&self, terms: &mut Value) -> Res<()> {
        for id in terms.as_array_mut().ok_or("E_STRAP terminal list")? {
            *id = json!(self.pin(id.as_str().ok_or("E_STRAP terminal")?)?);
        }
        Ok(())
    }
    fn net(&self, key: &str) -> Res<&str> {
        let pin = self.pin(key)?;
        self.board
            .pins
            .iter()
            .find(|p| p.id == pin && !p.net.is_empty())
            .map(|p| p.net.as_str())
            .ok_or_else(|| format!("E_STRAP unbound {key}"))
    }
    fn owners(&self, n: &str) -> Set<&str> {
        self.board
            .d
            .parts
            .iter()
            .filter(|p| p.bind.values().any(|v| v == n))
            .map(|p| p.id.as_str())
            .collect()
    }
    fn branch(&self, x: &Leg, rail: &str, bias: &str, cond: &Value, pull: &str) -> Res<()> {
        let d = &self.board.d;
        let sw = part(d, &x.switch)?;
        let r = part(d, &x.series)?;
        let rb = part(d, &x.bias)?;
        require(
            cond["mpn"] == sw.mpn && cond["series"] == r.mpn && rb.mpn == pull,
            "unproven switch or resistor",
        )?;
        pair(sw, rail, &x.leg)?;
        pair(r, &x.leg, &x.net)?;
        pair(rb, bias, &x.net)?;
        require(
            self.pin(&x.common)? == node(sw, rail)?
                && self.pin(&x.contact)? == node(sw, &x.leg)?
                && self.pin(&x.rail_pin)? == node(rb, bias)?
                && self.owners(&x.leg) == Set::from([x.switch.as_str(), x.series.as_str()]),
            "control branch evidence mismatch",
        )
    }
}

fn pin_token(v: &Value) -> Res<String> {
    match v {
        Value::String(s) if !s.is_empty() => Ok(s.clone()),
        Value::Number(n) if n.is_u64() => Ok(n.to_string()),
        _ => Err("E_STRAP ordinal or pin name".into()),
    }
}

// Preserve the actual SWD pair. A spare must be electrically unused,
// physically populated and explicitly unassigned in every projection.
fn spare_pins(w: &Wiring<'_>, src: &Value, h: &Part, mcu: &Part) -> Res<Set<String>> {
    let debug = &src["headers"]["debug"];
    let mux = &src["mux"];
    let mut groups = mux["selected"]
        .as_array()
        .ok_or("E_STRAP mux")?
        .iter()
        .filter(|v| v["interface"] == "debug");
    let g = groups.next().ok_or("E_STRAP no debug group")?;
    require(
        groups.next().is_none() && g["header"] == h.id && g["unit"] == "SWD",
        "SWD header ownership",
    )?;
    for name in ["SWCLK", "SWDIO"] {
        let io = &g["assignments"][name];
        let n = text(io, "net")?;
        let pin = format!("{}.{}", mcu.id, text(io, "pin")?);
        require(
            w.pin(&format!("{}.{}", h.id, pin_token(&io["header_pin"])?))? == node(h, n)?
                && w.pin(&format!("{}.{}", mcu.id, pin_token(&io["pad"])?))? == w.pin(&pin)?
                && w.pin(&pin)? == node(mcu, n)?,
            "debug assignment",
        )?;
    }
    let header = &src["header_design"];
    let book = Book::read("harwin_m20", "M20Vertical/1")?;
    let model = book.get(&h.mpn)?;
    let posts: Vec<Pt> = parse(&model.parameters["mating_post_centers_um"])?;
    let contacts = header["mating"][&h.id]
        .as_array()
        .ok_or("E_STRAP header contact evidence")?;
    let pkg = site(h)?;
    let declared: Vec<String> = parse(&debug["pins"])?;
    let seen: Set<_> = h.bind.values().collect();
    require(
        !h.bottom
            && header["ok"] == true
            && seen.len() == h.bind.len()
            && declared.len() <= pkg.sites.len()
            && contacts.len() == pkg.sites.len()
            && posts.len() == pkg.sites.len()
            && model.functions.len() == pkg.sites.len()
            && model.pads_um.len() == pkg.sites.len()
            && pkg.source["ref"] == model.source,
        "header scope",
    )?;
    let mut claims = Map::new();
    for row in contacts {
        let key = w.pin(&format!("{}.{}", h.id, pin_token(&row["pin"])?))?;
        require(
            claims.insert(key, row).is_none(),
            "duplicate mating contact",
        )?;
    }
    let mut spares = Set::new();
    for (i, (pad, label, role, at, land)) in pkg.sites.iter().enumerate() {
        let terminal = format!("{}.{pad}", h.id);
        let mate = claims.get(terminal.as_str()).ok_or("E_STRAP contact id")?;
        let n = h.bind.get(pad);
        let [x, y, _, _] = model.pads_um[i];
        require(
            label == &model.functions[i]
                && *at == Pt(x, y)
                && pkg.lands.contains_key(land)
                && mate["pad_um"] == json!(h.at.plus(at.rotate(h.rot)))
                && mate["post_um"] == json!(h.at.plus(posts[i].rotate(h.rot)))
                && mate["name"] == *label
                && mate["role"] == *role
                && mate.get("net") == Some(&json!(n))
                && declared.get(i).map_or("", String::as_str) == n.map_or("", String::as_str),
            "mating contact drift",
        )?;
        if n.is_none() {
            require(
                role == "unused"
                    && matches!(src["roles"][&terminal].as_str(), Some("unused" | "passive")),
                "unverified spare",
            )?;
            spares.insert(pad.clone());
        }
    }
    require(!spares.is_empty(), "no unused SWD contact")?;
    Ok(spares)
}

struct Plan {
    header: String,
    spares: Set<String>,
    reset: Leg,
    boot: Leg,
    rst_pin: String,
}

// Only the exact rated switch family and series value are accepted. This
// verifies the old assignments, not the suitability of an external shunt.
fn plan(src: &Value, w: &Wiring<'_>) -> Res<Plan> {
    let d = &w.board.d;
    let supply = &src["supply_audit"];
    let evidence = &supply["contacts"];
    let cond = &evidence["conditions"];
    let mcu = part(d, text(&src["mux"], "controller")?)?;
    let debug = part(d, text(&src["headers"]["debug"], "id")?)?;
    let common = Book::read("mcu_supply", "MCUSupplyParts/1")?;
    let spec = &common.interfaces["contacts"];
    let series = common.get(text(spec, "series")?)?;
    let ctl = &supply["source"]["controller"];
    require(
        src["mux"]["mpn"] == mcu.mpn
            && ctl["mpn"] == mcu.mpn
            && ["series", "mpn", "bias", "source"]
                .iter()
                .all(|k| cond[*k] == spec[*k])
            && number(&series.parameters, "r_ohm")? == 330.,
        "control material source",
    )?;
    let profile = Book::read("mcu_supply_f0", "MCUSupplyDomains/1")?;
    if common.interfaces["controller"]["mpn"] != mcu.mpn {
        require(
            ctl == &profile.interfaces["controllers"][&mcu.mpn]
                && supply["supply_groups"]["controller"] == mcu.id
                && cond["divider_option"] == ctl["contacts"]["divider_option"],
            "power model binding",
        )?;
    } else {
        require(
            *ctl == common.interfaces["controller"],
            "power model identity",
        )?;
    }
    let reset_net = w.net(&format!("{}.NRST", mcu.id))?;
    let boot_net = w.net(&format!("{}.BOOT0", mcu.id))?;
    let [a, b]: [Leg; 2] = parse(&evidence["legs"])?;
    let (reset, boot) = if a.net == reset_net { (a, b) } else { (b, a) };
    let gnd = d.ground.as_str();
    let rail = w.net(&boot.common)?;
    let names = Set::from([gnd, rail, reset_net, boot_net, &reset.leg, &boot.leg]);
    require(
        names.len() == 6
            && reset.net == reset_net
            && boot.net == boot_net
            && !d.rules.fixed.contains(&debug.id)
            && !d.rules.fixed.contains(&reset.switch)
            && !d.rules.fixed.contains(&boot.switch),
        "control identity or freeze",
    )?;
    node(debug, gnd)?;
    node(debug, rail)?;
    let rst_pin = node(debug, reset_net)?;
    let rst_pin = rst_pin
        .strip_prefix(&format!("{}.", debug.id))
        .ok_or("E_STRAP header")?
        .to_owned();
    let bias = text(cond, "bias")?;
    w.branch(&reset, gnd, rail, cond, bias)?;
    let divider = &evidence["boot_divider"];
    let mut attached = Set::from([boot.bias.as_str(), mcu.id.as_str(), boot.series.as_str()]);
    let pull = if !divider.is_null() {
        let rule = &cond["divider_option"];
        let top = part(d, text(divider, "top")?)?;
        let list: Vec<String> = parse(&rule["choices"])?;
        require(
            divider["bottom"] == boot.bias
                && list.contains(&top.mpn)
                && attached.insert(top.id.as_str()),
            "boot divider provenance",
        )?;
        pair(top, boot_net, rail)?;
        text(rule, "bottom")?
    } else {
        bias
    };
    w.branch(&boot, rail, gnd, cond, pull)?;
    require(
        w.owners(boot_net) == attached
            && Set::from([
                &reset.switch,
                &boot.switch,
                &reset.bias,
                &boot.bias,
                &reset.series,
                &boot.series,
            ])
            .len()
                == 6,
        "unexpected boot wiring",
    )?;
    let mut other = w.owners(reset_net);
    for id in [&reset.bias, &reset.series, &debug.id, &mcu.id] {
        require(other.remove(id.as_str()), "reset wiring")?;
    }
    require(
        other.len() == 1,
        "reset branch must have one reset capacitor",
    )?;
    let cap = part(d, other.first().copied().ok_or("E_STRAP reset capacitor")?)?;
    pair(cap, reset_net, gnd)?;
    let card = crate::catalog::query(&cap.mpn, None)?;
    require(
        card["parameters"]["value"] == "100nF",
        "reset capacitor evidence",
    )?;
    for (id, name, role, _, _) in &site(mcu)?.sites {
        if role == "power" || role == "ground" {
            let terminal = format!("{}.{}", mcu.id, id);
            let n = w.net(&terminal)?;
            require(
                n == if role == "power" { rail } else { gnd },
                "controller supply binding",
            )?;
            if let Some(number) = ctl["pins"].get(name) {
                require(
                    w.pin(&format!("{}.{}", mcu.id, pin_token(number)?))? == terminal,
                    "controller pad map",
                )?;
            }
        }
    }
    let spares = spare_pins(w, src, debug, mcu)?;
    Ok(Plan {
        header: debug.id.clone(),
        spares,
        reset,
        boot,
        rst_pin,
    })
}

fn source_checks(src: &Value, w: &Wiring<'_>) -> Res<()> {
    let b = w.board;
    let d = &b.d;
    let runs: Vec<Run> = parse(&src["routes"])?;
    let probes: Vec<String> = parse(&src["board"]["probes"])?;
    require(
        src["ok"] == true
            && src["open"] == json!([])
            && src["key"] == b.key
            && src["timing"]["candidate_key"] == b.key
            && src["timing"]["routes_sha256"] == hash(&src["routes"].to_string())
            && d.locked.is_empty()
            && !d.probes.is_empty()
            && probes.len() == d.probes.len(),
        "strap source identity, probes or locked nets",
    )?;
    let mut paths = Set::new();
    let rules = d
        .rules
        .power
        .as_ref()
        .ok_or("E_STRAP missing power rules")?;
    for path in rules["paths"].as_array().ok_or("E_STRAP power paths")? {
        let net = text(path, "net")?;
        let expected: Set<_> = b
            .pins
            .iter()
            .filter(|p| p.net == net)
            .map(|p| p.id.as_str())
            .collect();
        let terms: Vec<String> = parse(&path["terminals"])?;
        require(
            paths.insert(net.to_owned())
                && expected.len() == terms.len()
                && terms
                    .iter()
                    .map(|pin| w.pin(pin))
                    .collect::<Res<Set<_>>>()?
                    == expected,
            "incomplete power path",
        )?;
    }
    let active: Set<_> = runs
        .iter()
        .filter(|r| r.probe.is_some())
        .map(|r| r.net.clone())
        .collect();
    require(
        active == d.probes
            && paths.is_subset(&active)
            && d.rules.width_um.keys().all(|k| paths.contains(k))
            && d.planes.values().all(|name| paths.contains(name))
            && paths.contains(&d.ground),
        "unbound probe or power path",
    )?;
    let inspected = dft::run(
        &json!({"op":"power_access","board":src["board"],"routes":src["routes"],
        "fixture":src["fixture"],"repair":false}),
        None,
    )?;
    require(
        inspected["ok"] == true
            && inspected["key"] == b.key
            && inspected["contacts"] == src["contacts"]
            && inspected["fixture"] == src["fixture"],
        "missing access evidence",
    )?;
    let mut bypass: Vec<(String, String, i32, i32)> = parse(&src["bypass"])?;
    let mut bound = Set::new();
    for (cap, lead, _, _) in &mut bypass {
        *cap = w.pin(cap)?.to_owned();
        *lead = w.pin(lead)?.to_owned();
        require(
            bound.insert((cap.clone(), lead.clone())),
            "duplicate bypass",
        )?;
    }
    for item in src["supply_audit"]["capacitors"]["bypass"]
        .as_array()
        .ok_or("E_STRAP supply bypass")?
    {
        let pad = w.pin(text(item, "pad")?)?;
        let feed = w.pin(text(item, "supply")?)?;
        let owner = part(d, text(item, "id")?)?;
        require(
            item["mpn"] == owner.mpn
                && node(owner, w.net(feed)?)? == pad
                && bound.remove(&(pad.to_owned(), feed.to_owned())),
            "unbound bypass",
        )?;
    }
    require(bound.is_empty(), "incomplete bypass evidence")?;
    check_links(b, &runs, &json!(bypass))?;
    Ok(())
}

fn schematic(d: &Deck) -> V {
    let mut nets: Map<String, Vec<String>> = Map::new();
    let mut nc = Set::new();
    let mut bom = Map::new();
    for p in &d.parts {
        require(bom.insert(&p.id, &p.mpn).is_none(), "duplicate strap part")?;
        for (pin, _, _, _, _) in &site(p)?.sites {
            let id = format!("{}.{pin}", p.id);
            if let Some(n) = p.bind.get(pin) {
                nets.entry(n.clone()).or_default().push(id)
            } else {
                require(nc.insert(id), "duplicate strap NC")?;
            }
        }
    }
    require(
        nets.values().all(|v| v.len() > 1),
        "orphan net after strap replacement",
    )?;
    Ok(json!({"bom":bom,"nets":nets,"nc":nc}))
}

fn rewire(
    d0: &Deck,
    p: &Plan,
    pin: &str,
    series: bool,
    mut prior: Set<String>,
    aliases: &Map<String, String>,
) -> Res<(Deck, Value, Set<String>)> {
    require(
        d0.locked.is_empty()
            && !d0.rules.fixed.contains(&p.header)
            && !d0.rules.fixed.contains(&p.boot.switch)
            && !d0.rules.fixed.contains(&p.reset.switch),
        "frozen control topology",
    )?;
    let mut d = d0.clone();
    let mut drop = Set::from([p.reset.switch.clone(), p.boot.switch.clone()]);
    if !series {
        require(
            !d.rules.fixed.contains(&p.reset.series),
            "frozen reset resistor",
        )?;
        drop.insert(p.reset.series.clone());
    }
    let h = d
        .parts
        .iter_mut()
        .find(|part| part.id == p.header)
        .ok_or("E_STRAP header")?;
    let pkg = h.package.as_mut().ok_or("E_STRAP debug footprint")?;
    let t = pkg
        .sites
        .iter_mut()
        .find(|s| s.0 == pin)
        .ok_or("E_STRAP contact not found")?;
    require(
        p.spares.contains(pin)
            && t.2 == "unused"
            && h.bind.insert(pin.to_owned(), p.boot.leg.clone()).is_none(),
        "strap pin in use",
    )?;
    t.2 = "passive".into();
    if series {
        require(
            h.bind
                .insert(p.rst_pin.clone(), p.reset.leg.clone())
                .as_ref()
                == Some(&p.reset.net),
            "reset endpoint",
        )?;
    }
    let mut removed = Set::new();
    for part in &d.parts {
        if drop.contains(&part.id) {
            for (pad, _, _, _, _) in &site(part)?.sites {
                removed.insert(format!("{}.{pad}", part.id));
            }
        }
    }
    d.parts.retain(|part| !drop.contains(&part.id));
    let exposed = format!("{}.{pin}", p.header);
    let sc = schematic(&d)?;
    require(
        prior.remove(&exposed) && sc["nc"] == json!(prior),
        "NC delta",
    )?;
    let power = d.rules.power.as_mut().ok_or("E_STRAP missing paths")?;
    for path in power["paths"].as_array_mut().ok_or("E_STRAP paths")? {
        let net = text(path, "net")?.to_owned();
        let expected: Vec<String> = parse(&sc["nets"][&net])?;
        let mut terms = Vec::new();
        for old in parse::<Vec<String>>(&path["terminals"])? {
            let key = aliases.get(&old).ok_or("E_STRAP unknown rail terminal")?;
            if !removed.contains(key) {
                terms.push(key.clone());
            }
        }
        require(
            terms.len() == expected.len()
                && terms.iter().collect::<Set<_>>() == expected.iter().collect::<Set<_>>(),
            "power terminal delta",
        )?;
        path["terminals"] = json!(terms);
    }
    Ok((d, sc, drop))
}

fn project(src: &Value, w: &Wiring<'_>, p: &Plan, pin: &str, series: bool, lib: &Value) -> V {
    let prior: Vec<String> = parse(&src["schematic"]["nc"])?;
    let prior = prior
        .iter()
        .map(|k| w.pin(k).map(str::to_owned))
        .collect::<Res<_>>()?;
    let (d, sc, drop) = rewire(&w.board.d, p, pin, series, prior, &w.aliases)?;
    let exposed = format!("{}.{pin}", p.header);
    let changed = Board::compile(d, lib)?;
    fabrication::terminals(&sc, &changed)?;
    Ok(
        json!({"board":changed.d,"schematic":sc,"drop":drop,"limited":series,
        "reset":format!("{}.{}",p.header,p.rst_pin),"exposed":exposed}),
    )
}

pub(super) fn alternatives(src: &Value) -> V {
    let lib = library()?;
    let b = Board::compile(parse(&src["board"])?, &lib)?;
    let w = Wiring::bind(&b, src)?;
    source_checks(src, &w)?;
    let p = plan(src, &w)?;
    let mut candidates = vec![];
    let mut rejected = vec![];
    require(
        p.spares.len() <= 4,
        "too many spare contacts for control search",
    )?;
    for pin in &p.spares {
        for limited in [true, false] {
            match project(src, &w, &p, pin, limited, &lib) {
                Ok(x) => candidates.push(x),
                Err(e) => rejected.push(json!({"pin":pin,"limited":limited,"error":e})),
            }
        }
    }
    Ok(
        json!({"status":"proposal_only","source_key":b.key,"adopted":false,"candidates":candidates,
      "rejected":rejected,"requires":["external_preset_harness","routing","fresh_power_and_contacts","DFT","ERC","DRC","assembly","CAM"]}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    // A topological unit fixture only. Neither manufactured dimensions
    // nor wiring from a released assembly are embedded in the search.
    fn component(id: &str, pins: &[(&str, &str, &str)]) -> Part {
        let sites: Vec<_> = pins
            .iter()
            .enumerate()
            .map(|(i, (key, label, n))| {
                json!([
                    key,
                    label,
                    if n.is_empty() { "unused" } else { "passive" },
                    [i, 0],
                    key
                ])
            })
            .collect();
        let bind: Map<_, _> = pins
            .iter()
            .filter(|t| !t.2.is_empty())
            .map(|t| (t.0, t.2))
            .collect();
        parse(
            &json!({"id":id,"mpn":"unit","at":[0,0],"bind":bind,"package":{
            "body":[2,2],"height":1,"court":0,"tolerance":0,"kind":"unit","lands":{},
            "sites":sites,"source":{}}}),
        )
        .unwrap()
    }
    fn fixture() -> (Deck, Plan) {
        let two = |id: &str, a: &str, b: &str| component(id, &[("A", "start", a), ("B", "end", b)]);
        let header = component(
            "Port",
            &[
                ("CLK", "line", "rst"),
                ("K", "spare", ""),
                ("H", "rail", "V"),
                ("L", "ground", "Z"),
            ],
        );
        let parts = vec![
            header,
            two("rst_switch", "Z", "reset_input"),
            two("boot_switch", "mode_input", "V"),
            two("rst_lim", "rst", "reset_input"),
            two("boot_lim", "mode_input", "mode"),
            two("controls", "mode", "rst"),
            two("feeds", "V", "Z"),
        ];
        let d = parse(
            &json!({"size":[10,10],"grid":1,"line":1,"gap":1,"process":"unit",
          "ground":"Z","parts":parts,"copper":[],"dielectric":[],"planes":{},
          "rules":{"power":{"paths":[{"net":"Z","terminals":["Port.L","rst_switch.A","feeds.end"]},
             {"net":"V","terminals":["Port.H","boot_switch.B","feeds.A"]}]}}}),
        )
        .unwrap();
        let leg = |net: &str, name: &str| Leg {
            net: net.into(),
            leg: format!("{name}_input"),
            switch: format!("{net}_switch"),
            series: format!("{net}_lim"),
            common: String::new(),
            contact: String::new(),
            bias: String::new(),
            rail_pin: String::new(),
        };
        let p = Plan {
            header: "Port".into(),
            spares: Set::from(["K".into()]),
            reset: leg("rst", "reset"),
            boot: leg("boot", "mode"),
            rst_pin: "CLK".into(),
        };
        (d, p)
    }
    fn proposal(d: &Deck, p: &Plan, limited: bool) -> Res<(Deck, Value, Set<String>)> {
        let a = aliases(&d.parts)?;
        rewire(d, p, "K", limited, Set::from([a["Port.spare"].clone()]), &a)
    }

    #[test]
    fn two_variants_keep_original_and_power_projection() {
        let (d, p) = fixture();
        let old = json!(d);
        for series in [true, false] {
            let (new, sc, drop) = proposal(&d, &p, series).unwrap();
            assert_eq!(drop.len(), if series { 2 } else { 3 });
            assert_eq!(drop.contains("rst_lim"), !series);
            assert!(!drop.contains("boot_lim"));
            assert_eq!(sc["nc"], json!([]));
            assert_eq!(sc["nets"]["mode_input"], json!(["Port.K", "boot_lim.A"]));
            assert_eq!(sc["nets"]["reset_input"].is_array(), series);
            assert_eq!(
                new.parts[0].bind["CLK"],
                if series { "reset_input" } else { "rst" }
            );
            assert_eq!(
                new.rules.power.unwrap()["paths"][0]["terminals"],
                json!(["Port.L", "feeds.B"])
            );
            assert_eq!(json!(d), old);
        }
    }

    #[test]
    fn alias_and_power_counterexamples() {
        let (mut d, p) = fixture();
        let mut pin = component("Ambiguous", &[("Q", "X", "rst"), ("X", "Y", "mode")]);
        assert!(aliases(&[pin.clone()]).is_err());
        pin.bind.insert("X".into(), "rst".into());
        assert!(node(&pin, "rst").is_err());
        let a = aliases(&d.parts).unwrap();
        assert!(rewire(&d, &p, "K", true, Set::new(), &a).is_err());
        assert!(rewire(&d, &p, "CLK", true, Set::from(["Port.K".into()]), &a).is_err());
        d.rules.power.as_mut().unwrap()["paths"][0]["terminals"] =
            json!(["Port.L", "rst_switch.A"]);
        assert!(proposal(&d, &p, true).is_err());
        d.rules.power.as_mut().unwrap()["paths"][0]["terminals"] =
            json!(["Port.L", "feeds.B", "feeds.end"]);
        assert!(proposal(&d, &p, false).is_err());
    }

    #[test]
    fn reject_locked_design_frozen_resistor_and_live_terminal() {
        let (mut d, p) = fixture();
        d.locked.insert("rst".into());
        assert!(proposal(&d, &p, true).is_err());
        d.locked.clear();
        d.rules.fixed.insert(p.reset.series.clone());
        assert!(proposal(&d, &p, true).is_ok());
        assert!(proposal(&d, &p, false).is_err());
        d.parts[0].bind.insert("K".into(), "reserved".into());
        assert!(proposal(&d, &p, true).is_err());
    }
}
