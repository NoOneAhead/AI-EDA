use super::*;
use std::fmt::Write;
// Search space consists of movable groups. Connector banks follow the number of
// strips that fit the outline. Only mounting keepouts are fixed mechanical inputs.
pub fn compose(p: &V, fw: &V, n: usize, link: &str, trial: usize) -> Res<V> {
    assemble(p, fw, n, link, trial, &V::Null)
}
pub fn assemble(p: &V, fw: &V, n: usize, link: &str, trial: usize, options: &V) -> Res<V> {
    let w = num(&p["max_mm"][0]);
    let h = num(&p["max_mm"][1]);
    let mut request = json!({"module":"scanner","params":{"count":n,"driver":link,"end":p["bus"]["role"]=="end"},"mux":fw["pins"],"directions":{"SWDIO":"io","TX":"output","RUN":"output","DIR":"output"}});
    for key in ["definitions", "lock"] {
        if let Some(v) = options.get(key) {
            request[key] = v.clone()
        }
    }
    let c = hierarchy::Circuit::compile(&request)?;
    let mut zones = Map::new();
    zones.insert("local".into(), String::new());
    let mut zone = |k: &str, x: f64, y: f64, a: f64, b: f64| {
        zones.insert(
            k.into(),
            format!(
                "{:.3}mm,{:.3}mm,{:.3}mm,{:.3}mm",
                x * w,
                y * h,
                a * w,
                b * h
            ),
        );
    };
    let split = [0.59, 0.56, 0.62, 0.55][trial / 8 % 4];
    zone("supply", 0.69, 0.01, 0.94, 0.28);
    zone("reference", 0.32, 0.1, 0.60, 0.90);
    zone("mcu", split - 0.08, 0.27, 0.85, 0.74);
    zone("bus", 0.76, 0.44, 0.98, 0.85);
    zone("bus_edge", 0.87, 0.4, 1., 0.88);
    zone("debug", 0.50, 0.74, 0.90, 1.);
    for i in 0..n {
        let row = if (trial / 8).is_multiple_of(2) {
            i
        } else {
            n - 1 - i
        };
        let mid = 0.08 + 0.84 * (row as f64 + 0.5) / n as f64;
        let span = (0.65 / n as f64).max(0.15);
        zone(
            &format!("input{i}"),
            0.,
            (mid - span).max(0.),
            0.14,
            (mid + span).min(1.),
        );
        zone(
            &format!("afe{i}"),
            0.095,
            (mid - span).max(0.),
            split,
            (mid + span).min(1.),
        );
    }
    let (x, y) = (
        (w * 1e3).round() as i32 - 4000,
        (h * 1e3).round() as i32 - 4000,
    );
    let holes=[[4000,4000],[x,4000],[4000,y],[x,y]].iter().enumerate().map(|(i,at)|json!({"id":format!("H{i}"),"at":at,"diameter":3200,"guard":7000,"type":"NPTH"})).collect::<Vec<_>>();
    let mech = json!({"holes":holes,"test":{"mode":"bed","face":"top","nets":c.test,"add":c.test}});
    let pair_rule = if p["bus"]["role"] == "end" {
        "hard match A,B max=8mm"
    } else {
        "hard diff A,B max=8mm spacing=4mm"
    };
    let mut src = format!(
        "board acquisition = rect({w:.3}mm,{h:.3}mm) | layers(4)\nmanufacture {mech}\nlayer L1 signal ref=L2\nlayer L2 ground net=GND\nlayer L3 power net=VCC\nlayer L4 signal ref=L3\ndielectric L1 thickness=0.18mm er=4.2\ndielectric L2 thickness=1.10mm er=4.2\ndielectric L3 thickness=0.18mm er=4.2\nrules cluster=bypass grid=0.125mm width=0.200mm gap=0.200mm edge=0.400mm via=0.600mm drill=0.300mm angles=45 strategy=balanced\nvariant = {}\nclass rail power width=0.250mm gap=0.200mm = VIN,VCC,GND\npath A,B priority=120 max_vias=4\n{pair_rule}\npath SWCLK priority=90 max_vias=4\n",
        trial % 8
    );
    for i in 0..n {
        writeln!(
            src,
            "path ADC{i} priority=100 max_vias=6\nhard length ADC{i} max={w:.3}mm"
        )
        .unwrap()
    }
    c.render(&zones, &mut src)?;
    let mut net = c.net();
    net["source"] = json!(src);
    net["zones"] = json!(zones);
    net["holes"] = json!(holes);
    net["trial"] = json!(trial);
    Ok(net)
}
