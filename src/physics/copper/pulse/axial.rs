//! Equal-length parallel conductors with equipotential ends. The analytical
//! axial Neumann kernel is integrated over the *finite* transverse cells.
//! Parallel subcurrents are free, not locked to DC fractions.
use super::*;
use rf::Z;
struct Cell {
    id: usize,
    x: f64,
    y: f64,
    w: f64,
    h: f64,
    angle: f64,
}
fn kernel(l: f64, d: f64) -> f64 {
    2e-7 * (l * (l / d).asinh() - l.hypot(d) + d)
}
fn couple(a: &Cell, b: &Cell, l: f64) -> f64 {
    let mut v = 0.;
    if std::ptr::eq(a, b) {
        // Difference density 4(1-x)(1-y); two Duffy triangles remove log pole.
        for (r, w) in volume::G {
            for (t, s) in volume::G {
                let u = r * r;
                v += w
                    * s
                    * 8.
                    * u
                    * r
                    * (1. - u)
                    * (1. - u * t)
                    * (kernel(l, (a.w * u).hypot(a.h * u * t))
                        + kernel(l, (a.w * u * t).hypot(a.h * u)))
            }
        }
    } else {
        let pt = |c: &Cell, x: f64, y: f64| {
            let (s, t) = c.angle.sin_cos();
            [
                c.x + t * c.w * x - s * c.h * y,
                c.y + s * c.w * x + t * c.h * y,
            ]
        };
        let g = [
            (-0.3872983346207417, 5. / 18.),
            (0., 8. / 18.),
            (0.3872983346207417, 5. / 18.),
        ];
        for (i, u) in g {
            for (j, t) in g {
                let [x, y] = pt(a, i, j);
                for (k, h) in g {
                    for (p, m) in g {
                        let [z, r] = pt(b, k, p);
                        v += u * t * h * m * kernel(l, (x - z).hypot(y - r))
                    }
                }
            }
        }
    }
    v
}
pub(super) fn run(q: &Value) -> V {
    let mat = ir::Material::load(q)?;
    let rho = mat.resistivity(real(q, "temp_c", 25.)?)?;
    let length = pos(q, "length_m")?;
    let mut cells = vec![];
    let ids = list(q, "ports", 16)?;
    let n = ids.len();
    let mut shapes: Vec<(f64, f64, f64, f64)> = vec![];
    for (id, b) in ids.iter().enumerate() {
        for p in list(b, "sections", 24)? {
            let x = num(p, "x_m")?;
            let y = num(p, "y_m")?;
            let nx = count(p, "columns", 8, 64)?;
            let ny = count(p, "rows", 2, 32)?;
            if cells.len() + nx * ny > 160 {
                return Err(invalid("section cells"));
            }
            let circle = p.get("inner_m").is_some();
            let t = pos(p, "thickness_m")?;
            let r = if circle { pos(p, "inner_m")? } else { 0. };
            let w = if circle {
                2. * (r + t)
            } else {
                pos(p, "width_m")?
            };
            let h = if circle { w } else { t };
            if circle && nx < 6
                || shapes.iter().any(|&(u, v, a, b)| {
                    (x - u).abs() * 2. < a + w - 1e-14 && (y - v).abs() * 2. < b + h - 1e-14
                })
            {
                return Err(invalid("section overlap or coarse wall"));
            }
            shapes.push((x, y, w, h));
            for j in 0..ny {
                for i in 0..nx {
                    let f = (i as f64 + 0.5) / nx as f64;
                    let g = (j as f64 + 0.5) / ny as f64;
                    let a = 2. * PI * f;
                    let m = r + t * g;
                    let (cx, cy, dx, angle) = if circle {
                        (
                            x + m * a.cos(),
                            y + m * a.sin(),
                            2. * PI * m / nx as f64,
                            a + PI / 2.,
                        )
                    } else {
                        (x + w * (f - 0.5), y + t * (g - 0.5), w / nx as f64, 0.)
                    };
                    cells.push(Cell {
                        id,
                        x: cx,
                        y: cy,
                        w: dx,
                        h: t / ny as f64,
                        angle,
                    })
                }
            }
        }
    }
    let m = cells.len();
    let mut l = vec![vec![0.; m]; m];
    let r = cells
        .iter()
        .map(|c| rho * length / (c.w * c.h))
        .collect::<Vec<_>>();
    for (i, a) in cells.iter().enumerate() {
        for (j, b) in cells[..=i].iter().enumerate() {
            let u = couple(a, b, length);
            l[i][j] = u;
            l[j][i] = u;
        }
    }
    em::passive(&l)?;
    let zeros = Z(0., 0.);
    let mut rows = vec![];
    for freq in list(q, "hz", 64)? {
        let f = freq
            .as_f64()
            .filter(|x| *x >= 0. && *x <= 1e12)
            .ok_or("E_HZ")?;
        let y = rf::inv(&rf::square(m, |i, j| {
            Z(if i == j { r[i] } else { 0. }, 2. * PI * f * l[i][j])
        }))?;
        let mut b = vec![vec![zeros; n]; m];
        let mut adm = vec![vec![zeros; n]; n];
        for (i, a) in cells.iter().enumerate() {
            for (j, c) in cells.iter().enumerate() {
                b[i][c.id] = b[i][c.id] + y[i][j];
                adm[a.id][c.id] = adm[a.id][c.id] + y[i][j]
            }
        }
        let z = rf::inv(&adm)?;
        if !rf::passive(rf::square(n, |i, j| Z(z[i][j].0, 0.))) {
            return Err("E_PASSIVITY section".into());
        }
        let mut currents = vec![];
        let mut peak = 0_f64;
        for j in 0..n {
            let mut total = vec![zeros; n];
            let mut loss = 0.;
            let mut ii = vec![];
            for (i, a) in cells.iter().enumerate() {
                let c = (0..n).fold(zeros, |s, k| s + b[i][k] * z[k][j]);
                total[a.id] = total[a.id] + c;
                loss += r[i] * c.abs().powi(2);
                ii.push([c.0, c.1]);
            }
            for (i, c) in total.iter().enumerate() {
                peak = peak.max((*c - Z(f64::from(i == j), 0.)).abs())
            }
            peak = peak.max((loss / z[j][j].0 - 1.).abs());
            currents.push(ii)
        }
        if !peak.is_finite() || peak > 1e-7 {
            return Err("E_CONSERVATION section".into());
        }
        let mut row = json!({"hz":f,"z":rf::dump(&z),"residual":peak});
        if q["detail"] == true {
            row["currents"] = json!(currents)
        }
        rows.push(row)
    }
    let mut out = json!({"ok":true,"passive":true,"level":3,"ports":n,"cells":m,"rho":rho,"samples":rows.len(),"first":rows[0]["z"][0][0],"last":rows.last().unwrap()["z"][0][0],"scope":"Straight quasi-static parallel strips and annular sectors only. Tangent wall cells, equipotential end faces, open partial L. No bends, displacement current, entry or die."});
    if q["detail"] == true {
        out["rows"] = json!(rows);
        out["l_h"] = json!(l);
        out["r_ohm"] = json!(r);
        out["geometry"] = json!(
            cells
                .iter()
                .map(|c| (c.id, c.x, c.y, c.w, c.h, c.angle))
                .collect::<Vec<_>>()
        );
        if q["deck"] == true {
            if m > 80 {
                return Err(invalid("deck size"));
            }
            let mut parts = vec![];
            for (i, a) in cells.iter().enumerate() {
                parts.push(json!({"type":"R","id":format!("r{i}"),"p":format!("p{}",a.id),"n":format!("b{i}"),"value":r[i]}));
                parts.push(json!({"type":"L","id":format!("l{i}"),"p":format!("b{i}"),"n":"0","value":l[i][i]}));
                for j in 0..i {
                    parts.push(json!({"type":"K","id":format!("k{i}_{j}"),"a":format!("l{i}"),"b":format!("l{j}"),"value":l[i][j]/(l[i][i]*l[j][j]).sqrt()}))
                }
            }
            out["parts"] = json!(parts)
        }
    }
    Ok(out)
}
