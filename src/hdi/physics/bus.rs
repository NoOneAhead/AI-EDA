//! Source-synchronous buses, explicit member groups and physical reference planes.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lane {
    data: Vec<String>,
    strobe: String,
    max_delta_ps: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    board: Deck,
    routes: Vec<Run>,
    lanes: Vec<Lane>,
    single_ohm: [f64; 2],
    link: Value,
    #[serde(default)]
    detail: bool,
}
#[derive(Deserialize)]
struct Corner {
    er: f64,
    etch_um: i32,
    dielectric_scale: f64,
    mesh_um: Option<f64>,
}

fn section(b: &Board, l: usize, x: &Corner, cache: &mut crate::physics::Cache) -> V {
    let above = (1..l).rev().find(|a| b.d.planes.contains_key(a));
    let below = (l + 1..=b.n()).find(|a| b.d.planes.contains_key(a));
    let references: Vec<_> = [above, below].into_iter().flatten().collect();
    require(
        !references.is_empty() && (l == 1 || l == b.n() || references.len() == 2),
        "inner bus conductor needs adjacent bounding planes",
    )?;
    let sep = |other: usize| {
        let a = l.min(other);
        let z = l.max(other);
        f64::from(b.d.dielectric[a - 1..z - 1].iter().sum::<i32>()) * x.dielectric_scale
            + f64::from(b.d.copper[a..z - 1].iter().sum::<i32>())
    };
    let w = b.d.line - 2 * x.etch_um;
    require(w >= b.proc.min_line, "corner width")?;
    let mut q = json!({"op":"impedance","level":3,"width_um":w,"height_um":sep(references[0]),
        "copper_um":b.d.copper[l-1],"er":x.er});
    if let Some(&other) = references.get(1) {
        q["upper_um"] = json!(sep(other))
    }
    // Use the smaller spacing for asymmetric striplines on either face.
    let nearest = references
        .iter()
        .map(|&k| sep(k))
        .fold(f64::INFINITY, f64::min);
    q["mesh_um"] = json!(x.mesh_um.unwrap_or((nearest / 20.).clamp(1.5, 4.)));
    let value = cache.request(None, &q)?;
    let mut m = value["metrics"].clone();
    require(
        m["delay_s_m"].as_f64().is_some_and(|v| v > 0.)
            && m["z_ohm"].as_f64().is_some_and(|v| v > 0.),
        "missing section result",
    )?;
    m["references"] = json!(references);
    m["section"] = q;
    m["grid_um"] = value["mesh_um"].clone();
    m["ac_reference_assumed"] = json!(references.iter().any(|l| b.d.planes[l] != b.d.ground));
    Ok(m)
}

pub(in crate::hdi) fn run(q: &Value) -> V {
    let r: Request = parse(q)?;
    let [lo, hi] = r.single_ohm;
    require(
        r.op == "bus_audit"
            && lo > 0.
            && hi > lo
            && (1..=16).contains(&r.lanes.len())
            && r.link["full_trunk"] == true,
        "bus constraints or missing full_trunk",
    )?;
    let b = Board::compile(r.board, &library()?)?;
    let open = b.verify(&r.routes)?;
    if !open.is_empty() {
        return Ok(
            json!({"status":"open_or_unmatched","ok":false,"open":open,"qualified":false,"measured":false}),
        );
    }
    let pair = pair::link::audit(&b, &r.routes, &json!({"link":r.link,"detail":true}), &[])?;
    let corners: Vec<Corner> = parse(&r.link["corners"])?;
    let mut pass = pair["ok"] == true;
    let mut cache = crate::physics::Cache::default();
    let mut sections = Map::new();
    let mut signals = Set::new();
    let mut results = vec![];
    let mut failures = Set::new();
    let mut worst_delta = 0.0f64;
    let mut min_margin = f64::INFINITY;
    let mut limits = Set::new();
    let mut low_z = f64::INFINITY;
    let mut high_z = 0.0f64;
    let mut member = Set::new();
    for lane in &r.lanes {
        require(
            (1..=32).contains(&lane.data.len())
                && lane.max_delta_ps >= 0.
                && member.insert(&lane.strobe),
            "lane or repeated strobe",
        )?;
        let strobe = pair["pairs"]
            .as_array()
            .ok_or("E_BUS reference pairs")?
            .iter()
            .find(|row| row["nets"][0] == lane.strobe)
            .ok_or("E_BUS strobe must be positive rail of an audited differential pair")?;
        for name in &lane.data {
            require(
                signals.insert(name)
                    && signals.len() <= 128
                    && !b.d.coupled.iter().any(|p| p.nets.contains(name)),
                "data member repeated or differential",
            )?;
            let route = r
                .routes
                .iter()
                .find(|s| s.net == *name)
                .ok_or("E_BUS missing signal")?;
            let f = b.flight(route)?;
            let mut stats = vec![];
            if f.stub_um > 0. {
                limits.insert("unused_via_barrel");
            }
            for (i, x) in corners.iter().enumerate() {
                let mut delay = 0.;
                let mut impedance_ok = true;
                for (&l, &length) in &f.layer_um {
                    if let std::collections::btree_map::Entry::Vacant(v) = sections.entry((i, l)) {
                        v.insert(section(&b, l, x, &mut cache)?);
                    }
                    let m = &sections[&(i, l)];
                    let z = m["z_ohm"].as_f64().ok_or("E_BUS impedance")?;
                    low_z = low_z.min(z);
                    high_z = high_z.max(z);
                    if m["ac_reference_assumed"] == true {
                        limits.insert("supply_plane_ac_reference");
                    }
                    impedance_ok &= (lo..=hi).contains(&z);
                    delay += length * 1e6 * m["delay_s_m"].as_f64().ok_or("E_BUS delay")?;
                }
                let wall = f
                    .hops
                    .iter()
                    .map(|&(a, z)| {
                        f64::from(b.d.dielectric[a - 1]) * x.dielectric_scale
                            + 0.5 * f64::from(b.d.copper[a - 1] + b.d.copper[z - 1])
                    })
                    .sum::<f64>();
                delay += wall * 1e6 * x.er.sqrt() / 299792458.;
                let reference = strobe["corners"][i]["full_trunk"]["delay_ps"][0]
                    .as_f64()
                    .ok_or("E_BUS strobe delay")?;
                let delta = (delay - reference).abs();
                let ok = impedance_ok && delta <= lane.max_delta_ps;
                worst_delta = worst_delta.max(delta);
                min_margin = min_margin.min(lane.max_delta_ps - delta);
                if !ok {
                    pass = false;
                    failures.insert(name);
                }
                stats.push(json!({"index":i,"data_ps":delay,"strobe_ps":reference,"delta_ps":delta,"impedance_ok":impedance_ok,
                    "delay_ok":delta<=lane.max_delta_ps,"ok":ok}));
            }
            results.push(json!({"net":name,"strobe":lane.strobe,"layer_um":f.layer_um,"travelled_via_um":f.wall_um,
                "stub_um":f.stub_um,"length_um":f.total(),"corners":stats}));
        }
    }
    let mut out = json!({"ok":pass,"status":if pass{"conditional_only"}else{"screen_failed"},"board":b.key,
        "routes_sha256":pair["routes_sha256"],"pairs_ok":pair["ok"],"signals":signals.len(),"corners":corners.len(),
        "max_delta_ps":worst_delta,"min_delta_margin_ps":min_margin,"single_ohm":[low_z,high_z],"failed_signals":failures,
        "sections":sections.len(),"differential":pair["metrics"],"risks":limits,"qualified":false,"measured":false,
        "scope":"L3 homogeneous dielectric sections and L1 flight times. DQ uses traversed copper centrelines. Strobe uses full trunk and hole depths. No loading, reference transfer, launches, skew calibration, eye or protocol signoff."});
    if r.detail {
        out["members"] = json!(results);
        out["field"] = json!(
            sections
                .into_iter()
                .map(|((i, l), v)| json!({"index":i,"layer":l,"result":v}))
                .collect::<Vec<_>>()
        );
        out["pairs"] = pair;
    }
    Ok(out)
}
