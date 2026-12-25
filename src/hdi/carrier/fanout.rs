//! Centerline-first constrained router. Use existing geometry and hole
//! checks for every proposed step, then independently verify the copper.
use super::*;
use std::{cmp::Reverse, collections::BinaryHeap};
type Key = (Pt, usize);
pub(in crate::hdi) mod joint;

fn through(p: &Pin) -> bool {
    p.land.as_ref().is_some_and(|a| a.pth_um.is_some())
}
fn tails(p: Pt, z: Pt, bottom: usize, l: usize) -> [Pt; 4] {
    let d = z.minus(p);
    let size = d.0.abs().min(d.1.abs());
    let mid = Pt(size * d.0.signum(), size * d.1.signum());
    if bottom >= 6 {
        if l % 2 == 1 {
            [Pt(z.0, p.1), Pt(p.0, z.1), z.minus(mid), p.plus(mid)]
        } else {
            [Pt(p.0, z.1), Pt(z.0, p.1), z.minus(mid), p.plus(mid)]
        }
    } else {
        [z.minus(mid), p.plus(mid), Pt(p.0, z.1), Pt(z.0, p.1)]
    }
}
fn metric(p: Pt, z: Pt) -> i32 {
    let d = z.minus(p);
    let (x, y) = (d.0.abs(), d.1.abs());
    x.max(y) + 414 * x.min(y) / 1000
}
fn unwind(b: &Board, key: &str, mut head: Key, prev: &Map<Key, (Key, i32)>, mut r: Run) -> Run {
    while let Some(&(parent, _)) = prev.get(&head) {
        if parent == head {
            break;
        }
        if parent.1 != head.1 {
            r.vias.push(b.via(head.0, None));
        } else if let Some((u, v, l)) = r.lines.last_mut()
            && *v == head.0
            && *l == head.1
            && {
                let a = v.minus(*u);
                let b = parent.0.minus(*v);
                (a.0.signum(), a.1.signum()) == (b.0.signum(), b.1.signum())
            }
        {
            *v = parent.0
        } else {
            r.lines.push((head.0, parent.0, head.1));
        }
        head = parent;
    }
    r.net = key.to_owned();
    r
}

// Targets are physical pins, or a plane via when end=None. Stopping at
// the center, including at arbitrary off-grid SMT land coordinates, keeps
// resistance extraction independent from accidental overlap of pad edges.
pub(in crate::hdi) fn path(
    w: &World,
    start: &Pin,
    end: Option<&Pin>,
    top: bool,
    left: &mut usize,
) -> Option<Run> {
    seek(w, start, end, top, left, &[])
}

pub(in crate::hdi) fn link_to(
    w: &World,
    start: &Pin,
    goal: (Pt, usize),
    left: &mut usize,
) -> Option<Run> {
    seek(w, start, None, false, left, &[goal])
}

fn ends(p: &Pin, bottom: usize, top: bool) -> Vec<Key> {
    if through(p) && !top {
        vec![(p.at, 1), (p.at, bottom)]
    } else {
        vec![(p.at, p.l)]
    }
}

// A shared supply can terminate at any earlier, explicit tree node.
// Keep the ordinary pin target, including both faces of a through pad.
fn seek(
    w: &World,
    start: &Pin,
    end: Option<&Pin>,
    top: bool,
    left: &mut usize,
    extra: &[Key],
) -> Option<Run> {
    let bottom = w.b.n();
    let roots = ends(start, bottom, top);
    let mut goals = end.map(|pin| ends(pin, bottom, false)).unwrap_or_default();
    goals.extend_from_slice(extra);
    traverse(w, &start.net, &roots, &goals, top, left, w.b.d.grid.into())
}

// The occupied board only prices displacing mutable copper. The primary
// world always enforces fixed copper, pads and manufacturing limits.
#[derive(Clone, Copy)]
struct Lattice<'a> {
    step: i32,
    occupied: Option<(&'a World<'a>, i32)>,
    partner: Option<(&'a [(Pt, Pt, usize)], i32)>,
    zone: Option<&'a board::PowerZone>,
}
impl From<i32> for Lattice<'_> {
    fn from(step: i32) -> Self {
        Self {
            step,
            occupied: None,
            partner: None,
            zone: None,
        }
    }
}

fn partner_corridor_penalty(
    partner: (&[(Pt, Pt, usize)], i32),
    p: Pt,
    z: Pt,
    l: usize,
    step: i32,
) -> i32 {
    let (lines, pitch) = partner;
    if lines.is_empty() {
        return 0;
    }
    let mid = Pt((p.0 + z.0) / 2, (p.1 + z.1) / 2);
    let mut best_same = i32::MAX;
    let mut best_any = i32::MAX;
    for &(a, b, pl) in lines {
        let dx_ab = f64::from(b.0 - a.0);
        let dy_ab = f64::from(b.1 - a.1);
        let l2 = dx_ab * dx_ab + dy_ab * dy_ab;
        let d = if l2 <= 1.0 {
            (mid.d2(a) as f64).sqrt().round() as i32
        } else {
            let t = ((f64::from(mid.0 - a.0) * dx_ab + f64::from(mid.1 - a.1) * dy_ab) / l2)
                .clamp(0.0, 1.0);
            let px = f64::from(a.0) + t * dx_ab;
            let py = f64::from(a.1) + t * dy_ab;
            let ex = f64::from(mid.0) - px;
            let ey = f64::from(mid.1) - py;
            (ex * ex + ey * ey).sqrt().round() as i32
        };
        if d < best_any {
            best_any = d;
        }
        if pl == l && d < best_same {
            best_same = d;
        }
    }
    // Strongly reward hugging the partner trace inside its target coupling pitch corridor
    // on the same layer, without exceeding via cost and causing premature pop-ups near QFN pins.
    if best_same <= pitch + 2 * step {
        0
    } else if best_same <= pitch + 5 * step {
        step / 5
    } else if best_any <= pitch + 5 * step {
        step / 4
    } else {
        step / 3
    }
}

// A frontier may contain explicit line ends, pads and barrel contacts. The
// search lattice is independent of the manufacturing deck and terminal sites.
fn traverse(
    w: &World,
    key: &str,
    roots: &[Key],
    goals: &[Key],
    top: bool,
    left: &mut usize,
    lattice: Lattice<'_>,
) -> Option<Run> {
    let Lattice {
        step,
        occupied,
        partner,
        zone,
    } = lattice;
    let b = w.b;
    let width = b.width(key);
    let mut q = BinaryHeap::new();
    let mut seen = Map::new();
    let bottom = b.n();
    let signal_layers: Vec<usize> = (1..=bottom)
        .filter(|&k| !b.d.planes.contains_key(&k) && !b.d.zones.iter().any(|z| z.layer == k))
        .collect();
    for &site in roots {
        q.push(Reverse((0, 0_i32, site)));
        seen.insert(site, (site, 0));
    }
    while let Some(Reverse((_, cost, (p, l)))) = q.pop() {
        if seen[&(p, l)].1 != cost {
            continue;
        }
        *left = left.checked_sub(1)?;
        let clear = |a: Pt, z: Pt| a == z || w.clear(key, Shape::stroke(a, z, width), l);
        if !goals.is_empty() {
            for &(at, face) in goals {
                if l != face || p.taxicab(at) > step * 10 {
                    continue;
                }
                for u in tails(p, at, bottom, l) {
                    // A long unpriced tail could cut straight through several
                    // neighboring nets. Keep that shortcut for clear copper.
                    if clear(p, u)
                        && clear(u, at)
                        && (p.taxicab(at) <= step * 2
                            || occupied.is_none_or(|(all, _)| {
                                all.clear(key, Shape::stroke(p, u, width), l)
                                    && all.clear(key, Shape::stroke(u, at, width), l)
                            }))
                    {
                        let mut r = Run::default();
                        if u != at {
                            r.lines.push((at, u, l));
                        }
                        if u != p {
                            r.lines.push((u, p, l));
                        }
                        return Some(unwind(b, key, (p, l), &seen, r));
                    }
                }
            }
        } else if let Some(zn) = zone {
            let hole = b.via(p, None);
            let margin = hole.pad(zn.layer) / 2;
            if p.0 >= zn.lo.0 + margin
                && p.0 <= zn.hi.0 - margin
                && p.1 >= zn.lo.1 + margin
                && p.1 <= zn.hi.1 - margin
                && w.drill(key, &hole)
            {
                let mut r = Run::default();
                r.vias.push(hole);
                return Some(unwind(b, key, (p, l), &seen, r));
            }
        } else if w.drill(key, &b.via(p, None)) {
            let mut r = Run::default();
            r.vias.push(b.via(p, None));
            return Some(unwind(b, key, (p, l), &seen, r));
        }
        let prior = seen[&(p, l)].0;
        let mut push = |z: Pt, k: usize, add: i32| {
            let mut new = cost.saturating_add(add);
            if seen.get(&(z, k)).is_some_and(|&(_, v)| v <= new) {
                return;
            }
            if if k == l {
                !clear(p, z)
            } else {
                !w.drill(key, &b.via(p, None))
            } {
                return;
            }
            if let Some((all, price)) = occupied {
                let extra = if k == l {
                    i32::from(!all.clear(key, Shape::stroke(p, z, width), l))
                } else {
                    3 * i32::from(!all.drill(key, &b.via(p, None)))
                };
                if extra != 0 {
                    new = new.saturating_add(step * price * extra);
                    if seen.get(&(z, k)).is_some_and(|&(_, v)| v <= new) {
                        return;
                    }
                }
            }
            let estimate = if let Some(zn) = zone {
                let tx = z.0.clamp(zn.lo.0, zn.hi.0);
                let ty = z.1.clamp(zn.lo.1, zn.hi.1);
                metric(z, Pt(tx, ty))
            } else {
                goals
                    .iter()
                    .map(|&(pt, face)| metric(z, pt) + if k == face { 0 } else { step * 7 })
                    .min()
                    .unwrap_or(0)
            };
            let h = if partner.is_some() {
                estimate
            } else {
                estimate * 5 / 4
            };
            seen.insert((z, k), ((p, l), new));
            q.push(Reverse((new.saturating_add(h), new, (z, k))));
        };
        for d in [
            Pt(step, 0),
            Pt(0, step),
            Pt(-step, 0),
            Pt(0, -step),
            Pt(step, step),
            Pt(-step, step),
            Pt(step, -step),
            Pt(-step, -step),
        ] {
            let bend = if prior.1 == l && prior.0 != p && prior.0.plus(d) != p {
                step
            } else {
                0
            };
            let pref = if bottom >= 6 {
                let diag = d.0 != 0 && d.1 != 0;
                if l == 1 || l == bottom {
                    if diag { step / 6 } else { 0 }
                } else if l % 2 == 1 {
                    if d.1 != 0 { step / 5 } else { 0 }
                } else if d.0 != 0 {
                    step / 5
                } else {
                    0
                }
            } else {
                0
            };
            let pair_pen = partner
                .map_or(0, |guide| partner_corridor_penalty(guide, p, p.plus(d), l, step));
            let pref = if pair_pen == 0 && partner.is_some() {
                0
            } else if partner.is_some() {
                pref / 2
            } else {
                pref
            };
            push(p.plus(d), l, metric(Pt(0, 0), d) + bend + pref + pair_pen);
        }
        if !top && !goals.is_empty() && prior.1 == l {
            for &k in &signal_layers {
                if k != l {
                    push(p, k, step * 12);
                }
            }
        }
    }
    None
}

#[derive(Clone)]
struct Router<'a> {
    w: World<'a>,
    copper: Map<String, Run>,
    counts: Map<String, usize>,
    remain: usize,
    missed: Vec<Value>,
    prelinked: Set<(usize, usize)>,
    disable_pair_guide: bool,
}
impl Router<'_> {
    /// Synchronous dual-lane coupled differential-pair trunk router.
    /// Routes a virtual centerline on a shared signal layer checking BOTH parallel offset
    /// lanes simultaneously at exact mitered separation `pitch = width_um + gap_um`,
    /// then attaches short breakout pigtails at both ends and verifies atomically.
    fn route_coupled_pair(&mut self, dp: &DiffPair) -> Res<bool> {
        let b = self.w.b;
        let (n0, n1) = (&dp.nets[0], &dp.nets[1]);
        if b.plane(n0).is_some() || b.plane(n1).is_some() {
            return Ok(false);
        }
        let (Some(p0s), Some(p1s)) = (b.nets.get(n0), b.nets.get(n1)) else {
            return Ok(false);
        };
        if p0s.len() != 2
            || p1s.len() != 2
            || !self.copper[n0].lines.is_empty()
            || !self.copper[n1].lines.is_empty()
        {
            return Ok(false);
        }
        let (a0, b0) = (&b.pins[p0s[0]], &b.pins[p0s[1]]);
        let (mut a1, mut b1) = (&b.pins[p1s[0]], &b.pins[p1s[1]]);
        if a0.at.d2(a1.at) + b0.at.d2(b1.at) > a0.at.d2(b1.at) + b0.at.d2(a1.at) {
            std::mem::swap(&mut a1, &mut b1);
        }
        if a0.l != a1.l || b0.l != b1.l || a0.l != b0.l {
            return Ok(false);
        }
        let layer = a0.l;
        if b.d.planes.contains_key(&layer) || b.d.zones.iter().any(|z| z.layer == layer) {
            return Ok(false);
        }
        let step = b.d.grid;
        let w0 = b.width(n0);
        let w1 = b.width(n1);
        let net_gap = |n: &str| b.d.rules.clearance.get(n).copied().unwrap_or(b.d.gap);
        let min_gap = net_gap(n0).max(net_gap(n1)).max(dp.gap_um);
        let pitch = (dp.width_um + dp.gap_um).max(w0.max(w1) + min_gap);
        let half_p = pitch / 2;
        let half_n = pitch - half_p;
        let snap = |v: i32| ((v + step / 2).div_euclid(step)) * step;
        let mid_pt = |u: Pt, v: Pt| Pt(snap((u.0 + v.0) / 2), snap((u.1 + v.1) / 2));
        let cs = mid_pt(a0.at, a1.at);
        let ct = mid_pt(b0.at, b1.at);
        if cs.taxicab(ct) < pitch * 4 {
            return Ok(false);
        }

        // Pull trunk start/end along the dominant axis cleanly outside the pad pair.
        let dx_all = ct.0 - cs.0;
        let dy_all = ct.1 - cs.1;
        let dir_hint = if dx_all.abs() >= dy_all.abs() {
            Pt(dx_all.signum(), 0)
        } else {
            Pt(0, dy_all.signum())
        };
        let pull = ((pitch * 2 + step - 1) / step).max(4) * step;
        let s_anchor = Pt(snap(cs.0 + dir_hint.0 * pull), snap(cs.1 + dir_hint.1 * pull));
        let t_anchor = Pt(snap(ct.0 - dir_hint.0 * pull), snap(ct.1 - dir_hint.1 * pull));
        if s_anchor.taxicab(t_anchor) < step * 6 {
            return Ok(false);
        }

        // Determine consistent left/right polarity so track 0 stays on the side of pin a0.
        let perp_of = |d: Pt| Pt(-d.1.signum(), d.0.signum());
        let init_dir = if (t_anchor.0 - s_anchor.0).abs() >= (t_anchor.1 - s_anchor.1).abs() {
            Pt((t_anchor.0 - s_anchor.0).signum().max(1).min(1) * if t_anchor.0 < s_anchor.0 { -1 } else { 1 }, 0)
        } else {
            Pt(0, if t_anchor.1 < s_anchor.1 { -1 } else { 1 })
        };
        let p_init = perp_of(init_dir);
        let dot0 = i64::from(a0.at.0 - a1.at.0) * i64::from(p_init.0)
            + i64::from(a0.at.1 - a1.at.1) * i64::from(p_init.1);
        let sign_pref = if dot0 >= 0 { [1, -1] } else { [-1, 1] };

        let dirs = [Pt(step, 0), Pt(-step, 0), Pt(0, step), Pt(0, -step)];
        for sign in sign_pref {
            let mut q = BinaryHeap::new();
            let mut seen: Map<Pt, (Pt, i32)> = Map::new();
            q.push(Reverse((s_anchor.taxicab(t_anchor), 0i32, s_anchor)));
            seen.insert(s_anchor, (s_anchor, 0));
            let mut budget = self.remain.min(25_000);
            let mut reached = false;
            while let Some(Reverse((_, cost, p))) = q.pop() {
                if seen[&p].1 != cost {
                    continue;
                }
                if budget == 0 {
                    break;
                }
                budget -= 1;
                if p.taxicab(t_anchor) <= step {
                    if p != t_anchor {
                        seen.insert(t_anchor, (p, cost + p.taxicab(t_anchor)));
                    }
                    reached = true;
                    break;
                }
                let prev = seen[&p].0;
                for d in dirs {
                    let z = p.plus(d);
                    if z.0 <= pitch
                        || z.1 <= pitch
                        || z.0 >= b.d.size.0 - pitch
                        || z.1 >= b.d.size.1 - pitch
                    {
                        continue;
                    }
                    let bend = if prev != p && prev.plus(d) != p { step * 2 } else { 0 };
                    let new = cost + step + bend;
                    if seen.get(&z).is_some_and(|&(_, v)| v <= new) {
                        continue;
                    }
                    let nrm = perp_of(d);
                    let off_p = Pt(nrm.0 * sign * half_p, nrm.1 * sign * half_p);
                    let off_n = Pt(-nrm.0 * sign * half_n, -nrm.1 * sign * half_n);
                    // Check BOTH lanes simultaneously against every board obstacle!
                    let stroke_p = Shape::stroke(p.plus(off_p), z.plus(off_p), w0);
                    let stroke_n = Shape::stroke(p.plus(off_n), z.plus(off_n), w1);
                    if !self.w.clear(n0, stroke_p, layer) || !self.w.clear(n1, stroke_n, layer) {
                        continue;
                    }
                    seen.insert(z, (p, new));
                    q.push(Reverse((new + z.taxicab(t_anchor), new, z)));
                }
            }
            if !reached {
                continue;
            }
            // Unwind centerline vertices and collapse collinear steps into clean segments.
            let mut raw_pts = vec![t_anchor];
            let mut cur = t_anchor;
            while cur != s_anchor {
                let prev = seen[&cur].0;
                if prev == cur {
                    break;
                }
                raw_pts.push(prev);
                cur = prev;
            }
            raw_pts.reverse();
            let mut poly = vec![raw_pts[0]];
            for &pt in &raw_pts[1..] {
                if poly.len() >= 2 {
                    let a = poly[poly.len() - 2];
                    let m = poly[poly.len() - 1];
                    if (m.0 - a.0).signum() == (pt.0 - m.0).signum()
                        && (m.1 - a.1).signum() == (pt.1 - m.1).signum()
                    {
                        *poly.last_mut().unwrap() = pt;
                        continue;
                    }
                }
                poly.push(pt);
            }
            if poly.len() < 2 {
                continue;
            }
            // Offset centerline polyline into exact mitered parallel tracks (zero gaps/stubs!).
            let build_offset = |dist: i32| -> Vec<Pt> {
                let seg_nrm = |u: Pt, v: Pt| {
                    let d = Pt((v.0 - u.0).signum(), (v.1 - u.1).signum());
                    let n = perp_of(d);
                    Pt(n.0 * dist, n.1 * dist)
                };
                let mut pts = Vec::with_capacity(poly.len());
                let first_n = seg_nrm(poly[0], poly[1]);
                pts.push(poly[0].plus(first_n));
                for idx in 1..poly.len() - 1 {
                    let n_prev = seg_nrm(poly[idx - 1], poly[idx]);
                    let n_next = seg_nrm(poly[idx], poly[idx + 1]);
                    pts.push(poly[idx].plus(n_prev).plus(n_next));
                }
                let last_n = seg_nrm(poly[poly.len() - 2], poly[poly.len() - 1]);
                pts.push(poly[poly.len() - 1].plus(last_n));
                pts
            };
            let pts_p = build_offset(sign * half_p);
            let pts_n = build_offset(-sign * half_n);
            let to_lines = |pts: &[Pt]| -> Vec<(Pt, Pt, usize)> {
                pts.windows(2)
                    .filter(|w| w[0] != w[1])
                    .map(|w| (w[0], w[1], layer))
                    .collect()
            };
            let trunk_p = Run {
                net: n0.clone(),
                lines: to_lines(&pts_p),
                ..Run::default()
            };
            let trunk_n = Run {
                net: n1.clone(),
                lines: to_lines(&pts_n),
                ..Run::default()
            };
            if trunk_p.lines.is_empty() || trunk_n.lines.is_empty() {
                continue;
            }
            let mut scratch = self.w.clone();
            if scratch.insert(&trunk_p).is_err() || scratch.insert(&trunk_n).is_err() {
                continue;
            }
            // Attach short breakout pigtails at both ends on scratch world.
            let mut p_limit = self.remain.min(30_000);
            let leg_a0 = seek(&scratch, a0, None, false, &mut p_limit, &[(pts_p[0], layer)]);
            let Some(leg_a0) = leg_a0 else { continue };
            if scratch.insert(&leg_a0).is_err() { continue; }
            let leg_b0 = seek(&scratch, b0, None, false, &mut p_limit, &[(*pts_p.last().unwrap(), layer)]);
            let Some(leg_b0) = leg_b0 else { continue };
            if scratch.insert(&leg_b0).is_err() { continue; }
            let leg_a1 = seek(&scratch, a1, None, false, &mut p_limit, &[(pts_n[0], layer)]);
            let Some(leg_a1) = leg_a1 else { continue };
            if scratch.insert(&leg_a1).is_err() { continue; }
            let leg_b1 = seek(&scratch, b1, None, false, &mut p_limit, &[(*pts_n.last().unwrap(), layer)]);
            let Some(leg_b1) = leg_b1 else { continue };
            if scratch.insert(&leg_b1).is_err() { continue; }

            // Commit atomically!
            self.w = scratch;
            let r0 = self.copper.get_mut(n0).ok_or("E_CARRIER missing net")?;
            r0.lines.extend(trunk_p.lines);
            r0.lines.extend(leg_a0.lines);
            r0.vias.extend(leg_a0.vias);
            r0.lines.extend(leg_b0.lines);
            r0.vias.extend(leg_b0.vias);
            let r1 = self.copper.get_mut(n1).ok_or("E_CARRIER missing net")?;
            r1.lines.extend(trunk_n.lines);
            r1.lines.extend(leg_a1.lines);
            r1.vias.extend(leg_a1.vias);
            r1.lines.extend(leg_b1.lines);
            r1.vias.extend(leg_b1.vias);
            return Ok(true);
        }
        Ok(false)
    }

    fn join(&mut self, start: usize, end: Option<usize>, top: bool) -> Res<Option<i64>> {
        self.attach(start, end, top, &[])
    }
    fn attach(
        &mut self,
        start: usize,
        end: Option<usize>,
        top: bool,
        extra: &[Key],
    ) -> Res<Option<i64>> {
        let b = self.w.b;
        let a = &b.pins[start];
        let z = end.map(|i| &b.pins[i]);
        let count = self.counts.entry(a.net.clone()).or_insert(0);
        let budget = self.remain.min(b.d.budget.saturating_sub(*count));
        let mut limit = budget;
        let partner = if self.disable_pair_guide {
            None
        } else {
            b.d
                .diff_pairs
                .iter()
                .find(|dp| dp.nets[1] == a.net)
                .and_then(|dp| {
                    self.copper
                        .get(&dp.nets[0])
                        .filter(|r| !r.lines.is_empty())
                        .map(|r| (r.lines.as_slice(), dp.width_um + dp.gap_um))
                })
        };
        let picked = if partner.is_some() {
            let bottom = b.n();
            let roots = ends(a, bottom, top);
            let mut goals = z.map(|pin| ends(pin, bottom, false)).unwrap_or_default();
            goals.extend_from_slice(extra);
            traverse(
                &self.w,
                &a.net,
                &roots,
                &goals,
                top,
                &mut limit,
                Lattice {
                    step: b.d.grid,
                    occupied: None,
                    partner,
                    zone: None,
                },
            )
        } else {
            seek(&self.w, a, z, top, &mut limit, extra)
        };
        *count += budget - limit;
        self.remain -= budget - limit;
        let Some(r) = picked else {
            self.missed.push(json!({"net":a.net,"from":a.id,"to":z.map(|p|p.id.as_str()),"expanded":budget-limit,"exhausted":limit==0}));
            return Ok(None);
        };
        self.w.insert(&r)?;
        let total = r.length();
        let dest = self.copper.get_mut(&a.net).ok_or("E_CARRIER missing net")?;
        dest.lines.extend(r.lines);
        dest.vias.extend(r.vias);
        Ok(Some(total))
    }

    // The ordinary target heuristic may overshoot the corner of the
    // shortest off-grid route. Enumerate both octilinear orderings here.
    fn bond(&mut self, a: &Pin, z: &Pin) -> Res<()> {
        let k = &a.net;
        let b = self.w.b;
        let entry = self.counts.entry(k.clone()).or_default();
        for mid in tails(a.at, z.at, b.n(), 1).into_iter().take(2) {
            require(*entry < b.d.budget && self.remain > 0, "ground bond budget")?;
            *entry += 1;
            self.remain -= 1;
            let mut r = Run {
                net: k.clone(),
                ..Run::default()
            };
            for (p, q) in [(a.at, mid), (mid, z.at)] {
                if p != q {
                    r.lines.push((p, q, 1));
                }
            }
            if r.lines
                .iter()
                .all(|&(p, q, l)| self.w.clear(k, Shape::stroke(p, q, b.width(k)), l))
            {
                self.w.insert(&r)?;
                self.copper
                    .get_mut(k)
                    .ok_or("E_CARRIER bond net")?
                    .lines
                    .extend(r.lines);
                return Ok(());
            }
        }
        Err("E_CARRIER no direct bond".into())
    }
    fn tree(&mut self, net: &str, top: bool) -> Res<()> {
        self.branch(net, top, false, false, None)
    }
    fn tap_zone(&mut self, start: usize, zn: &board::PowerZone) -> Res<bool> {
        let b = self.w.b;
        let a = &b.pins[start];
        let count = self.counts.entry(a.net.clone()).or_insert(0);
        let budget = self
            .remain
            .min(b.d.budget.saturating_sub(*count))
            .min(4_000);
        if budget == 0 {
            return Ok(false);
        }
        let mut limit = budget;
        let roots = ends(a, b.n(), false);
        let picked = traverse(
            &self.w,
            &a.net,
            &roots,
            &[],
            false,
            &mut limit,
            Lattice {
                step: b.d.grid,
                occupied: None,
                partner: None,
                zone: Some(zn),
            },
        );
        *count += budget - limit;
        self.remain -= budget - limit;
        let Some(r) = picked else {
            return Ok(false);
        };
        self.w.insert(&r)?;
        let dest = self.copper.get_mut(&a.net).ok_or("E_CARRIER missing net")?;
        dest.lines.extend(r.lines);
        dest.vias.extend(r.vias);
        Ok(true)
    }

    fn branch(
        &mut self,
        net: &str,
        top: bool,
        narrow_first: bool,
        grow: bool,
        root: Option<usize>,
    ) -> Res<()> {
        let b = self.w.b;
        // On multilayer boards with inner-layer PowerZones for this net, tap nearby
        // pads directly into their copper zone via short vias and prelink all pads
        // sharing the same zone so the MST only bridges out-of-zone terminals.
        if !top {
            let net_zones: Vec<usize> = b
                .d
                .zones
                .iter()
                .enumerate()
                .filter_map(|(zi, z)| (z.net == net).then_some(zi))
                .collect();
            if !net_zones.is_empty() {
                let mut tapped: Map<usize, Vec<usize>> = Map::new();
                let mut candidates: Vec<(i32, usize, usize)> = Vec::new();
                for &pi in &b.nets[net] {
                    let p = &b.pins[pi];
                    let best = net_zones
                        .iter()
                        .map(|&zi| {
                            let zn = &b.d.zones[zi];
                            let cx = p.at.0.clamp(zn.lo.0, zn.hi.0);
                            let cy = p.at.1.clamp(zn.lo.1, zn.hi.1);
                            (metric(p.at, Pt(cx, cy)), zi)
                        })
                        .min();
                    if let Some((dist, zi)) = best {
                        let wide_pad = p
                            .land
                            .as_ref()
                            .is_some_and(|r| r.size.0.min(r.size.1) > 400);
                        if through(p) && dist == 0 {
                            tapped.entry(zi).or_default().push(pi);
                        } else if !through(p) && wide_pad && dist <= 600 {
                            candidates.push((dist, pi, zi));
                        }
                    }
                }
                candidates.sort_by_key(|&(dist, pi, _)| {
                    (
                        dist,
                        Reverse(b.pins[pi].land.as_ref().map(|r| r.size.0.min(r.size.1))),
                    )
                });
                for (_, pi, zi) in candidates {
                    if self.tap_zone(pi, &b.d.zones[zi])? {
                        tapped.entry(zi).or_default().push(pi);
                    }
                }
                for group in tapped.values() {
                    for &u in group {
                        for &v in group {
                            if u != v {
                                self.prelinked.insert((u, v));
                            }
                        }
                    }
                }
            }
        }
        let mut pins = b.nets[net].clone();
        pins.sort_by_key(|&i| (pad_order(&b.pins[i]), root != Some(i)));
        // On a two-face stack there is no internal plane. Grow a tree
        // from connected terminals and full-width line endpoints. Joining
        // to the middle of an unsplit line would break rail extraction.
        let tree = b.n() == 2 && (grow || b.d.rules.width_um.contains_key(net)) && pins.len() > 2;
        let start = self.copper[net].lines.len();
        let mut connected = true;
        let mut done = vec![pins.remove(0)];
        while !pins.is_empty() {
            let mut edges = vec![];
            for &u in &done {
                for (idx, &v) in pins.iter().enumerate() {
                    edges.push((b.pins[u].at.d2(b.pins[v].at), u, v, idx));
                }
            }
            let (_, u, v, i) = edges.into_iter().min().ok_or("E_CARRIER empty tree")?;
            let already_linked = done.iter().any(|&j| self.prelinked.contains(&(j, v)));
            if tree && connected {
                if !already_linked {
                    let p = b.pins[v].at;
                    let mut goals = Set::new();
                    for &j in &done {
                        let pad = &b.pins[j];
                        goals.insert((pad.at, pad.l));
                        if through(pad) {
                            goals.insert((pad.at, b.n()));
                        }
                    }
                    for &(a, z, l) in &self.copper[net].lines[start..] {
                        goals.extend([(a, l), (z, l)]);
                    }
                    goals.remove(&(b.pins[u].at, b.pins[u].l));
                    let mut extra = goals.into_iter().collect::<Vec<_>>();
                    extra.sort_by_key(|(at, _)| p.d2(*at));
                    extra.truncate(12);
                    // A missed leg cannot provide a target for later leaves.
                    connected = self.attach(v, Some(u), top, &extra)?.is_some();
                }
            } else if !already_linked {
                let width = |i: usize| {
                    b.pins[i]
                        .land
                        .as_ref()
                        .map(|r| r.size.0.min(r.size.1))
                        .unwrap_or_default()
                };
                // Start in the narrow escape corridor. A wide pad is easier
                // to approach with an off-grid tail than a crowded lead.
                if narrow_first && !through(&b.pins[v]) && width(v) <= width(u) {
                    self.join(v, Some(u), top)?;
                } else {
                    self.join(u, Some(v), top)?;
                }
            }
            done.push(v);
            pins.remove(i);
        }
        Ok(())
    }
}

pub(super) fn solve(b: &Board, bypass: &[(String, String, i32, i32)], rear: bool) -> V {
    ordered(b, bypass, rear, &Set::new())
}

pub(super) fn ordered(
    b: &Board,
    bypass: &[(String, String, i32, i32)],
    rear: bool,
    priority: &Set<String>,
) -> V {
    tied(b, bypass, rear, priority, &[])
}

// Ties are local plane-net bonds. They consume the ordinary net and
// board budgets but do not replace either pin's independent plane exit.
pub(super) fn tied(
    b: &Board,
    bypass: &[(String, String, i32, i32)],
    rear: bool,
    priority: &Set<String>,
    ties: &[(String, String, i32, i32)],
) -> V {
    route_with(b, bypass, rear, priority, ties, false)
}

pub(super) fn route_with(
    b: &Board,
    bypass: &[(String, String, i32, i32)],
    rear: bool,
    priority: &Set<String>,
    ties: &[(String, String, i32, i32)],
    narrow_first: bool,
) -> V {
    budgeted(
        b,
        bypass,
        rear,
        priority,
        ties,
        narrow_first,
        Trial {
            limit: 350000,
            first: &Set::new(),
            grow: false,
            prefix: None,
            signals: &[],
            roots: None,
        },
    )
}

// A trial may reuse only the immutable bypass prefix on the same
// board. The per-net limits retain the costs of that prefix, while the
// board budget charges actual work just once for the entire placement.
pub(in crate::hdi) struct Prefix<'a> {
    links: &'a [(String, String, i32, i32)],
    router: Router<'a>,
    rows: Vec<Value>,
    linked: Set<usize>,
}
fn pad_order(p: &Pin) -> (bool, Reverse<Option<i32>>) {
    (
        through(p),
        Reverse(p.land.as_ref().map(|r| r.size.0.min(r.size.1))),
    )
}

impl Prefix<'_> {
    /// Prefer a root near the mandatory bypass pads when several surface
    /// terminals have equal width. The usual order remains the first trial.
    pub(in crate::hdi) fn central_roots(&self) -> Map<String, usize> {
        let b = self.router.w.b;
        let mut anchors: Map<&str, Vec<Pt>> = Map::new();
        for &i in &self.linked {
            let p = &b.pins[i];
            anchors.entry(&p.net).or_default().push(p.at);
        }
        let mut roots = Map::new();
        for (name, at) in anchors {
            let pins = &b.nets[name];
            if pins.len() < 3 || b.plane(name).is_some() {
                continue;
            }
            let order = |i: &usize| pad_order(&b.pins[*i]);
            let Some(&original) = pins.iter().min_by_key(|p| order(p)) else {
                continue;
            };
            if through(&b.pins[original]) {
                continue;
            }
            let chosen = pins
                .iter()
                .copied()
                .filter(|i| order(i) == order(&original))
                .min_by_key(|i| {
                    let p = &b.pins[*i];
                    let cost: i128 = at.iter().map(|&q| i128::from(p.at.d2(q))).sum();
                    (cost, p.at, p.l)
                });
            if let Some(i) = chosen
                && i != original
            {
                roots.insert(name.to_owned(), i);
            }
        }
        roots
    }
}
pub(in crate::hdi) struct Trial<'a, 'b> {
    pub limit: usize,
    pub first: &'a Set<String>,
    pub grow: bool,
    pub prefix: Option<&'a mut Option<Prefix<'b>>>,
    pub signals: &'a [Run],
    pub roots: Option<&'a Map<String, usize>>,
}
pub(in crate::hdi) fn budgeted<'b>(
    b: &'b Board,
    bypass: &'b [(String, String, i32, i32)],
    rear: bool,
    priority: &Set<String>,
    ties: &[(String, String, i32, i32)],
    narrow_first: bool,
    Trial {
        limit,
        first,
        grow,
        prefix,
        signals,
        roots,
    }: Trial<'_, 'b>,
) -> V {
    crate::hdi::preview::routing(b, &[], false);
    let find = |name: &str| {
        b.pins
            .iter()
            .position(|p| p.id == name)
            .ok_or_else(|| format!("E_CARRIER absent pin {name}"))
    };
    let (mut router, rows, linked) = if let Some(Some(saved)) = prefix.as_deref() {
        require(
            std::ptr::eq(saved.router.w.b, b) && saved.links == bypass,
            "different bypass prefix",
        )?;
        let mut router = saved.router.clone();
        router.remain = limit;
        (router, saved.rows.clone(), saved.linked.clone())
    } else {
        let mut router = Router {
            w: World::new(b)?,
            counts: Map::new(),
            remain: limit,
            missed: vec![],
            prelinked: Set::new(),
            disable_pair_guide: false,
            copper: b
                .nets
                .keys()
                .map(|k| {
                    (
                        k.clone(),
                        Run {
                            net: k.clone(),
                            ..Run::default()
                        },
                    )
                })
                .collect(),
        };
        let mut rows = vec![];
        let mut linked = Set::new();
        for (cap, lead, radius, limit) in bypass {
            let (i, j) = (find(cap)?, find(lead)?);
            let (start, end) = (&b.pins[i], &b.pins[j]);
            let distance = (start.at.d2(end.at) as f64).sqrt();
            require(
                start.l == 1
                    && end.l == 1
                    && start.net == end.net
                    && distance <= f64::from(*radius),
                "local bypass centers",
            )?;
            let n = router.join(j, Some(i), true)?;
            if n.is_some() {
                linked.insert(j);
                router.prelinked.extend([(i, j), (j, i)]);
            }
            rows.push(
                json!({"from":cap,"to":lead,"net":start.net,"center_um":distance,"trace_um":n,
            "radius_um":radius,"trace_limit_um":limit,"ok":n.is_some_and(|t|t<=i64::from(*limit))}),
            );
        }
        if prefix.is_some() && rows.iter().any(|v| v["ok"] != true) {
            // The required top connection is determined solely by the placement
            // and this prefix. Signal order and downstream tree growth cannot
            // change it. Keep all spent work and the actual partial copper.
            let runs = router.copper.into_values().collect::<Vec<_>>();
            let open = b.verify(&runs)?;
            return Ok(
                json!({"ok":false,"connected":b.nets.len()-open.len(),"open":open,
            "missed":router.missed,"expanded":limit-router.remain,"counts":router.counts,
            "reserved":[],"routes":runs,"bypass":rows,"clock":[],"stopped":"bypass"}),
            );
        }
        if let Some(slot) = prefix {
            *slot = Some(Prefix {
                links: bypass,
                router: router.clone(),
                rows: rows.clone(),
                linked: linked.clone(),
            });
        }
        (router, rows, linked)
    };
    for (a, z, _, _) in ties {
        let (i, j) = (find(a)?, find(z)?);
        let (p, q) = (&b.pins[i], &b.pins[j]);
        require(
            i != j
                && p.at != q.at
                && p.l == 1
                && q.l == 1
                && p.net == q.net
                && b.plane(&p.net).is_some()
                && !linked.contains(&i)
                && !linked.contains(&j),
            "local ground bond",
        )?;
        router.bond(p, q)?;
    }
    // Reserve eligible parent signals after solving the new mandatory links.
    // The immutable prefix above remains independent of these tentative runs.
    let mut preserved = Set::new();
    for run in signals {
        let name = &run.net;
        if b.n() != 2
            || run.probe.is_some()
            || b.d.probes.contains(name)
            || !b.nets.contains_key(name)
            || b.plane(name).is_some()
            || b.d.rules.width_um.contains_key(name)
            || !run.width_um.is_empty()
            || matches!(name.as_str(), "OSCIN" | "OSCOUT")
            || !router.copper[name].lines.is_empty()
            || !router.copper[name].vias.is_empty()
        {
            continue;
        }
        // Insertion can fail halfway, e.g. at a newly placed pad.
        let mut world = router.w.clone();
        if world.insert(run).is_ok() {
            router.w = world;
            router.copper.insert(name.clone(), run.clone());
            preserved.insert(name);
        }
    }
    let mut clocks = vec![];
    let mut order: Vec<_> = b
        .nets
        .keys()
        .filter(|n| b.plane(n).is_none() && !preserved.contains(n))
        .collect();
    let mut pair_rank: Map<&str, (usize, usize)> = Map::new();
    let mut pair_first: Set<&str> = Set::new();
    for (idx, dp) in b.d.diff_pairs.iter().enumerate() {
        pair_rank.insert(dp.nets[0].as_str(), (idx, 0));
        pair_rank.insert(dp.nets[1].as_str(), (idx, 1));
        if first.contains(&dp.nets[0]) || first.contains(&dp.nets[1]) {
            pair_first.insert(dp.nets[0].as_str());
            pair_first.insert(dp.nets[1].as_str());
        }
    }
    order.sort_by_key(|&n| {
        let pr = pair_rank.get(n.as_str()).copied();
        let promoted = first.contains(n) || pair_first.contains(n.as_str());
        (
            !promoted,
            pr.is_none(),
            pr.unwrap_or((usize::MAX, 0)),
            Reverse(b.d.rules.priority.get(n).copied().unwrap_or_default()),
            Reverse(b.nets[n].len()),
            n.as_str(),
        )
    });
    for &net in &order {
        if matches!(net.as_str(), "OSCIN" | "OSCOUT") {
            router.tree(net, true)?;
            let r = &router.copper[net];
            let top = r.vias.is_empty()
                && r.lines.iter().all(|l| l.2 == 1)
                && !router.missed.iter().any(|m| m["net"] == *net);
            let length = r.length();
            clocks.push(json!({"net":net,"ok":top && length<=16000,"top":top,"length_um":length}));
        }
    }
    // Reserve a straight outlet across the higher-voltage land before
    // attaching plane stubs. This is a routing obstacle only. Neither the
    // copper graph nor connectivity checks may count a reservation.
    let mut reserved = Vec::new();
    for pin in priority {
        let p = &b.pins[find(pin)?];
        if !linked.contains(&find(pin)?) || b.plane(&p.net).is_none() {
            continue;
        }
        let Some(axis) = dominator::leads(&router.copper[&p.net], p.at) else {
            continue;
        };
        for n in 1..=18 {
            let x = b.d.grid * n;
            let at = p.at.plus(Pt(axis.0 * x, axis.1 * x));
            let hole = b.via(at, None);
            if router.w.drill(&p.net, &hole)
                && router
                    .w
                    .clear(&p.net, Shape::stroke(p.at, at, b.width(&p.net)), 1)
            {
                router.w.insert(&Run {
                    net: p.net.clone(),
                    lines: vec![(p.at, at, 1)],
                    vias: vec![hole],
                    ..Run::default()
                })?;
                reserved.push(json!({"pin":pin,"to":at,"axis":axis}));
                break;
            }
        }
    }
    // On 6L/8L boards (`rear == true`), 0.5 mm-pitch QFN/LQFP plane vias (<= 320 um
    // pad width) must wait until after signals so adjacent pins can escape. However,
    // if a prior pass left a plane net open (e.g. a BGA ground ball or discrete pad
    // boxed in by passing traces) and promoted it into `first`, fan out coarser
    // plane pads (> 320 um) before signals while keeping 0.5 mm QFN/LQFP pads after.
    let split_planes = rear && first.iter().any(|n| b.plane(n).is_some());
    let mut plane_all: Vec<_> = b
        .pins
        .iter()
        .enumerate()
        .filter(|(i, p)| !linked.contains(i) && !through(p) && b.plane(&p.net).is_some())
        .map(|(i, _)| i)
        .collect();
    plane_all.sort_by_key(|&i| b.pins[i].land.as_ref().map(|r| r.size.0.min(r.size.1)));
    let (pre_plane, post_plane): (Vec<usize>, Vec<usize>) = if !rear {
        (plane_all, vec![])
    } else if split_planes {
        plane_all.into_iter().partition(|&i| {
            b.pins[i]
                .land
                .as_ref()
                .is_some_and(|r| r.size.0.min(r.size.1) > 320)
        })
    } else {
        (vec![], plane_all)
    };
    for i in pre_plane {
        router.join(i, None, false)?;
    }
    // Snapshot router before synchronous coupled trunk routing so crowded boards
    // never suffer a routing regression if a rigid trunk blocks an adjacent pin.
    let pre_coupled = if !b.d.diff_pairs.is_empty() {
        Some(router.clone())
    } else {
        None
    };
    let mut coupled_done: Set<String> = Set::new();
    for dp in &b.d.diff_pairs {
        if !preserved.contains(&dp.nets[0])
            && !preserved.contains(&dp.nets[1])
            && router.route_coupled_pair(dp)?
        {
            coupled_done.insert(dp.nets[0].clone());
            coupled_done.insert(dp.nets[1].clone());
        }
    }
    for &net in &order {
        if !matches!(net.as_str(), "OSCIN" | "OSCOUT") && !coupled_done.contains(net) {
            router.branch(
                net,
                false,
                narrow_first && !b.d.rules.width_um.contains_key(net),
                grow,
                roots.and_then(|r| r.get(net)).copied(),
            )?;
            crate::hdi::preview::candidate(
                "routing",
                false,
                || json!({"board":b.d,"routes":router.copper.values().collect::<Vec<_>>()}),
            );
        }
    }
    if !router.missed.is_empty()
        && let Some(mut fallback) = pre_coupled
    {
        fallback.disable_pair_guide = true;
        for &net in &order {
            if !matches!(net.as_str(), "OSCIN" | "OSCOUT") {
                fallback.branch(
                    net,
                    false,
                    narrow_first && !b.d.rules.width_um.contains_key(net),
                    grow,
                    roots.and_then(|r| r.get(net)).copied(),
                )?;
            }
        }
        if fallback.missed.len() < router.missed.len() {
            router = fallback;
        }
    }
    for i in post_plane {
        router.join(i, None, false)?;
    }
    let runs = router.copper.into_values().collect::<Vec<Run>>();
    let open = b.verify(&runs)?;
    let ok = rows.iter().chain(&clocks).all(|r| r["ok"] == true)
        && open.is_empty()
        && router.missed.is_empty();
    Ok(
        json!({"ok":ok,"connected":b.nets.len()-open.len(),"open":open,"missed":router.missed,
        "expanded":limit-router.remain,"counts":router.counts,"reserved":reserved,"routes":runs,"bypass":rows,"clock":clocks}),
    )
}

/// DRC-checked post-route copper widening for power/ground nets backed by
/// internal planes or PowerZones. Widens clear segments up to 600 um (in
/// descending steps) to reduce DC IR drop and IPC-2152 temperature rise on
/// high-current feed stubs without disturbing routed topology or diff pairs.
pub(in crate::hdi) fn widen_power_rails(b: &Board, runs: &mut Vec<Run>) -> Res<usize> {
    if b.d.planes.is_empty() && b.d.zones.is_empty() {
        return Ok(0);
    }
    let backup = runs.clone();
    let mut widened = 0usize;
    let is_diff = |net: &str| {
        b.d.diff_pairs
            .iter()
            .any(|dp| dp.nets[0] == net || dp.nets[1] == net)
    };
    let is_power_pour = |net: &str| {
        !is_diff(net) && (b.plane(net).is_some() || b.d.zones.iter().any(|zn| zn.net == net))
    };
    let target_idx: Vec<usize> = runs
        .iter()
        .enumerate()
        .filter(|(_, r)| !r.lines.is_empty() && is_power_pour(&r.net))
        .map(|(i, _)| i)
        .collect();
    if target_idx.is_empty() {
        return Ok(0);
    }
    for idx in target_idx {
        let net = runs[idx].net.clone();
        let base_w = b.width(&net);
        let others: Vec<Run> = runs
            .iter()
            .enumerate()
            .filter(|&(j, _)| j != idx)
            .map(|(_, r)| r.clone())
            .collect();
        let world_others = route::replay(b, &others)?;
        let lines = runs[idx].lines.clone();
        for (si, &(a, z, l)) in lines.iter().enumerate() {
            if runs[idx].width_um.contains_key(&si) {
                continue;
            }
            for &cand_w in &[600_i32, 500, 400, 300, 240, 200, 180, 160, 140, 120] {
                if cand_w <= base_w {
                    break;
                }
                if world_others.clear(&net, Shape::stroke(a, z, cand_w), l) {
                    runs[idx].width_um.insert(si, cand_w);
                    widened += 1;
                    break;
                }
            }
        }
    }
    if widened > 0 && !b.verify(runs)?.is_empty() {
        *runs = backup;
        return Ok(0);
    }
    Ok(widened)
}

// Verify the released copper, without reusing the router's path lengths.
// Only explicit segment ends on the top layer can transfer a path. This
// conservative bound excludes shortcuts through pours, vias and pad areas.
pub(in crate::hdi) fn check_bypass(b: &Board, paths: &[Run], rules: &Value) -> V {
    let bypass: Vec<(String, String, i32, i32)> = parse(rules)?;
    require(!bypass.is_empty(), "missing bypass constraints")?;
    let pin = |key: &str| {
        b.pins
            .iter()
            .find(|p| p.id == key)
            .ok_or_else(|| format!("E_CARRIER bypass pin {key}"))
    };
    let copper = |key: &str| {
        paths
            .iter()
            .find(|p| p.net == key)
            .ok_or_else(|| format!("E_CARRIER missing copper {key}"))
    };
    let mut rows = vec![];
    for (cap, lead, radius, limit) in bypass {
        let (start, end) = (pin(&cap)?, pin(&lead)?);
        let span = (start.at.d2(end.at) as f64).sqrt();
        require(
            start.net == end.net && start.l == 1 && end.l == 1 && span <= f64::from(radius),
            "bypass separation",
        )?;
        let run = copper(&start.net)?;
        let mut q = BinaryHeap::from([Reverse((0_i64, start.at))]);
        let mut seen = Set::new();
        let mut length = None;
        while let Some(Reverse((cost, at))) = q.pop() {
            if cost > i64::from(limit) {
                break;
            }
            if !seen.insert(at) {
                continue;
            }
            if at == end.at {
                length = Some(cost);
                break;
            }
            for &(u, v, l) in &run.lines {
                if l != 1 || (u != at && v != at) {
                    continue;
                }
                let step = (u.d2(v) as f64).sqrt().ceil() as i64;
                q.push(Reverse((cost + step, if u == at { v } else { u })));
            }
        }
        let bound = length.ok_or_else(|| format!("E_CARRIER top bypass path {cap} {lead}"))?;
        rows.push(
            json!({"from":cap,"to":lead,"center_um":span,"radius_um":radius,
               "upper_um":bound,"limit_um":limit}),
        );
    }
    Ok(Value::Array(rows))
}

pub(in crate::hdi) fn check_links(b: &Board, paths: &[Run], rules: &Value) -> V {
    let rows = check_bypass(b, paths, rules)?;
    let copper = |key: &str| {
        paths
            .iter()
            .find(|p| p.net == key)
            .ok_or_else(|| format!("E_CARRIER missing copper {key}"))
    };
    let mut clock = vec![];
    for net in ["OSCIN", "OSCOUT"] {
        let r = copper(net)?;
        let upper: i64 = r
            .lines
            .iter()
            .map(|(p, z, _)| (p.d2(*z) as f64).sqrt().ceil() as i64)
            .sum();
        require(
            r.vias.is_empty() && r.lines.iter().all(|l| l.2 == 1) && upper > 0 && upper <= 16000,
            "HSE routing changed",
        )?;
        clock.push(json!({"net":net,"upper_um":upper,"limit_um":16000}));
    }
    Ok(
        json!({"bypass":rows,"clock":clock,"scope":"Explicit top segment endpoints, rounded up per segment"}),
    )
}

pub(super) fn subset(b: &Board, keep: &[Run], order: &[String], reverse: &Set<String>) -> V {
    subset_with(b, keep, order, reverse, false)
}

pub(super) fn cut(b: &Board, keep: &[Run], order: &[String], narrow: bool) -> V {
    subset_with(b, keep, order, &Set::new(), narrow)
}

fn subset_with(
    b: &Board,
    keep: &[Run],
    order: &[String],
    reverse: &Set<String>,
    narrow: bool,
) -> V {
    let all: Set<String> = b.nets.keys().cloned().collect();
    let frozen: Set<String> = keep.iter().map(|r| r.net.clone()).collect();
    let dirty: Set<String> = order.iter().cloned().collect();
    require(
        !dirty.is_empty()
            && keep.len() == frozen.len()
            && order.len() == dirty.len()
            && dirty.is_disjoint(&frozen)
            && frozen.union(&dirty).cloned().collect::<Set<_>>() == all,
        "incomplete net partition",
    )?;
    require(
        dirty.iter().all(|n| {
            b.plane(n).is_none()
                && !b.d.locked.contains(n)
                && !b.d.probes.contains(n)
                && !b.d.rules.width_um.contains_key(n)
        }) && b.d.coupled.is_empty()
            && b.d.pairs.is_empty(),
        "dirty signal scope",
    )?;
    require(
        reverse
            .iter()
            .all(|k| dirty.contains(k) && b.nets[k].len() == 2),
        "invalid direction override",
    )?;
    let mut router = Router {
        w: route::replay(b, keep)?,
        counts: Map::new(),
        remain: 350000,
        missed: vec![],
        prelinked: Set::new(),
            disable_pair_guide: false,
        copper: order
            .iter()
            .map(|k| {
                (
                    k.clone(),
                    Run {
                        net: k.clone(),
                        ..Default::default()
                    },
                )
            })
            .collect(),
    };
    for net in order {
        if reverse.contains(net) && b.nets[net].len() == 2 {
            router.join(b.nets[net][1], Some(b.nets[net][0]), false)?;
        } else {
            router.branch(net, false, narrow, false, None)?;
        }
    }
    let mut routes = keep.to_vec();
    routes.extend(router.copper.into_values());
    routes.sort_by(|a, z| a.net.cmp(&z.net));
    let missed = b.verify(&routes)?;
    Ok(
        json!({"ok":missed.is_empty() && router.missed.is_empty(),"open":missed,
        "missed":router.missed,"counts":router.counts,"expanded":350000-router.remain,"routes":routes}),
    )
}

#[cfg(test)]
mod stalled;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn central_retry_keeps_pad_priority_and_uses_bypass_positions() {
        let (mut b, _, _) = bypass::tests::coupon();
        let pin = |name| b.pins.iter().position(|p| p.id == name).unwrap();
        let (p, q, a, mid) = (pin("P.1"), pin("Q.1"), pin("A.1"), pin("B.1"));
        b.nets.insert("rail".into(), vec![p, q, a, mid]);
        let roots = |board: &Board, linked| {
            let prefix = Prefix {
                links: &[],
                router: Router {
                    w: World::new(board).unwrap(),
                    copper: Map::new(),
                    counts: Map::new(),
                    remain: 10,
                    missed: vec![],
                    prelinked: Set::new(),
            disable_pair_guide: false,
                },
                rows: vec![],
                linked,
            };
            prefix.central_roots()
        };
        assert!(roots(&b, Set::new()).is_empty());
        let links = Set::from([p, q]);
        assert_eq!(roots(&b, links.clone())["rail"], mid);
        b.nets.insert("rail".into(), vec![q, a, mid, p]);
        assert_eq!(roots(&b, links.clone())["rail"], mid);
        b.nets.insert("rail".into(), vec![mid, a, q, p]);
        assert!(roots(&b, links).is_empty());
    }

    #[test]
    fn rail_branch_targets_real_endpoints_on_the_matching_face() {
        let (board, mut runs, _) = bypass::tests::coupon();
        let mut deck = board.d;
        deck.copper = vec![35, 35];
        deck.dielectric = vec![1530];
        deck.min_finished_um = Some(250);
        deck.budget = 1000;
        let profile = board::two_layer::selection().unwrap();
        deck.through_um = Some(parse(&profile["drill_design"]["through_um"]).unwrap());
        let b = Board::compile(deck, &library().unwrap()).unwrap();
        let pin = |name| b.pins.iter().find(|p| p.id == name).unwrap();
        let start = pin("A.1");
        let end = pin("P.1");
        let (_, joint, face) = runs[0].lines.remove(3);
        runs[0].width_um.clear();
        let w = route::replay(&b, &runs).unwrap();
        for targets in [&[][..], &[(joint, 2)]] {
            let mut left = 1;
            assert!(seek(&w, start, Some(end), true, &mut left, targets).is_none());
            assert_eq!(left, 0);
        }
        let mut left = 1;
        let leg = seek(&w, start, Some(end), true, &mut left, &[(joint, face)]).unwrap();
        assert_eq!(left, 0);
        assert_eq!(leg.lines, [(joint, start.at, face)]);
        runs[0].lines.extend(leg.lines);
        assert!(b.verify(&runs).unwrap().is_empty());
        let solution = solve(&b, &[], false).unwrap();
        assert_eq!(solution["ok"], true, "{solution}");
    }
}
