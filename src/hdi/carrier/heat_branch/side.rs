//! Try existing same-net barrels first, then paired perpendicular grid offsets.
use super::*;

pub(super) fn midpoint(p: Pt, q: Pt) -> Pt {
    Pt((p.0 + q.0).div_euclid(2), (p.1 + q.1).div_euclid(2))
}

pub(super) fn offset(p: Pt, q: Pt, d: i32) -> Pt {
    let c = midpoint(p, q);
    if p.0 == q.0 {
        c.plus(Pt(d, 0))
    } else {
        c.plus(Pt(0, d))
    }
}

fn choices(job: &Job<'_>, r: &Run, a: &neck::Arm, search: &mut Search) -> Vec<(Pt, bool)> {
    let [u, p, q, v] = a.points;
    let center = midpoint(p, q);
    let grid = job.b.d.grid;
    let span = (neck::length(u, v) + grid - 1) / grid;
    let steps = span.min(job.limit.steps as i32);
    if steps < span {
        search.truncated = true
    }
    let mut out = Vec::new();
    for via in &r.vias {
        let at = via.at;
        let coaxial = if p.0 == q.0 {
            at.1 == center.1
        } else {
            at.0 == center.0
        };
        if coaxial
            && via.drill == Drill::Through
            && at != center
            && neck::length(at, center) <= steps * grid
        {
            out.push((at, true));
        }
    }
    out.sort_by_key(|&(at, _)| (neck::length(at, center), at));
    for i in 1..=steps {
        for d in [-grid * i, grid * i] {
            let at = offset(p, q, d);
            if !r.vias.iter().any(|v| v.at == at) {
                out.push((at, false))
            }
        }
    }
    out
}

fn clear(
    job: &Job<'_>,
    w: &World<'_>,
    a: &neck::Arm,
    end: Pt,
    reused: bool,
) -> Result<(), &'static str> {
    let [_, p, q, _] = a.points;
    let b = job.b;
    let stem = Shape::stroke(midpoint(p, q), end, a.old_um);
    let via = b.via(end, None);
    let ring = Shape::circle(end, via.land);
    let gap = b.d.gap.max(b.spacing(&job.initial[a.run].net));
    for m in &w.marks {
        if m.l == 1 && m.pin.is_some() && stem.too_close(m.s, gap) {
            return Err("side_pad_or_slot");
        }
        let Some(mask) = m.mask else { continue };
        if ![1, b.n()].contains(&m.l) {
            continue;
        }
        if ring.too_close(mask, job.policy.via_mask_um) {
            return Err("via_window");
        }
        if m.l == 1 && stem.touches(super::envelope(mask, job.policy.mask_shift_um)) {
            return Err("changed_mask");
        }
    }
    if !reused
        && w.holes
            .iter()
            .any(|(_, other)| ring.too_close(Shape::circle(other.at, other.land), gap))
    {
        return Err("drill_separation");
    }
    Ok(())
}

pub(super) fn extend(r: &mut Run, a: &neck::Arm, end: Pt, new_hole: Option<Via>) {
    let [_, p, q, _] = a.points;
    let center = midpoint(p, q);
    r.lines[a.index] = (p, center, 1);
    r.width_um.insert(r.lines.len(), a.width_um);
    r.lines.push((center, q, 1));
    r.width_um.insert(r.lines.len(), a.old_um);
    r.lines.push((center, end, 1));
    if let Some(v) = new_hole {
        r.vias.push(v)
    }
}

pub(super) fn propose(
    job: &Job<'_>,
    runs: &[Run],
    arms: &[neck::Arm],
    search: &mut Search,
) -> Res<Option<Proposal>> {
    if job.b.d.through_um.is_none() || job.b.proc.buildup != 0 {
        search.reject("missing_mechanical_stack");
        return Ok(None);
    }
    // An invalid intermediate belongs to the proposed collar, even when the
    // original routes were valid. Keep the original as the only return value.
    let w = match route::replay(job.b, runs) {
        Ok(w) => w,
        Err(reason) => {
            search.reject("collar_replay");
            search.examined += 1;
            search.checked += 1;
            search
                .rejected
                .push(json!({"stage":"collar","reason":reason,"spines":arms}));
            return Ok(None);
        }
    };
    for a in arms {
        let r = &runs[a.run];
        let center = midpoint(a.points[1], a.points[2]);
        for (end, reused) in choices(job, r, a, search) {
            if search.checked >= job.limit.checks {
                search.truncated = true;
                return Ok(None);
            }
            search.examined += 1;
            if let Err(why) = clear(job, &w, a, end, reused) {
                search.reject(why);
                continue;
            }
            let mut next = runs.to_vec();
            extend(
                &mut next[a.run],
                a,
                end,
                (!reused).then(|| job.b.via(end, None)),
            );
            let action = json!({"source":a.source,"net":r.net,"center":center,"end":end,
                "distance_um":neck::length(center,end),"reused":reused,"width_um":a.old_um,"index":a.index,
                "spines":arms});
            if let Some(verified) = search.review(job, next, action) {
                return Ok(Some(verified));
            }
        }
    }
    Ok(None)
}
