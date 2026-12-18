use super::*;

fn deck(book: &Value) -> Value {
    json!({
        "copper":book["choices"][0]["copper_um"],"line":180,"gap":100,
        "min_finished_um":250,"planes":{"2":"return"},"rules":{"edge_um":350},
        "parts":[
            {"mpn":"catalog"},
            {"package":{"lands":{"p":{"size":[280,390],"mask":[350,510]}}}},
            {"package":{"source":{"footprint_revision":"locked"},
                        "lands":{"p":{"size":[280,390],"mask":[350,510]}}}}
        ]
    })
}

#[test]
fn apply_preserves_copper_stronger_limits_and_signed_lands() {
    let (book, digest) = load().unwrap();
    let mut d = deck(&book);
    let original = d.clone();
    let chosen = apply(&mut d).unwrap();
    assert_eq!(chosen["stock_provenance"]["sha256"], digest);
    assert_eq!(chosen["qualified"], false);
    assert!(chosen["laminate"]["residual_inner_pct_max_inclusive"].is_null());
    assert_eq!(d["copper"], original["copper"]);
    assert_eq!(d["line"], original["line"]);
    assert_eq!(d["gap"], book["screen"]["line_gap_um"][1]);
    assert_eq!(d["rules"]["edge_um"], book["screen"]["trace_to_edge_um"]);
    assert_eq!(d["dielectric"], chosen["laminate"]["dielectric_um"]);
    assert_eq!(d["through_um"], chosen["drill_design"]["through_um"]);
    assert_eq!(d["parts"][0], original["parts"][0]);
    assert_eq!(d["parts"][2], original["parts"][2]);
    assert_eq!(
        d["parts"][1]["package"]["lands"]["p"]["mask"],
        json!([380, 510])
    );
    let same = d.clone();
    assert_eq!(apply(&mut d).unwrap(), chosen);
    assert_eq!(d, same);
}

#[test]
fn select_does_not_downgrade_a_plane_or_ignore_the_finished_bore_corner() {
    let (mut book, _) = load().unwrap();
    let mut d = deck(&book);
    let at_limit = book["screen"]["through_options_um"]
        .as_array()
        .unwrap()
        .iter()
        .map(|row| row[1].as_i64().unwrap())
        .max()
        .unwrap()
        - book["screen"]["finished_plus_minus_um"].as_i64().unwrap();
    // Local, unsigned mutations exercise select only. None are sent to apply.
    d["min_finished_um"] = json!(at_limit);
    assert!(select(&d, &book, "test").is_ok());
    d["min_finished_um"] = json!(at_limit + 1);
    assert!(select(&d, &book, "test").is_err());
    d["min_finished_um"] = json!(at_limit);
    book["choices"]
        .as_array_mut()
        .unwrap()
        .retain(|row| !row["residual_inner_pct_max_inclusive"].is_null());
    assert!(select(&d, &book, "test").is_err());
    d["planes"] = json!({});
    assert!(select(&d, &book, "test").is_ok());
    book["screen"]["xy_each_um"] = json!(0);
    assert!(select(&d, &book, "test").is_err());
}

#[test]
fn four_layer_copper_is_selected_before_routing() {
    for (cu, dielectric) in [
        (json!([70, 35, 35, 70]), json!([93, 130, 93])),
        (json!([70, 70, 70, 70]), json!([305, 630, 305])),
    ] {
        let spec = four(&cu).unwrap();
        let mut d = json!({"line":150,"gap":150,"parts":[],"rules":{"edge_um":400}});
        install(&mut d, &spec).unwrap();
        assert_eq!(d["copper"], cu);
        assert_eq!(d["dielectric"], dielectric);
        assert_eq!(d["through_um"], json!([390, 350, 750]));
        assert_eq!(d["line"], 154);
        assert_eq!(d["gap"], 154);
        assert_eq!(spec["qualified"], false);
    }
    for bad in [
        json!([35, 70, 70, 35]),
        json!([70, 35, 35, 35]),
        json!([70, 70]),
    ] {
        assert!(four(&bad).is_err());
    }
}
