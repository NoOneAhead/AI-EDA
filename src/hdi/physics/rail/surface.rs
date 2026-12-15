//! Board surface statistics beneath selected component courtyards.
//! Uses the converged conductor solution, never a junction/air estimate.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    parts: Vec<String>,
    #[serde(default)]
    cells: bool,
}

struct Window {
    id: String,
    layer: usize,
    rect: Shape,
    // Board intersection in um, high edge excluded.
    cut: [i32; 4],
}
pub(super) struct Probe {
    windows: Vec<Window>,
    cells: bool,
}

impl Window {
    fn new(id: String, (rect, layer): (Shape, usize), m: &Mesh) -> Res<Self> {
        let size = Pt(m.nx as i32 * m.pitch, m.ny as i32 * m.pitch);
        let cut = [
            rect.lo.0.max(0),
            rect.lo.1.max(0),
            rect.hi.0.min(size.0),
            rect.hi.1.min(size.1),
        ];
        require(
            rect.radius == 0 && cut[2] > cut[0] && cut[3] > cut[1],
            "empty thermal footprint",
        )?;
        Ok(Self {
            id,
            layer,
            rect,
            cut,
        })
    }
    fn sample(&self, mesh: &Mesh, rise: &[f64], ambient: f64, detail: bool) -> V {
        let h = mesh.pitch;
        let [x0, y0, x1, y1] = self.cut;
        let mut total = 0_i64;
        let mut integral = 0.0;
        let mut min = f64::INFINITY;
        let mut max = f64::NEG_INFINITY;
        let mut hotspot = Pt(0, 0);
        let mut cells = Vec::new();
        let mut count = 0;
        for y in y0 / h..=(y1 - 1) / h {
            for x in x0 / h..=(x1 - 1) / h {
                let dx = x1.min((x + 1) * h) - x0.max(x * h);
                let dy = y1.min((y + 1) * h) - y0.max(y * h);
                let area = i64::from(dx) * i64::from(dy);
                let i = mesh.cell((Pt(x * h, y * h), self.layer));
                let t = ambient + rise[i];
                require(area > 0 && t.is_finite(), "invalid board surface")?;
                let center = mesh.center(i).0;
                if t > max {
                    max = t;
                    hotspot = center;
                }
                min = min.min(t);
                total += area;
                count += 1;
                integral += area as f64 * t;
                if detail {
                    cells.push((center, area, t));
                }
            }
        }
        require(
            total == i64::from(x1 - x0) * i64::from(y1 - y0),
            "surface quadrature",
        )?;
        let mut report = json!({"layer":self.layer, "courtyard_um":[self.rect.lo,self.rect.hi],
            "on_board_um":self.cut,"area_um2":total,"count":count,
            "min_c":min,"mean_c":integral/total as f64,"max_c":max,"hotspot_cell_um":hotspot});
        if detail {
            report["cells"] = json!(cells);
        }
        Ok(report)
    }
}

pub(super) fn prepare(b: &Board, m: &Mesh, q: &Value) -> Res<Option<Probe>> {
    let Some(item) = q.get("surface") else {
        return Ok(None);
    };
    let req: Request = parse(item)?;
    let keys: Set<_> = req.parts.iter().collect();
    require(
        !keys.is_empty() && keys.len() <= 128 && keys.len() == req.parts.len(),
        "unique surface parts, max 128",
    )?;
    let windows =
        b.d.parts
            .iter()
            .zip(&b.bodies)
            .filter(|(p, _)| keys.contains(&p.id))
            .map(|(p, &body)| Window::new(p.id.clone(), body, m))
            .collect::<Res<Vec<_>>>()?;
    require(windows.len() == keys.len(), "unknown surface part")?;
    if req.cells {
        let h = m.pitch;
        let size = windows
            .iter()
            .map(|w| {
                let [a, b, x, y] = w.cut;
                (((x - 1) / h - a / h + 1) as usize) * (((y - 1) / h - b / h + 1) as usize)
            })
            .sum::<usize>();
        require(size <= 32768, "surface detail budget")?;
    }
    Ok(Some(Probe {
        windows,
        cells: req.cells,
    }))
}
impl Probe {
    pub(super) fn report(&self, m: &Mesh, rise: &[f64], ambient: f64, solved: bool) -> V {
        if !solved {
            return Ok(json!({"status":"not_converged","qualified":false}));
        }
        let mut parts = Map::new();
        for w in &self.windows {
            parts.insert(&w.id, w.sample(m, rise, ambient, self.cells)?);
        }
        Ok(
            json!({"status":"sampled","pitch_um":m.pitch,"ambient_c":ambient,
            "scope":"Board face over positive-area courtyard overlap. Cell values use the final thermal solve. Area-weighted mean. No ambient-air, case, junction or temperature-rating inference.",
            "parts":parts,"qualified":false,"measured":false}),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn clipped_off_centre_on_the_back_face() {
        let m = Mesh {
            refine: 1,
            pitch: 200,
            nx: 2,
            ny: 2,
        };
        let rect = Shape::rect(Pt(100, 200), Pt(400, 200));
        let w = Window::new("sample".into(), (rect, 2), &m).unwrap();
        let samples = [200., 300., 400., 500., 4., 2., -1., 7.];
        let v = w.sample(&m, &samples, 21., true).unwrap();
        assert_eq!(v["hotspot_cell_um"], json!([300, 300]));
        assert_eq!(v["area_um2"], 60000);
        assert_eq!(v["min_c"], 20.);
        assert_eq!(v["max_c"], 28.);
        assert_eq!(v["mean_c"], 23.5);
        assert_eq!(v["cells"][3], json!([[300, 300], 10000, 28.]));
        assert_eq!(v["count"], 4);
        let probe = Probe {
            windows: vec![w],
            cells: false,
        };
        assert!(
            probe
                .report(&m, &samples, 21., false)
                .unwrap()
                .get("parts")
                .is_none()
        );
    }
    #[test]
    fn aligned_boundary_has_no_sliver_or_external_hotspot() {
        let m = Mesh {
            refine: 1,
            pitch: 200,
            nx: 2,
            ny: 2,
        };
        let w = Window::new(
            "sample".into(),
            (Shape::rect(Pt(100, 100), Pt(200, 200)), 1),
            &m,
        )
        .unwrap();
        let v = w.sample(&m, &[1., 40., 40., 40.], 25., false).unwrap();
        assert_eq!(v["count"], 1);
        assert_eq!(v["mean_c"], 26.);
        assert!(v.get("cells").is_none());
        assert!(
            Window::new(
                "outside".into(),
                (Shape::rect(Pt(500, 100), Pt(200, 200)), 1),
                &m
            )
            .is_err()
        );
    }
}
