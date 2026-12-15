use super::*;

#[test]
fn polarity_evidence_and_sizings() {
    let mut item = json!({"id":"CAP","mpn":"EEUFR1E470",
        "geometry":"header(1,2,2mm,1.8mm,1mm,5.5mm,5.5mm)",
        "parameters":{"c_f":47e-6},"stress":{"voltage_v":10},
        "pin_functions":{"1":"+","2":"-"}});
    let status = |x: &Value| {
        execute(&json!({"op":"qualify_parts","items":[x],"detail":true})).unwrap()["rows"][0]
            .clone()
    };
    assert_eq!(status(&item)["status"], "PASS");
    item["geometry"] = json!("header(1,2,2mm,1.8mm,1mm)");
    assert_eq!(status(&item)["issues"][0]["check"], "body_envelope_um");
    item["geometry"] = json!("header(1,2,5mm,1.8mm,1mm)");
    assert_eq!(status(&item)["issues"][0]["check"], "pitch_um");
    item["pin_functions"] = json!({"1":"-","2":"+"});
    item["stress"]["voltage_v"] = json!(26);
    let a = status(&item);
    assert_eq!(a["mapping"], "FAIL");
    assert_eq!(a["ratings"], "FAIL");
    assert_eq!(
        status(&json!({"id":"X","mpn":"TBD"}))["status"],
        "UNSUPPORTED"
    );
}

#[test]
fn no_implicit_board_rewrite_or_qualification() {
    let input = "board experiment = rect(50mm,35mm) | layers(2)\nfootprint AX = header(1,2,5mm,1.8mm,1mm)\nX = part(\"AX\", \"EEUFR1E470\") | auto() # retained\nY = part(\"AX\", \"EEUFR1H221\") | auto()\nnet P = [X.1,Y.1]\nnet N = [X.2,Y.2]\n";
    let mut q = json!({"op":"qualify_parts","boards":[{"id":"p","text":input}],"detail":true});
    let a = execute(&q).unwrap();
    assert_eq!(a["summary"]["repairable"], 2);
    assert_eq!(a["branches"], json!([]));
    q["repair_pitch"] = json!(true);
    let revision = execute(&q).unwrap();
    assert_eq!(revision["ok"], false);
    assert_eq!(revision["branches"][0]["before_sha256"], hash(input));
    let t = &revision["branches"][0]["text"];
    assert!(t.as_str().unwrap().contains("# retained"));
    q["boards"][0]["text"] = t.clone();
    let check = execute(&q).unwrap();
    assert_eq!(check["summary"]["counts"]["geometry"]["PASS"], 2);
    assert_eq!(check["summary"]["counts"]["status"]["UNKNOWN"], 2);
    assert_eq!(check["summary"]["revisions"], 0);
    q["boards"][0]["expected"] = json!({});
    assert!(execute(&q).is_err())
}

#[test]
fn same_device_does_not_imply_safe_loading() {
    let q = json!({"op":"qualify_parts","items":[{"id":"RF","mpn":"CRCW080510K0FKEA",
        "geometry":"chip(1.95mm,0.95mm,1.45mm)","parameters":{"r_ohm":10000},
        "stress":{"voltage_v":50,"power_w":0.1}}],"detail":true});
    let a = execute(&q).unwrap();
    let r = &a["rows"][0];
    assert_eq!(r["legacy_blocked"], true);
    assert_eq!(r["parameters"], "PASS");
    assert_eq!(r["ratings"], "FAIL");
    assert_eq!(r["issues"][0]["check"], "continuous_power_w");
}
