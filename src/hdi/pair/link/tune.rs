//! Inverse design on a verified routed board. Width, pitch and laminate
//! changes are proposals only. Each proposal is reloaded by the normal
//! geometry checker and the original complete link screen.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Options {
    width: Option<bool>,
    pitch: Option<bool>,
    stack: Option<bool>,
    trials: Option<usize>,
}

type Segment = (Pt, Pt, usize);
fn unit(a: Pt, z: Pt) -> Pt {
    Pt((z.0 - a.0).signum(), (z.1 - a.1).signum())
}
fn translate(b: &Board, r: &mut Run, segment: Segment, move_by: Pt) -> Res<()> {
    let (start, end, l) = segment;
    let mut points = [start, end];
    let i = r
        .lines
        .iter()
        .position(|&(p, q, j)| j == l && ((p, q) == (start, end) || (q, p) == (start, end)))
        .ok_or("E_TUNE unknown span")?;
    let mut replacement = vec![];
    for point in &mut points {
        let p = *point;
        require(
            !r.vias.iter().any(|v| v.at == p) && !b.pins.iter().any(|v| v.at == p && v.l == l),
            "fixed launch",
        )?;
        let mut attached = r
            .lines
            .iter()
            .enumerate()
            .filter(|(j, (x, y, z))| *j != i && *z == l && (*x == p || *y == p));
        let (j, &(x, y, _)) = attached.next().ok_or("E_TUNE missing taper")?;
        require(attached.next().is_none(), "branch at taper")?;
        let other = if p == x { y } else { x };
        let direction = unit(other, p);
        let normal = unit(start, end).rotate(90);
        let den = proj(normal, direction);
        require(den.abs() == 1, "tangent")?;
        let shifted = p.plus(times(direction, proj(normal, move_by) / den));
        require(unit(other, shifted) == direction, "collapsed launch")?;
        replacement.push((
            j,
            if x == p {
                (shifted, y, l)
            } else {
                (x, shifted, l)
            },
        ));
        *point = shifted;
    }
    let [a, z] = points;
    require(unit(a, z) == unit(start, end), "collapsed span")?;
    for (j, line) in replacement {
        r.lines[j] = line
    }
    r.lines[i] = if r.lines[i].0 == start {
        (a, z, l)
    } else {
        (z, a, l)
    };
    Ok(())
}

// Move only the longest paired axial overlap, sliding each end along
// its adjacent taper. Endpoints, vias, polarity, branches and other nets
// remain immutable. A fixed, branched or collapsing taper is rejected.
fn spread(b: &Board, c: &Pair, runs: &mut [Run], pitch: i32) -> Res<()> {
    require(
        pitch > c.pitch && (pitch - c.pitch) % 2 == 0 && pitch <= 5000,
        "pitch step",
    )?;
    let run = |j: usize| {
        runs.iter()
            .position(|r| r.net == c.nets[j])
            .ok_or("E_TUNE missing rail")
    };
    let index = [run(0)?, run(1)?];
    let p = rail(b, c, &runs[index[0]], 0)?;
    let n = rail(b, c, &runs[index[1]], 1)?;
    let mut best = None;
    for &(a, z, l) in &p.trunk.lines {
        let u = unit(a, z);
        if proj(u, u) != 1 {
            continue;
        }
        let side = u.rotate(90);
        let end = proj(z.minus(a), u);
        for &(x, y, j) in &n.trunk.lines {
            let sep = proj(x.minus(a), side);
            if j != l || proj(y.minus(x), side) != 0 || sep.abs() != c.pitch {
                continue;
            }
            let i = proj(x.minus(a), u);
            let k = proj(y.minus(a), u);
            let overlap = i.max(k).min(end) - i.min(k).max(0);
            if overlap > 0 && best.is_none_or(|(old, _, _)| overlap > old) {
                best = Some((
                    overlap,
                    [(a, z, l), (x, y, j)],
                    times(side, sep.signum() * ((pitch - c.pitch) / 2)),
                ));
            }
        }
    }
    let (_, segments, delta) = best.ok_or("E_TUNE no matched span")?;
    for i in 0..2 {
        translate(
            b,
            &mut runs[index[i]],
            segments[i],
            if i == 0 { times(delta, -1) } else { delta },
        )?;
    }
    Ok(())
}

struct Bound {
    ohm: f64,
    section: Value,
}
struct Window {
    target: [f64; 2],
    low: Bound,
    high: Bound,
}
impl Window {
    fn read(pair: &Value, link: &Value) -> Res<Self> {
        let target = if let Some(range) = pair.get("range_ohm") {
            parse(range)?
        } else {
            [parse(&link["min_ohm"])?, parse(&link["max_ohm"])?]
        };
        let mut low = Bound {
            ohm: f64::INFINITY,
            section: Value::Null,
        };
        let mut high = Bound {
            ohm: 0.,
            section: Value::Null,
        };
        for c in pair["corners"].as_array().ok_or("E_TUNE missing corners")? {
            for s in c["full_trunk"]["sections"]
                .as_array()
                .ok_or("E_TUNE missing sections")?
            {
                let ohm = parse::<f64>(&s["diff_ohm"])?;
                if ohm < low.ohm {
                    low = Bound {
                        ohm,
                        section: s["section"].clone(),
                    };
                }
                if ohm > high.ohm {
                    high = Bound {
                        ohm,
                        section: s["section"].clone(),
                    };
                }
            }
        }
        require(low.ohm > 0. && low.ohm <= high.ohm, "missing trunk extrema")?;
        Ok(Self { target, low, high })
    }
    fn guard(&self, f: f64) -> f64 {
        (self.target[1] - self.target[0]) * f
    }
}
impl Bound {
    // Screening uses a witness from the source, not a certificate. The
    // governing pitch/layer/corner may change after a move.
    fn predict(&self, cache: &mut crate::physics::Cache, scale: f64, extra: i32) -> Res<f64> {
        if scale == 1. && extra == 0 {
            return Ok(self.ohm);
        }
        let mut q = self.section.clone();
        q["height_um"] = json!(parse::<f64>(&q["height_um"])? * scale);
        q["width_um"] = json!(parse::<i32>(&q["width_um"])? + extra);
        let v = cache.request(None, &q)?;
        if q.get("gap_um").is_some() {
            parse(&v["metrics"]["diff_ohm"])
        } else {
            Ok(2. * parse::<f64>(&v["metrics"]["z_ohm"])?)
        }
    }
}

fn search(mut lo: i32, mut hi: i32, mut qualifies: impl FnMut(i32) -> Res<bool>) -> Res<i32> {
    while lo < hi {
        let mid = (lo + hi) / 2;
        if qualifies(mid)? {
            hi = mid
        } else {
            lo = mid + 1
        }
    }
    Ok(lo)
}

struct Study {
    board: Board,
    runs: Vec<Run>,
    windows: Vec<Window>,
    options: Options,
    cache: crate::physics::Cache,
}
impl Study {
    fn heights(&mut self, reserve: f64, allow_stack: bool) -> Res<Vec<i32>> {
        let b = &self.board;
        let mut stack = b.d.dielectric.clone();
        let end = stack.len() - 1;
        let h = stack[0];
        if !allow_stack
            || !self.options.stack.unwrap_or(true)
            || h != stack[end]
            || !b.d.locked.is_empty()
        {
            return Ok(stack);
        }
        let core = (1..end).max_by_key(|&i| stack[i]).ok_or("E_TUNE no core")?;
        let lo = (h * 4 / 5).max(40).max(h - (2000 - stack[core]) / 2);
        let hi = (h * 6 / 5).min(2000).min(h + (stack[core] - 40) / 2);
        let mut floor = lo;
        let mut top = hi;
        for w in &self.windows {
            let g = w.guard(reserve);
            if w.low.ohm < w.target[0] || w.high.ohm > w.target[1] - g {
                let floor_target = if w.low.ohm < w.target[0] {
                    w.target[0] + g
                } else {
                    w.target[0]
                };
                let m = search(lo, hi, |t| {
                    Ok(w.low.predict(&mut self.cache, t as f64 / h as f64, 0)? >= floor_target)
                })?;
                floor = floor.max(m);
                let n = search(lo, hi, |t| {
                    Ok(w.high.predict(&mut self.cache, t as f64 / h as f64, 0)? > w.target[1] - g)
                })?;
                top = top.min((n - 1).max(lo));
            } else {
                floor = floor.max(h);
                top = top.min(h);
            }
        }
        // A too-low impedance cannot be fixed by widening the trace.
        let selected = h.max(floor).min(top.max(floor));
        stack[0] = selected;
        stack[end] = selected;
        stack[core] += 2 * (h - selected);
        Ok(stack)
    }
    fn proposal(
        &mut self,
        reserve: f64,
        allow_stack: bool,
        allow_pitch: bool,
        allow_width: bool,
    ) -> Res<(Deck, Vec<Run>)> {
        let stack = self.heights(reserve, allow_stack)?;
        let b = &self.board;
        let mut d = b.d.clone();
        let mut runs = self.runs.clone();
        let scale = stack[0] as f64 / d.dielectric[0] as f64;
        d.dielectric = stack;
        for (i, (pair, w)) in b.d.coupled.iter().zip(&self.windows).enumerate() {
            if pair.nets.iter().any(|k| d.locked.contains(k)) {
                continue;
            }
            let width = b.width(&pair.nets[0]);
            let high = w.high.predict(&mut self.cache, scale, 0)?;
            let mut chosen = width;
            let spread_allowed =
                self.options.pitch.unwrap_or(true) && allow_pitch && pair.via_pitch_um.is_some();
            let gap = pair.nets.iter().map(|k| b.spacing(k)).max().unwrap();
            if allow_width
                && self.options.width.unwrap_or(true)
                && high > w.target[1] - w.guard(reserve)
            {
                let max_pitch = if spread_allowed {
                    pair.via_pitch_um.unwrap_or(pair.pitch)
                } else {
                    pair.pitch
                };
                let steps = ((max_pitch - gap - width) / 2).max(0).min(width / 4);
                chosen += 2 * search(0, steps, |step| {
                    Ok(w.high.predict(&mut self.cache, scale, step * 2)?
                        <= w.target[1] - w.guard(reserve))
                })?;
            }
            if chosen != width {
                d.rules.pair_width_um.insert(pair.nets[0].clone(), chosen);
            }
            if spread_allowed
                && (chosen > width || w.low.predict(&mut self.cache, scale, 0)? < w.target[0])
            {
                // Preserve spacing/width ratio when widening, and grow
                // pitch further if the coupled witness remains below target.
                let mut pitch =
                    ((pair.pitch as f64 * chosen as f64 / width as f64 / 2.).ceil() as i32) * 2;
                if pitch <= pair.pitch {
                    pitch += 2 * ((gap / 8).max(1));
                }
                pitch = pitch
                    .max(chosen + gap)
                    .min(pair.via_pitch_um.unwrap_or(pair.pitch));
                if pitch > pair.pitch {
                    spread(b, pair, &mut runs, pitch)?;
                    d.coupled[i].pitch = pitch;
                }
            }
        }
        Ok((d, runs))
    }
}
fn ranges(report: &Value, link: &Value) -> V {
    let mut rows = vec![];
    for pair in report["link"]["pairs"]
        .as_array()
        .ok_or("E_TUNE missing pair audit")?
    {
        let w = Window::read(pair, link)?;
        rows.push(
            json!({"nets":pair["nets"],"target":w.target,"range":[w.low.ohm,w.high.ohm],
            "margin_ohm":(w.low.ohm-w.target[0]).min(w.target[1]-w.high.ohm)}),
        );
    }
    Ok(json!(rows))
}
fn state(deck: &Deck) -> Value {
    json!({"dielectric_um":deck.dielectric,"pair_width_um":deck.rules.pair_width_um,
        "pitch_um":deck.coupled.iter().map(|c|(&c.nets[0],c.pitch)).collect::<Map<_,_>>()})
}
fn sections(report: &Value, p: usize, c: usize) -> Res<&[Value]> {
    report["link"]["pairs"][p]["corners"][c]["full_trunk"]["sections"]
        .as_array()
        .filter(|s| !s.is_empty())
        .map(Vec::as_slice)
        .ok_or_else(|| "E_TUNE absent trunk sections".into())
}

// Rediscretize the same copper independently of the design search. The
// numerical gate bounds observed sensitivity, never manufacturing error.
pub(in crate::hdi) fn refine(request: &Value, coarse: &Value, row: &mut Value) -> V {
    let mut fine = request.clone();
    let n = coarse["link"]["pairs"]
        .as_array()
        .ok_or("E_TUNE missing audit")?
        .len();
    let corners = fine["link"]["corners"]
        .as_array_mut()
        .ok_or("E_TUNE missing conditions")?;
    let count = corners.len();
    for (i, corner) in corners.iter_mut().enumerate() {
        let mut m = f64::INFINITY;
        for p in 0..n {
            for sec in sections(coarse, p, i)? {
                m = m.min(parse(&sec["mesh_um"])?);
            }
        }
        require(
            (2.0..=100.).contains(&m),
            "mesh refinement outside permitted interval",
        )?;
        corner["mesh_um"] = json!(0.5 * m);
    }
    let result = query(&fine, None)?;
    let mut delta = 0.0_f64;
    let mut relative = 0.0_f64;
    let mut residual = 0.0_f64;
    let mut compared = 0;
    let mut spare = f64::INFINITY;
    for p in 0..n {
        let [lo, hi] = Window::read(&coarse["link"]["pairs"][p], &request["link"])?.target;
        for i in 0..count {
            let a = sections(coarse, p, i)?;
            let b = sections(&result, p, i)?;
            require(a.len() == b.len(), "section count changed")?;
            for (x, y) in a.iter().zip(b) {
                require(
                    ["layer", "pitch_um", "length_um", "reference_layer"]
                        .iter()
                        .all(|key| x[*key] == y[*key])
                        && 2. * parse::<f64>(&y["mesh_um"])?
                            <= parse::<f64>(&x["mesh_um"])? + 1e-10,
                    "changed geometry or coarse refinement",
                )?;
                let z = parse::<f64>(&y["diff_ohm"])?;
                let error = (parse::<f64>(&x["diff_ohm"])? - z).abs();
                spare = spare.min((z - lo).min(hi - z) - error);
                delta = delta.max(error);
                relative = relative.max(error / z);
                for sec in [x, y] {
                    residual = residual.max(parse(&sec["field_residual_inf"])?);
                }
                compared += 1;
            }
        }
    }
    require(compared > 0, "no sections compared")?;
    row["refined_ranges"] = ranges(&result, &fine["link"])?;
    row["mesh"] = json!({"sections":compared,"max_delta_ohm":delta,"max_relative":relative,
        "relative_limit":0.01,"residual_inf":residual,"residual_limit":1e-9,
        "refined_link_ok":result["ok"],"margin_after_delta_ohm":spare});
    row["ok"] = json!(
        result["ok"] == true
            && result["geometry_drc"] == true
            && result["open"] == json!([])
            && residual <= 1e-9
            && relative <= 0.01
            && spare >= 0.0
    );
    Ok(result)
}
fn gate(request: &Value, coarse: &Value, row: &mut Value) -> Option<Value> {
    if coarse["ok"] != true {
        return None;
    }
    match refine(request, coarse, row) {
        Ok(fine) if row["ok"] == true => Some(fine),
        Ok(_) => None,
        Err(e) => {
            row["ok"] = json!(false);
            row["refinement_error"] = json!(e);
            None
        }
    }
}
pub(crate) fn run(q: &Value) -> V {
    require(
        q.as_object().is_some_and(|v| {
            v.keys().all(|k| {
                matches!(
                    k.as_str(),
                    "op" | "board" | "routes" | "link" | "detail" | "options"
                )
            })
        }) && q.get("detail").is_none_or(Value::is_boolean)
            && q["link"]["full_trunk"] == true,
        "strict link_optimize with full_trunk required",
    )?;
    let options: Options = parse(&q.get("options").cloned().unwrap_or_else(|| json!({})))?;
    let trials = options.trials.unwrap_or(8);
    require((1..=8).contains(&trials), "invalid number of link trials")?;
    let link = &q["link"];
    let original =
        json!({"op":"check","board":q["board"],"routes":q["routes"],"link":link,"detail":true});
    let initial = query(&original, None)?;
    require(
        initial["geometry_drc"] == true && initial["open"] == json!([]),
        "routing must already be complete",
    )?;
    let board = Board::compile(parse(&q["board"])?, &library()?)?;
    require(
        (1..=8).contains(&board.d.coupled.len()) && board.n() >= 4,
        "one to eight outer differential pairs",
    )?;
    let windows = initial["link"]["pairs"]
        .as_array()
        .ok_or("E_TUNE no link data")?
        .iter()
        .map(|p| Window::read(p, link))
        .collect::<Res<Vec<_>>>()?;
    require(windows.len() == board.d.coupled.len(), "mismatched audit")?;
    let mut study = Study {
        board,
        runs: parse(&q["routes"])?,
        windows,
        options,
        cache: Default::default(),
    };
    let mut seen = Set::from([state(&study.board.d).to_string()]);
    let mut history = vec![
        json!({"source":true,"plan":state(&study.board.d),"ok":initial["ok"],"ranges":ranges(&initial,link)?,
        "key":initial["link"]["board_key"],"routes":initial["link"]["routes_sha256"]}),
    ];
    let mut winner =
        gate(&original, &initial, &mut history[0]).map(|fine| (original, initial.clone(), fine));
    let source_ok = winner.is_some();
    for (reserve, stack, pitch, width) in [
        (0.05, true, false, false),
        (0.05, true, false, true),
        (0.05, true, true, true),
        (0.05, false, true, true),
        (0.08, true, true, true),
        (0.02, true, true, true),
        (0., true, true, true),
        (0., false, false, true),
    ]
    .into_iter()
    .take(trials)
    {
        if winner.is_some() {
            break;
        }
        let (d, r) = match study.proposal(reserve, stack, pitch, width) {
            Ok(v) => v,
            Err(e) => {
                history.push(json!({"ok":false,"error":e,"reserve_fraction":reserve,"stack":stack,"pitch":pitch,"width":width}));
                continue;
            }
        };
        let plan = state(&d);
        if !seen.insert(plan.to_string()) {
            continue;
        }
        let candidate = original_request(q, &d, &r);
        let v = match query(&candidate, None) {
            Ok(v) => v,
            Err(e) => {
                history.push(json!({"ok":false,"error":e,"plan":plan}));
                continue;
            }
        };
        let ok = v["ok"] == true && v["geometry_drc"] == true && v["open"] == json!([]);
        history.push(json!({"plan":plan,"ok":ok,"ranges":ranges(&v,link)?,
          "key":v["link"]["board_key"],"routes":v["link"]["routes_sha256"]}));
        if ok && let Some(fine) = gate(&candidate, &v, history.last_mut().unwrap()) {
            winner = Some((candidate, v, fine));
        }
    }
    let mut out = json!({"ok":winner.is_some(),"changed":winner.is_some() && !source_ok,
        "source_ok":source_ok,"source_link_ok":initial["ok"],"evaluated":history.len(),"selected":winner.as_ref().and_then(|_|history.last()),
        "qualified":false,"protocol":false,"measured":false,"model_error_bound":null,
        "scope":"Candidate only. Complete routed geometry, correlated etch corners and full trunk. No process certificates, launches, finite plane, stub loading or protocol guarantees."});
    if q["detail"] == true {
        out["history"] = json!(history);
        out["source_audit"] = initial;
        if let Some((candidate, check, fine)) = winner {
            out["candidate"] = candidate;
            out["audit"] = check;
            out["refined_audit"] = fine;
        }
    }
    Ok(out)
}

fn original_request(q: &Value, d: &Deck, r: &[Run]) -> Value {
    let mut board = q["board"].clone();
    board["dielectric"] = json!(d.dielectric);
    if !d.rules.pair_width_um.is_empty() {
        board["rules"]["pair_width_um"] = json!(d.rules.pair_width_um);
    }
    for (i, c) in d.coupled.iter().enumerate() {
        board["coupled"][i]["pitch"] = json!(c.pitch);
    }
    let mut routes = q["routes"].clone();
    for (i, run) in r.iter().enumerate() {
        if d.coupled.iter().any(|p| p.nets.contains(&run.net)) {
            routes[i]["lines"] = json!(run.lines);
        }
    }
    json!({"op":"check","board":board,"routes":routes,"link":q["link"],"detail":true})
}

#[cfg(test)]
mod tests {
    use super::*;

    fn example() -> Deck {
        let q: Value =
            serde_json::from_str(include_str!("../../../../examples/route23/D.json")).unwrap();
        parse(&q["board"]).unwrap()
    }

    #[test]
    fn width_follows_both_polarities_and_rekeys_board() {
        let lib = library().unwrap();
        let mut d = example();
        let base = Board::compile(d.clone(), &lib).unwrap();
        let width = d.line + 12;
        let [p, n] = d.coupled[0].nets.clone();
        d.rules.pair_width_um.insert(p.clone(), width);
        let changed = Board::compile(d.clone(), &lib).unwrap();
        assert_ne!(base.key, changed.key);
        assert_eq!(changed.width(&n), width);
        assert_eq!(changed.width(&p), width);
        assert_eq!(changed.width(&d.coupled[1].nets[0]), d.line);
        for (key, w) in [
            (&n, width),
            (&p, width + 1),
            (&p, d.line - 2),
            (&p, d.coupled[0].pitch),
        ] {
            let mut invalid = d.clone();
            invalid.rules.pair_width_um.insert(key.clone(), w);
            assert!(Board::compile(invalid, &lib).is_err());
        }
    }
    #[test]
    fn orthogonal_and_diagonal_tapers_are_reversible_in_all_orientations() {
        let b = Board::compile(example(), &library().unwrap()).unwrap();
        for angle in [0, 90, 180, 270] {
            let pt = |x, y| Pt(3000, 3000).plus(Pt(x, y).rotate(angle));
            let mut r = Run {
                lines: vec![
                    (pt(0, 0), pt(100, 100), 1),
                    (pt(500, 100), pt(100, 100), 1),
                    (pt(500, 100), pt(500, 0), 1),
                ],
                ..Default::default()
            };
            let original = r.clone();
            translate(
                &b,
                &mut r,
                (pt(100, 100), pt(500, 100), 1),
                Pt(0, -20).rotate(angle),
            )
            .unwrap();
            assert_eq!(r.lines[1], (pt(500, 80), pt(80, 80), 1));
            translate(
                &b,
                &mut r,
                (pt(500, 80), pt(80, 80), 1),
                Pt(0, 20).rotate(angle),
            )
            .unwrap();
            assert!(r == original);
        }
    }
    #[test]
    fn collapsed_or_branched_taper_never_commits_partial_move() {
        let b = Board::compile(example(), &library().unwrap()).unwrap();
        let segment = (Pt(500, 500), Pt(950, 500), 1);
        let mut r = Run {
            lines: vec![
                segment,
                (Pt(100, 100), segment.0, 1),
                (segment.1, Pt(950, 400), 1),
            ],
            ..Default::default()
        };
        let original = r.clone();
        assert!(translate(&b, &mut r, segment, Pt(0, -120)).is_err());
        assert!(original == r);
        r.lines.push((segment.1, Pt(1000, 500), 1));
        let original = r.clone();
        assert!(translate(&b, &mut r, segment, Pt(0, 20)).is_err());
        assert!(original == r);
    }
    #[test]
    fn control_fields_cannot_replace_constraints() {
        for item in [
            json!({"ignored_rule":1}),
            json!({"pitch":234}),
            json!({"trials":false}),
        ] {
            assert!(parse::<Options>(&item).is_err());
        }
        assert!(run(&json!({"op":"link_optimize","link":{"full_trunk":false}})).is_err());
        assert!(
            run(&json!({"op":"link_optimize","link":{"full_trunk":true},"options":{"trials":9}}))
                .is_err()
        );
    }
}
