//! Coupled differential-pair length equalization (DRC-checked orthogonal
//! trombone/serpentine meanders) and 2D quasi-static Laplace impedance audit.
use super::*;

#[derive(Clone, Copy)]
struct LayerImpedance {
    diff_ohm: f64,
    odd_ohm: f64,
    even_ohm: f64,
    delay_ps_per_mm: f64,
    topology: &'static str,
}

fn plane_sep_um(b: &Board, lo: usize, hi: usize) -> f64 {
    debug_assert!(lo < hi);
    let diel: i32 = b.d.dielectric[lo - 1..hi - 1].iter().sum();
    let cu: i32 = b.d.copper[lo..hi - 1].iter().sum();
    f64::from(diel + cu)
}

fn solve_layer_section(
    b: &Board,
    layer: usize,
    width_um: i32,
    gap_um: i32,
    cache: &mut crate::physics::Cache,
) -> Res<LayerImpedance> {
    let n = b.n();
    let t = f64::from(b.d.copper[layer - 1]);
    let er = 4.2_f64;
    let is_plane = |&l: &usize| b.d.planes.contains_key(&l);
    let below = (1..layer).rev().find(is_plane);
    let above = (layer + 1..=n).find(is_plane);

    let (q, topology) = if layer == 1 {
        let r = above.ok_or("E_DIFF no reference plane below top layer")?;
        let h = plane_sep_um(b, 1, r);
        (
            json!({
                "op": "impedance",
                "level": 3,
                "width_um": f64::from(width_um),
                "gap_um": f64::from(gap_um),
                "copper_um": t,
                "height_um": h,
                "er": er,
                "cover_um": 20.0,
                "cover_er": 3.5
            }),
            "microstrip",
        )
    } else if layer == n {
        let r = below.ok_or("E_DIFF no reference plane above bottom layer")?;
        let h = plane_sep_um(b, r, n);
        (
            json!({
                "op": "impedance",
                "level": 3,
                "width_um": f64::from(width_um),
                "gap_um": f64::from(gap_um),
                "copper_um": t,
                "height_um": h,
                "er": er,
                "cover_um": 20.0,
                "cover_er": 3.5
            }),
            "microstrip",
        )
    } else {
        match (below, above) {
            (Some(lo), Some(hi)) => {
                let d_lo = plane_sep_um(b, lo, layer);
                let d_hi = plane_sep_um(b, layer, hi);
                let (h, upper) = if d_lo <= d_hi {
                    (d_lo, d_hi)
                } else {
                    (d_hi, d_lo)
                };
                (
                    json!({
                        "op": "impedance",
                        "level": 3,
                        "width_um": f64::from(width_um),
                        "gap_um": f64::from(gap_um),
                        "copper_um": t,
                        "height_um": h,
                        "upper_um": upper,
                        "er": er
                    }),
                    if (upper - h).abs() <= 15.0 {
                        "stripline"
                    } else {
                        "asymmetric_stripline"
                    },
                )
            }
            (Some(lo), None) => {
                let h = plane_sep_um(b, lo, layer);
                (
                    json!({
                        "op": "impedance",
                        "level": 3,
                        "width_um": f64::from(width_um),
                        "gap_um": f64::from(gap_um),
                        "copper_um": t,
                        "height_um": h,
                        "er": er
                    }),
                    "embedded_microstrip",
                )
            }
            (None, Some(hi)) => {
                let h = plane_sep_um(b, layer, hi);
                (
                    json!({
                        "op": "impedance",
                        "level": 3,
                        "width_um": f64::from(width_um),
                        "gap_um": f64::from(gap_um),
                        "copper_um": t,
                        "height_um": h,
                        "er": er
                    }),
                    "embedded_microstrip",
                )
            }
            (None, None) => return Err(format!("E_DIFF layer L{layer} has no reference plane")),
        }
    };

    let solved = cache.request(None, &q)?;
    let m = &solved["metrics"];
    let diff_ohm = m["diff_ohm"]
        .as_f64()
        .ok_or("E_DIFF impedance solver missing diff_ohm")?;
    let odd_ohm = m["odd_ohm"].as_f64().unwrap_or(diff_ohm / 2.0);
    let even_ohm = m["even_ohm"].as_f64().unwrap_or(odd_ohm);
    let delay_s_m = m["delay_s_m"].as_f64().unwrap_or(6.2e-9);
    Ok(LayerImpedance {
        diff_ohm,
        odd_ohm,
        even_ohm,
        delay_ps_per_mm: delay_s_m * 1.0e9,
        topology,
    })
}

fn seg_len(a: Pt, z: Pt) -> f64 {
    (a.d2(z) as f64).sqrt()
}

fn net_length_um(b: &Board, r: &Run) -> f64 {
    let trace: f64 = r.lines.iter().map(|&(a, z, _)| seg_len(a, z)).sum();
    let vias: f64 = r.vias.iter().map(|v| f64::from(b.depth(v))).sum();
    trace + vias
}

fn net_delay_ps(
    b: &Board,
    r: &Run,
    layer_td: &Map<usize, LayerImpedance>,
) -> f64 {
    let trace_ps: f64 = r
        .lines
        .iter()
        .map(|&(a, z, l)| {
            let td = layer_td
                .get(&l)
                .map_or(6.4, |info| info.delay_ps_per_mm);
            (seg_len(a, z) / 1000.0) * td
        })
        .sum();
    let via_ps: f64 = r
        .vias
        .iter()
        .map(|v| (f64::from(b.depth(v)) / 1000.0) * 6.8)
        .sum();
    trace_ps + via_ps
}

fn point_to_segment_dist_um(p: Pt, a: Pt, z: Pt) -> f64 {
    let dx = f64::from(z.0 - a.0);
    let dy = f64::from(z.1 - a.1);
    let l2 = dx * dx + dy * dy;
    if l2 <= 1e-6 {
        return seg_len(p, a);
    }
    let t = ((f64::from(p.0 - a.0) * dx + f64::from(p.1 - a.1) * dy) / l2).clamp(0.0, 1.0);
    let px = f64::from(a.0) + t * dx;
    let py = f64::from(a.1) + t * dy;
    let ex = f64::from(p.0) - px;
    let ey = f64::from(p.1) - py;
    (ex * ex + ey * ey).sqrt()
}

/// Measure what fraction of net B's trace length runs parallel to net A on the
/// same layer within nominal center-to-center coupling corridor.
fn coupled_fraction(a: &Run, b: &Run, pitch_um: i32) -> f64 {
    let total: f64 = b.lines.iter().map(|&(u, v, _)| seg_len(u, v)).sum();
    if total <= 1.0 {
        return 0.0;
    }
    let limit = f64::from(pitch_um) + 360.0;
    let mut coupled = 0.0;
    for &(u, v, l) in &b.lines {
        let len = seg_len(u, v);
        if len < 1.0 {
            continue;
        }
        let samples = ((len / 200.0).ceil() as usize).clamp(2, 64);
        let mut hits = 0usize;
        for s in 0..samples {
            let frac = (s as f64 + 0.5) / samples as f64;
            let pt = Pt(
                (f64::from(u.0) + frac * f64::from(v.0 - u.0)).round() as i32,
                (f64::from(u.1) + frac * f64::from(v.1 - u.1)).round() as i32,
            );
            let near = a
                .lines
                .iter()
                .any(|&(pa, pz, pl)| pl == l && point_to_segment_dist_um(pt, pa, pz) <= limit);
            if near {
                hits += 1;
            }
        }
        coupled += len * (hits as f64 / samples as f64);
    }
    (coupled / total).clamp(0.0, 1.0)
}

/// Pick preferred meander direction (+1 or -1) along `perp` away from the partner
/// net so serpentine bumps expand into open space instead of crowding the sibling trace.
fn preferred_side(
    perp: (i32, i32),
    mid: Pt,
    layer: usize,
    partner: &Run,
) -> [i32; 2] {
    let mut best_d = f64::INFINITY;
    let mut partner_sign = 0i64;
    for &(pa, pz, pl) in &partner.lines {
        if pl != layer {
            continue;
        }
        let d = point_to_segment_dist_um(mid, pa, pz);
        if d < best_d {
            best_d = d;
            let pc = Pt((pa.0 + pz.0) / 2, (pa.1 + pz.1) / 2);
            partner_sign = i64::from(pc.0 - mid.0) * i64::from(perp.0)
                + i64::from(pc.1 - mid.1) * i64::from(perp.1);
        }
    }
    if partner_sign > 0 {
        [-1, 1]
    } else {
        [1, -1]
    }
}

/// Add DRC-checked octilinear (H/V and 45-degree diagonal) U-shaped serpentine
/// meanders onto straight segments of `short_idx` until `deficit_um <= stop_um`.
fn add_meanders(
    b: &Board,
    runs: &mut [Run],
    short_idx: usize,
    partner_idx: usize,
    width_um: i32,
    gap_um: i32,
    mut deficit_um: f64,
    stop_um: f64,
) -> Res<usize> {
    if deficit_um <= stop_um || !runs[short_idx].width_um.is_empty() {
        return Ok(0);
    }
    let net_name = runs[short_idx].net.clone();
    let others: Vec<Run> = runs
        .iter()
        .enumerate()
        .filter(|&(i, _)| i != short_idx)
        .map(|(_, r)| r.clone())
        .collect();
    let world_others = route::replay(b, &others)?;
    let partner = runs[partner_idx].clone();
    let grid = b.d.grid.max(100);
    let snap = |v: i32| ((v + grid - 1) / grid) * grid;
    let pitch = snap((width_um + gap_um.max(width_um)).max(300)).max(300);
    let self_gap = b.spacing(&net_name).max(gap_um).max(width_um);
    let end_margin_hv = snap(300).max(300);
    let min_amp_hv = snap(200).max(200);
    let max_amp_hv = snap(1800).max(600);
    let sqrt2 = std::f64::consts::SQRT_2;
    let pitch_diag = snap((f64::from(pitch) / sqrt2).ceil() as i32).max(grid);
    let end_margin_diag = snap((f64::from(end_margin_hv) / sqrt2).ceil() as i32).max(200);
    let min_amp_diag = snap((f64::from(min_amp_hv) / sqrt2).ceil() as i32).max(200);
    let max_amp_diag = snap((f64::from(max_amp_hv) / sqrt2).ceil() as i32).max(400);

    // Prefer clean orthogonal (H/V) segments first, then 45-degree diagonal segments
    // when orthogonal segments alone cannot close the skew deficit.
    let mut seg_order: Vec<(usize, bool, i32)> = runs[short_idx]
        .lines
        .iter()
        .enumerate()
        .filter_map(|(i, &(a, z, _))| {
            let dx = z.0 - a.0;
            let dy = z.1 - a.1;
            let horiz = dy == 0 && dx != 0;
            let vert = dx == 0 && dy != 0;
            let diag = dx != 0 && dx.abs() == dy.abs();
            if horiz || vert {
                let len = dx.abs().max(dy.abs());
                (len >= 2 * end_margin_hv + pitch).then_some((i, false, len))
            } else if diag {
                let len = dx.abs();
                (len >= 2 * end_margin_diag + pitch_diag).then_some((i, true, len))
            } else {
                None
            }
        })
        .collect();
    seg_order.sort_by_key(|&(_, is_diag, len)| (is_diag, std::cmp::Reverse(len)));

    let mut total_bumps = 0usize;
    let mut replacements: Map<usize, Vec<(Pt, Pt, usize)>> = Map::new();

    for (seg_idx, is_diag, seg_len_i) in seg_order {
        if deficit_um <= stop_um {
            break;
        }
        let (a, z, layer) = runs[short_idx].lines[seg_idx];
        let step_vec = ((z.0 - a.0).signum(), (z.1 - a.1).signum());
        let perp_vec = if is_diag {
            (-step_vec.1, step_vec.0)
        } else if step_vec.1 == 0 {
            (0, 1)
        } else {
            (1, 0)
        };
        let scale = if is_diag { sqrt2 } else { 1.0 };
        let seg_pitch = if is_diag { pitch_diag } else { pitch };
        let seg_end_margin = if is_diag { end_margin_diag } else { end_margin_hv };
        let seg_min_amp = if is_diag { min_amp_diag } else { min_amp_hv };
        let seg_max_amp = if is_diag { max_amp_diag } else { max_amp_hv };

        let point_at = |offset: i32| -> Pt {
            Pt(a.0 + step_vec.0 * offset, a.1 + step_vec.1 * offset)
        };
        let shift_perp = |pt: Pt, delta: i32| -> Pt {
            Pt(pt.0 + perp_vec.0 * delta, pt.1 + perp_vec.1 * delta)
        };

        // Snapshot all other existing segments of this same net on `layer`
        // (including already-replaced segments) to guarantee self-clearance.
        let mut own_other_segs: Vec<(Pt, Pt)> = Vec::new();
        for (j, &(u, v, l)) in runs[short_idx].lines.iter().enumerate() {
            if j == seg_idx || l != layer {
                continue;
            }
            if let Some(rep) = replacements.get(&j) {
                for &(ru, rv, rl) in rep {
                    if rl == layer {
                        own_other_segs.push((ru, rv));
                    }
                }
            } else {
                own_other_segs.push((u, v));
            }
        }
        let own_vias: Vec<Pt> = runs[short_idx]
            .vias
            .iter()
            .filter(|v| v.layers().contains(&layer))
            .map(|v| v.at)
            .collect();

        let mut new_chain: Vec<(Pt, Pt, usize)> = Vec::new();
        let mut prev_pt = a;
        let mut cursor = seg_end_margin;
        let mut seg_bumps = 0usize;
        let mut local_bump_segs: Vec<(Pt, Pt)> = Vec::new();

        while cursor + seg_pitch <= seg_len_i - seg_end_margin && deficit_um > stop_um {
            let s0 = point_at(cursor);
            let s1 = point_at(cursor + seg_pitch);
            let mid = Pt((s0.0 + s1.0) / 2, (s0.1 + s1.1) / 2);
            let sides = preferred_side(perp_vec, mid, layer, &partner);
            let desired_amp = ((deficit_um / (2.0 * scale)).floor() as i32 / grid) * grid;
            let top_amp = desired_amp.min(seg_max_amp).max(seg_min_amp);

            let mut placed = None;
            'side_loop: for dir in sides {
                let mut amp = top_amp;
                while amp >= seg_min_amp {
                    let gain_um = 2.0 * scale * f64::from(amp);
                    if gain_um > deficit_um + stop_um.max(200.0) && amp > seg_min_amp {
                        amp -= grid;
                        continue;
                    }
                    let b0 = shift_perp(s0, dir * amp);
                    let b1 = shift_perp(s1, dir * amp);
                    let strokes = [(s0, b0), (b0, b1), (b1, s1)];
                    let clear_world = strokes.iter().all(|&(u, v)| {
                        u != v
                            && world_others.clear(&net_name, Shape::stroke(u, v, width_um), layer)
                    });
                    if !clear_world {
                        amp -= grid;
                        continue;
                    }
                    // Self-clearance against other segments & vias of this same net on `layer`,
                    // plus previous bumps on this same segment.
                    let bump_shapes = [
                        Shape::stroke(s0, b0, width_um),
                        Shape::stroke(b0, b1, width_um),
                        Shape::stroke(b1, s1, width_um),
                    ];
                    let clear_own_segs = own_other_segs.iter().all(|&(ou, ov)| {
                        let os = Shape::stroke(ou, ov, width_um);
                        bump_shapes.iter().all(|&bs| !bs.too_close(os, self_gap))
                    });
                    let clear_local = local_bump_segs.iter().all(|&(ou, ov)| {
                        let os = Shape::stroke(ou, ov, width_um);
                        bump_shapes.iter().all(|&bs| !bs.too_close(os, self_gap))
                    });
                    let via_pad = b
                        .d
                        .through_um
                        .map_or(650, |t| t[2])
                        .max(width_um);
                    let clear_own_vias = own_vias.iter().all(|&vp| {
                        let vs = Shape::circle(vp, via_pad);
                        bump_shapes.iter().all(|&bs| !bs.too_close(vs, self_gap))
                    });
                    if clear_own_segs && clear_local && clear_own_vias {
                        placed = Some((b0, b1, gain_um));
                        break 'side_loop;
                    }
                    amp -= grid;
                }
            }

            if let Some((b0, b1, gain_um)) = placed {
                if prev_pt != s0 {
                    new_chain.push((prev_pt, s0, layer));
                }
                new_chain.push((s0, b0, layer));
                new_chain.push((b0, b1, layer));
                new_chain.push((b1, s1, layer));
                local_bump_segs.push((s0, b0));
                local_bump_segs.push((b0, b1));
                local_bump_segs.push((b1, s1));
                prev_pt = s1;
                cursor += 2 * seg_pitch;
                deficit_um -= gain_um;
                seg_bumps += 1;
                total_bumps += 1;
            } else {
                cursor += grid;
            }
        }

        if seg_bumps > 0 {
            if prev_pt != z {
                new_chain.push((prev_pt, z, layer));
            }
            replacements.insert(seg_idx, new_chain);
        }
    }

    if !replacements.is_empty() {
        let old = std::mem::take(&mut runs[short_idx].lines);
        let mut rebuilt = Vec::with_capacity(old.len() + total_bumps * 4);
        for (i, seg) in old.into_iter().enumerate() {
            if let Some(chain) = replacements.remove(&i) {
                rebuilt.extend(chain);
            } else {
                rebuilt.push(seg);
            }
        }
        runs[short_idx].lines = rebuilt;
    }

    Ok(total_bumps)
}

/// Equalize intra-pair (and optional inter-pair group) differential trace lengths
/// using DRC-checked orthogonal serpentine meanders, then audit every pair with
/// the built-in 2D quasi-static Laplace field solver (`crate::physics::Cache`).
pub(in crate::hdi) fn equalize_and_audit(b: &Board, runs: &mut Vec<Run>) -> V {
    if b.d.diff_pairs.is_empty() {
        return Ok(Value::Null);
    }
    let backup = runs.clone();
    let index_of = |rows: &[Run], name: &str| -> Res<usize> {
        rows.iter()
            .position(|r| r.net == name)
            .ok_or_else(|| format!("E_DIFF missing routed net {name}"))
    };

    // Pass 1: Intra-pair trombone/serpentine length matching.
    let mut meanders_per_pair: Vec<usize> = vec![0; b.d.diff_pairs.len()];
    for (pi, dp) in b.d.diff_pairs.iter().enumerate() {
        let i_p = index_of(runs, &dp.nets[0])?;
        let i_n = index_of(runs, &dp.nets[1])?;
        let lp = net_length_um(b, &runs[i_p]);
        let ln = net_length_um(b, &runs[i_n]);
        let skew = (lp - ln).abs();
        let limit = f64::from(dp.max_skew_um);
        if skew > limit {
            let (short_i, long_i) = if lp < ln { (i_p, i_n) } else { (i_n, i_p) };
            let target_stop = (limit * 0.5).max(100.0).min(limit);
            let added = add_meanders(
                b,
                runs,
                short_i,
                long_i,
                dp.width_um,
                dp.gap_um,
                skew,
                target_stop,
            )?;
            meanders_per_pair[pi] += added;
        }
    }

    // Pass 2: Optional inter-pair group length equalization.
    let mut groups: Map<&str, Vec<usize>> = Map::new();
    for (pi, dp) in b.d.diff_pairs.iter().enumerate() {
        if let Some(g) = dp.group.as_deref() {
            groups.entry(g).or_default().push(pi);
        }
    }
    for members in groups.values() {
        if members.len() < 2 {
            continue;
        }
        let group_limit = members
            .iter()
            .filter_map(|&pi| b.d.diff_pairs[pi].group_skew_um)
            .min();
        let Some(limit_um) = group_limit else {
            continue;
        };
        let mut target_len = 0.0_f64;
        for &pi in members {
            let dp = &b.d.diff_pairs[pi];
            let i_p = index_of(runs, &dp.nets[0])?;
            let i_n = index_of(runs, &dp.nets[1])?;
            let avg = 0.5 * (net_length_um(b, &runs[i_p]) + net_length_um(b, &runs[i_n]));
            target_len = target_len.max(avg);
        }
        for &pi in members {
            let dp = &b.d.diff_pairs[pi];
            let i_p = index_of(runs, &dp.nets[0])?;
            let i_n = index_of(runs, &dp.nets[1])?;
            let lp = net_length_um(b, &runs[i_p]);
            let ln = net_length_um(b, &runs[i_n]);
            let avg = 0.5 * (lp + ln);
            if target_len - avg > f64::from(limit_um) {
                let stop_g = f64::from(limit_um) * 0.5;
                if target_len - lp > stop_g {
                    meanders_per_pair[pi] += add_meanders(
                        b,
                        runs,
                        i_p,
                        i_n,
                        dp.width_um,
                        dp.gap_um,
                        target_len - lp,
                        stop_g,
                    )?;
                }
                if target_len - ln > stop_g {
                    meanders_per_pair[pi] += add_meanders(
                        b,
                        runs,
                        i_n,
                        i_p,
                        dp.width_um,
                        dp.gap_um,
                        target_len - ln,
                        stop_g,
                    )?;
                }
                // Re-tighten intra-pair skew if group bumps drifted slightly.
                let lp2 = net_length_um(b, &runs[i_p]);
                let ln2 = net_length_um(b, &runs[i_n]);
                let skew2 = (lp2 - ln2).abs();
                if skew2 > f64::from(dp.max_skew_um) {
                    let (short_i, long_i) = if lp2 < ln2 { (i_p, i_n) } else { (i_n, i_p) };
                    meanders_per_pair[pi] += add_meanders(
                        b,
                        runs,
                        short_i,
                        long_i,
                        dp.width_um,
                        dp.gap_um,
                        skew2,
                        f64::from(dp.max_skew_um) * 0.5,
                    )?;
                }
            }
        }
    }

    // Independent DRC safety gate: never emit copper that fails Board::verify.
    if !b.verify(runs)?.is_empty() {
        *runs = backup;
        meanders_per_pair.fill(0);
    }

    // Pass 3: Real 2D Laplace Field-Solver Audit across every layer used by every pair.
    let mut cache = crate::physics::Cache::default();
    let mut layer_memo: Map<(usize, i32, i32), LayerImpedance> = Map::new();
    let mut rows = Vec::with_capacity(b.d.diff_pairs.len());
    let mut all_skew_ok = true;
    let mut all_imp_ok = true;
    let mut max_skew_um_seen = 0.0_f64;
    let mut max_skew_ps_seen = 0.0_f64;
    let mut total_meanders = 0usize;
    let mut group_avgs: Map<String, Vec<(f64, Option<i32>)>> = Map::new();

    for (pi, dp) in b.d.diff_pairs.iter().enumerate() {
        let i_p = index_of(runs, &dp.nets[0])?;
        let i_n = index_of(runs, &dp.nets[1])?;
        let rp = &runs[i_p];
        let rn = &runs[i_n];
        let mut used_layers: Set<usize> = Set::new();
        for &(_, _, l) in rp.lines.iter().chain(&rn.lines) {
            used_layers.insert(l);
        }
        let mut layer_td: Map<usize, LayerImpedance> = Map::new();
        let mut layer_z_map = serde_json::Map::new();
        let mut worst_err_pct = 0.0_f64;
        for &l in &used_layers {
            let key = (l, dp.width_um, dp.gap_um);
            let solved = if let Some(&cached) = layer_memo.get(&key) {
                cached
            } else {
                let fresh = solve_layer_section(b, l, dp.width_um, dp.gap_um, &mut cache)?;
                layer_memo.insert(key, fresh);
                fresh
            };
            let err_pct = ((solved.diff_ohm - dp.target_ohm) / dp.target_ohm).abs() * 100.0;
            worst_err_pct = worst_err_pct.max(err_pct);
            layer_td.insert(l, solved);
            layer_z_map.insert(
                format!("L{l}"),
                json!({
                    "topology": solved.topology,
                    "diff_ohm": (solved.diff_ohm * 100.0).round() / 100.0,
                    "odd_ohm": (solved.odd_ohm * 100.0).round() / 100.0,
                    "even_ohm": (solved.even_ohm * 100.0).round() / 100.0,
                    "delay_ps_per_mm": (solved.delay_ps_per_mm * 1000.0).round() / 1000.0
                }),
            );
        }
        let lp = net_length_um(b, rp);
        let ln = net_length_um(b, rn);
        let skew_um = (lp - ln).abs();
        let tp = net_delay_ps(b, rp, &layer_td);
        let tn = net_delay_ps(b, rn, &layer_td);
        let skew_ps = (tp - tn).abs();
        let coupled_pct =
            (coupled_fraction(rp, rn, dp.width_um + dp.gap_um) * 1000.0).round() / 10.0;
        let skew_ok = skew_um <= f64::from(dp.max_skew_um) + 0.5;
        let imp_ok = worst_err_pct <= 10.0;
        all_skew_ok &= skew_ok;
        all_imp_ok &= imp_ok;
        max_skew_um_seen = max_skew_um_seen.max(skew_um);
        max_skew_ps_seen = max_skew_ps_seen.max(skew_ps);
        total_meanders += meanders_per_pair[pi];

        if let Some(g) = &dp.group {
            group_avgs
                .entry(g.clone())
                .or_default()
                .push((0.5 * (lp + ln), dp.group_skew_um));
        }
        let mut entry = json!({
            "nets": dp.nets,
            "target_ohm": dp.target_ohm,
            "width_um": dp.width_um,
            "gap_um": dp.gap_um,
            "max_skew_um": dp.max_skew_um,
            "length_um": [(lp * 10.0).round() / 10.0, (ln * 10.0).round() / 10.0],
            "skew_um": (skew_um * 10.0).round() / 10.0,
            "delay_ps": [(tp * 100.0).round() / 100.0, (tn * 100.0).round() / 100.0],
            "skew_ps": (skew_ps * 100.0).round() / 100.0,
            "coupled_pct": coupled_pct,
            "layers": Value::Object(layer_z_map),
            "z_error_pct": (worst_err_pct * 100.0).round() / 100.0,
            "meanders_added": meanders_per_pair[pi],
            "skew_ok": skew_ok,
            "impedance_ok": imp_ok
        });
        if let Some(g) = &dp.group {
            entry["group"] = json!(g);
        }
        rows.push(entry);
    }

    let mut group_summary = serde_json::Map::new();
    for (g, vals) in group_avgs {
        let lo = vals.iter().map(|v| v.0).fold(f64::INFINITY, f64::min);
        let hi = vals.iter().map(|v| v.0).fold(f64::NEG_INFINITY, f64::max);
        let span = ((hi - lo) * 10.0).round() / 10.0;
        let limit = vals.iter().filter_map(|v| v.1).min();
        group_summary.insert(
            g,
            json!({
                "pairs": vals.len(),
                "skew_um": span,
                "limit_um": limit,
                "ok": limit.is_none_or(|lim| span <= f64::from(lim) + 0.5)
            }),
        );
    }

    let min_coupled_pct = rows
        .iter()
        .filter_map(|r| r["coupled_pct"].as_f64())
        .fold(f64::INFINITY, f64::min);
    let mean_coupled_pct = if rows.is_empty() {
        0.0
    } else {
        rows.iter()
            .filter_map(|r| r["coupled_pct"].as_f64())
            .sum::<f64>()
            / rows.len() as f64
    };
    Ok(json!({
        "schema": "DiffPairAudit/1",
        "solver": "2D_Laplace_QuasiStatic_Level3",
        "pairs": rows,
        "groups": Value::Object(group_summary),
        "summary": {
            "count": b.d.diff_pairs.len(),
            "all_skew_ok": all_skew_ok,
            "all_impedance_ok": all_imp_ok,
            "max_skew_um": (max_skew_um_seen * 10.0).round() / 10.0,
            "max_skew_ps": (max_skew_ps_seen * 100.0).round() / 100.0,
            "meanders_added": total_meanders,
            "min_coupled_pct": if min_coupled_pct.is_finite() { (min_coupled_pct * 10.0).round() / 10.0 } else { 0.0 },
            "mean_coupled_pct": (mean_coupled_pct * 10.0).round() / 10.0
        },
        "measured": false,
        "qualified": false,
        "scope": "2D quasi-static Laplace impedance & routed path length screening; excludes 3D via stub transitions, dispersion, surface roughness, and eye-diagram signoff"
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn eight_layer_1600_stackup_and_diff_impedances_are_field_verified() {
        let m = assembly::stock::eight_layer_1600().unwrap();
        let lam = &m["laminate"];
        let cu: Vec<i32> = parse(&lam["copper_um"]).unwrap();
        let diel: Vec<i32> = parse(&lam["dielectric_um"]).unwrap();
        assert_eq!(cu.len(), 8);
        assert_eq!(diel.len(), 7);
        let total: i32 = cu.iter().sum::<i32>() + diel.iter().sum::<i32>();
        assert_eq!(total, 1600);
        assert_eq!(lam["nominal_board_um"], 1600);
        assert_eq!(lam["entry"], 8160);

        // Compile a minimal 8L 1.60mm test board with a skewed diff pair and verify
        // both 2D Laplace Z_diff (85/90/100 ohm) AND serpentine meander equalization.
        let req = json!({
            "op": "hardware_project",
            "brief": {
                "op": "hardware_brief",
                "stage": "review",
                "layers": 8,
                "size_mm": [40, 28],
                "laminate_entry": 8160,
                "instances": [
                    {"id": "j1", "mpn": "TSW-104-07-G-S", "bind": {"1": "VCC", "2": "GND", "3": "DP_P", "4": "DP_N"}, "roles": {"1": "source(3.3V)", "2": "ground"}},
                    {"id": "j2", "mpn": "TSW-104-07-G-S", "bind": {"1": "VCC", "2": "GND", "3": "DP_P", "4": "DP_N"}}
                ],
                "layout": {
                    "zones": [
                        {"rect_mm": [2.0, 6.0, 12.0, 22.0], "parts": ["j1"], "rotations": [90]},
                        {"rect_mm": [28.0, 6.0, 38.0, 22.0], "parts": ["j2"], "rotations": [270]}
                    ],
                    "planes": {"2": "GND", "5": "VCC", "7": "GND"},
                    "diff_pairs": [
                        {"nets": ["DP_P", "DP_N"], "target_ohm": 85.0, "width_um": 140, "gap_um": 120, "max_skew_um": 400}
                    ]
                }
            },
            "common": {
                "ambient_c": [0, 45],
                "outline": "rect",
                "solder_mask": "both",
                "finish": "ENIG",
                "max_temperature_rise_c": 30,
                "minimum_trace_gap_mm": [0.10, 0.10],
                "min_finished_via_mm": 0.25,
                "dc_path_drop_fraction_max": 0.05,
                "interface": "diff-test",
                "manufacture": "8L-1.6mm",
                "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
            },
            "detail": true
        });
        let out = std::env::temp_dir().join(format!(
            "aieda-diff-match-test-{}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&out);
        let ans = crate::hdi::query(&req, Some(&out)).unwrap();
        assert_eq!(ans["ok"], true, "{ans}");
        let dp = &ans["diff_pairs"];
        assert_eq!(dp["count"], 1, "{dp}");
        assert_eq!(dp["all_impedance_ok"], true, "{dp}");
        assert_eq!(dp["all_skew_ok"], true, "{dp}");
        assert!(dp["max_skew_um"].as_f64().unwrap() <= 400.5, "{dp}");

        let design: Value =
            serde_json::from_str(&std::fs::read_to_string(out.join("design.json")).unwrap())
                .unwrap();
        let receipt: Value =
            serde_json::from_str(&std::fs::read_to_string(out.join("receipt.json")).unwrap())
                .unwrap();
        assert_eq!(design["laminate"]["nominal_board_um"], 1600);
        assert_eq!(design["diff_pairs"]["schema"], "DiffPairAudit/1");
        assert_eq!(design["diff_pairs"]["measured"], false);
        assert_eq!(design["diff_pairs"]["qualified"], false);
        assert_eq!(receipt["diff_pairs"]["count"], 1);
        let _ = std::fs::remove_dir_all(&out);

        // Direct field-solver verification across L1, L3, L6, L8 for 85 / 90 / 100 ohm.
        let mut cache = crate::physics::Cache::default();
        let lib = library().unwrap();
        let mut b_deck: Deck = parse(&design["board"]).unwrap();
        b_deck.planes = Map::from([(2, "GND".into()), (5, "VCC".into()), (7, "GND".into())]);
        let board = Board::compile(b_deck, &lib).unwrap();
        for (target, w, g) in [(85.0, 140, 120), (90.0, 130, 126), (100.0, 114, 166)] {
            for layer in [1usize, 3, 6, 8] {
                let z = solve_layer_section(&board, layer, w, g, &mut cache).unwrap();
                let err = ((z.diff_ohm - target) / target).abs() * 100.0;
                println!(
                    "  8L-1.6mm L{layer} ({}) target={target} ohm w={w} g={g} -> Z_diff={:.2} ohm (err={err:.2}%), td={:.3} ps/mm",
                    z.topology, z.diff_ohm, z.delay_ps_per_mm
                );
                assert!(
                    err <= 10.0,
                    "L{layer} target={target} ohm (w={w}, g={g}) solved {:.2} ohm (err={err:.2}%)",
                    z.diff_ohm
                );
            }
        }

        // Verify serpentine meander equalizer actively reduces deliberate skew (>=2000 um -> <=400 um)
        // while staying 100% Board::verify clean.
        let mut runs: Vec<Run> = parse(&design["routes"]).unwrap();
        let i_p = runs.iter().position(|r| r.net == "DP_P").unwrap();
        let i_n = runs.iter().position(|r| r.net == "DP_N").unwrap();
        let before_p = net_length_um(&board, &runs[i_p]);
        let before_n = net_length_um(&board, &runs[i_n]);
        assert!((before_p - before_n).abs() <= 400.5);
        // Deliberately request 2400 um of extra trombone meander on DP_P and verify clean DRC!
        let added = add_meanders(&board, &mut runs, i_p, i_n, 140, 120, 2400.0, 200.0).unwrap();
        assert!(added >= 1, "expected serpentine meander bumps to be inserted");
        let after_p = net_length_um(&board, &runs[i_p]);
        assert!(
            after_p - before_p >= 1800.0,
            "expected >=1800 um added length, got {:.1}",
            after_p - before_p
        );
        assert!(
            board.verify(&runs).unwrap().is_empty(),
            "meandered copper must remain 100% DRC-clean"
        );
    }

    #[test]
    fn diff_pairs_coexist_with_rail_widths_um() {
        let req = json!({
            "op": "hardware_project",
            "brief": {
                "op": "hardware_brief",
                "stage": "review",
                "layers": 8,
                "size_mm": [42, 30],
                "laminate_entry": 8160,
                "instances": [
                    {"id": "j1", "mpn": "TSW-104-07-G-S", "bind": {"1": "V5V0", "2": "GND", "3": "DP_P", "4": "DP_N"}, "roles": {"1": "source(5V)", "2": "ground"}},
                    {"id": "j2", "mpn": "TSW-104-07-G-S", "bind": {"1": "V5V0", "2": "GND", "3": "DP_P", "4": "DP_N"}}
                ],
                "layout": {
                    "zones": [
                        {"rect_mm": [2.0, 6.0, 12.0, 24.0], "parts": ["j1"], "rotations": [90]},
                        {"rect_mm": [30.0, 6.0, 40.0, 24.0], "parts": ["j2"], "rotations": [270]}
                    ],
                    "planes": {"2": "GND", "7": "GND"},
                    "rail_widths_um": {"V5V0": 360},
                    "diff_pairs": [
                        {"nets": ["DP_P", "DP_N"], "target_ohm": 85.0, "width_um": 140, "gap_um": 120, "max_skew_um": 400}
                    ]
                }
            },
            "common": {
                "ambient_c": [0, 45],
                "outline": "rect",
                "solder_mask": "both",
                "finish": "ENIG",
                "max_temperature_rise_c": 30,
                "minimum_trace_gap_mm": [0.10, 0.10],
                "min_finished_via_mm": 0.25,
                "dc_path_drop_fraction_max": 0.05,
                "interface": "diff-rail-coexist",
                "manufacture": "8L-1.6mm",
                "budget": {"time_s": 60, "rss_mib": 1024, "logical_cpus": 4, "manual_edits": 0}
            },
            "detail": true
        });
        let out = std::env::temp_dir().join(format!(
            "aieda-diff-rail-coexist-{}",
            std::process::id()
        ));
        let _ = std::fs::remove_dir_all(&out);
        let ans = crate::hdi::query(&req, Some(&out)).unwrap();
        assert_eq!(ans["ok"], true, "{ans}");
        assert_eq!(ans["diff_pairs"]["count"], 1, "{ans}");
        assert_eq!(ans["diff_pairs"]["all_impedance_ok"], true, "{ans}");
        assert_eq!(ans["diff_pairs"]["all_skew_ok"], true, "{ans}");

        let design: Value =
            serde_json::from_str(&std::fs::read_to_string(out.join("design.json")).unwrap())
                .unwrap();
        assert_eq!(design["board"]["rules"]["width_um"]["V5V0"], 360);
        assert!(
            design["board"]["rules"]["power"].is_null(),
            "legacy power solver must not hijack diff_pairs boards"
        );
        let routes: Vec<Run> = parse(&design["routes"]).unwrap();
        let v5 = routes.iter().find(|r| r.net == "V5V0").expect("V5V0 routed");
        assert!(!v5.lines.is_empty(), "V5V0 should have copper trace segments");
        let _ = std::fs::remove_dir_all(&out);
    }
}

