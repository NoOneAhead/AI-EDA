//! Derive the narrow end sections directly from the aperture and trace cap.
use super::*;
use std::cmp::Reverse;

#[derive(Clone, Serialize)]
pub(super) struct Arm {
    pub run: usize,
    pub index: usize,
    pub points: [Pt; 4],
    contacts: [String; 2],
    pub source: String,
    support: usize,
    pub old_um: i32,
    pub width_um: i32,
}

pub(super) fn length(a: Pt, b: Pt) -> i32 {
    (a.0 - b.0).abs() + (a.1 - b.1).abs()
}

fn guard_length(mask: i32, shift: i32, old: i32, wide: i32) -> i32 {
    let d = (wide / 2).pow(2) - (old / 2).pow(2);
    mask / 2 + shift + (d - 1).isqrt() + 2
}

pub(super) fn shape(
    a: Pt,
    z: Pt,
    mask: [Pt; 2],
    shift: i32,
    old: i32,
    wide: i32,
) -> Option<[Pt; 4]> {
    if wide <= old || (a.0 == z.0) == (a.1 == z.1) {
        return None;
    }
    let signed = Pt((z.0 - a.0).signum(), (z.1 - a.1).signum());
    let [first, last] =
        mask.map(|sz| guard_length(if signed.0 != 0 { sz.0 } else { sz.1 }, shift, old, wide));
    if first + last + 2 > length(a, z) {
        return None;
    }
    let shift = |d| Pt(d * signed.0, d * signed.1);
    Some([a, a.plus(shift(first)), z.minus(shift(last)), z])
}

fn plain(p: &Pin) -> Option<Pt> {
    let m = p.land.as_ref()?;
    (p.l == 1
        && m.rect
        && m.extra_copper_um.is_empty()
        && m.paste_windows_um.is_empty()
        && m.paste_offsets.is_none()
        && m.pth_um.is_none()
        && m.vip_um.is_empty())
    .then_some(m.mask)
}

fn locate(r: &Run, a: Pt, z: Pt) -> Option<(usize, bool)> {
    let mut hits = r.lines.iter().enumerate().filter_map(|(i, &(p, q, l))| {
        (l == 1 && ((a == p && z == q) || (a == q && z == p))).then_some((i, p == z))
    });
    let first = hits.next()?;
    hits.next().is_none().then_some(first)
}

fn axis(
    job: &Job<'_>,
    runs: &[Run],
    world: &World<'_>,
    pins: [&Pin; 2],
    mode: Mode,
) -> Result<Arm, &'static str> {
    let [a, z] = pins;
    let b = job.b;
    let n = &a.net;
    let source = pins
        .into_iter()
        .filter(|p| job.votes.contains_key(&p.id))
        .min_by_key(|p| (Reverse(job.votes[&p.id]), &p.id))
        .ok_or("cold")?;
    if n == &b.d.ground
        || !b.d.rules.width_um.contains_key(n)
        || !b.d.planes.values().any(|v| v == n)
        || b.d.pairs.iter().any(|(u, v, _)| n == u || n == v)
        || b.d.coupled.iter().any(|v| v.nets.contains(n))
    {
        return Err("unsupported_supply");
    }
    if b.d.locked.contains(n) || pins.iter().any(|p| job.fixed.contains(p.id.as_str())) {
        return Err("fixed");
    }
    let run = runs
        .iter()
        .position(|r| &r.net == n)
        .ok_or("missing_route")?;
    let r = &runs[run];
    let old = b.width(n);
    let wide = job.policy.width_um;
    let masks = [
        plain(a).ok_or("unsupported_land")?,
        plain(z).ok_or("unsupported_land")?,
    ];
    let mut points =
        shape(a.at, z.at, masks, job.policy.mask_shift_um, old, wide).ok_or("no_collar")?;
    let [u, p, q, v] = points;
    let (index, reverse) = if mode == Mode::Side {
        for (x, y) in [(u, p), (q, v)] {
            let (i, _) = locate(r, x, y).ok_or("missing_collar")?;
            if b.trace_width(r, i) != old {
                return Err("collar_width");
            }
        }
        let (i, rev) = locate(r, p, q).ok_or("missing_spine")?;
        if b.trace_width(r, i) != wide {
            return Err("spine_width");
        }
        (i, rev)
    } else {
        let (i, rev) = locate(r, u, v).ok_or("not_direct")?;
        if b.trace_width(r, i) != old {
            return Err("original_width");
        }
        (i, rev)
    };
    let core = Shape::stroke(p, q, wide);
    for site in world.marks.iter().filter(|m| m.l == 1 && m.mask.is_some()) {
        if site
            .pin
            .is_some_and(|i| b.pins[i].id == a.id || b.pins[i].id == z.id)
        {
            continue;
        }
        if core.touches(super::envelope(
            site.mask.unwrap(),
            job.policy.mask_shift_um,
        )) {
            return Err("adjacent_mask");
        }
    }
    let mut contacts = [a.id.clone(), z.id.clone()];
    if reverse {
        points.reverse();
        contacts.reverse()
    }
    Ok(Arm {
        run,
        index,
        points,
        contacts,
        source: source.id.clone(),
        support: job.votes[&source.id],
        old_um: old,
        width_um: wide,
    })
}

pub(super) fn find(job: &Job<'_>, mode: Mode, search: &mut Search) -> Res<Vec<Arm>> {
    let mut arms = vec![];
    let world = route::replay(job.b, job.initial)?;
    let pins: Map<_, _> = job.b.pins.iter().map(|p| (p.id.as_str(), p)).collect();
    for (cap, lead, _, _) in job.links {
        let ends = [
            *pins.get(cap.as_str()).ok_or("E_BRANCH capacitor")?,
            *pins.get(lead.as_str()).ok_or("E_BRANCH lead")?,
        ];
        match axis(job, job.initial, &world, ends, mode) {
            Ok(a) => arms.push(a),
            Err(reason) => search.reject(reason),
        }
    }
    rank(&mut arms);
    search.eligible = arms.len();
    if arms.len() > job.limit.arms {
        search.truncated = true;
        arms.truncate(job.limit.arms)
    }
    Ok(arms)
}

pub(super) fn rank(arms: &mut [Arm]) {
    arms.sort_by_key(|a| {
        (
            Reverse(a.support),
            Reverse(length(a.points[1], a.points[2])),
            a.run,
            a.index,
        )
    });
}

pub(super) fn form(runs: &mut [Run], arms: &mut [Arm]) {
    // Canonical original-index order preserves the identities of pre-existing turns.
    arms.sort_by_key(|a| (a.run, a.index));
    for arm in arms {
        let r = &mut runs[arm.run];
        let [u, p, q, v] = arm.points;
        r.lines[arm.index] = (u, p, 1);
        r.width_um.insert(arm.index, arm.old_um);
        arm.index = r.lines.len();
        r.width_um.insert(arm.index, arm.width_um);
        r.lines.push((p, q, 1));
        r.width_um.insert(r.lines.len(), arm.old_um);
        r.lines.push((q, v, 1));
    }
}
