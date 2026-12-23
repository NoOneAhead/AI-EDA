//! Optional rectangular envelope search. Candidate dimensions are derived
//! from the unplaced assembly. An estimate is never a user requirement.
use super::*;
mod trial;
pub(in crate::hdi) use trial::{explore, report};

#[derive(Deserialize, Default)]
#[serde(deny_unknown_fields)]
struct Options {
    min_mm: Option<[f64; 2]>,
    max_mm: Option<[f64; 2]>,
    trials: Option<usize>,
    #[serde(default)]
    compact: bool,
}

pub(in crate::hdi) fn requested(q: &Value) -> bool {
    q.get("size_mm").is_none() || q.get("sizing").is_some()
}

pub(in crate::hdi) fn fixed(q: &Value, size: [i32; 2]) -> Value {
    let mut b = q.clone();
    b.as_object_mut().unwrap().remove("sizing");
    b["size_mm"] = json!(size.map(|u| f64::from(u) / 1000.));
    b
}

struct Range {
    lo: [i32; 2],
    hi: [i32; 2],
    count: usize,
    bounded: bool,
    compact: bool,
}

impl Range {
    fn read(q: &Value) -> Res<Self> {
        require(
            q.is_object() && q.get("size_mm").is_none(),
            "E_SIZING give a fixed size_mm or sizing, never both",
        )?;
        let o: Options = if let Some(v) = q.get("sizing") {
            require(
                v.as_object()
                    .is_some_and(|m| m.values().all(|x| !x.is_null())),
                "E_SIZING expected an object without null fields",
            )?;
            parse(v)?
        } else {
            Options::default()
        };
        let pair = |[w, h]: [f64; 2]| -> Res<[i32; 2]> {
            require(
                (12.0..=200.0).contains(&w) && (12.0..=200.0).contains(&h),
                "E_SIZING expected 12..200 mm on both axes",
            )?;
            Ok([
                units::exact(w * 1000., "width um")? as i32,
                units::exact(h * 1000., "height um")? as i32,
            ])
        };
        let lo = pair(o.min_mm.unwrap_or([12.; 2]))?;
        let hi = pair(o.max_mm.unwrap_or([200.; 2]))?;
        let count = o.trials.unwrap_or(5);
        require(
            lo[0] <= hi[0] && lo[1] <= hi[1] && (1..=8).contains(&count),
            "E_SIZING conflicting bounds or trials outside 1..8",
        )?;
        Ok(Self {
            lo,
            hi,
            count,
            bounded: o.min_mm.is_some() || o.max_mm.is_some(),
            compact: o.compact,
        })
    }

    fn clamp(&self, i: usize, x: i32) -> i32 {
        x.clamp(self.lo[i], self.hi[i])
    }

    // Preserve exact fractional boundaries. Prefer full millimetres otherwise.
    fn nearby(&self, i: usize, x: i32) -> Vec<i32> {
        let s = (self.clamp(i, x) + 500) / 1000;
        let mut axis: Set<i32> = (-6..=6)
            .map(|delta| self.clamp(i, (s + delta) * 1000))
            .collect();
        if self.hi[i] - self.lo[i] < 4000 {
            for n in 0..=4 {
                axis.insert(self.lo[i] + (self.hi[i] - self.lo[i]) * n / 4);
            }
        }
        axis.into_iter().collect()
    }
}

pub(in crate::hdi) struct Plan {
    pub(super) sizes: Vec<[i32; 2]>,
    pub(super) record: Value,
}

impl Plan {
    pub(in crate::hdi) fn matches(&self, record: &Value) -> bool {
        self.record
            .as_object()
            .unwrap()
            .iter()
            .all(|(k, v)| record.get(k) == Some(v))
    }
}

fn compile_at(q: &Value, size: [i32; 2], common: Option<&Value>) -> V {
    let mut c = fixed(q, size);
    c["stage"] = json!("compile");
    execute(&c, None, common, None, None)
}

struct Demand {
    area: i64,
    span: [i32; 2],
    layers: usize,
    mixed: bool,
    basis: Value,
}

impl Demand {
    fn estimate(q: &Value, common: Option<&Value>, r: &Range) -> Res<Self> {
        let layers = parse(&q["layers"])?;
        // Use a generous virtual envelope for resolving actual part sizes.
        // The envelope is never submitted to the router or added to intent.
        let seed = [0, 1].map(|i| r.clamp(i, (r.lo[i] + r.hi[i]) / 2));

        let deck = |p: &Value| -> Res<Deck> {
            let spec = &p["spec"];
            match p["engine"].as_str() {
                Some("module_assembly") => modules::physical::unplaced(spec),
                Some("mixed_capture") => carrier::mixed::unplaced(spec),
                _ => Err("E_SIZING unsupported assembly".into()),
            }
        };
        // Some providers cover only part of the search domain. Try both
        // allowed limits before rejecting a virtual assembly. If probing
        // fails, prefer the first actual part/stack error to a size error.
        let mut probed = Set::new();
        let mut assembly_error = None;
        let mut compile_error = None;
        let mut selected = None;
        for size in [seed, r.hi, r.lo] {
            if !probed.insert(size) {
                continue;
            }
            let plan = match compile_at(q, size, common) {
                Ok(p) => p,
                Err(e) => {
                    compile_error.get_or_insert(e);
                    continue;
                }
            };
            if q.get("instances").is_none() {
                // Without an unplaced assembly, sample the geometric center
                // of the requested range and preserve the unknown estimate.
                let span = [0, 1].map(|i| (f64::from(r.lo[i]) * f64::from(r.hi[i])).sqrt() as i32);
                return Ok(Self {
                    layers,
                    mixed: plan["engine"] == "mixed_capture",
                    span: [0; 2],
                    area: i64::from(span[0]) * i64::from(span[1]),
                    basis: json!({"mode":"range_only","assembly_estimate":"UNKNOWN"}),
                });
            }
            match deck(&plan) {
                Ok(d) => {
                    selected = Some((plan, d));
                    break;
                }
                Err(e) => {
                    assembly_error.get_or_insert(e);
                }
            }
        }
        let (plan, d) = selected.ok_or_else(|| {
            assembly_error
                .or(compile_error)
                .unwrap_or_else(|| "E_SIZING empty domain".into())
        })?;
        let mut top_area = 0i64;
        let mut bot_area = 0i64;
        let mut pins = 0i64;
        let lib = library()?;
        for part in &d.parts {
            // Legacy envelopes can be referenced by MPN rather than embedded.
            // Reuse the board compiler's exact projection, including tolerances.
            let (body, sites) = part.map(&lib, layers, true)?;
            let Pt(w, h) = body.hi.minus(body.lo);
            let a = i64::from(w) * i64::from(h);
            if part.bottom {
                bot_area += a;
            } else {
                top_area += a;
            }
            pins += sites.len() as i64;
        }
        let area = if bot_area > 0 {
            top_area.max(bot_area) + top_area.min(bot_area) / 4
        } else {
            top_area
        };
        let span = modules::layout::span(&plan["spec"], &d)?;
        // Starting density heuristic: legacy mode reserves 2x courtyard + 9 mm2/pin;
        // compact commercial mode targets 1.35x courtyard + 2.5 mm2/pin to eliminate empty space.
        let target_area = if r.compact {
            (area * 135 / 100) + 2_500_000 * pins
        } else {
            2 * area + 9_000_000 * pins
        };
        Ok(Self {
            area: target_area,
            span,
            layers,
            mixed: plan["engine"] == "mixed_capture",
            basis: json!({"mode":"assembly","parts":d.parts.len(),"contacts":pins,
              "courtyard_um2":area,"bank_span_estimate_um":span}),
        })
    }

    fn proposals(&self, r: &Range) -> Vec<[i32; 2]> {
        // Vary area and aspect independently. When one bank dictates the
        // long side, expand the other side only to meet the target area.
        let mut result = Vec::new();
        let schedule: &[(i64, i64)] = if r.compact {
            &[
                (85, 130),
                (100, 140),
                (118, 135),
                (72, 120),
                (138, 150),
                (92, 110),
                (160, 140),
                (190, 150),
            ]
        } else {
            &[
                (100, 145),
                (83, 185),
                (116, 160),
                (92, 110),
                (125, 205),
                (77, 125),
                (135, 95),
                (107, 75),
                (145, 180),
                (67, 170),
                (180, 140),
                (240, 180),
            ]
        };
        for &(pct, ratio) in schedule {
            let area = self.area * pct / 100;
            let vertical = self.span[1] > self.span[0];
            let long = usize::from(vertical);
            let short = 1 - long;
            let mut aim = [0; 2];
            aim[long] = r.clamp(
                long,
                ((area as f64 * ratio as f64 / 100.).sqrt() as i32).max(self.span[long]),
            );
            aim[short] = r.clamp(short, (area / i64::from(aim[long])).min(200_000) as i32);
            aim[short] = r.clamp(short, aim[short].max(self.span[short]));
            if aim[short] == r.hi[short] {
                aim[long] = r.clamp(
                    long,
                    aim[long].max((area / i64::from(aim[short])).min(200_000) as i32),
                );
            }
            let mut best = None;
            for x in r.nearby(0, aim[0]) {
                for y in r.nearby(1, aim[1]) {
                    if result.contains(&[x, y]) {
                        continue;
                    }
                    let small = x < self.span[0].min(r.hi[0]) || y < self.span[1].min(r.hi[1]);
                    let few = self.mixed
                        && (x % carrier::SCREEN_PITCH_UM != 0
                            || y % carrier::SCREEN_PITCH_UM != 0
                            || carrier::thermal_repair::mixed::screen_pitches(
                                Pt(x, y),
                                self.layers,
                                carrier::SCREEN_PITCH_UM,
                            )
                            .len()
                                < 2);
                    let delta = i64::from(x - aim[0]).pow(2) + i64::from(y - aim[1]).pow(2);
                    let rank = (small, few, delta, [x, y]);
                    if best.is_none_or(|b| rank < b) {
                        best = Some(rank);
                    }
                }
            }
            if let Some((_, _, _, size)) = best {
                result.push(size);
            }
            if result.len() >= r.count {
                break;
            }
        }
        result
    }
}

pub(in crate::hdi) fn plan(q: &Value, common: Option<&Value>) -> Res<Plan> {
    let r = Range::read(q)?;
    let needs = Demand::estimate(q, common, &r)?;
    let sizes = needs.proposals(&r);
    require(!sizes.is_empty(), "E_SIZING no admissible dimensions")?;
    let mut record = json!({"schema":"OutlineSearch/1","policy":if r.bounded{"bounded"}else{"free"},
        "min_um":r.lo,"max_um":r.hi,"requested_trials":r.count,"candidates_um":sizes,
        "basis":needs.basis,"target_area_um2":needs.area,
        "selection":"Eligible candidates in best thermal band (at least 10%, 5%, below 5% reserve, unknown). Within 10% of minimum area prefer fewer vias, then shorter tracks, smaller area and earlier index. No optimality or vendor quote."});
    if r.compact {
        record["compact"] = json!(true);
    }
    Ok(Plan { sizes, record })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn virtual_probe_cannot_mask_an_incompatible_assembly() {
        let req: Value = serde_json::from_str(include_str!(
            "../../../examples/composition/layout/control-swd.json"
        ))
        .unwrap();
        let mut q = req["brief"].clone();
        q["stage"] = json!("compile");
        let original = plan(&q, None).unwrap();
        q["sizing"] = json!({"min_mm":[112,68]});
        let bounded = plan(&q, None).unwrap();
        assert_eq!(original.record["basis"], bounded.record["basis"]);
        assert!(
            bounded
                .sizes
                .iter()
                .all(|s| s[0] >= 112000 && s[1] >= 68000)
        );
        for name in ["sizing", "laminate_entry", "copper_um"] {
            q.as_object_mut().unwrap().remove(name);
        }
        let err = plan(&q, None).err().unwrap();
        assert!(
            err.contains("E_LAYOUT") && err.contains("1600") && err.contains("laminate"),
            "{err}"
        );
        q["sizing"] = json!({"max_mm":[145,145]});
        assert_eq!(err, plan(&q, None).err().unwrap());
    }

    #[test]
    fn exact_fractional_bounds_and_no_implicit_constraint() {
        let q = json!({"sizing":{"min_mm":[58.125,31.125],"max_mm":[58.125,33.125],"trials":8}});
        let r = Range::read(&q).unwrap();
        let needs = Demand {
            area: 1_700_000_000,
            span: [58000, 0],
            layers: 2,
            mixed: false,
            basis: Value::Null,
        };
        let sizes = needs.proposals(&r);
        assert!((2..=8).contains(&sizes.len()));
        assert!(
            sizes
                .iter()
                .all(|&[x, y]| x == 58125 && (31125..=33125).contains(&y))
        );
        assert_eq!(sizes, needs.proposals(&r));
        assert_eq!(sizes.len(), sizes.iter().collect::<Set<_>>().len());
        assert!(requested(&json!({})));
        assert!(!requested(&json!({"size_mm":[14,15]})));
        for options in [
            json!({"min_mm":[66,39],"max_mm":[65,90]}),
            json!({"width":4}),
            json!({"min_mm":[12.0015,55]}),
            json!({"trials":0}),
            json!({"trials":9}),
            json!({"trials":null}),
            Value::Null,
        ] {
            assert!(Range::read(&json!({"sizing":options})).is_err());
        }
        assert!(Range::read(&json!({"size_mm":[24,18],"sizing":{}})).is_err());
    }

    #[test]
    fn timeout_keeps_failed_attempts_and_never_promotes_a_partial_result() {
        let plan = Plan {
            record: json!({}),
            sizes: vec![[60000, 38000], [62000, 36000]],
        };
        let failed = explore(plan, Some(Instant::now()), true, |_| {
            panic!("trial after deadline")
        })
        .unwrap();
        assert_eq!(failed["status"], "time_budget");
        assert!(failed["sizing"]["selected"].is_null());
        assert_eq!(failed["ok"], false);
    }
}
