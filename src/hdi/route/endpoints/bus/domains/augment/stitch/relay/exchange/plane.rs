//! Move one plane into another plane's vacated barrel. Rebuild only the
//! exposed leads. Compare every terminal, even those outside the window.
use super::*;
use crate::hdi::eco::local::paths;

fn attach(w: &mut World, m: &mut Meter, r: &mut Run, root: Pt, h: i32) -> Res<()> {
    let b = w.b;
    let mut pending = orphans(b, r);
    pending.sort_by_key(|&i| (root.d2(b.pins[i].at), i));
    let mut tips: Vec<(Pt, usize)> = vec![];
    for i in pending {
        let p = &b.pins[i];
        require(allowed(b, m, p.l), "plane lead on excluded layer")?;
        let mut ends = vec![root];
        ends.extend(tips.iter().filter(|(_, l)| *l == p.l).map(|&(a, _)| a));
        ends.sort_by_key(|&at| (at.d2(p.at), at));
        let mut linked = false;
        'tip: for z in ends {
            for lines in paths(p.at, z, p.l) {
                charge(m, &r.net)?;
                if lines
                    .iter()
                    .all(|&(x, y, l)| w.clear(&r.net, Shape::stroke(x, y, b.d.line), l))
                {
                    let leg = Run {
                        net: r.net.clone(),
                        lines,
                        ..Default::default()
                    };
                    w.insert(&leg)?;
                    r.lines.extend(leg.lines);
                    tips.push((p.at, p.l));
                    linked = true;
                    break 'tip;
                }
            }
        }
        require(linked, "no plane tap")?;
    }
    // At a new interstitial site a second, already served pad may have
    // an unobstructed diagonal exit. Do not duplicate a restored lead.
    for &i in &b.nets[&r.net] {
        let p = &b.pins[i];
        if p.array
            && straight(root, p.at, h)
            && !fixed(p)
            && allowed(b, m, p.l)
            && !tips.contains(&(p.at, p.l))
        {
            charge(m, &r.net)?;
            if w.clear(&r.net, Shape::stroke(p.at, root, b.d.line), p.l) {
                let leg = Run {
                    net: r.net.clone(),
                    lines: vec![(p.at, root, p.l)],
                    ..Default::default()
                };
                w.insert(&leg)?;
                r.lines.extend(leg.lines);
            }
        }
    }
    Ok(())
}

// Invert a bend without changing either arm's length. Only a bare
// interior corner can move. Verify the whole conductor afterwards.
fn flip(r: &Run, at: Pt) -> Option<(Run, usize)> {
    let arms = touches(r, at);
    let &[(i, a, l), (j, z, k)] = arms.as_slice() else {
        return None;
    };
    if l != k || hole(r, at) || axial(a.minus(at)) == axial(z.minus(at)) {
        return None;
    }
    let corner = a.plus(z.minus(at));
    let mut next = r.clone();
    next.lines[i] = (a, corner, l);
    next.lines[j] = (corner, z, l);
    Some((next, l))
}

fn reserve(
    plan: &Repair,
    m: &mut Meter,
    runs: &mut [Run],
    index: usize,
    root: Pt,
) -> Res<Option<usize>> {
    let b = plan.b;
    let v = b.via(root, None);
    let k = &runs[index].net;
    charge(m, k)?;
    b.validate(&v)?;
    if replay(b, runs)?.drill(k, &v) {
        return Ok(None);
    }
    for (id, r) in runs.iter().enumerate() {
        if !plan.g.required.contains(&r.net) || plan.g.planes.contains(&r.net) || !simple(b, r) {
            continue;
        }
        if let Some((next, l)) = flip(r, root)
            && allowed(b, m, l)
            && l > 1
            && l < b.n()
        {
            charge(m, &r.net)?;
            let mut trial = runs.to_vec();
            trial[id] = next;
            if let Ok(w) = replay(b, &trial)
                && w.drill(k, &v)
            {
                check(b, m, r, &trial[id])?;
                runs[id] = trial.swap_remove(id);
                return Ok(Some(id));
            }
        }
    }
    Err("no legal plane site".into())
}

impl Pair {
    pub(super) fn transfer(
        &self,
        plan: &Repair,
        m: &mut Meter,
        runs: &mut [Run],
        info: &mut Value,
    ) -> Res<()> {
        let b = plan.b;
        let [i, j] = self.planes;
        let via = Run {
            net: runs[i].net.clone(),
            vias: vec![b.via(self.transit, None)],
            ..Default::default()
        };
        let mut temp = runs.to_vec();
        temp[i] = clip_plane(b, &runs[i], &runs[runs.len() - 1]);
        temp[j] = clip_plane(b, &runs[j], &via);
        for id in [i, j] {
            require(
                temp[id].vias.len() + 1 == runs[id].vias.len(),
                "extra plane hole displaced",
            )?;
            require(
                runs[id]
                    .lines
                    .iter()
                    .all(|e| allowed(b, m, e.2) || temp[id].lines.contains(e)),
                "excluded plane lead",
            )?;
        }
        temp[i].vias.extend(via.vias);
        let mut w = replay(b, &temp)?;
        attach(&mut w, m, &mut temp[i], self.transit, plan.h)?;
        let lead = check(b, m, &runs[i], &temp[i])?;
        let mut options = Set::new();
        let h = plan.h;
        for i in orphans(b, &temp[j]) {
            let p = &b.pins[i];
            if p.array {
                for x in [-h, h] {
                    for y in [-h, h] {
                        let at = p.at.plus(Pt(x, y));
                        options.insert((at.d2(self.transit), at));
                    }
                }
            }
        }
        let original = profile(b, m, &runs[j])?;
        let sites = World::new(b)?;
        let mut best = None;
        let mut tried = vec![];
        for (_, root) in options {
            let v = b.via(root, None);
            charge(m, &runs[j].net)?;
            if b.validate(&v).is_err() || !sites.drill(&runs[j].net, &v) {
                continue;
            }
            let mut next = temp.clone();
            let result = (|| -> Res<_> {
                let jog = reserve(plan, m, &mut next, j, root)?;
                next[j].vias.push(v);
                let mut world = replay(b, &next)?;
                attach(&mut world, m, &mut next[j], root, h)?;
                let score = compare(&original, &profile(b, m, &next[j])?, true)?;
                Ok((score, jog))
            })();
            match result {
                Ok((score, jog)) => {
                    tried.push(json!({"site":root,"leads_um":score}));
                    if best
                        .as_ref()
                        .is_none_or(|(a, ..): &(i64, _, _, _)| score < *a)
                    {
                        best = Some((score, root, jog, next));
                    }
                }
                Err(e) => tried.push(json!({"site":root,"issue":e})),
            }
        }
        info["sites"] = json!(tried);
        let (score, root, jog, next) = best.ok_or("no non-increasing plane leads")?;
        info["transfer"] = json!({"planes":[runs[i].net,runs[j].net],"sites":[self.ends[0],self.transit,root],"bend":jog.map(|id|&runs[id].net),"leads_um":[lead,score]});
        runs.clone_from_slice(&next);
        Ok(())
    }
}
