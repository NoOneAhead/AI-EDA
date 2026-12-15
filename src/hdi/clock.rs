//! Audit an external Pierce crystal on an existing HDI board. Keep package
//! changes in a new branch and make baseline stray assumptions explicit.
use super::*;
use assembly::{Book, Record, number, text};
mod area;
mod contract;
mod feedback;
mod model;
mod proof;
mod shunts;

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Anchor {
    dielectric_um: f64,
    stray_pf: f64,
}
#[derive(Deserialize, Serialize, Default)]
#[serde(default, deny_unknown_fields)]
struct Test {
    crystal_ma_rms: Option<f64>,
    motional_ff: Option<f64>,
    shunt_pf: Option<f64>,
    fall_ns: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    peer_count: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    face_um: Option<f64>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    design: Value,
    er: [f64; 2],
    bus_pf: f64,
    ambient_c: [f64; 2],
    anchor: Anchor,
    #[serde(default)]
    test: Test,
    #[serde(default)]
    detail: bool,
    #[serde(default)]
    contract: bool,
    #[serde(default)]
    shunt_pair: Option<shunts::Stress>,
}
impl Request {
    fn validate(&self) -> Res<()> {
        let [lo, hi] = self.er;
        let [cold, hot] = self.ambient_c;
        let t = &self.test;
        require(
            self.op == "clock_margin"
                && (1.0..=10_000.).contains(&self.bus_pf)
                && lo >= 1.
                && hi <= 20.
                && lo <= hi
                && cold >= -40.
                && hot <= 85.
                && hot >= cold
                && (1.0..=10_000.).contains(&self.anchor.dielectric_um)
                && (0.0..=100.).contains(&self.anchor.stray_pf)
                && t.face_um.is_none_or(|x| self.contract && x >= 1.)
                && t.peer_count
                    .is_none_or(|n| self.contract && (1..=128).contains(&n))
                && t.crystal_ma_rms.is_none_or(|x| (0.0..=100.).contains(&x))
                && t.fall_ns.is_none_or(|x| (0.0..=1e6).contains(&x))
                && t.motional_ff.is_some() == t.shunt_pf.is_some()
                && t.motional_ff.is_none_or(|x| x > 0. && x <= 1000.)
                && t.shunt_pf.is_none_or(|x| x > 0. && x <= 100.),
            "HSE conditions",
        )
    }
}

fn one<I: Iterator>(mut i: I, ctx: &str) -> Res<I::Item> {
    let first = i.next().ok_or_else(|| format!("E_HSE missing {ctx}"))?;
    require(i.next().is_none(), ctx)?;
    Ok(first)
}

fn part<'a>(b: &'a Board, mpn: &str) -> Res<&'a Part> {
    one(b.d.parts.iter().filter(|p| p.mpn == mpn), "HSE unique part")
}

fn net<'a>(p: &'a Part, n: &str) -> Res<&'a String> {
    p.bind
        .get(n)
        .ok_or_else(|| format!("E_HSE missing {}.{}", p.id, n))
}

fn matches_land(p: &Part, mpn: &str, book: &Book, mask50: bool) -> Res<bool> {
    let mut a = assembly::Assembly::default();
    a.add(
        book,
        &p.id,
        mpn,
        assembly::Assignment::ordered(&[net(p, "1")?, net(p, "2")?]),
    )?;
    // Check the full land, mask, paste and conservative 3D body before
    // sharing the existing copper. Apply the board mask profile before comparison.
    let mut new_pkg: Package = parse(&a.parts[0]["package"])?;
    let Some(actual) = &p.package else {
        return Ok(false);
    };
    new_pkg.source["ref"] = json!(book.get(&p.mpn)?.source);
    if mask50 {
        for l in new_pkg.lands.values_mut().filter(|l| l.pth_um.is_none()) {
            l.mask.0 = l.mask.0.max(l.size.0 + 100);
            l.mask.1 = l.mask.1.max(l.size.1 + 100);
        }
    }
    Ok(a.mounts.is_empty() && json!(new_pkg) == json!(actual))
}

struct Circuit<'a> {
    caps: [&'a Part; 2],
    nets: [&'a str; 2],
    crystal: &'a Record,
    resonator: &'a Part,
    mask50: bool,
    profile: &'a Value,
    i2c: Value,
}
fn circuit<'a>(b: &'a Board, book: &'a Book) -> Res<Circuit<'a>> {
    terminals(b, book, false)
}

fn terminals<'a>(b: &'a Board, book: &'a Book, pairs: bool) -> Res<Circuit<'a>> {
    let f = &book.interfaces;
    let chip = &f["controller"];
    let u = part(b, text(chip, "mpn")?)?;
    let names: Set<String> = parse(&f["contract"]["crystals"])?;
    let y = one(
        b.d.parts.iter().filter(|p| names.contains(&p.mpn)),
        "HSE unique crystal",
    )?;
    let crystal = book.get(&y.mpn)?;
    let osc: [String; 2] = parse(&chip["osc_pins"])?;
    let nets = [net(u, &osc[0])?.as_str(), net(u, &osc[1])?.as_str()];
    // Decide from parts outside the crystal network. A single opened-up
    // shunt, a mixed pair, or an unrelated aperture change is not a profile.
    let mask50 =
        b.d.parts
            .iter()
            .filter(|p| !p.bind.values().any(|n| nets.contains(&n.as_str())))
            .filter_map(|p| p.package.as_ref())
            .flat_map(|p| p.lands.values())
            .filter(|l| l.pth_um.is_none())
            .all(|l| l.mask.0 >= l.size.0 + 100 && l.mask.1 >= l.size.1 + 100);
    if mask50 {
        require(
            b.pins
                .iter()
                .filter_map(|p| p.land.as_ref())
                .filter(|l| l.pth_um.is_none())
                .all(|l| l.mask.0 >= l.size.0 + 100 && l.mask.1 >= l.size.1 + 100),
            "clock mask profile",
        )?;
    }
    require(
        nets[0] != nets[1]
            && !nets.contains(&b.d.ground.as_str())
            && net(y, "1")? == nets[0]
            && net(y, "2")? == nets[1]
            && matches_land(y, &y.mpn, book, mask50)?
            && u.package.as_ref().is_some_and(|x| x.sites.len() == 48)
            && !u.bottom
            && !y.bottom
            && b.d.planes.get(&2) == Some(&b.d.ground),
        "HSE crystal, polarity or L2",
    )?;
    let mut options: Set<String> = parse(&f["caps"])?;
    options.extend(parse::<Vec<String>>(&f["contract"]["extra_caps"])?);
    let lookup = |n: &str| -> Res<&Part> {
        require(
            b.nets.get(n).is_some_and(|list| list.len() == 3),
            "HSE terminal count",
        )?;
        let c = one(
            b.d.parts.iter().filter(|p| {
                options.contains(&p.mpn)
                    && p.bind.get("1").is_some_and(|k| k == n)
                    && p.bind.get("2") == Some(&b.d.ground)
            }),
            "HSE shunt",
        )?;
        let card = book.get(&c.mpn)?;
        require(
            matches_land(c, &c.mpn, book, mask50)?
                && !c.bottom
                && c.package
                    .as_ref()
                    .is_some_and(|p| p.source["ref"] == card.source),
            "HSE shunt land/source",
        )?;
        Ok(c)
    };
    let caps = [lookup(nets[0])?, lookup(nets[1])?];
    require(
        pairs || caps[0].mpn == caps[1].mpn,
        "HSE equal shunt parts required",
    )?;
    let supply = net(u, text(chip, "supply")?)?;
    let options: Vec<[String; 2]> = parse(&chip["i2c_pair_options"])?;
    let bus = &f["bus"];
    let profiles = bus["profiles"]
        .as_array()
        .ok_or("E_HSE resistor profiles")?;
    let find = |pin: &str| -> Option<&Part> {
        let signal = u.bind.get(pin)?;
        if b.nets.get(signal)?.len() != 3 || signal == supply || signal == &b.d.ground {
            return None;
        }
        let mut it = b.d.parts.iter().filter(|p| {
            p.bind.get("1") == Some(supply)
                && p.bind.get("2") == Some(signal)
                && profiles.iter().any(|v| v["mpn"] == p.mpn)
        });
        let r = it.next()?;
        it.next().is_none().then_some(r)
    };
    let (scl, sda, x, z) = one(
        options.iter().filter_map(|[p, q]| {
            let x = find(p)?;
            let z = find(q)?;
            (x.id != z.id).then_some((p, q, x, z))
        }),
        "HSE I2C pullup pair",
    )?;
    let profile = one(
        profiles
            .iter()
            .filter(|p| p["mpn"] == x.mpn && p["mpn"] == z.mpn),
        "identical I2C pullups",
    )?;
    let sha = text(profile, "catalog_sha256")?;
    let mut expected = bus["verified_pull_package"].clone();
    expected["source"] = json!({"ref":format!("catalog:{} SHA256 {sha}",x.mpn)});
    let pkg: Package = parse(&expected)?;
    for pull in [x, z] {
        require(
            pull.package
                .as_ref()
                .is_some_and(|p| json!(p) == json!(pkg)),
            "clock pullup land or catalog provenance",
        )?;
    }
    let mut i2c = json!({"pins":[scl,sda],"pullups":[x.id,z.id],"nets":[u.bind[scl],u.bind[sda]],"profile":profile});
    if f.get("synchronized").is_some() {
        i2c["binding"] = feedback::bus(f, [scl, sda])?;
    }
    Ok(Circuit {
        caps,
        nets,
        crystal,
        resonator: y,
        mask50,
        profile,
        i2c,
    })
}

fn branch(
    req: &Request,
    b: &Board,
    runs: &[Run],
    c: &Circuit<'_>,
    pick: &str,
    book: &Book,
    lib: &Value,
) -> V {
    let mut board = req.design["board"].clone();
    let mut sheet = req.design["schematic"].clone();
    let parts = board["parts"].as_array_mut().ok_or("E_HSE BOM")?;
    let card = book.get(pick)?;
    for cap in c.caps {
        require(
            matches_land(cap, pick, book, c.mask50)?,
            "HSE incompatible replacement",
        )?;
        let p = parts
            .iter_mut()
            .find(|p| p["id"] == cap.id)
            .ok_or("E_HSE part")?;
        p["mpn"] = json!(pick);
        p["package"]["source"]["ref"] = json!(card.source);
        sheet["bom"][&cap.id] = json!(pick);
    }
    let alt = Board::compile(parse(&board)?, lib)?;
    require(
        alt.verify(runs)?.is_empty() && ((pick == c.caps[0].mpn) == (alt.key == b.key)),
        "HSE branch",
    )?;
    fabrication::terminals(&sheet, &alt)?;
    Ok(
        json!({"key":alt.key,"parent":b.key,"board":board,"schematic":sheet,"routes":runs,
        "status":"electrical_screen_only","qualified":false,"measured":false,"production":false,
        "requires_fresh":["rail","thermal","CAM","clock_validation"]}),
    )
}

pub(super) fn run(q: &Value) -> V {
    let req: Request = parse(q)?;
    req.validate()?;
    let lib = library()?;
    let b = Board::compile(parse(&req.design["board"])?, &lib)?;
    let runs: Vec<Run> = parse(&req.design["routes"])?;
    require(
        req.design["key"] == b.key && b.verify(&runs)?.is_empty(),
        "HSE stale/open design",
    )?;
    fabrication::terminals(&req.design["schematic"], &b)?;
    let mut book = Book::read("hse", "HseParts/1")?;
    let mut base = Book::read("mcu_carrier", "MCUCarrierParts/1")?;
    let timed = feedback::prepare(&b, &mut book, &mut base)?;
    let mcu = &base.interfaces["mcu"];
    require(
        mcu["mpn"] == book.interfaces["controller"]["mpn"],
        "HSE controller metadata",
    )?;
    let imports: Vec<String> = parse(&book.interfaces["imports"]["mcu_carrier"])?;
    for k in imports {
        let card = base.parts.remove(&k).ok_or("E_HSE missing import")?;
        require(book.parts.insert(k, card).is_none(), "HSE duplicate import")?;
    }
    if let Some(profile) = &req.shunt_pair {
        require(
            req.contract
                && timed
                && req.test.crystal_ma_rms.is_none()
                && req.test.motional_ff.is_none()
                && req.test.fall_ns.is_none()
                && req.test.peer_count.is_none(),
            "ordered shunt scope",
        )?;
        return shunts::search(&req, &b, &runs, profile, book, mcu, &lib);
    }
    let circuit = circuit(&b, &book)?;
    let projections = [
        area::measure(&b, &runs, circuit.nets[0])?,
        area::measure(&b, &runs, circuit.nets[1])?,
    ];
    let model = model::Model::new(&req, mcu, &book, &circuit, projections, b.d.dielectric[0])?;
    let mut choices: Vec<String> = parse(&book.interfaces["caps"])?;
    if req.contract {
        choices.extend(parse::<Vec<String>>(
            &book.interfaces["contract"]["extra_caps"],
        )?);
    }
    let mut trials = vec![];
    for k in choices {
        let item = book.get(&k)?;
        require(
            matches_land(circuit.caps[0], &k, &book, circuit.mask50)?
                && matches_land(circuit.caps[1], &k, &book, circuit.mask50)?,
            "HSE component geometry",
        )?;
        trials.push(model.rank(&k, item)?);
    }
    trials.sort_by(|a, b| {
        a.error
            .total_cmp(&b.error)
            .then_with(|| a.nominal_error.total_cmp(&b.nominal_error))
            .then_with(|| b.unchanged.cmp(&a.unchanged))
            .then_with(|| a.mpn.cmp(&b.mpn))
    });
    let best = trials.first().ok_or("E_HSE no supported capacitors")?;
    let old = trials
        .iter()
        .find(|x| x.unchanged)
        .ok_or("E_HSE original absent")?;
    let candidate = branch(&req, &b, &runs, &circuit, &best.mpn, &book, &lib)?;
    let mut report = json!({"op":"clock_margin","ok":true,"status":"conditional","qualified":false,"measured":false,
         "parent":b.key,"routes_sha256":hash(&req.design["routes"].to_string()),"candidate_key":candidate["key"],"changed":!best.unchanged,"current":old.summary(),"selected":best.summary(),
         "drive":model.drive(),"startup_at_rated_load":model.startup(),"bus":if timed{Value::Null}else{model.timing(circuit.profile)?},
         "unknown":["actual_stray","mounted_frequency","motional_parameters","start_time","crystal_current","bus_edges","filter_delay","junction","manufacturing"]});
    if req.contract || timed {
        let screen = contract::Screen {
            req: &req,
            b: &b,
            runs: &runs,
            c: &circuit,
            book: &book,
            lib: &lib,
            trials: &trials,
        };
        report["contract"] = screen.assess(&candidate)?;
        if timed {
            report["bus"] = report["contract"]["installed_bus"].take();
            report["contract"]
                .as_object_mut()
                .ok_or("E_TIMING summary")?
                .remove("installed_bus");
            report["unknown"] = json!([
                "mounted_load_and_frequency",
                "startup_and_drive",
                "actual_fall_and_filter",
                "physical_400khz_service",
                "absolute_tick_error",
                "remote_endpoint",
                "protocol_timing",
                "hardware"
            ]);
        }
    }
    if req.detail {
        report["candidate"] = candidate;
        report["trials"] = json!(trials.iter().map(|x| &x.values).collect::<Vec<_>>());
        report["copper"] = json!({"nets":circuit.nets,"columns":["top_union_um2","l2_ground_um2","delta_1_vs_0p5_um2"],"projections":projections});
        report["conditions"] = json!({"design_key":b.key,"mask_policy":if circuit.mask50 {"max_original_and_50_per_edge"}else{"original_package"},"dielectric_um":b.d.dielectric[0],"anchor":req.anchor,"er":req.er,
            "ambient_c":req.ambient_c,"bus_pf":req.bus_pf,"test":req.test,"i2c":circuit.i2c,"refs":circuit.caps.map(|p|&p.id),
            "model":"Level 1 planar delta about same artwork, no change to edge fields, mask, pin or mutual terms. Equal nominal pair. No absolute load or clock certification."});
        report["evidence"] = book.interfaces["source"].clone();
        if timed {
            proof::attach(&mut report, &circuit, mcu, &req.design["board"])?;
        }
    }
    Ok(report)
}
