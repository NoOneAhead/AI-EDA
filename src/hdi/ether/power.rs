//! Share the buck selector and land generator. Preserve the land keepout
//! independently of all floorplanning and route choices.
use super::*;

use assembly::power::import;

pub(super) fn load(b: &mut Book, q: &Request) -> V {
    let d = buck::electrical(
        q.vin_v,
        q.ambient_c,
        q.max_rise_k,
        0.03,
        &[
            buck::Output {
                voltage_v: 5.,
                rated_a: 0.2,
            },
            buck::Output {
                voltage_v: 3.3,
                rated_a: 1.0,
            },
        ],
    )?;
    for branch in d["branches"].as_array().ok_or("E_BUCK branches")? {
        for k in ["regulator", "inductor", "top", "bottom", "input_hf", "boot"] {
            import(b, &d, text(branch, k)?)?
        }
        for k in ["input_caps", "output_caps"] {
            for c in parse::<Vec<String>>(&branch[k])? {
                import(b, &d, &c)?
            }
        }
    }
    Ok(d)
}

pub(super) fn build(sys: &mut System, d: &Value) -> Res<()> {
    sys.header("JPWR", "two", &[("VIN", "source"), ("GND", "source")])?;
    for (branch, rail) in d["branches"]
        .as_array()
        .ok_or("E_BUCK branches")?
        .iter()
        .zip(["V5", "V33"])
    {
        let s = text(branch, "id")?;
        let (sw, fb, boot) = (&format!("SW{s}"), &format!("FB{s}"), &format!("BOOT{s}"));
        let u = format!("U{s}");
        sys.add(
            &u,
            text(branch, "regulator")?,
            &["GND", sw, "VIN", fb, "VIN", boot],
        )?;
        let mut nearby = vec![];
        for (tag, mpn, net1, net2) in [
            (
                "I0",
                parse::<String>(&branch["input_caps"][0])?,
                "VIN",
                "GND",
            ),
            ("I1", parse(&branch["input_caps"][1])?, "VIN", "GND"),
            ("C", parse(&branch["input_hf"])?, "VIN", "GND"),
            ("B", parse(&branch["boot"])?, boot, sw),
            ("L", parse(&branch["inductor"])?, sw, rail),
            ("O0", parse(&branch["output_caps"][0])?, rail, "GND"),
            ("O1", parse(&branch["output_caps"][1])?, rail, "GND"),
            ("T", parse(&branch["top"])?, rail, fb),
            ("R", parse(&branch["bottom"])?, fb, "GND"),
        ] {
            let id = format!("{tag}{s}");
            sys.add(&id, &mpn, &[net1, net2])?;
            if tag == "L" {
                sys.feed(2)?;
                sys.keepout[&id] = d["parts"][&mpn]["route_keepout_um"].clone();
            }
            nearby.push(id);
        }
        sys.group(&u, "switching", None, &nearby);
        sys.near
            .push(json!([format!("{u}.3"), format!("C{s}"), 5000]));
    }
    Ok(())
}
