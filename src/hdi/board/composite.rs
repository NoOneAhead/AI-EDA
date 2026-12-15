//! Orthogonal compound contacts in package-local integer micrometres.
use super::*;

fn shape([x, y, w, h]: [i32; 4]) -> Shape {
    Shape::rect(Pt(x, y), Pt(w, h))
}

// Each interval between consecutive copper edges has a constant set of
// covering rectangles. Merge the vertical spans instead of checking corners.
fn covered(target: Shape, copper: &[Shape]) -> bool {
    let mut edges = vec![target.lo.0, target.hi.0];
    for r in copper {
        edges.extend(
            [r.lo.0, r.hi.0]
                .into_iter()
                .filter(|&x| target.lo.0 < x && x < target.hi.0),
        );
    }
    edges.sort_unstable();
    edges.dedup();
    edges.windows(2).all(|x| {
        let mut spans: Vec<_> = copper
            .iter()
            .filter(|r| r.lo.0 <= x[0] && r.hi.0 >= x[1])
            .map(|r| (r.lo.1, r.hi.1))
            .collect();
        spans.sort_unstable();
        let mut y = target.lo.1;
        for (start, end) in spans {
            if start > y {
                break;
            }
            y = y.max(end);
        }
        y >= target.hi.1
    })
}

impl Land {
    pub(super) fn compound(&self) -> Res<()> {
        require(
            self.rect
                && !self.smd
                && self.pth_um.is_none()
                && self.paste_offsets.as_deref() == Some(&[])
                && self.paste == Pt(0, 0)
                && self.extra_copper_um.len() <= 64
                && (1..=64).contains(&self.paste_windows_um.len())
                && self.vip_um.len() <= 64
                && [self.size.0, self.size.1, self.mask.0, self.mask.1]
                    .into_iter()
                    .all(between)
                && self.mask.0 >= self.size.0
                && self.mask.1 >= self.size.1
                && self
                    .extra_copper_um
                    .iter()
                    .chain(&self.paste_windows_um)
                    .all(|&[x, y, w, h]| bounds(Pt(x, y)) && between(w) && between(h)),
            "composite geometry, mask or stencil",
        )?;
        let mut copper = vec![Shape::rect(Pt(0, 0), self.size)];
        copper.extend(self.extra_copper_um.iter().copied().map(shape));
        let mut used = 1;
        while used < copper.len() {
            let next = (used..copper.len())
                .find(|&i| {
                    copper[..used].iter().any(|a| {
                        let b = copper[i];
                        let dx = a.hi.0.min(b.hi.0) - a.lo.0.max(b.lo.0);
                        let dy = a.hi.1.min(b.hi.1) - a.lo.1.max(b.lo.1);
                        dx >= 0 && dy >= 0 && (dx > 0 || dy > 0)
                    })
                })
                .ok_or("E_LAND detached or point contact")?;
            copper.swap(next, used);
            used += 1;
        }
        let mut windows = vec![];
        for win in self.paste_windows_um.iter().copied().map(shape) {
            require(
                covered(win, &copper) && windows.iter().all(|&prev| !win.too_close(prev, 80)),
                "composite window outside copper or bridge",
            )?;
            windows.push(win);
        }
        Ok(())
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn cross_seam_requires_every_strip() {
        let mut pad: Land = parse(&json!({"size":[600,400],"mask":[700,500],"paste":[0,0],
            "rect":true,"paste_offsets":[],"extra_copper_um":[[500,0,400,200]],
            "paste_windows_um":[[300,0,500,150]]}))
        .unwrap();
        pad.check().unwrap();
        pad.extra_copper_um[0][0] += 1;
        assert!(pad.check().is_err());
        pad.extra_copper_um = vec![[500, -70, 400, 60], [500, 70, 400, 60]];
        assert!(pad.check().is_err());
        pad.extra_copper_um = vec![[500, 300, 400, 200]];
        pad.paste_windows_um = vec![[0, 0, 200, 100]];
        assert!(pad.check().is_err());
    }
}
