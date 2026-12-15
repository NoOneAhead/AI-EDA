use super::*;
#[test]
fn reject_control_codes_and_wrap_without_truncation() {
    for bad in [
        "",
        "   ",
        "a\u{1b}b",
        "\u{202e}abc",
        "a\u{fffe}",
        "\u{200e}",
        "a\u{200b}",
    ] {
        assert!(layout::label(bad, 6).is_err());
    }
    let original = "VREF+Ω<&\"'中文数据";
    let lines = layout::label(original, 6).unwrap();
    assert!(lines.len() > 1);
    assert_eq!(lines.concat(), original);
    assert!(
        lines
            .iter()
            .all(|s| s.chars().map(layout::units).sum::<usize>() <= 6)
    );
}
#[test]
fn ambiguous_filters_and_unrecognised_options_rejected() {
    let q = json!({"op":"schematic_review","design":{},"net":"GND","part":"U1"});
    assert!(run(&q, None).unwrap_err().contains("one sheet filter"));
    let q = json!({"op":"schematic_review","design":{},"file":"board.gbr"});
    assert!(run(&q, None).is_err());
}
