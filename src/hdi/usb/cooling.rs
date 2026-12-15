//! Opt-in, symmetric USB stack and capped through-hole array for one grounded
//! exposed pad. Never mutate a library footprint, solder mask or stencil.
use super::*;

#[derive(Deserialize, Serialize, Copy, Clone)]
#[serde(deny_unknown_fields)]
pub(in crate::hdi) struct Cooling {
    pub outer_copper_um: i32,
    pub inner_copper_um: i32,
    pub vip_grid: usize,
    #[serde(default)]
    pub antipad_reserve: bool,
}

impl Cooling {
    fn core(self, h: i32) -> Res<i32> {
        require(
            matches!(self.outer_copper_um, 18 | 35)
                && matches!(self.inner_copper_um, 35 | 70)
                && (1..=3).contains(&self.vip_grid)
                && (40..=344).contains(&h),
            "USB thermal process",
        )?;
        let core = 800 - 2 * (h + self.outer_copper_um + self.inner_copper_um);
        require(core >= 80, "USB thermal core below 80 um")?;
        Ok(core)
    }

    fn holes(self, size: Pt, drill: [i32; 3]) -> Res<Vec<[i32; 5]>> {
        let [tool, finished, land] = drill;
        require(
            drill == [340, 300, 600]
                && between(size.0)
                && between(size.1)
                && (1..=3).contains(&self.vip_grid),
            "USB thermal via profile",
        )?;
        // Reserve 350 um beyond the land, including at the pin-1 corner.
        // Derive the lattice from the eligible pad. Retain the same pitch
        // for a sparser trial, so a single hole is always at the centre.
        let pitch = (size.0.min(size.1) - land - 2 * 350) / 200 * 100;
        require(pitch >= land + 200, "USB thermal via clearance")?;
        let n = self.vip_grid as i32;
        let offset = |i: i32| (2 * i + 1 - n) * pitch / 2;
        Ok((0..n)
            .flat_map(|i| (0..n).map(move |j| [offset(i), offset(j), tool, finished, land]))
            .collect())
    }

    pub(super) fn apply(
        self,
        h: i32,
        board: &mut Value,
        parts: &mut [Value],
        mpn: &str,
    ) -> Res<()> {
        let core = self.core(h)?;
        let mut owners = parts.iter_mut().filter(|p| p["mpn"] == mpn);
        let part = owners.next().ok_or("E_USB no thermal device")?;
        require(owners.next().is_none(), "USB ambiguous bridge")?;
        let package: Package = parse(&part["package"])?;
        let mut pads = package.sites.iter().filter(|(pin, _, role, _, group)| {
            role == "ground"
                && part["bind"][pin] == board["ground"]
                && package.lands.get(group).is_some_and(|l| {
                    l.rect && l.paste_offsets.as_ref().is_some_and(|v| v.len() > 1)
                })
        });
        let (_, _, _, _, key) = pads.next().ok_or("E_USB no grounded exposed pad")?;
        require(pads.next().is_none(), "USB ambiguous exposed pad")?;
        let pad = &package.lands[key];
        require(
            pad.vip_um.is_empty() && pad.pth_um.is_none() && pad.extra_copper_um.is_empty(),
            "USB occupied thermal pad",
        )?;
        let array = self.holes(pad.size, parse(&board["through_um"])?)?;
        part["package"]["lands"][key]["vip_um"] = json!(array);
        let (o, i) = (self.outer_copper_um, self.inner_copper_um);
        board["copper"] = json!([o, i, i, o]);
        board["dielectric"] = json!([h, core, h]);
        Ok(())
    }
}

fn target(b: &Board, net: &str, v: &Via) -> Option<i32> {
    let alien = v
        .layers()
        .any(|layer| b.d.planes.get(&layer).is_some_and(|k| k != net));
    alien.then_some(v.land + 2 * (b.d.gap + 2 * b.proc.etch))
}

/// Annular clearance to a plane can shrink at both copper boundaries.
/// Check all barrels, including those added by test access and packages.
pub(in crate::hdi) fn check_plane(b: &Board, runs: &[Run]) -> Res<()> {
    for (net, v) in b.barrels(runs) {
        if let Some(d) = target(b, net, v) {
            require(v.anti >= d, "plane antipad reserve lost")?;
        }
    }
    Ok(())
}

/// Preserve the generated route history, then enlarge each foreign-plane
/// antipad and re-evaluate the actual geometry, link and physical reports.
/// A failed replay rejects the thermal branch, never the original geometry.
pub(super) fn reserve(r: &mut Value, input: &Value, lib: &Value) -> V {
    let b = Board::compile(parse(&r["board"])?, lib)?;
    let mut runs: Vec<Run> = parse(&r["routes"])?;
    let mut edits = vec![];
    for run in &mut runs {
        for v in &mut run.vias {
            if let Some(d) = target(&b, &run.net, v)
                && d > v.anti
            {
                edits.push(json!({"net":run.net,"at":v.at,"from":v.anti,"to":d,
                    "before_um":(v.anti-d)/2,"after_um":0}));
                v.anti = d;
            }
        }
    }
    let original = r["revision"].clone();
    require(b.verify(&runs)?.is_empty(), "plane antipad rerouting")?;
    check_plane(&b, &runs)?;
    let link = pair::link::audit(&b, &runs, input, &[])?;
    require(link["ok"] == true, "plane antipad link")?;
    r["link"] = link;
    r["coupled"] = json!(pair::review(&b, &runs)?);
    r["return_risk"] = json!(physics::risk(&b, &runs));
    r["physics"] = physics::report(&b, &runs);
    r["routes"] = json!(runs);
    r["revision"] = json!(session::digest(r));
    Ok(
        json!({"before_revision":original,"revision":r["revision"],"edits":edits,
        "etch_um":b.proc.etch,"gap_um":b.d.gap,
        "basis":"Per-boundary etch on annular land and alien plane clearance. Registration, mask and manufacturing capability unconfirmed."}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn profile(n: usize) -> Cooling {
        Cooling {
            outer_copper_um: 35,
            inner_copper_um: 70,
            vip_grid: n,
            antipad_reserve: true,
        }
    }

    #[test]
    fn homogeneous_barrels_in_exposed_pad() {
        for n in 1..=3 {
            let c = profile(n);
            for h in [40, 77, 90, 255] {
                assert_eq!(2 * (h + 35 + 70) + c.core(h).unwrap(), 800);
            }
            let v = c.holes(Pt(3350, 3350), [340, 300, 600]).unwrap();
            assert_eq!(v.len(), n * n);
            for &[x, y, t, f, l] in &v {
                assert_eq!([t, f, l], [340, 300, 600]);
                assert!(x.abs().max(y.abs()) + l / 2 + 350 <= 1675);
                assert!(v.contains(&[-x, -y, t, f, l]));
            }
        }
    }

    #[test]
    fn reject_unavailable_process() {
        let c = profile(3);
        for h in [i32::MIN, 39, 256, i32::MAX] {
            assert!(c.core(h).is_err());
        }
        for n in [0, 4, usize::MAX] {
            assert!(profile(n).core(76).is_err());
        }
        assert!(
            Cooling {
                inner_copper_um: 105,
                ..c
            }
            .core(77)
            .is_err()
        );
        assert!(c.holes(Pt(2300, 3350), [340, 300, 600]).is_err());
        assert!(c.holes(Pt(3350, 3350), [340, 200, 600]).is_err());
    }
}
