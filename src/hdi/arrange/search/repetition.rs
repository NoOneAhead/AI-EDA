//! Match pin-to-pin translations between repeated channels. Only the
//! position of already placed real parts supplies a relative anchor.
use super::*;

#[derive(Copy, Clone, PartialEq, Eq, PartialOrd, Ord)]
pub(super) struct Peer {
    port: usize,
    other_port: usize,
    other_device: usize,
}

fn relate(rows: &[(usize, usize)], lists: &mut [Set<Peer>]) {
    // A bus shared with other ports, or one chip serving several channels,
    // cannot define a translation between separate device bodies.
    if !(2..=24).contains(&rows.len())
        || rows.iter().map(|v| v.0).collect::<Set<_>>().len() != rows.len()
        || rows.iter().map(|v| v.1).collect::<Set<_>>().len() != rows.len()
    {
        return;
    }
    for &(port, i) in rows {
        for &(other_port, other_device) in rows {
            if i != other_device {
                lists[i].insert(Peer {
                    port,
                    other_port,
                    other_device,
                });
            }
        }
    }
}

pub(super) fn match_ports(
    d: &Deck,
    poses: &[Vec<Pose>],
    nets: &Map<String, Vec<Ref>>,
    near: &[(Ref, Ref, i32, i32)],
) -> Vec<Set<Peer>> {
    let mut links = vec![Set::new(); d.parts.len()];
    if d.rules.repeat_weight.is_none() {
        return links;
    }
    let mut groups = Map::new();
    for (signal, pads) in nets {
        if !(2..=6).contains(&pads.len())
            || signal == &d.ground
            || d.planes.values().any(|n| n == signal)
        {
            continue;
        }
        let mut edge = pads
            .iter()
            .filter(|p| d.rules.edge.contains_key(&d.parts[p.0].id));
        let Some(&(port, Some(site))) = edge.next() else {
            continue;
        };
        if edge.next().is_some() {
            continue;
        }
        let plug = &d.parts[port];
        let [(side, _, turn)] = d.rules.edge[&plug.id].as_slice() else {
            continue;
        };
        let Some(pkg) = &plug.package else { continue };
        if !pkg.source["mating"].is_object()
            && !pkg.sites.iter().all(|p| p.1.starts_with("CONTACT"))
        {
            continue;
        }
        let pin = &poses[port][0].pins[site];
        for &(i, idx) in pads {
            if i == port {
                continue;
            }
            let Some(k) = idx else { continue };
            let part = &d.parts[i];
            let Some(fp) = &part.package else { continue };
            let target = &poses[i][0].pins[k];
            let (Some(a), Some(b)) = (
                pin.id.strip_prefix(&plug.id),
                target.id.strip_prefix(&part.id),
            ) else {
                continue;
            };
            let numbers = (a, b);
            let key = (
                &plug.mpn,
                &pkg.kind,
                side,
                turn,
                plug.bottom,
                numbers,
                &part.mpn,
                &fp.kind,
                part.bottom,
            );
            groups.entry(key).or_insert_with(Vec::new).push((port, i));
        }
    }
    for group in groups.values() {
        relate(group, &mut links);
    }
    attachments(d, poses, near, &mut links);
    links
}

// Propagate exactly one hop along a declared pin proximity constraint.
// A common rail alone is never enough to infer a decoupler's owner.
fn attachments(
    d: &Deck,
    poses: &[Vec<Pose>],
    near: &[(Ref, Ref, i32, i32)],
    links: &mut [Set<Peer>],
) {
    let mut by_owner = vec![Map::new(); d.parts.len()];
    let mut degree = vec![0; d.parts.len()];
    for &(a, b, _, limit) in near {
        degree[a.0] += 1;
        degree[b.0] += 1;
        for ((owner, site), (child, other)) in [(a, b), (b, a)] {
            let (Some(k), Some(j)) = (site, other) else {
                continue;
            };
            let p = &d.parts[child];
            if links[owner].is_empty()
                || !links[child].is_empty()
                || d.rules.edge.contains_key(&p.id)
            {
                continue;
            }
            let Some(pkg) = &p.package else { continue };
            let source = &poses[owner][0].pins[k];
            let load = &poses[child][0].pins[j];
            if source.net.is_empty() || source.net != load.net {
                continue;
            }
            let (Some(a), Some(b)) = (
                source.id.strip_prefix(&d.parts[owner].id),
                load.id.strip_prefix(&p.id),
            ) else {
                continue;
            };
            let key = (a, b, limit, &p.mpn, &pkg.kind, p.bottom);
            by_owner[owner]
                .entry(key)
                .or_insert_with(Vec::new)
                .push(child);
        }
    }
    for (owner, devices) in by_owner.iter().enumerate() {
        let peers: Set<_> = links[owner].iter().map(|p| p.other_device).collect();
        for (key, group) in devices {
            let [child] = group.as_slice() else { continue };
            if degree[*child] != 1 {
                continue;
            }
            for &other in &peers {
                if let Some([target]) = by_owner[other].get(key).map(Vec::as_slice)
                    && degree[*target] == 1
                    && child != target
                {
                    links[*child].insert(Peer {
                        port: owner,
                        other_port: other,
                        other_device: *target,
                    });
                }
            }
        }
    }
}

impl Scene<'_> {
    pub(super) fn repeats<'a>(
        &'a self,
        state: &'a State,
        i: usize,
    ) -> impl Iterator<Item = (Pt, i32)> + 'a {
        self.repeated[i].iter().filter_map(|link| {
            let peer = state[link.other_device]?;
            let a = state[link.port]?;
            let b = state[link.other_port]?;
            if self.poses[link.port][a.r].rot != self.poses[link.other_port][b.r].rot {
                return None;
            }
            let displacement = a.at.minus(b.at);
            Some((
                peer.at.plus(displacement),
                self.poses[link.other_device][peer.r].rot,
            ))
        })
    }
    pub(super) fn repeat_cost(&self, state: &State, i: usize, seat: Seat, pose: &Pose) -> i64 {
        let Some(weight) = self.d.rules.repeat_weight else {
            return 0;
        };
        let mut cost = 0i64;
        let mut count = 0;
        for (goal, angle) in self.repeats(state, i) {
            let offset = seat.at.taxicab(goal).min(5000);
            cost += i64::from(offset + if angle == pose.rot { 0 } else { 2000 });
            count += 1;
        }
        // Multiple ports may have incompatible pitches. Bound the influence
        // per device and retain all original fallback seats.
        cost * i64::from(weight) / count.max(1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn shared_owner_or_ambiguous_pad_cannot_define_a_match() {
        let mut links = vec![Set::new(); 8];
        relate(&[(0, 2), (1, 2)], &mut links);
        relate(&[(0, 2), (0, 3)], &mut links);
        assert!(links.iter().all(Set::is_empty));
        relate(&[(0, 2), (1, 3), (4, 5)], &mut links);
        relate(&[(0, 2), (1, 3)], &mut links);
        assert_eq!(links[2].len(), 2);
        assert_eq!(links[3].len(), 2);
        assert!(links[2].contains(&Peer {
            port: 0,
            other_port: 1,
            other_device: 3
        }));
    }
}
