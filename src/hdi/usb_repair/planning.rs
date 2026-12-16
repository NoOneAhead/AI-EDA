use super::*;

#[derive(Clone, Copy)]
pub(super) struct Plan {
    pub width: i32,
    pub pitch: i32,
    pub outer: i32,
    pub estimate: [f64; 2],
    pub score: f64,
}
impl Plan {
    pub fn request(&self, d: &Value, reserve: i32) -> Value {
        let mut q = d.clone();
        q["line_um"] = json!(self.width);
        q["pitch_um"] = json!(self.pitch);
        q["launch"]["outer_um"] = json!(self.outer);
        q["launch"]["fold_reserve_um"] = json!(reserve);
        q["detail"] = json!(true);
        q
    }
}

struct Estimate<'a> {
    board: &'a Board,
    outer_copper: i32,
    spec: &'a Value,
    cache: crate::physics::Cache,
    calls: usize,
}
impl Estimate<'_> {
    fn range(&mut self, width: i32, pitch: i32, outer: i32) -> Res<[f64; 2]> {
        let mut lo = f64::INFINITY;
        let mut hi = 0.0_f64;
        for x in self.spec["corners"]
            .as_array()
            .ok_or("E_USB_REPAIR corners")?
        {
            let etch = parse::<i32>(&x["etch_um"])?;
            require(
                etch.unsigned_abs() <= self.board.proc.etch as u32,
                "etch outside process",
            )?;
            let w = width - 2 * etch;
            let height = f64::from(outer) * parse::<f64>(&x["dielectric_scale"])?;
            let mut q = json!({"op":"impedance","level":3,"er":x["er"],"height_um":height,
        "copper_um":self.outer_copper,"width_um":w});
            let single = self.cache.request(None, &q)?;
            q["gap_um"] = json!(pitch - w);
            let pair = self.cache.request(None, &q)?;
            self.calls += 2;
            hi = hi.max(2. * parse::<f64>(&single["metrics"]["z_ohm"])?);
            lo = lo.min(parse::<f64>(&pair["metrics"]["diff_ohm"])?);
        }
        Ok([lo, hi])
    }
}
fn list(input: &Option<Vec<i32>>, defaults: Vec<i32>, test: impl Fn(i32) -> bool) -> Res<Vec<i32>> {
    let mut v = input.clone().unwrap_or(defaults);
    require(
        !v.is_empty() && (input.is_none() || v.len() <= 8) && v.iter().all(|&x| test(x)),
        "invalid USB repair search axis",
    )?;
    v.sort_unstable();
    v.dedup();
    Ok(v)
}
/// Preserve the compiler's nominal pitch as the lower bound for a new stack.
/// Anti-pad diameter includes etch on both boundaries. The copper neck
/// between the pair's two voids must survive on both inner references.
pub(super) fn drill_pitch(b: &Board) -> Res<i32> {
    let p =
        b.d.coupled
            .first()
            .and_then(|c| c.via_pitch_um)
            .ok_or("E_USB missing transition")?;
    let via = b.via(Pt(0, 0), None);
    let anti = via.anti.max(via.land + 2 * (b.d.gap + 2 * b.proc.etch));
    let need = anti + 4 * b.proc.etch + b.proc.min_line.max(b.d.gap);
    let pitch = (p.max(need) + 1) & !1;
    require(pitch <= 5000, "USB via spacing outside supported range")?;
    Ok(pitch)
}

/// A catalog buildup is immutable. Instead of varying the press thickness,
/// bracket the trace width at each permitted spacing. Always include the
/// contact pitch to avoid adding lateral offsets at a dense launch.
pub(super) fn fixed(b: &Board, ports: &ports::Ports, spec: &Value) -> Res<(Vec<Plan>, usize)> {
    let pair = &b.d.coupled[0];
    let max = ports.span.min(pair.via_pitch_um.unwrap_or(0) - 2) & !1;
    let min = (b.d.line + b.d.gap + 1) & !1;
    require(max >= min, "no legal controlled pair on fixed laminate")?;
    let outer = b.d.dielectric[0];
    let mut search = Estimate {
        board: b,
        outer_copper: b.d.copper[0],
        spec,
        cache: Default::default(),
        calls: 0,
    };
    let (low, high) = (
        parse::<f64>(&spec["min_ohm"])?,
        parse::<f64>(&spec["max_ohm"])?,
    );
    let mut out = vec![];
    for pitch in Set::from([
        max,
        (max - (max - min) / 8) & !1,
        (max - (max - min) / 4) & !1,
    ]) {
        let mut left = (b.d.line + 1) / 2;
        let mut right = (pitch - b.d.gap).min(1000) / 2;
        while left <= right {
            let mid = (left + right) / 2;
            let width = mid * 2;
            let estimate = search.range(width, pitch, outer)?;
            let a = estimate[0] - low;
            let z = high - estimate[1];
            out.push(Plan {
                width,
                pitch,
                outer,
                estimate,
                score: a.min(z),
            });
            if a > z {
                left = mid + 1;
            } else {
                right = mid - 1;
            }
        }
    }
    out.sort_by(|a, b| b.score.total_cmp(&a.score).then(b.pitch.cmp(&a.pitch)));
    require(!out.is_empty(), "no process compatible section")?;
    Ok((out, search.calls))
}

pub(super) fn proposals(
    b: &Board,
    ports: &ports::Ports,
    spec: &Value,
    opt: &Options,
) -> Res<(Vec<Plan>, usize)> {
    with_foil(b, ports, spec, opt, b.d.copper[0])
}

pub(super) fn with_foil(
    b: &Board,
    ports: &ports::Ports,
    spec: &Value,
    opt: &Options,
    outer_copper: i32,
) -> Res<(Vec<Plan>, usize)> {
    let c = &b.d.coupled[0];
    let max_pitch = ports.span.min(c.via_pitch_um.unwrap_or(0) - 2);
    let trace = b.d.line;
    let widths = list(&opt.width_um, vec![trace, (trace + 4).min(1000)], |v| {
        between(v) && v >= trace && v <= 1000
    })?;
    let min = trace + b.d.gap;
    require(min <= max_pitch, "pitch unavailable")?;
    let defaults = [1, 2, 3]
        .into_iter()
        .map(|i| (min + (max_pitch - min) * i / 4) & !1)
        .collect::<Vec<_>>();
    let pitches = list(&opt.pitch_um, defaults, |v| {
        between(v) && v >= min && v <= max_pitch
    })?;
    let h = b.d.dielectric[0];
    let low = (h * 4 / 5).max(40);
    let high = (h * 6 / 5).min(344);
    let outer = list(&opt.outer_um, (low..=high).collect(), |x| {
        (low..=high).contains(&x)
    })?;
    require(
        widths.len() * pitches.len() <= 12,
        "USB repair geometry count",
    )?;
    let range: [f64; 2] = if spec["pair_ohm"].is_object() && !spec["pair_ohm"][&c.nets[0]].is_null()
    {
        parse(&spec["pair_ohm"][&c.nets[0]])?
    } else {
        [parse(&spec["min_ohm"])?, parse(&spec["max_ohm"])?]
    };
    let mut search = Estimate {
        board: b,
        outer_copper,
        spec,
        cache: Default::default(),
        calls: 0,
    };
    let mut plans = vec![];
    for &width in &widths {
        for &pitch in &pitches {
            if pitch < width + b.d.gap {
                continue;
            }
            let (mut left, mut right) = (0, outer.len());
            let mut best = None;
            // The sign of the paired-vs-isolated imbalance chooses the next
            // process choice. Never change material, etch limits or signal budget.
            while left < right {
                let mid = (left + right) / 2;
                let [lo, hi] = search.range(width, pitch, outer[mid])?;
                let lower = lo - range[0];
                let upper = range[1] - hi;
                let score = lower.min(upper);
                if best.is_none_or(|p: Plan| p.score < score) {
                    best = Some(Plan {
                        width,
                        pitch,
                        outer: outer[mid],
                        estimate: [lo, hi],
                        score,
                    });
                }
                if lower < upper {
                    left = mid + 1;
                } else {
                    right = mid;
                }
            }
            if let Some(p) = best {
                plans.push(p);
            }
        }
    }
    require(!plans.is_empty(), "no pitch respects source routing rules")?;
    plans.sort_by(|a, b| b.score.total_cmp(&a.score));
    Ok((plans, search.calls))
}

#[test]
fn no_illegal_process_axis() {
    assert!(list(&Some(vec![]), vec![], |_| true).is_err());
    assert!(list(&Some(vec![1; 9]), vec![], |_| true).is_err());
    assert!(list(&Some(vec![2, 3]), vec![], between).is_err());
    assert_eq!(
        list(&Some(vec![4, 2, 4]), vec![], between).unwrap(),
        vec![2, 4]
    );
}
