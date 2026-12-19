//! Free a two-layer transition by sliding to another interstitial site.
//! Process masks and clearances are tested before routing the new legs.
use super::*;

fn peel(r: &mut Run, at: Pt, pitch: i32) -> Res<[Gap; 2]> {
    let mut endpoints = vec![];
    let mut bound = 0;
    for (_, _, layer) in touches(r, at) {
        let mut gap = Gap {
            index: 0,
            a: at,
            z: at,
            layer,
        };
        while let Some((j, q, _)) = edge(r, gap.z, Some(layer)) {
            r.lines.remove(j);
            bound += 1;
            gap.z = q;
            if hole(r, q) || q.taxicab(at) >= 6 * pitch {
                break;
            }
        }
        require(gap.z != at, "branched supply endpoint")?;
        endpoints.push(gap);
    }
    require(
        bound > 1 && endpoints.len() == 2 && endpoints[0].layer != endpoints[1].layer,
        "complex transition",
    )?;
    Ok([endpoints[0], endpoints[1]])
}

// Reuse nearby face copper before attempting a detour to a barrel.
// A grid path to the nearest tip may itself worsen the lead length.
fn reconnect(world: &mut World, m: &mut Meter, r: &mut Run) -> Res<()> {
    let b = world.b;
    for i in orphans(b, r) {
        let p = &b.pins[i];
        require(allowed(b, m, p.l), "excluded plane layer")?;
        let mut tips = face_tips(b, r, p.l);
        tips.sort_unstable_by_key(|&z| (p.at.d2(z), z));
        tips.dedup();
        for z in tips.into_iter().take(6) {
            let leg = Gap {
                index: 0,
                a: p.at,
                z,
                layer: p.l,
            };
            if simple_leg(world, m, r, leg).is_ok() {
                break;
            }
        }
    }
    cover(world, m, r)
}

fn shield(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    idx: usize,
    at: Pt,
    log: &mut Value,
) -> Res<()> {
    let b = fix.b;
    let v = b.via(at, None);
    let mut patches = vec![];
    for i in 0..runs.len() {
        if i == idx {
            continue;
        }
        let r = &runs[i];
        let k = &r.net;
        let gap = b.spacing(k).max(b.spacing(&runs[idx].net));
        let Some((j, &(x, y, l))) = r.lines.iter().enumerate().find(|(_, e)| {
            Shape::stroke(e.0, e.1, b.d.line).too_close(Shape::circle(at, v.pad(e.2)), gap)
        }) else {
            continue;
        };
        require(allowed(b, m, l), "blocked via layer")?;
        if fix.g.planes.contains(k) && simple(b, r) {
            let site = Run {
                net: runs[idx].net.clone(),
                vias: vec![v.clone()],
                ..Default::default()
            };
            charge(m, k)?;
            let cut = clip_plane(b, r, &site);
            require(
                cut.vias == r.vias
                    && !orphans(b, &cut).is_empty()
                    && r.lines
                        .iter()
                        .all(|e| allowed(b, m, e.2) || cut.lines.contains(e)),
                "plane via or trunk",
            )?;
            patches.push((i, std::mem::replace(&mut runs[i], cut)));
        } else if delay::tunable(b, fix.g, r) && axial(y.minus(x)) {
            let n = direction(y.minus(x)).rotate(90);
            let mut jogs = [-fix.h, fix.h].map(|delta| scaled(n, dot(at.minus(x), n) + delta));
            jogs.sort_by_key(|d| d.taxicab(Pt(0, 0)));
            let mut chosen = None;
            for d in jogs {
                charge(m, k)?;
                if let Some(next) = shove::slide(r, j, d)
                    && delay::same(b, r, &next)
                {
                    let mut view = runs.to_vec();
                    view[i] = next.clone();
                    if replay(b, &view).is_ok() {
                        chosen = Some((next, d));
                        break;
                    }
                }
            }
            let (new, d) = chosen.ok_or("blocked matched shoulder")?;
            log["slide"] = json!([r.net, j, d]);
            runs[i] = new;
        } else {
            return Err("fixed copper near supply".into());
        }
    }
    let mut world = replay(b, runs)?;
    for (i, old) in patches {
        let r = &mut runs[i];
        reconnect(&mut world, m, r)?;
        exchange::check(b, m, &old, r)?;
        log["plane"] = json!(r.net);
    }
    Ok(())
}

// Record the exact replaceable segment interval. A later timing move
// can obstruct one of the two leads after the site has been chosen.
pub(super) struct Transition {
    original: Run,
    index: usize,
    sides: [(Gap, std::ops::Range<usize>); 2],
}

fn link(world: &mut World, m: &mut Meter, r: &mut Run, leg: Gap) -> Res<()> {
    if simple_leg(world, m, r, leg).is_err() {
        let limit = m
            .left(&r.net)
            .saturating_sub(2 * world.b.nets[&r.net].len());
        let segment = lay(
            world,
            m,
            &r.net,
            Gap {
                a: leg.z,
                z: leg.a,
                ..leg
            },
            limit,
            false,
        )?;
        world.insert(&segment)?;
        r.lines.extend(segment.lines);
    }
    Ok(())
}

impl Transition {
    pub(super) fn clear(
        &self,
        b: &Board,
        m: &mut Meter,
        runs: &mut [Run],
        track: usize,
    ) -> Res<()> {
        if !clashes(b, &runs[track], &runs[self.index]) {
            return Ok(());
        }
        let net = runs[self.index].net.clone();
        let mut pending = vec![];
        for (leg, range) in self.sides.iter().rev() {
            let segment = Run {
                net: net.clone(),
                lines: runs[self.index]
                    .lines
                    .get(range.clone())
                    .ok_or("changed supply span")?
                    .to_vec(),
                ..Default::default()
            };
            if clashes(b, &runs[track], &segment) {
                runs[self.index].lines.drain(range.clone());
                pending.push(*leg);
            }
        }
        let mut w = replay(b, runs)?;
        let r = &mut runs[self.index];
        for leg in pending {
            link(&mut w, m, r, leg)?;
        }
        exchange::check(b, m, &self.original, r)?;
        Ok(())
    }
}

fn choose(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    index: usize,
    from: Pt,
    log: &mut Value,
) -> Res<Transition> {
    let b = fix.b;
    let k = runs[index].net.clone();
    let pitch = 2 * fix.h;
    let old = runs[index].clone();
    let mut stripped = old.clone();
    let via = old
        .vias
        .iter()
        .position(|v| v.at == from)
        .ok_or("absent transition")?;
    let [x, y] = peel(&mut stripped, from, pitch)?;
    require(
        allowed(b, m, x.layer) && allowed(b, m, y.layer),
        "excluded supply layer",
    )?;
    let base = World::new(b)?;
    let mut candidates = Set::new();
    for u in -4..=4 {
        for v in -4..=4 {
            let at = from.plus(scaled(Pt(u, v), pitch));
            if at != from {
                candidates.insert((x.z.d2(at) + y.z.d2(at), at));
            }
        }
    }
    let mut rejected = vec![];
    for (_, at) in candidates {
        if m.left(&k) == 0 {
            break;
        }
        charge(m, &k)?;
        let plug = b.via(at, None);
        if b.validate(&plug).is_err() || !base.drill(&k, &plug) {
            continue;
        }
        let mut trial = runs.to_vec();
        trial[index] = stripped.clone();
        trial[index].vias[via] = plug;
        let mut details = json!({"via":at});
        let result = (|| -> Res<_> {
            shield(fix, m, &mut trial, index, at, &mut details)?;
            let mut world = replay(b, &trial)?;
            let supply = &mut trial[index];
            let mut side = |tip: Gap| -> Res<_> {
                let leg = Gap {
                    a: at,
                    index,
                    ..tip
                };
                let start = supply.lines.len();
                link(&mut world, m, supply, leg)?;
                Ok((leg, start..supply.lines.len()))
            };
            let sides = [side(x)?, side(y)?];
            exchange::check(b, m, &old, supply)?;
            Ok(sides)
        })();
        match result {
            Ok(sides) => {
                log["transition"] = details;
                runs.clone_from_slice(&trial);
                return Ok(Transition {
                    original: old,
                    index,
                    sides,
                });
            }
            Err(reason) => rejected.push(json!([at, reason])),
        }
    }
    log["blocked"] = json!(rejected);
    Err("no equally conductive supply transition".into())
}

pub(super) fn close(
    fix: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    chain: &Chain,
    index: usize,
    mut gaps: Vec<Gap>,
    log: &mut Value,
) -> Res<(Gap, Transition)> {
    let from = chain.row.last().ok_or("empty chain")?.to;
    // The step which shares the new launch must clear its former elbow.
    let gap = &mut gaps[0];
    let r = &mut runs[gap.index];
    let mut at = gap.z;
    if !hole(r, at)
        && let Some((j, q, l)) = edge(r, at, Some(gap.layer))
    {
        let n = direction(q.minus(at));
        let keep = fix.h / 4;
        if !axial(n) && keep > 0 && q.0.abs_diff(at.0) > keep as u32 {
            at = q.minus(scaled(n, keep));
            r.lines[j] = (at, q, l);
            gap.z = at;
        }
    }
    let feed = choose(fix, m, runs, index, from, log)?;
    let mut world = replay(fix.b, runs)?;
    for &other in &gaps[1..] {
        simple_leg(&mut world, m, &mut runs[other.index], other)?;
    }
    Ok((gaps[0], feed))
}
