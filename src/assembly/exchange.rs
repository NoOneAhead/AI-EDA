//! On-demand surfaces and headless exchange.
use super::*;
use std::io::Write;
pub fn section(s: &Scene, q: &Value) -> Res<Value> {
    let norm = V::parse(&q["normal"])?;
    ensure(norm.norm() > EPS, "plane normal")?;
    let norm = norm.unit();
    let plane = num(&q["offset_um"])?;
    let mut paths = vec![];
    for a in s
        .nodes
        .iter()
        .filter(|n| q.get("target").is_none_or(|k| n.matches(string(k))))
    {
        let surface = a.shape.surface()?;
        for t in surface.faces {
            let pts = t.map(|i| a.frame.point(surface.pts[i]));
            let mut seg = vec![];
            for i in 0..3 {
                let (p, r) = (pts[i], pts[(i + 1) % 3]);
                let (x, y) = (norm.dot(p) - plane, norm.dot(r) - plane);
                if x.abs() <= EPS {
                    seg.push(p.a())
                } else if y.abs() > EPS && x.signum() != y.signum() {
                    seg.push((p + (r - p) * (x / (x - y))).a())
                }
            }
            if seg.len() == 2 {
                paths.push(json!({"id":a.id,"segment":seg}))
            }
        }
    }
    let mut v = page(paths.into_iter(), q);
    v["surface"] = json!("tessellated, coplanar triangles omitted");
    Ok(v)
}
fn publish(dir: &Path, name: &str, b: &[u8]) -> Res<()> {
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(dir.join(name))
        .map_err(|e| e.to_string())?;
    f.write_all(b)
        .and_then(|_| f.sync_all())
        .map_err(|e| e.to_string())
}
fn color(role: &str) -> [u8; 3] {
    match role {
        "pcb" => [15, 117, 104],
        "pad" | "pin" => [239, 185, 93],
        "component" => [44, 58, 76],
        "probe" | "driver" | "plug" => [26, 164, 215],
        "post" | "shaft" | "head" | "washer" => [152, 171, 191],
        "wall" | "lid" | "base" => [99, 136, 174],
        _ => [162, 121, 209],
    }
}
fn u32le(bytes: &mut Vec<u8>, n: usize) {
    bytes.extend_from_slice(&(n as u32).to_le_bytes());
}
fn point(bytes: &mut Vec<u8>, p: V) {
    for c in p.a() {
        bytes.extend_from_slice(&(c as f32).to_le_bytes())
    }
}
fn models(scene: &Scene) -> Res<(Vec<u8>, Vec<u8>, Value)> {
    let mut bin = vec![];
    let mut stl = vec![0u8; 84];
    stl[..12].copy_from_slice(b"AI-EDA mm Z+");
    let (mut views, mut access, mut meshes, mut nodes, mut materials) =
        (vec![], vec![], vec![], vec![], vec![]);
    let mut cache = BTreeMap::new();
    let mut surfaces: Vec<Surface> = vec![];
    let mut payload = vec![];
    let mut instances = vec![];
    let mut count = 0;
    for n in &scene.nodes {
        let rgb = color(n.kind());
        let key = (Rc::as_ptr(&n.shape), rgb);
        let idx = if let Some(&i) = cache.get(&key) {
            i
        } else {
            let i = surfaces.len();
            let s = n.shape.surface()?;
            let start = bin.len();
            let (mut lo, mut hi) = (s.pts[0] * 1e-6, s.pts[0] * 1e-6);
            for v in &s.pts {
                let p = *v * 1e-6;
                point(&mut bin, p);
                lo = lo.min(p);
                hi = hi.max(p)
            }
            views.push(
                json!({"buffer":0,"byteOffset":start,"byteLength":bin.len()-start,"target":34962}),
            );
            access.push(json!({"bufferView":i*2,"componentType":5126,"count":s.pts.len(),"type":"VEC3","min":lo.a().map(|x|x as f32),"max":hi.a().map(|x|x as f32)}));
            let start = bin.len();
            for t in &s.faces {
                for v in t {
                    u32le(&mut bin, *v)
                }
            }
            views.push(
                json!({"buffer":0,"byteOffset":start,"byteLength":bin.len()-start,"target":34963}),
            );
            access.push(json!({"bufferView":i*2+1,"componentType":5125,"count":s.faces.len()*3,"type":"SCALAR"}));
            meshes.push(json!({"primitives":[{"attributes":{"POSITION":i*2},"indices":i*2+1,"material":i}]}));
            let [r, g, b] = rgb.map(|x| x as f64 / 255.);
            materials.push(json!({"doubleSided":true,"pbrMetallicRoughness":{"baseColorFactor":[r,g,b,1.0],"metallicFactor":0.1,"roughnessFactor":0.72}}));
            payload.push(json!([
                s.pts.iter().map(|p| p.a()).collect::<Vec<_>>(),
                s.faces,
                rgb
            ]));
            cache.insert(key, i);
            surfaces.push(s);
            i
        };
        let s = &surfaces[idx];
        let f = n.frame;
        let mut matrix = vec![];
        for (p, w) in [(f.x, 0.), (f.y, 0.), (f.z, 0.), (f.p * 1e-6, 1.)] {
            matrix.extend([p.0, p.2, -p.1, w])
        }
        nodes.push(json!({"name":n.id,"mesh":idx,"matrix":matrix,"extras":{"role":n.kind(),"owner":n.owner(),"net":n.meta["net"],"temporary":n.passive()}}));
        count += s.faces.len();
        ensure(count <= 3_000_000, "export exceeds triangle budget")?;
        let mirrored = f.det() < 0.;
        for &face in &s.faces {
            let [a, mut b, mut c] = face.map(|i| f.point(s.pts[i]) * 0.001);
            if mirrored {
                std::mem::swap(&mut b, &mut c)
            }
            point(&mut stl, (b - a).cross(c - a).unit());
            for p in [a, b, c] {
                point(&mut stl, p)
            }
            stl.extend([0, 0]);
        }
        instances.push(json!({"id":n.id,"role":n.kind(),"owner":n.owner(),"net":n.meta["net"],"mesh":idx,"frame":f.data(),"quality":n.meta["quality"],"bounds":n.bounds.data(),"tools":n.passive()&&n.kind()!="pad","size":n.bounds.size().a()}));
    }
    stl[80..84].copy_from_slice(&(count as u32).to_le_bytes());
    let doc = json!({"asset":{"version":"2.0","generator":"AI-EDA","extras":{"revision":scene.revision,"map":"X,Z,-Y metres"}},"scene":0,"scenes":[{"nodes":(0..nodes.len()).collect::<Vec<_>>()}],"nodes":nodes,"meshes":meshes,"materials":materials,"buffers":[{"byteLength":bin.len()}],"bufferViews":views,"accessors":access});
    let mut j = doc.to_string().into_bytes();
    while !j.len().is_multiple_of(4) {
        j.push(b' ')
    }
    let mut glb = b"glTF".to_vec();
    u32le(&mut glb, 2);
    u32le(&mut glb, 28 + j.len() + bin.len());
    u32le(&mut glb, j.len());
    glb.extend(b"JSON");
    glb.extend(j);
    u32le(&mut glb, bin.len());
    glb.extend(b"BIN\0");
    glb.extend(bin);
    Ok((
        glb,
        stl,
        json!({"meshes":payload,"instances":instances,"faces":count}),
    ))
}
pub fn write(s: &mut Scene, q: &Value) -> Res<Value> {
    use sha2::{Digest, Sha256};
    let target = Path::new(text(&q["out"])?);
    let mut report = s.check(&json!({"view":"full"}))?;
    report.as_object_mut().unwrap().remove("stats");
    if let Some(rows) = q.get("measure") {
        ensure(
            rows.is_array() && arr(rows).len() <= 128,
            "measurement pair list",
        )?;
        let mut measurements = vec![];
        for row in arr(rows) {
            ensure(arr(row).len() == 2, "measurement pair")?;
            let mut v = s.query("distance", &json!({"a":row[0],"b":row[1]}))?;
            v["a"] = row[0].clone();
            v["b"] = row[1].clone();
            measurements.push(v);
        }
        report["measures"] = json!(measurements);
    }
    let parts = s.nodes.iter().map(|n| n.data(true)).collect::<Vec<_>>();
    let ir = json!({"schema":"AI-EDA/assembly/1","unit":"um","design":s.design,"revision":s.revision,"locks":s.source,"board":s.board,"objects":parts,"motions":s.motions});
    let (glb, stl, mut data) = models(s)?;
    data["report"] = report.clone();
    let html =
        include_str!("viewer.html").replace("__SCENE__", &data.to_string().replace('<', "\\u003c"));
    let tmp = crate::job::review::stage3(target)?;
    let mut manifest = json!({"revision":s.revision,"engine":env!("CARGO_PKG_VERSION"),"triangles":data["faces"],"glb":"m, X Z -Y","stl":"mm, Z up, multiple shells, includes fixtures"});
    for (name, bytes) in [
        ("assembly.json", ir.to_string().into_bytes()),
        ("assembly.glb", glb),
        ("assembly.stl", stl),
        ("index.html", html.into_bytes()),
        ("report.json", report.to_string().into_bytes()),
    ] {
        manifest["sha256"][name] = json!(format!("{:x}", Sha256::digest(&bytes)));
        if name != "report.json" {
            publish(&tmp, name, &bytes)?
        }
    }
    publish(&tmp, "manifest.json", manifest.to_string().as_bytes())?;
    crate::job::review::finish3(&tmp, target, "report.json", &report)?;
    Ok(
        json!({"out":target,"status":report["status"],"revision":s.revision,"triangles":data["faces"]}),
    )
}
