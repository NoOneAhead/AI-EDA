//! Independent synchronous buck branches on one shared VIN and return.
//! Only the qualified pin map in the sealed component book is supported.
use super::*;
use crate::physics::copper;
mod layout;
mod ripple;
pub(in crate::hdi) mod standard;
/// Single and dual DC output portfolios share the CAM and editable-project path.
/// The final copper can be reviewed without implying an electrical release.
pub(in crate::hdi) fn project(plan: &Value, common: &Value) -> V {
    let start = std::time::Instant::now();
    let spec = &plan["spec"];
    let secs: u64 = parse(&common["budget"]["time_s"])?;
    let mut d = standard::solve(spec)?;
    let trials = d["trials"].clone();
    let mut result = json!({"engine":"buck_layout","spec":spec,"ok":false,
        "status":d["status"],"earlier_attempts":trials,"holds":d["holds"],
        "evidence_gaps":["post_layout_regulation","converter_losses_and_temperature","external_loads_and_assembly"]});
    if d["geometry_ok"] == true {
        // DFT already ran in the candidate search. A second pass may only
        // verify the chosen copper. Never substitute an alternate path.
        let review = fabrication::run(
            &json!({"op":"fabrication_review","design":d,
            "repair":false,"detail":true}),
            None,
        )?;
        let candidate = &review["candidate"];
        require(
            candidate["key"] == d["key"]
                && candidate["board"] == d["solution"]["board"]
                && candidate["routes"] == d["solution"]["routes"]
                && candidate["nets"] == d["required_access"]
                && candidate["contacts"] == d["solution"]["dft"]["contacts"],
            "final DC access does not match routed solution",
        )?;
        result["holds"] = review["holds"].clone();
        result["access"] = review["access"].clone();
        result["power"] = review["power"].clone();
        result["key"] = review["board"].clone();
        result["review"] = review;
    }
    if start.elapsed().as_secs() >= secs {
        result["status"] = json!("time_budget");
    }
    result["design"] = d.take();
    Ok(result)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Output {
    pub voltage_v: f64,
    pub rated_a: f64,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    op: String,
    size_mm: [f64; 2],
    vin_v: [f64; 2],
    load_fraction: [f64; 2],
    ambient_c: [f64; 2],
    outputs: Vec<Output>,
    accuracy: f64,
    min_efficiency: f64,
    bandwidth_hz: f64,
    ripple_pp_v: f64,
    max_rise_k: f64,
    variants: usize,
    stage: Option<String>,
    return_policy: Option<String>,
    loss_profiles: Option<Vec<Value>>,
    #[serde(default)]
    detail: bool,
}
impl Request {
    fn check(&self) -> Res<()> {
        let [w, h] = self.size_mm;
        let [vmin, vmax] = self.vin_v;
        let [fmin, fmax] = self.load_fraction;
        let [tmin, tmax] = self.ambient_c;
        let n = self.outputs.len();
        require(
            self.op == "buck_layout"
                && (1..=2).contains(&n)
                && (1..=16).contains(&self.variants)
                && self
                    .loss_profiles
                    .as_ref()
                    .is_none_or(|a| (1..=8).contains(&a.len()))
                && matches!(self.return_policy.as_deref(), None | Some("local" | "base"))
                && matches!(self.stage.as_deref(), None | Some("layout" | "full")),
            "buck branches, variants or stage",
        )?;
        require(
            (52.0..=110.0).contains(&w)
                && (19.0 * n as f64..=90.0).contains(&h)
                && [w, h]
                    .iter()
                    .all(|x| (x * 1000.0 - (x * 1000.0).round()).abs() < 1e-7),
            "buck board area or um precision",
        )?;
        require(
            vmin > 0.
                && vmin <= vmax
                && fmin > 0.
                && fmin <= fmax
                && fmax <= 1.
                && tmin >= -40.
                && tmin <= tmax
                && tmax <= 85.
                && self.accuracy > 0.
                && self.accuracy < 1.
                && self.bandwidth_hz > 0.
                && self.bandwidth_hz <= 1e9
                && self.min_efficiency > 0.
                && self.min_efficiency <= 1.
                && self.ripple_pp_v > 0.
                && self.max_rise_k > 0.
                && self.max_rise_k <= 100.,
            "buck operating envelope",
        )?;
        require(
            self.outputs.iter().all(|z| {
                z.voltage_v > 0. && z.voltage_v * (1. + self.accuracy) < vmin && z.rated_a > 0.
            }),
            "buck output or headroom",
        )
    }
}
#[derive(Deserialize)]
struct Headers {
    power: String,
}
#[derive(Deserialize)]
struct Reference {
    v: f64,
    inductor: String,
    l_h: f64,
    allowed_pairs_ohm: Vec<[f64; 2]>,
}
#[derive(Deserialize)]
struct Book {
    schema: String,
    regulator: String,
    input_bulk: String,
    input_hf: String,
    boot: String,
    output_bulk: String,
    input_qty: usize,
    output_qty: usize,
    headers: Headers,
    resistors: Vec<String>,
    upper_ohm_range: [f64; 2],
    recommendations: Vec<Reference>,
}
fn scalar(p: &Value, k: &str) -> Res<f64> {
    p[k].as_f64()
        .filter(|v| *v > 0.0)
        .ok_or_else(|| format!("E_BUCK_MODEL {k}"))
}
fn pair(p: &Value, k: &str) -> Res<[f64; 2]> {
    let a: [f64; 2] = parse(&p[k])?;
    require(a[0] > 0. && a[0] <= a[1], "buck pair parameter")?;
    Ok(a)
}
type Parts = Map<String, Value>;
fn divider(ambient_c: [f64; 2], max_rise_k: f64, b: &Book, r: &Reference, parts: &Parts) -> V {
    let reg = &parts[&b.regulator]["parameters"];
    let [lo, hi] = pair(reg, "feedback_v")?;
    let nominal = scalar(reg, "vfb_v")?;
    require(lo <= nominal && nominal <= hi, "buck reference")?;
    let mut options = vec![];
    let mut best = None;
    let mut score = f64::INFINITY;
    let resistor = |ohm: f64| -> Res<(&str, f64)> {
        let mpn = b
            .resistors
            .iter()
            .find(|p| parts[*p]["parameters"]["r_ohm"].as_f64() == Some(ohm))
            .ok_or("E_BUCK_MODEL divider pair")?;
        let p = &parts[mpn]["parameters"];
        let tr = scalar(p, "reference_c")?;
        let dt = (ambient_c[0] - tr)
            .abs()
            .max((ambient_c[1] + max_rise_k - tr).abs());
        let t =
            (1. + scalar(p, "tolerance")?) * (1. + scalar(p, "tcr_ppm_per_k")? * dt * 1e-6) - 1.;
        require(t < 1.0, "buck resistor spread")?;
        Ok((mpn, t))
    };
    for &[rt, rb] in &r.allowed_pairs_ohm {
        require(
            rt >= b.upper_ohm_range[0] && rt <= b.upper_ohm_range[1] && rt > 0. && rb > 0.,
            "buck divider range",
        )?;
        let (top, ta) = resistor(rt)?;
        let (bottom, tb) = resistor(rb)?;
        let low = lo * (1. + rt * (1. - ta) / (rb * (1. + tb)));
        let high = hi * (1. + rt * (1. + ta) / (rb * (1. - tb)));
        let worst = (1. - low / r.v).abs().max((high / r.v - 1.).abs());
        let row = json!({"top":top,"bottom":bottom,"ohm":[rt,rb],"nominal_v":nominal*(1.+rt/rb),
           "sensitivity_v":[low,high],"max_error":worst});
        if worst < score {
            best = Some(row.clone());
            score = worst
        }
        options.push(row);
    }
    Ok(
        json!({"selected":best.ok_or("E_BUCK_MODEL resistor candidates")?,"options":options,"scope":"VFB range sensitivity only; conditions, input range, copper, regulation, bias and loop stability are not certified by this comparison"}),
    )
}
fn design(q: &Request) -> V {
    electrical(q.vin_v, q.ambient_c, q.max_rise_k, q.accuracy, &q.outputs)
}

/// Topology synthesis without the independent power-board floorplan.
pub(super) fn electrical(
    vin_v: [f64; 2],
    ambient_c: [f64; 2],
    max_rise_k: f64,
    accuracy: f64,
    outputs: &[Output],
) -> V {
    electrical_with_book("buck", vin_v, ambient_c, max_rise_k, accuracy, outputs)
}

impl Book {
    fn common(&self) -> impl Iterator<Item = &String> {
        [
            &self.regulator,
            &self.input_bulk,
            &self.input_hf,
            &self.boot,
            &self.output_bulk,
            &self.headers.power,
        ]
        .into_iter()
        .chain(self.resistors.iter())
    }
}

fn manifest(directory: &str) -> Res<(Book, Value, String)> {
    let root = crate::catalog::root()?.join(directory);
    let raw =
        fs::read_to_string(root.join("parts.json")).map_err(|e| format!("E_BUCK_BOOK {e}"))?;
    let digest = hash(&raw);
    require(
        digest
            == fs::read_to_string(root.join("parts.sha256"))
                .unwrap_or_default()
                .trim(),
        "buck digest",
    )?;
    let book: Value = serde_json::from_str(&raw).map_err(|e| format!("E_BUCK_BOOK {e}"))?;
    let b: Book = parse(&book)?;
    require(
        b.schema == "BuckParts/1"
            && b.input_qty == 2
            && b.output_qty == 2
            && !b.resistors.is_empty(),
        "buck book format",
    )?;
    Ok((b, book, digest))
}

pub(super) fn electrical_with_book(
    directory: &str,
    vin_v: [f64; 2],
    ambient_c: [f64; 2],
    max_rise_k: f64,
    accuracy: f64,
    outputs: &[Output],
) -> V {
    require(
        (1..=2).contains(&outputs.len())
            && vin_v[0] > 0.
            && vin_v[0] <= vin_v[1]
            && ambient_c[0] <= ambient_c[1]
            && max_rise_k > 0.
            && accuracy > 0.
            && accuracy < 1.
            && outputs.iter().all(|o| {
                o.rated_a > 0. && o.voltage_v > 0. && o.voltage_v * (1. + accuracy) < vin_v[0]
            }),
        "buck electrical envelope",
    )?;

    let (b, book, digest) = manifest(directory)?;
    let mut parts = Parts::new();
    let mut hashes = Map::new();
    let refs = outputs
        .iter()
        .map(|z| {
            b.recommendations
                .iter()
                .find(|r| r.v == z.voltage_v)
                .ok_or("E_BUCK_MODEL unsupported output voltage")
        })
        .collect::<Result<Vec<_>, _>>()?;
    for n in b.common().chain(refs.iter().map(|r| &r.inductor)) {
        if !parts.contains_key(n) {
            let device = crate::catalog::load(n, false)?;
            require(device.raw["mpn"] == *n, "buck MPN")?;
            parts.insert(n.clone(), device.raw.clone());
            hashes.insert(n.clone(), device.digest.clone());
        }
    }
    let reg = &parts[&b.regulator];
    let [lo, hi] = pair(reg, "supply_mv")?;
    require(
        vin_v[0] * 1000. >= lo && vin_v[1] * 1000. <= hi,
        "buck VIN rating",
    )?;
    let reg = &reg["parameters"];
    for name in [&b.input_bulk, &b.input_hf, &b.boot] {
        let c = &parts[name]["parameters"];
        require(
            scalar(c, "rated_v")? >= vin_v[1] && scalar(c, "cap_f")? > 0.,
            "buck input or bootstrap capacitor",
        )?;
    }
    let mut branches = vec![];
    for (i, (z, r)) in outputs.iter().zip(refs).enumerate() {
        let ind = &parts[&r.inductor];
        let l = &ind["parameters"];
        let nominal = scalar(l, "l_h")?;
        let lmin = nominal * (1. - scalar(l, "tolerance")?);
        require(
            (nominal - r.l_h).abs() < 1e-15 && lmin > 0. && ind["route_keepout_um"].is_array(),
            "buck inductor or exclusion",
        )?;
        let rated_v = scalar(&parts[&b.output_bulk]["parameters"], "rated_v")?;
        require(
            rated_v >= r.v * (1. + accuracy) && z.rated_a <= scalar(reg, "rated_a")?,
            "buck output rating",
        )?;
        let peak = z.rated_a + r.v * (1. - r.v / vin_v[1]) / (2. * lmin * scalar(reg, "hz_min")?);
        require(
            peak < scalar(l, "isat_typ_a")? && z.rated_a <= scalar(l, "irp_40k_a")?,
            "buck inductor screen",
        )?;
        let fb = divider(ambient_c, max_rise_k, &b, r, &parts)?;
        branches.push(json!({"id":(["A","B"][i]),"voltage_v":z.voltage_v,"rated_a":z.rated_a,
            "regulator":b.regulator,"inductor":r.inductor,"top":fb["selected"]["top"],"bottom":fb["selected"]["bottom"],
            "input_caps":[b.input_bulk,b.input_bulk],"input_hf":b.input_hf,"boot":b.boot,
            "output_caps":[b.output_bulk,b.output_bulk],"divider":fb,"ccm_peak_screen_a":peak}));
    }
    Ok(
        json!({"branches":branches,"parts":parts,"interfaces":book,"sha256":hashes,"book_sha256":digest,
         "limits":["CCM screen uses minimum L and switching frequency with typical saturation current; no validated transient or core loss limit","parallel header contacts require independent current and mechanical review"]}),
    )
}

pub(super) fn run(input: &Value, out: Option<&Path>) -> V {
    let now = Instant::now();
    let q: Request = parse(input)?;
    q.check()?;
    let d = design(&q)?;
    let mut search = layout::search(&q, &d)?;
    let geometry = search["geometry"].take();
    let solved = geometry["ok"] == true;
    let screen = if solved && q.stage.as_deref() != Some("layout") {
        match ripple::audit(input, &d, &geometry) {
            Ok(v) => v,
            Err(e) => json!({"status":"incomplete","error":e}),
        }
    } else {
        json!({"status":"not_run"})
    };
    let exported = solved
        && out.is_some()
        && screen["error"].is_null()
        && (q.stage.as_deref() == Some("layout") || screen["ok"] == true);
    if exported {
        let replay = copper::run(&geometry["request"], out)?;
        require(
            replay["revision"] == geometry["revision"] && replay["ok"] == true,
            "buck CAM revision",
        )?;
    }
    let mut v = json!({"ok":solved && screen["error"].is_null(),"geometry_ok":solved,"screening_ok":screen["ok"],
        "status":screen["status"],"review_cam":exported,"qualified":false,"measured":false,"release":false,
        "revision":geometry["revision"],"selected":search["chosen"],"rank":search["rank"],"distinct_copper":search["distinct_copper"],
        "attempted":q.variants,"failed":search["attempts"].as_array().map(|a|a.iter().filter(|x|x["ok"]!=true).count()),
        "book_sha256":d["book_sha256"],"connectors":{"input":"J0","outputs":"J<id>","positive":[1,3],"ground":[2,4]},
        "metrics":{"worst_accuracy":screen["worst_accuracy"],"worst_pp_v":screen["worst_pp_v"],"min_full_efficiency":screen["min_full_efficiency"]},
        "limits":"Proposed ENIG, solder mask both sides. Geometry and conditional sensitivity only. No fabrication tolerance, device dynamics or measured approval."});
    if !solved {
        v["error"] = json!("E_BUCK_LAYOUT all candidates failed");
    }
    if !screen["error"].is_null() {
        v["error"] = screen["error"].clone();
    }
    if q.detail {
        v["process"] = json!({"basis":"declared four-layer FR4 engineering candidate, review only","finish":"ENIG",
            "mask":"both","trace_gap_um":[200,200],"rail_width_um":500,"edge_um":400,"via_land_um":600,"drill_um":300,
            "plating_um":20,"nominal_finished_um_if_tool":260,"vendor_confirmed":false,
            "limit":"native copper IR uses identical tool and bore; confirm drilling compensation, finished holes and connector fit"});
        v["design"] = d;
        v["geometry"] = geometry;
        v["search"] = search;
        v["audit"] = screen;
    }
    v["total_us"] = json!(now.elapsed().as_micros());
    Ok(v)
}
