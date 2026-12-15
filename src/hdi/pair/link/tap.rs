//! Alternating supplementary contacts in the same row cannot both take
//! straight taps: one bypass stays on the launch face, one crosses underneath.
use super::*;

fn add(r: &mut Run, points: &[Pt], l: usize) {
    for w in points.windows(2) {
        if w[0] != w[1] {
            r.lines.push((w[0], w[1], l))
        }
    }
}
pub(super) fn bridge(
    b: &Board,
    c: &Pair,
    path: &Ribbon,
    runs: &mut [Run; 2],
    base: &mut [Run],
) -> Res<Set<usize>> {
    let mut assigned = Set::new();
    if c.max_stub_um.is_none() {
        return Ok(assigned);
    }
    for (side, [p, n]) in c.ends(b)?.iter().enumerate() {
        let d = p.at.minus(n.at);
        let normal = Pt(d.0.signum(), d.1.signum());
        let away = if side == 0 {
            times(path.u, -1)
        } else if !path.quarter {
            path.u
        } else {
            times(path.n, path.shift.signum())
        };
        let spacing = proj(d, normal);
        let extra = |j: usize, other: Pt| {
            b.nets[&c.nets[j]].iter().copied().find(|&i| {
                let z = &b.pins[i];
                let v = z.at.minus(other);
                !c.pins.iter().any(|e| e[j] == z.id)
                    && z.l == p.l
                    && proj(v, away) == 0
                    && proj(v, normal) == if j == 0 { -spacing } else { spacing }
            })
        };
        let (Some(a), Some(z)) = (extra(0, n.at), extra(1, p.at)) else {
            continue;
        };
        let (x, y) = (&b.pins[a], &b.pins[z]);
        let pads = [*p, *n, x, y];
        let half = |size: Pt| proj(size, away).abs() / 2;
        let pad = pads
            .iter()
            .filter_map(|v| v.land.as_ref())
            .map(|v| half(v.size))
            .max()
            .ok_or("E_PAIR pad")?;
        let mask = pads
            .iter()
            .filter_map(|v| v.land.as_ref())
            .map(|v| half(v.mask))
            .max()
            .ok_or("E_PAIR mask")?;
        let via = b.via(p.at, None);
        let lead = pad + b.d.line / 2 + b.d.gap;
        let sep =
            ((via.land + b.d.line) / 2 + b.d.gap).max((via.anti + b.d.line) / 2) + 2 * b.proc.etch;
        let fan = (sep - spacing).max(0);
        let drill = (mask + via.land / 2 + b.proc.mask_bridge).max(lead + 2 * fan) + b.d.grid / 2;
        let back = drill + sep;
        let escape = |start: Pt, offset: i32, depth: i32| {
            let tip = start.plus(times(away, lead));
            let shift = times(normal, offset);
            [
                start,
                tip,
                tip.plus(shift).plus(times(away, offset.abs())),
                start.plus(shift).plus(times(away, depth)),
            ]
        };
        let left = escape(p.at, fan, back);
        let right = escape(x.at, -fan, back);
        add(&mut runs[0], &left, p.l);
        add(&mut runs[0], &right, p.l);
        add(&mut runs[0], &[left[3], right[3]], p.l);
        let lower = escape(n.at, 0, drill);
        let upper = escape(y.at, 2 * fan, drill);
        add(&mut runs[1], &lower, p.l);
        add(&mut runs[1], &upper, p.l);
        add(&mut runs[1], &[lower[3], upper[3]], b.n() + 1 - p.l);
        for at in [lower[3], upper[3]] {
            runs[1].vias.push(b.via(at, None))
        }
        let mid = lower[3].plus(times(normal, spacing + fan));
        let gnd = b.via(mid.plus(times(away, 2 * sep + b.d.grid)), None);
        let ground = base
            .iter_mut()
            .find(|r| r.net == b.d.ground)
            .ok_or("E_PAIR no return")?;
        ground.vias.push(gnd);
        assigned.extend([a, z]);
    }
    Ok(assigned)
}

pub(super) fn returns(b: &Board, c: &Pair, all: &[Run], rails: [&Rail; 2]) -> Res<Vec<Value>> {
    let mut rows = vec![];
    for (j, r) in rails.iter().enumerate() {
        for v in &r.stub_vias {
            let (d, h) = all
                .iter()
                .filter(|e| e.net == b.d.ground)
                .flat_map(|e| &e.vias)
                .filter(|h| h.first <= v.first && h.last >= v.last && !h.nfp.contains(&c.reference))
                .map(|h| (h.at.d2(v.at), h))
                .min_by_key(|k| k.0)
                .ok_or("E_PAIR missing stub return")?;
            require(d <= i64::from(c.stitch).pow(2), "stub return distance")?;
            rows.push(json!({"net":c.nets[j],"at_um":v.at,"return_um":h.at,"distance_um":(d as f64).sqrt(),"depth_um":b.depth(v)}));
        }
    }
    Ok(rows)
}
