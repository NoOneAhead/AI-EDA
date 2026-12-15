//! Keep the parent placement and non-incident traces frozen. A changed
//! two-terminal net with an array endpoint keeps its inner escape and trunk.
use super::*;

fn retained(v: &View, eco: &Eco, gates: &[Gate]) -> Res<(Vec<Run>, Map<String, Pin>)> {
    let mut runs: Vec<Run> = parse(&v.card.design["solution"]["routes"])?;
    let mut anchors = Map::new();
    for g in gates {
        let start = &v.board.pins[v.pins[&g.pin]];
        let run = runs
            .iter_mut()
            .find(|x| x.net == g.net)
            .ok_or("E_PORT missing trace")?;
        if v.board.nets[&g.net].len() == 2 && g.active.iter().any(|p| v.board.pins[v.pins[p]].array)
        {
            let mut x = start.at;
            let mut rem = run.lines.clone();
            while !run
                .vias
                .iter()
                .any(|z| z.at == x && z.first == 1 && z.last == v.board.n())
            {
                let Some(i) = rem
                    .iter()
                    .position(|&(p, q, l)| l == start.l && (p == x || q == x))
                else {
                    break;
                };
                let (p, q, _) = rem.remove(i);
                x = if x == p { q } else { p };
            }
            if run
                .vias
                .iter()
                .any(|z| z.at == x && z.first == 1 && z.last == v.board.n())
            {
                run.lines = rem;
                let mut p = start.clone();
                p.at = x;
                p.id = format!("via_{}_{}", x.0, x.1);
                anchors.insert(g.net.clone(), p);
                continue;
            }
        }
        run.lines.clear();
        run.vias.clear();
    }
    for g in gates {
        runs.push(Run {
            net: g.external_net.clone(),
            ..Default::default()
        });
    }
    require(eco.changed.len() == gates.len(), "duplicate branch")?;
    Ok((runs, anchors))
}

// Cluster offsets are in package-local coordinates. Keep the capacitor at
// the package supply pin and the pulls facing their respective gate inputs.
fn offsets(eco: &Eco, gates: &[Gate]) -> Res<Vec<(Pt, i32)>> {
    let mut offsets = vec![];
    for p in &eco.extra {
        let (group, x, y, rot) = if let Some(i) = gates.iter().position(|g| g.gate == p.id) {
            (i / 4, 0, 0, 0)
        } else if let Some(i) = gates.iter().position(|g| g.bias == p.id) {
            let Pt(x, y) = eco
                .extra
                .iter()
                .find(|n| n.id == gates[i].gate)
                .and_then(|n| n.package.as_ref())
                .ok_or("E_PORT missing gate geometry")?
                .sites[MAP[i % 4][0] - 1]
                .3;
            (i / 4, x.signum() * 5550, y, if x < 0 { 180 } else { 0 })
        } else {
            let k =
                p.id.strip_prefix("CBUF")
                    .and_then(|a| a.parse::<usize>().ok())
                    .ok_or("E_PORT capacitor")?;
            (k - 1, 3000, 5450, 180)
        };
        offsets.push((Pt(x + group as i32 * 14600, y), rot));
    }
    Ok(offsets)
}

struct Patch<'a> {
    w: World<'a>,
    runs: Map<String, Run>,
    calls: Map<String, usize>,
    expanded: usize,
    limit: usize,
}
impl Patch<'_> {
    fn connect(&mut self, start: &Pin, end: Option<&Pin>, surface: bool) -> Res<i64> {
        let k = &start.net;
        let n = self.calls.entry(k.clone()).or_default();
        let cap = self
            .limit
            .saturating_sub(self.expanded)
            .min(self.w.b.d.budget.saturating_sub(*n));
        let mut left = cap;
        let r = carrier::fanout::path(&self.w, start, end, surface, &mut left);
        self.expanded += cap - left;
        *n += cap - left;
        let Some(r) = r else {
            return Err(format!(
                "E_ECO_PATH {} {} -> {}",
                k,
                start.id,
                end.map_or("plane", |p| p.id.as_str())
            ));
        };
        self.w.insert(&r)?;
        let len = r.length();
        let trace = self.runs.get_mut(k).ok_or("E_PORT missing net")?;
        trace.lines.extend(r.lines);
        trace.vias.extend(r.vias);
        Ok(len)
    }

    fn route(
        &mut self,
        v: &View,
        gates: &[Gate],
        anchors: &Map<String, Pin>,
        mode: usize,
    ) -> Res<Vec<i64>> {
        let b = self.w.b;
        let mut bypass = vec![];
        let find = |id: &str| {
            b.pins
                .iter()
                .find(|p| p.id == id)
                .ok_or("E_PORT physical terminal")
        };
        let old = |p: &Pin| v.pins.contains_key(&p.id);
        let mut paired = Set::new();
        for (i, q) in gates.chunks(4).enumerate() {
            let c = find(&format!("CBUF{}.1", i + 1))?;
            let u = find(&format!("{}.14", q[0].gate))?;
            let len = self.connect(c, Some(u), true)?;
            require(len <= 5000, "bypass detour")?;
            bypass.push(len);
            paired.insert(&c.id);
        }
        let mut rail = vec![];
        for k in [&b.d.ground, &v.voltage_net] {
            let mut terminals = b.nets[k].iter().map(|&i| &b.pins[i]).collect::<Vec<_>>();
            let mut added = terminals
                .iter()
                .copied()
                .filter(|p| !old(p) && !paired.contains(&p.id))
                .collect::<Vec<_>>();
            terminals.retain(|p| old(p));
            if b.d.planes.values().any(|n| n == k) {
                for p in added {
                    self.connect(p, None, false)?;
                }
            } else {
                while !added.is_empty() {
                    let mut best = None;
                    for (i, &a) in added.iter().enumerate() {
                        for (j, &z) in terminals.iter().enumerate() {
                            let rank = (a.at.d2(z.at), i, j);
                            if best.is_none_or(|r| rank < r) {
                                best = Some(rank)
                            }
                        }
                    }
                    let (_, i, j) = best.ok_or("E_PORT unpowered")?;
                    let a = added.remove(i);
                    rail.push((a, terminals[j]));
                    terminals.push(a);
                }
            }
        }
        let mut requests = vec![];
        for g in gates {
            for k in [&g.net, &g.external_net] {
                let mut targets = if let Some(a) = anchors.get(k) {
                    vec![a]
                } else {
                    b.nets[k]
                        .iter()
                        .map(|&i| &b.pins[i])
                        .filter(|p| !p.id.starts_with(&format!("{}.", g.gate)))
                        .collect()
                };
                let slot = MAP[g.index - 1][if *k == g.net { 2 } else { 0 }];
                let mut tree = vec![find(&format!("{}.{}", g.gate, slot))?];
                while !targets.is_empty() {
                    let mut best = None;
                    for (i, a) in targets.iter().enumerate() {
                        for (j, z) in tree.iter().enumerate() {
                            let rank = (a.at.d2(z.at), i, j);
                            if best.is_none_or(|r| rank < r) {
                                best = Some(rank)
                            }
                        }
                    }
                    let (_, i, j) = best.ok_or("E_PORT tree")?;
                    let a = targets.remove(i);
                    requests.push((tree[j], a));
                    tree.push(a);
                }
            }
        }
        if mode.is_multiple_of(2) {
            requests.extend(rail)
        } else {
            rail.extend(requests);
            requests = rail
        }
        if mode.is_multiple_of(3) {
            requests.sort_by_key(|(a, z)| a.at.d2(z.at));
        }
        if mode % 3 == 1 {
            requests.reverse()
        }
        for (a, z) in requests {
            self.connect(a, Some(z), false)?;
        }
        Ok(bypass)
    }
}

pub(super) fn apply(v: &View, eco: &Eco, gates: &[Gate], lib: &Value, detail: bool) -> V {
    let (runs, anchors) = retained(v, eco, gates)?;
    let offsets = offsets(eco, gates)?;
    let d = &eco.board;
    let step = (d.grid * 8).clamp(800, 1500);
    let mut targets = vec![];
    for g in gates {
        targets.push(v.board.pins[v.pins[&g.pin]].at);
        for t in &g.active {
            targets.push(v.board.pins[v.pins[t]].at);
        }
    }
    let mut order = vec![];
    for x in (4000..d.size.0 - 4000).step_by(step as usize) {
        for y in (4000..d.size.1 - 4000).step_by(step as usize) {
            let p = Pt(x, y);
            let score = targets.iter().map(|&z| p.taxicab(z) as i64).sum::<i64>();
            order.push((score, p));
        }
    }
    order.sort();
    let mut searched = 0usize;
    let mut trials = vec![];
    let mut expanded = 0;
    let mut rejected = Map::new();
    let mut checked = 0;
    let mut best = None;
    let mut first = None;
    let mut min = usize::MAX;
    let world = route::replay(
        &v.board,
        &parse::<Vec<Run>>(&v.card.design["solution"]["routes"])?,
    )?;
    'outer: for (_, center) in order.into_iter().take(8000) {
        for rot in [0, 90, 180, 270] {
            searched += 1;
            let mut ok = true;
            let mut add = eco.extra.clone();
            for (p, &(delta, dr)) in add.iter_mut().zip(&offsets) {
                p.at = center.plus(delta.rotate(rot));
                p.rot = (rot + dr) % 360;
                let (body, pins) = p.map(lib, v.board.n(), true)?;
                if !body.inside(d.size, 300)
                    || v.board
                        .bodies
                        .iter()
                        .any(|&(s, l)| l == 1 && s.touches(body))
                    || pins.iter().any(|a| !world.clear(&a.net, a.shape(), a.l))
                {
                    ok = false;
                    break;
                }
            }
            if !ok {
                continue;
            }
            if checked >= 128 {
                break 'outer;
            }
            checked += 1;
            let mut deck = d.clone();
            deck.parts.extend(add);
            let b = match Board::compile(deck, lib) {
                Ok(b) => b,
                Err(e) => {
                    *rejected.entry(e).or_insert(0) += 1;
                    continue;
                }
            };
            let w = match route::replay(&b, &runs) {
                Ok(w) => w,
                Err(e) => {
                    *rejected.entry(e).or_insert(0) += 1;
                    continue;
                }
            };
            let mut patch = Patch {
                w,
                expanded: 0,
                limit: (800000usize - expanded).min(160000),
                calls: Map::new(),
                runs: runs.iter().map(|r| (r.net.clone(), r.clone())).collect(),
            };
            let result = patch.route(v, gates, &anchors, trials.len());
            expanded += patch.expanded;
            let traces = patch.runs.into_values().collect::<Vec<_>>();
            let open = b.verify(&traces)?;
            let valid = result.is_ok() && open.is_empty();
            let mut row = json!({"center_um":center,"rotation":rot,"expanded":patch.expanded,"open":open,"key":b.key});
            match result {
                Ok(r) => row["bypass_um"] = json!(r),
                Err(e) => row["failure"] = json!(e),
            }
            trials.push(row);
            if valid || open.len() < min {
                min = open.len();
                first = Some(trials.len() - 1);
                let schematic = eco.schematic(&b)?;
                best = Some(
                    json!({"key":b.key,"schematic":schematic,"solution":{"board":b.d,"routes":traces,"ok":valid,"open":open},
                   "ok":false,"status":"logic_receiver_requires_review","qualified":false,"measured":false}),
                );
            }
            if valid || trials.len() >= 12 || expanded >= 800000 {
                break 'outer;
            }
        }
    }
    let mut answer = json!({"geometry_ok":best.as_ref().is_some_and(|x|x["solution"]["ok"]==true),"positions":searched,"layout_checks":checked,"route_expansion_cap":800000,
      "expanded":expanded,"selected":first,"trials":trials,"rejected":rejected,"retained_array_trunks":anchors.len()});
    if detail {
        answer["design"] = json!(best);
    }
    Ok(answer)
}
