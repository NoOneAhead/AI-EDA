//! Additional screening for the entire rail. This is independent from the
//! nominal-pitch report, so an off-pitch run cannot vanish from the decision.
use super::*;

type Sections = Map<(usize, i32), [f64; 2]>;
pub(super) struct Trunk {
    spans: Sections,
    width: i32,
    references: Map<usize, usize>,
    evidence: Vec<Value>,
    unsupported: Set<&'static str>,
}

// Recognize a local return from actual routed geometry, never from a solver
// flag. Straight or symmetrically converging bridges need continuous copper
// under the entire verified interior, two side connections and two grounded
// plated returns. The launches at the four antipads remain uncalibrated.
fn plane(
    b: &Board,
    c: &Pair,
    rails: [&Run; 2],
    runs: &[Run],
    layer: usize,
    adjacent: usize,
) -> Option<Value> {
    let g = runs.iter().find(|v| v.net == b.d.ground)?;
    let [p, n] = rails.map(|r| r.lines.iter().filter(|a| a.2 == layer).collect::<Vec<_>>());
    let (a, z) = (&p.first()?.0, &p.last()?.1);
    let (u, v) = (&n.first()?.0, &n.last()?.1);
    let axis = z.minus(*a);
    let side = u.minus(*a);
    let t = Pt(axis.0.signum(), axis.1.signum());
    let w = Pt(side.0.signum(), side.1.signum());
    if axis != v.minus(*u) || proj(t, t) != 1 || proj(w, w) != 1 || proj(t, w) != 0 {
        return None;
    }
    let pitch = proj(side, w);
    let length = proj(axis, t);
    let mut setback = 0;
    for (r, ends) in rails.into_iter().zip([[a, z], [u, v]]) {
        for at in ends {
            let via = r.vias.iter().find(|x| {
                x.at == *at && x.layers().contains(&layer) && x.layers().contains(&adjacent)
            })?;
            setback = setback.max(
                ((via.land + b.d.line) / 2 + b.d.gap).max((via.anti + b.d.line) / 2)
                    + 2 * b.proc.etch,
            );
        }
    }
    // The opt-in inset shoulders use an extra keepaway at each antipad.
    // Never enlarge exclusions on a historical straight bridge.
    if p.len() == 3 && n.len() == 3 {
        setback += c.fold_reserve_um.unwrap_or(0);
    }
    if length <= 2 * setback {
        return None;
    }
    // A neck must lie wholly inside the proven strip envelope. Both 45°
    // changes end inside the same unmodelled launch exclusions as for a
    // straight bridge. No intervening layer, jog, or unaccounted gap.
    let neck = if p.len() == 1 && n.len() == 1 {
        0
    } else {
        let d = (pitch - c.pitch) / 2;
        if d <= 0 || d > setback || 2 * d + c.pitch != pitch {
            return None;
        }
        for (rail, lo, hi, side) in [(&p, *a, *z, 1), (&n, *u, *v, -1)] {
            let k = times(w, d * side);
            let m = lo.plus(times(t, d)).plus(k);
            let r = hi.minus(times(t, d)).plus(k);
            if rail.len() != 3
                || *rail[0] != (lo, m, layer)
                || *rail[1] != (m, r, layer)
                || *rail[2] != (r, hi, layer)
            {
                return None;
            }
        }
        d
    };
    let delta = |p: Pt| {
        let d = p.minus(*a);
        (proj(d, w), proj(d, t))
    };
    let keep = g
        .lines
        .iter()
        .enumerate()
        .filter(|(_, line)| line.2 == adjacent)
        .map(|(i, _)| b.trace_width(g, i))
        .min()?
        - 2 * b.proc.etch;
    if keep <= 0 {
        return None;
    }
    let h = b.d.dielectric[layer.min(adjacent) - 1];
    let margin = 8 * h;
    let mut xs = Set::new();
    let mut flanks = vec![];
    let mut bars = vec![];
    for &(x, y, l) in &g.lines {
        if l != adjacent {
            continue;
        }
        let ((r, s), (m, n)) = (delta(x), delta(y));
        if r == m && s.min(n) <= setback && s.max(n) >= length - setback {
            xs.insert(r);
            flanks.push((r, s.min(n), s.max(n)));
        } else if s == n && r.min(m) <= -margin && r.max(m) >= pitch + margin {
            bars.push((s, r.min(m), r.max(m)));
        }
    }
    let xs: Vec<_> = xs.into_iter().collect();
    let core = xs
        .windows(2)
        .filter(|x| x[0] < pitch + margin && x[1] > -margin)
        .map(|x| x[1] - x[0])
        .max()?;
    if *xs.first()? > -margin || *xs.last()? < pitch + margin || core >= keep {
        return None;
    }
    let mut returns = vec![];
    for (i, (left, right)) in [(a, u), (z, v)].into_iter().enumerate() {
        let end = g.vias.iter().find(|via| {
            let (x, y) = delta(via.at);
            via.layers().contains(&adjacent)
                && via.layers().contains(&c.reference)
                && !via.nfp.contains(&adjacent)
                && !via.nfp.contains(&c.reference)
                && via.at.d2(*left).max(via.at.d2(*right)) <= i64::from(c.stitch).pow(2)
                && if i == 0 { y < 0 } else { y > length }
                && bars.iter().any(|&(s, lo, hi)| {
                    s == y
                        && lo <= x
                        && hi >= x
                        && [-1, 1].into_iter().all(|side| {
                            flanks.iter().any(|&(r, b, e)| {
                                let pos = if side < 0 { -r } else { r - pitch };
                                pos >= setback && lo <= r && r <= hi && b <= y && y <= e
                            })
                        })
                })
        })?;
        returns.push(end.at);
    }
    let mut evidence = json!({"signal_layer":layer,"reference_layer":adjacent,"kind":"local_ground","returns_um":returns,
 "ground_overlap_min_um":keep-core,"pitch_um":pitch,"lateral_margin_um":margin,
 "span_um":length,"verified_interior_um":length-2*setback,"launch_exclusion_each_um":setback});
    if neck > 0 {
        evidence["inset_each_um"] = json!(neck);
        evidence["interior_pitch_um"] = json!(c.pitch);
        evidence["unverified_path_each_end_um"] =
            json!(setback as f64 + (2f64.sqrt() - 1.) * neck as f64);
    }
    Some(evidence)
}

// Split at every projected parallel endpoint. For each piece, use the nearest
// companion on the other rail; 0 denotes the isolated-line approximation.
fn fragments(r: &Run, other: &Run, j: usize, spans: &mut Sections) -> Res<()> {
    for &(a, z, l) in &r.lines {
        let vec = z.minus(a);
        let axis = Pt(vec.0.signum(), vec.1.signum());
        if proj(axis, axis) != 1 {
            spans.entry((l, 0)).or_default()[j] += (a.d2(z) as f64).sqrt();
            continue;
        }
        let len = proj(vec, axis);
        let mut cuts = Set::from([0, len]);
        let mut parallel = vec![];
        for &(p, q, k) in &other.lines {
            if k != l || proj(p.minus(q), axis.rotate(90)) != 0 {
                continue;
            }
            let f = |x: Pt| proj(x.minus(a), axis).clamp(0, len);
            let (x, y) = (f(p), f(q));
            if x != y {
                let sep = proj(p.minus(a), axis.rotate(90)).abs();
                cuts.extend([x, y]);
                parallel.push((x.min(y), x.max(y), sep));
            }
        }
        for w in cuts.into_iter().collect::<Vec<_>>().windows(2) {
            let pitch = parallel
                .iter()
                .filter(|t| t.0 <= w[0] && t.1 >= w[1])
                .map(|t| t.2)
                .min()
                .unwrap_or(0);
            spans.entry((l, pitch)).or_default()[j] += f64::from(w[1] - w[0]);
        }
        require(spans.len() <= 32, "too many trunk cross sections")?;
    }
    Ok(())
}

impl Trunk {
    pub(super) fn local_pair_reference(&self, layer: usize) -> Option<usize> {
        self.evidence
            .iter()
            .find(|v| v["signal_layer"] == layer && v["inset_each_um"].is_number())
            .and_then(|v| v["reference_layer"].as_u64())
            .map(|r| r as usize)
    }
    pub(super) fn extract(b: &Board, c: &Pair, rails: [&Run; 2], runs: &[Run]) -> Res<Self> {
        let mut v = Self {
            spans: Map::new(),
            width: b.width(&c.nets[0]),
            references: Map::new(),
            evidence: vec![],
            unsupported: Set::new(),
        };
        for j in 0..2 {
            fragments(rails[j], rails[1 - j], j, &mut v.spans)?;
        }
        for &(l, _) in v.spans.keys() {
            if v.references.contains_key(&l) {
                continue;
            }
            let reference = b.reference(&b.d.ground, l).unwrap_or(c.reference);
            if l.abs_diff(reference) == 1 {
                v.references.insert(l, reference);
                v.evidence
                    .push(json!({"signal_layer":l,"reference_layer":reference,"kind":"plane"}));
                continue;
            }
            let adj = if l == 1 { 2 } else { l - 1 };
            if let Some(row) = plane(b, c, rails, runs, l, adj) {
                v.references.insert(l, adj);
                v.evidence.push(row);
            } else {
                v.references.insert(l, reference);
                v.unsupported.insert("unverified_return");
                v.evidence.push(json!({"signal_layer":l,"reference_layer":reference,"kind":"remote_estimate","unverified_layer":adj}));
            }
        }
        Ok(v)
    }

    pub(super) fn cost(&self) -> usize {
        self.spans.len()
    }

    pub(super) fn assess(
        &self,
        b: &Board,
        x: &Corner,
        cache: &mut crate::physics::Cache,
        mut delay: [f64; 2],
        spec: &Spec,
    ) -> V {
        let mut min = f64::INFINITY;
        let mut max = 0.0_f64;
        let mut rows = vec![];
        let mut failures = self.unsupported.clone();
        for (&(layer, pitch), &lengths) in &self.spans {
            let reference = self.references[&layer];
            let a = layer.min(reference);
            let z = layer.max(reference);
            let h = b.d.dielectric[a - 1..z - 1].iter().sum::<i32>() as f64 * x.dielectric_scale
                + b.d.copper[a..z - 1].iter().sum::<i32>() as f64;
            let width = self.width - 2 * x.etch_um;
            require(
                width >= b.proc.min_line && (pitch == 0 || pitch - width >= b.proc.min_gap),
                "full trunk etched geometry",
            )?;
            let mut q = json!({"op":"impedance","level":3,"width_um":width,"copper_um":b.d.copper[layer-1],"height_um":h,"er":x.er});
            if pitch > 0 {
                q["gap_um"] = json!(pitch - width);
            }
            if let Some(mesh) = x.mesh_um {
                q["mesh_um"] = json!(mesh)
            }
            let result = cache.request(None, &q)?;
            let value = if pitch == 0 {
                2. * metric(&result, "z_ohm")?
            } else {
                metric(&result, "diff_ohm")?
            };
            let pace = metric(&result, "delay_s_m")?;
            let residual = result["numeric"]
                .as_array()
                .ok_or("E_PAIR missing trunk residual")?
                .iter()
                .filter_map(|v| v["residual_inf"].as_f64())
                .fold(0.0_f64, f64::max);
            min = min.min(value);
            max = max.max(value);
            for j in 0..2 {
                delay[j] += lengths[j] * 1e6 * pace;
            }
            if !(spec.min_ohm..=spec.max_ohm).contains(&value) {
                failures.insert("trunk_ohm");
            }
            rows.push(json!({"layer":layer,"reference_layer":reference,"pitch_um":pitch,"length_um":lengths,"section":q,
  "estimate":if pitch==0{"twice_isolated"}else{"parallel"},"diff_ohm":value,"delay_s_m":pace,
  "mesh_um":result["mesh_um"],"field_residual_inf":residual}));
        }
        require(delay.iter().all(|x| x.is_finite()), "nonfinite trunk delay")?;
        let skew = (delay[0] - delay[1]).abs();
        if skew > spec.max_skew_ps {
            failures.insert("trunk_skew");
        }
        if delay[0].max(delay[1]) > spec.max_delay_ps {
            failures.insert("trunk_delay");
        }
        Ok(
            json!({"ok":failures.is_empty(),"failures":failures,"references":self.evidence,"sections":rows,
 "diff_range_ohm":[min,max],"delay_ps":delay,"skew_ps":skew}),
        )
    }
}
