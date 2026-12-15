//! Manufacturing intent is keyed by actual plated hole, including the
//! difference between a lead, a capped thermal via and a routing via.
use super::*;

pub(super) fn declare(table: &mut [Value], layers: usize, buildup: usize, has_npth: bool) -> V {
    let mut components = false;
    let mut vip = false;
    let mut capped = false;
    let mut buried = false;
    for row in table.iter_mut() {
        let hole = &row["hole"];
        if row.get("component_terminal").is_some() {
            components = true;
            let embedded = hole["vip"] == true;
            require(
                hole["drill"] == "through"
                    && hole["filled"] == embedded
                    && hole["capped"] == embedded
                    && row["assembly"] == if embedded { "filled_capped" } else { "lead" },
                "inconsistent component hole treatment",
            )?;
            vip |= embedded;
        } else if hole["drill"] == "through" || hole["drill"] == "buried" {
            require(
                hole["filled"] == hole["capped"],
                "uncapped mechanical fill unsupported for export",
            )?;
            capped |= hole["filled"] == true;
            buried |= hole["drill"] == "buried";
        }
    }
    let start = if layers == 2 {
        "double-sided core / mechanical / plating"
    } else if buildup == 1 {
        "inner core / paired accumulation / laser / fill and cap / mechanical / plating"
    } else {
        "inner layers / lamination / mechanical / plating"
    };
    let etch = if layers == 2 { " / etch" } else { "" };
    let mut result = json!({"laser_fill":"copper and planar cap"});
    if components || capped || buried || has_npth {
        for row in table {
            let h = &row["hole"];
            row["finish"] = json!(if row["assembly"] == "lead" {
                "plated_open"
            } else if h["capped"] == true {
                "filled_capped"
            } else if h["drill"] == "buried" {
                "inner_plated"
            } else {
                "tented_both_sides"
            });
        }
        let pad = if vip {
            " / fill and cap component VIP"
        } else {
            ""
        };
        let route = if capped {
            " / fill and cap specified routed barrels"
        } else {
            ""
        };
        result["sequence"] = json!(format!(
            "{start}{pad}{route}{etch} / mask per drill_table / ENIG"
        ));
        result["mechanical"] = json!("see mechanical_finish and drill_table");
        result["mechanical_finish"] = json!({
          "routed_through":"tented_both_sides","component_lead":"plated_open",
          "component_vip":"filled_capped","npth":"unplated","qualified":false});
        result["finish_scope"] = json!(
            "Per-row finish overrides the routed through default. NPTH files exclude plating. Process order is schematic. Confirm fill material, planarization, plating, cap and buildup sequence with fabricator."
        );
    } else {
        result["mechanical"] = json!("tented both sides");
        let mask = if buildup == 1 { "mask" } else { "tent" };
        result["sequence"] = json!(format!("{start}{etch} / {mask} / ENIG"));
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn part(vip: bool) -> Value {
        json!({"assembly":if vip{"filled_capped"}else{"lead"},"component_terminal":"J1.1",
    "hole":{"drill":"through","vip":vip,"filled":vip,"capped":vip}})
    }
    #[test]
    fn separate_fills_leads_and_routes() {
        let mut table = [
            part(false),
            part(true),
            json!({"hole":{"drill":"through","capped":false,"filled":false}}),
        ];
        let policy = declare(&mut table, 4, 0, true).unwrap();
        assert_eq!(policy["mechanical_finish"]["qualified"], false);
        assert!(
            policy["sequence"]
                .as_str()
                .unwrap()
                .contains("fill and cap component VIP")
        );
        assert_eq!(
            table.map(|r| r["finish"].clone()),
            [
                json!("plated_open"),
                json!("filled_capped"),
                json!("tented_both_sides")
            ]
        );
        let mut missing = part(true);
        missing["hole"]["capped"] = json!(false);
        assert!(declare(&mut [missing], 4, 0, false).is_err());
        let mut lead = part(false);
        lead["assembly"] = json!("filled_capped");
        assert!(declare(&mut [lead], 4, 0, false).is_err());
    }
    #[test]
    fn ordinary_routed_and_stacked_barrel() {
        let mut rows = [json!({"hole":{"drill":"through","filled":false,"capped":false}})];
        assert_eq!(
            declare(&mut rows, 4, 0, false).unwrap()["sequence"],
            "inner layers / lamination / mechanical / plating / tent / ENIG"
        );
        rows[0]["hole"]["filled"] = json!(true);
        assert!(declare(&mut rows, 4, 0, false).is_err());
        rows[0]["hole"]["capped"] = json!(true);
        let policy = declare(&mut rows, 6, 1, false).unwrap();
        assert_eq!(rows[0]["finish"], "filled_capped");
        assert!(
            policy["sequence"]
                .as_str()
                .unwrap()
                .contains("specified routed")
        );
    }
}
