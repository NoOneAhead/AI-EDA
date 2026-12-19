//! Grow an exchange along occupied launch sites. Each member inherits a
//! real pad-to-hole diagonal. A chain ends at a removable face extension
//! or an interior supply transition; neither end may steal a fixed pin.
use super::*;
use crate::hdi::eco::local::paths;
mod channel;
mod feed;
mod fold;

#[derive(Clone, Copy)]
enum End {
    Fold(Move),
    Feed(usize),
}

#[derive(Clone)]
struct Chain {
    row: Vec<Move>,
    end: End,
}

pub(super) struct Plan([Chain; 2]);

fn candidates(fix: &Repair, runs: &[Run], pin: &Pin) -> Vec<Chain> {
    let Repair { b, g, h, .. } = *fix;
    let exits = launches(b, runs, g, pin, h);
    let folded = short_moves(b, runs, g, h);
    let mut next = vec![];
    for &site in exits.keys() {
        if straight(site, pin.at, h) {
            next.push((site, Vec::<Move>::new()));
        }
    }
    let mut out = vec![];
    while let Some((from, row)) = next.pop() {
        let (index, pin) = exits[&from];
        if row.iter().any(|mv| mv.index == index) {
            continue;
        }
        for d in [Pt(h, 0), Pt(-h, 0), Pt(0, h), Pt(0, -h)] {
            let to = from.plus(scaled(d, 2));
            if !straight(to, b.pins[pin].at, h) || row.iter().any(|mv| mv.from == to) {
                continue;
            }
            let mut path = row.clone();
            path.push(Move {
                index,
                pin,
                from,
                to,
            });
            if exits.contains_key(&to) {
                if path.len() < 4 {
                    next.push((to, path));
                }
                continue;
            }
            for &mv in &folded {
                if mv.from == to && !path.iter().any(|m| m.index == mv.index) {
                    out.push(Chain {
                        row: path.clone(),
                        end: End::Fold(mv),
                    });
                }
            }
            for (j, r) in runs.iter().enumerate() {
                if !g.required.contains(&r.net)
                    || g.planes.contains(&r.net)
                    || !simple(b, r)
                    || !hole(r, to)
                {
                    continue;
                }
                let legs = touches(r, to);
                if legs.len() == 2
                    && legs[0].2 != legs[1].2
                    && legs.iter().all(|s| s.2 != b.pins[pin].l)
                {
                    out.push(Chain {
                        row: path.clone(),
                        end: End::Feed(j),
                    });
                }
            }
        }
    }
    out.sort_by_key(|c| c.row.len());
    out
}

impl Chain {
    fn indices(&self) -> impl Iterator<Item = usize> + '_ {
        self.row.iter().map(|e| e.index).chain([match self.end {
            End::Fold(mv) => mv.index,
            End::Feed(i) => i,
        }])
    }
    fn site(&self) -> Pt {
        self.row[0].from
    }
}

pub(super) fn options(fix: &Repair, runs: &[Run]) -> Vec<Choice> {
    let [a, z] = fix.pins;
    if a.at >= z.at {
        return vec![];
    }
    let left = candidates(fix, runs, a);
    let right = candidates(fix, runs, z);
    let mut options = vec![];
    for first in &left {
        for second in &right {
            if first.indices().any(|i| second.indices().any(|j| i == j)) {
                continue;
            }
            options.push(Choice::Cascade(Plan([first.clone(), second.clone()])));
        }
    }
    options
}

fn lay(w: &World, m: &mut Meter, k: &str, gap: Gap, limit: usize, fine: bool) -> Res<Run> {
    let Gap { a, z, layer: l, .. } = gap;
    require(allowed(w.b, m, l), "excluded bridge layer")?;
    let grid = if fine {
        cluster::Grid::Aperture(limit)
    } else {
        cluster::Grid::Exterior(limit)
    };
    cluster::search_grid(w, k, [a, z], &[l], m, Some((l, l)), Some(grid))
        .ok_or_else(|| format!("no clearance for {k} on L{l}"))
}

fn simple_leg(w: &mut World, m: &mut Meter, r: &mut Run, gap: Gap) -> Res<()> {
    let Gap { a, z, layer: l, .. } = gap;
    require(allowed(w.b, m, l), "excluded leg")?;
    for lines in paths(a, z, l) {
        charge(m, &r.net)?;
        if lines
            .iter()
            .all(|&(p, q, l)| w.clear(&r.net, Shape::stroke(p, q, w.b.d.line), l))
        {
            let repair = Run {
                net: r.net.clone(),
                lines,
                ..Default::default()
            };
            w.insert(&repair)?;
            r.lines.extend(repair.lines);
            return Ok(());
        }
    }
    Err(format!("no local join on {}", r.net))
}

fn extend(r: &mut Run, gap: &mut Gap) -> Res<()> {
    require(!hole(r, gap.z), "cannot bypass a via")?;
    let (j, p, _) = edge(r, gap.z, Some(gap.layer)).ok_or("branched leg")?;
    r.lines.remove(j);
    gap.z = p;
    Ok(())
}

// Leave the far copper intact as soon as the cut clears all vacated
// sites. Keep one shoulder available for the shared exit lane.
fn shift(fix: &Repair, m: &mut Meter, runs: &mut [Run], chain: &Chain) -> Res<Vec<Gap>> {
    let mut gaps = vec![];
    let mut moves = chain.row.clone();
    if let End::Fold(mv) = chain.end {
        moves.push(mv);
    }
    for &mv in &moves {
        let index = mv.index;
        charge(m, &runs[index].net)?;
        let mut gap = relocate(fix.b, runs, mv, false)?;
        require(allowed(fix.b, m, gap.layer), "excluded trunk")?;
        while !hole(&runs[index], gap.z)
            && moves.iter().any(|e| {
                e.from.d2(gap.z) < i64::from(fix.h).pow(2)
                    || e.to.d2(gap.z) < i64::from(fix.h).pow(2)
            })
        {
            extend(&mut runs[index], &mut gap)?;
        }
        gaps.push(gap);
    }
    Ok(gaps)
}

impl Plan {
    pub(super) fn apply(
        &self,
        fix: &Repair,
        m: &mut Meter,
        runs: &mut Vec<Run>,
        info: &mut Value,
    ) -> Res<Vec<String>> {
        let b = fix.b;
        let k = &fix.pins[0].net;
        charge(m, k)?;
        let [a, z] = self.0.each_ref().map(Chain::site);
        let mut gaps = vec![];
        let mut transitions = vec![];
        let mut signal = Run {
            net: k.clone(),
            ..Default::default()
        };
        let mut turns = self.0.iter().zip(fix.pins).collect::<Vec<_>>();
        turns.sort_by_key(|(c, _)| matches!(c.end, End::Feed(_)));
        let mut sides = vec![];
        for (chain, p) in turns {
            let mut trace = json!({"launch":chain.site(),"pin":p.id,"members":chain.indices().map(|i|&runs[i].net).collect::<Vec<_>>()});
            let tips = shift(fix, m, runs, chain)?;
            signal.vias.push(b.via(chain.site(), None));
            signal.lines.push((p.at, chain.site(), p.l));
            runs.push(signal.clone());
            let result = match chain.end {
                End::Fold(mv) => fold::close(fix, m, runs, mv, tips, &mut trace),
                End::Feed(i) => {
                    feed::close(fix, m, runs, chain, i, tips, &mut trace).map(|(g, t)| {
                        transitions.push(t);
                        gaps.push((g, chain.site()));
                    })
                }
            };
            runs.pop();
            sides.push(trace);
            info["sides"] = json!(sides);
            result?;
        }
        runs.push(signal);
        channel::open(fix, m, runs, [a, z], &gaps, &transitions, info)?;
        b.flight_length(runs.last().ok_or("absent signal")?)?;
        b.verify(runs)
    }
}
