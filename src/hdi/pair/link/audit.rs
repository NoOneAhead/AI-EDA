use super::*;
mod trunk;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Corner {
    er: f64,
    // Positive means copper recession at each edge, so total width drops by 2e.
    etch_um: i32,
    dielectric_scale: f64,
    mesh_um: Option<f64>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Spec {
    basis: String,
    corners: Vec<Corner>,
    min_ohm: f64,
    max_ohm: f64,
    max_delay_ps: f64,
    max_skew_ps: f64,
    #[serde(default)]
    full_trunk: bool,
    #[serde(default)]
    pair_ohm: Map<String, [f64; 2]>,
}

struct LayerSpan {
    layer: usize,
    length: [f64; 2],
    paired: f64,
}
fn spans(b: &Board, c: &Pair, rails: [&Run; 2]) -> Res<Vec<LayerSpan>> {
    let mut rows = vec![];
    for layer in [1, b.n()] {
        let portions = rails.map(|r| Run {
            lines: r.lines.iter().filter(|s| s.2 == layer).copied().collect(),
            ..Run::default()
        });
        let length = portions.each_ref().map(|r| {
            r.lines
                .iter()
                .map(|(a, z, _)| (a.d2(*z) as f64).sqrt())
                .sum::<f64>()
        });
        if length == [0., 0.] {
            continue;
        }
        let [x, y] = &portions;
        let paired = coupled(x, y, c.pitch).min(coupled(y, x, c.pitch)) as f64;
        let reference = b.reference(&b.d.ground, layer).unwrap_or(c.reference);
        let first = layer.min(reference);
        let last = layer.max(reference);
        require(
            (first + 1..last).all(|l| !b.d.planes.contains_key(&l)),
            "intervening reference plane",
        )?;
        rows.push(LayerSpan {
            layer,
            length,
            paired,
        });
    }
    require(rows.iter().any(|r| r.paired > 0.), "missing coupled span")?;
    Ok(rows)
}

fn return_vias(b: &Board, c: &Pair, r: [&Run; 2], runs: &[Run]) -> Res<Vec<Value>> {
    let mut evidence = vec![];
    for (p, n) in r[0].vias.iter().zip(&r[1].vias) {
        let (d, v) = runs
            .iter()
            .filter(|run| run.net == b.d.ground)
            .flat_map(|run| &run.vias)
            .filter(|v| v.first <= p.first && v.last >= p.last && !v.nfp.contains(&c.reference))
            .map(|v| (v.at.d2(p.at).max(v.at.d2(n.at)), v))
            .min_by_key(|v| v.0)
            .ok_or("E_PAIR missing return via")?;
        require(d <= i64::from(c.stitch).pow(2), "distant return via")?;
        evidence.push(json!({"p_um":p.at,"n_um":n.at,"span":[p.first,p.last],"return_um":v.at,"max_distance_um":(d as f64).sqrt(),
            "antipads_um":[p.anti,n.anti],"barrel_um":b.depth(p)}));
    }
    Ok(evidence)
}

fn metric(result: &Value, name: &str) -> Res<f64> {
    result["metrics"][name]
        .as_f64()
        .filter(|v| v.is_finite() && *v > 0.)
        .ok_or_else(|| format!("E_PAIR missing {name}"))
}
fn section(
    cache: &mut crate::physics::Cache,
    b: &Board,
    c: &Pair,
    l: usize,
    x: &Corner,
    trunk: Option<&trunk::Trunk>,
) -> Res<(f64, f64, f64, Value)> {
    let reference = trunk
        .and_then(|t| t.local_pair_reference(l))
        .or_else(|| b.reference(&b.d.ground, l))
        .unwrap_or(c.reference);
    let a = l.min(reference);
    let z = l.max(reference);
    let h = b.d.dielectric[a - 1..z - 1].iter().sum::<i32>() as f64 * x.dielectric_scale
        + b.d.copper[a..z - 1].iter().sum::<i32>() as f64;
    let width = b.width(&c.nets[0]) - 2 * x.etch_um;
    let gap = c.pitch - width;
    require(
        width >= b.proc.min_line && gap >= b.proc.min_gap,
        "etched geometry",
    )?;
    let mut q = json!({"op":"impedance","level":3,"er":x.er,"width_um":width,"height_um":h,"copper_um":b.d.copper[l-1]});
    if let Some(mesh) = x.mesh_um {
        q["mesh_um"] = json!(mesh)
    }
    let single = cache.request(None, &q)?;
    q["gap_um"] = json!(gap);
    let pair = cache.request(None, &q)?;
    let zd = metric(&pair, "diff_ohm")?;
    let odd = metric(&pair, "delay_s_m")?;
    let free = metric(&single, "delay_s_m")?;
    let residual = pair["numeric"]
        .as_array()
        .ok_or("E_PAIR missing field stats")?
        .iter()
        .chain(
            single["numeric"]
                .as_array()
                .ok_or("E_PAIR missing field stats")?,
        )
        .filter_map(|r| r["residual_inf"].as_f64())
        .fold(0.0_f64, f64::max);
    let view = json!({"layer":l,"reference_layer":reference,"section":q,"diff_ohm":zd,"odd_s_m":odd,"single_s_m":free,
        "mesh_um":pair["mesh_um"],"field_residual_inf":residual,"odd_ohm":pair["metrics"]["odd_ohm"],"even_ohm":pair["metrics"]["even_ohm"]});
    Ok((zd, odd, free, view))
}

pub(super) fn validate(q: &Value, etch: i32, count: usize) -> Res<()> {
    let spec: Spec = parse(q)?;
    require(
        !spec.basis.trim().is_empty()
            && spec.basis.len() <= 1024
            && (1..=16).contains(&spec.corners.len())
            && spec.min_ohm > 0.
            && spec.max_ohm > spec.min_ohm
            && spec.max_delay_ps > 0.
            && spec.max_skew_ps >= 0.,
        "link limits or basis",
    )?;
    require(
        spec.pair_ohm.is_empty()
            || (spec.pair_ohm.len() == count
                && spec.pair_ohm.iter().all(|(name, [lo, hi])| {
                    ident(name) && *lo >= spec.min_ohm && lo < hi && *hi <= spec.max_ohm
                })),
        "explicit pair limits must cover all positive rails inside global bounds",
    )?;
    for x in &spec.corners {
        require(
            (1.0..=40.).contains(&x.er)
                && x.dielectric_scale > 0.
                && x.etch_um.unsigned_abs() <= etch as u32
                && x.mesh_um.is_none_or(|m| (1.0..=50.).contains(&m)),
            "link corner or process etch bound",
        )?;
    }
    require(
        count > 0 && count * spec.corners.len() <= 128,
        "link pair/corner count",
    )?;
    Ok(())
}
pub(crate) fn audit(b: &Board, runs: &[Run], q: &Value) -> V {
    // The caller performs Board::verify before auditing a connected board.
    validate(q, b.proc.etch, b.d.coupled.len())?;
    let mut spec: Spec = parse(q)?;
    let mut cache = crate::physics::Cache::default();
    let mut pairs = vec![];
    let mut pass = true;
    let mut min_ohm = f64::INFINITY;
    let mut max_ohm = 0.0_f64;
    let mut max_delay = 0.0_f64;
    let mut max_skew = 0.0_f64;
    let mut failed_corners = 0;
    let mut trunk_count = 0;
    let mut trunk_min = f64::INFINITY;
    let mut trunk_max = 0.0_f64;
    let mut trunk_delay = 0.0_f64;
    let mut trunk_skew = 0.0_f64;
    let mut trunk_failed = 0;
    for c in &b.d.coupled {
        if !spec.pair_ohm.is_empty() {
            let [lo, hi] = *spec
                .pair_ohm
                .get(&c.nets[0])
                .ok_or("E_PAIR missing limit on positive rail")?;
            spec.min_ohm = lo;
            spec.max_ohm = hi;
        }
        let run = |j: usize| {
            runs.iter()
                .find(|r| r.net == c.nets[j])
                .ok_or("E_PAIR missing rail")
        };
        let p = rail(b, c, run(0)?, 0)?;
        let n = rail(b, c, run(1)?, 1)?;
        let mut blocked = Set::new();
        for j in 0..2 {
            for &(_, _, l) in &run(j)?.lines {
                let reference = b.reference(&b.d.ground, l).unwrap_or(c.reference);
                for k in l.min(reference) + 1..l.max(reference) {
                    if b.d.planes.contains_key(&k) {
                        blocked.insert(k);
                    }
                }
            }
        }
        let rails = [&p.trunk, &n.trunk];
        let geometry = check(b, c, rails, runs)?;
        let transitions = return_vias(b, c, rails, runs)?;
        let spans = spans(b, c, rails)?;
        let full = if spec.full_trunk {
            let v = trunk::Trunk::extract(b, c, rails, runs)?;
            trunk_count += v.cost() * spec.corners.len();
            require(trunk_count <= 256, "trunk section budget")?;
            Some(v)
        } else {
            None
        };
        let mut corners = vec![];
        for (i, x) in spec.corners.iter().enumerate() {
            let mut delay = rails.map(|r| {
                r.vias
                    .iter()
                    .map(|v| {
                        let a = v.first - 1;
                        let z = v.last - 1;
                        let depth = b.d.dielectric[a..z].iter().sum::<i32>() as f64
                            * x.dielectric_scale
                            + b.d.copper[a..=z].iter().sum::<i32>() as f64;
                        depth * 1e6 * x.er.sqrt() / 299792458.
                    })
                    .sum::<f64>()
            });
            let mut sections = vec![];
            let mut failures = Set::new();
            let via_delay = delay;
            if !blocked.is_empty() {
                failures.insert("stub_reference");
            }
            for span in &spans {
                let (z, odd, free, mut row) =
                    section(&mut cache, b, c, span.layer, x, full.as_ref())?;
                if span.paired > 0. {
                    min_ohm = min_ohm.min(z);
                    max_ohm = max_ohm.max(z);
                    if !(spec.min_ohm..=spec.max_ohm).contains(&z) {
                        failures.insert("diff_ohm");
                    }
                }
                for (dt, len) in delay.iter_mut().zip(span.length) {
                    *dt += 1e6 * (span.paired * odd + (len - span.paired) * free);
                }
                row["length_um"] = json!(span.length);
                row["coupled_um"] = json!(span.paired);
                sections.push(row);
            }
            require(delay.iter().all(|d| d.is_finite()), "numeric link delay")?;
            let skew = (delay[0] - delay[1]).abs();
            if skew > spec.max_skew_ps {
                failures.insert("skew_ps");
            }
            if delay[0].max(delay[1]) > spec.max_delay_ps {
                failures.insert("delay_ps");
            }
            let mut full_row = Value::Null;
            if let Some(v) = &full {
                full_row = v.assess(b, x, &mut cache, via_delay, &spec)?;
                let [lo, hi] = parse::<[f64; 2]>(&full_row["diff_range_ohm"])?;
                trunk_min = trunk_min.min(lo);
                trunk_max = trunk_max.max(hi);
                let [a, z] = parse::<[f64; 2]>(&full_row["delay_ps"])?;
                trunk_delay = trunk_delay.max(a.max(z));
                trunk_skew = trunk_skew.max((a - z).abs());
                if full_row["ok"] != true {
                    trunk_failed += 1;
                    failures.insert("full_trunk");
                }
            }
            pass &= failures.is_empty();
            max_skew = max_skew.max(skew);
            max_delay = max_delay.max(delay[0].max(delay[1]));
            failed_corners += usize::from(!failures.is_empty());
            corners.push(json!({"index":i,"ok":failures.is_empty(),"failures":failures,"delay_ps":delay,"skew_ps":skew,"sections":sections}));
            if spec.full_trunk {
                corners.last_mut().unwrap()["full_trunk"] = full_row;
            }
        }
        pairs.push(json!({"nets":c.nets,"endpoints":c.pins,"geometry":geometry,"reference_net":b.d.ground,
            "intervening_planes":blocked,"transitions":transitions,"stub_returns":tap::returns(b,c,runs,[&p,&n])?,"stub_um":[p.stub_um,n.stub_um],"stubs":[p.stubs,n.stubs],"corners":corners}));
        if !spec.pair_ohm.is_empty() {
            pairs.last_mut().unwrap()["range_ohm"] = json!([spec.min_ohm, spec.max_ohm]);
        }
    }
    let mut result = json!({"ok":pass,"status":if pass {"pass"}else{"fail"},"levels":{"geometry":0,"impedance":3,"delay":1},"model_error_bound":null,"conditions":q,"pairs":pairs,
        "metrics":{"diff_range_ohm":[min_ohm,max_ohm],"max_delay_ps":max_delay,"max_skew_ps":max_skew,"failed_pair_corners":failed_corners},"board_key":b.key,"routes_sha256":hash(&json!(runs).to_string()),
        "protocol":false,"measured":false,"qualified":false,
        "scope":"2D quasi-TEM impedance on parallel spans. Trunk delay estimate uses odd, isolated and homogeneous barrel flight times. No launch, stub loading, discontinuity, intervening signal copper, connector model, compliance or eye simulation."});
    if spec.full_trunk {
        result["metrics"]["full_trunk"] = json!({"diff_range_ohm":[trunk_min,trunk_max],"max_delay_ps":trunk_delay,"max_skew_ps":trunk_skew,
 "failed_pair_corners":trunk_failed,"section_count":trunk_count});
        result["scope"] = json!(
            "Legacy pitch plus full trunk screening. Actual axial overlaps use nearest parallel pitch. Other pieces use twice isolated Z0. Local ground requires overlapping copper and two returns. Excluded via launches, turns, finite edges, branch loading, adjacent copper and pad capacitance are uncalibrated. No compliance claim."
        );
    }
    Ok(result)
}
