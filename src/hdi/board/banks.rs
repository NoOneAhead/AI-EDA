//! Opt-in ERC equivalence for the physical pads of a single output.
//! A binding on a deck never grants an equivalence. Each admitted footprint
//! and its precise set of source pad labels come from the reviewed catalog.
use super::*;
use std::sync::LazyLock;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Entry {
    package_sha256: String,
    output: Set<String>,
    source: String,
}

static REVIEW: LazyLock<Res<Map<String, Entry>>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../library/hdi/source_banks.json"))
        .map_err(|e| e.to_string())
});

#[derive(Default)]
pub(super) struct Banks(Map<String, Set<String>>);
impl Banks {
    pub(super) fn add(&mut self, part: &Part) -> Res<()> {
        let Some(rule) = REVIEW.as_ref().map_err(Clone::clone)?.get(&part.mpn) else {
            return Ok(());
        };
        let pkg = part
            .package
            .as_ref()
            .ok_or("E_HDI missing source package")?;
        let output: Set<_> = pkg
            .sites
            .iter()
            .filter(|p| p.2 == "source")
            .map(|p| p.0.clone())
            .collect();
        require(
            output.len() > 1
                && output == rule.output
                && pkg.source["ref"] == rule.source
                && hash(&json!(pkg).to_string()) == rule.package_sha256,
            "unrecognized source package or pins",
        )?;
        let mut net = None;
        let mut ids = Set::new();
        for label in output {
            let n = part.bind.get(&label).ok_or("E_HDI open parallel output")?;
            require(
                !n.is_empty() && net.replace(n).is_none_or(|old| old == n),
                "source bank split between nets",
            )?;
            ids.insert(format!("{}.{}", part.id, label));
        }
        require(
            self.0
                .insert(net.ok_or("E_HDI missing output")?.clone(), ids)
                .is_none(),
            "two source banks driving one net",
        )
    }
    pub(super) fn count(&self, name: &str, pins: &[Pin], ix: &[usize]) -> Res<usize> {
        let drivers = ix.iter().map(|&i| &pins[i]).filter(|p| p.role == "source");
        if let Some(expected) = self.0.get(name) {
            let actual: Set<_> = drivers.map(|p| p.id.clone()).collect();
            require(actual == *expected, "incomplete or competing source")?;
            Ok(1)
        } else {
            Ok(drivers.count())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn suffix_is_limited_to_an_orderable_part() {
        assert!(part_number("A1-2#PBF"));
        for name in ["A1#", "#ABC", "P#A/B", "P##Q", "P#a;"] {
            assert!(!part_number(name));
        }
        assert!(!ident("A1-2#PBF"));
        assert!(part_number("B6B-PH-SM4-TB(LF)(SN)"));
        assert!(!ident("IC(LF)(SN)"));
        for name in [
            "A()",
            "A(X)()",
            "(X)(Y)",
            "A(X)Y",
            "A((Y))",
            "A(X)(Y",
            "A(X)(",
            "A(X)(;)",
            "A(X)(Y)#Z",
        ] {
            assert!(!part_number(name), "{name}");
        }
    }

    #[test]
    fn independent_or_missing_sources_are_not_merged() {
        let pins: Vec<_> = ["U1.3", "U1.4", "U2.3"]
            .into_iter()
            .map(|name| Pin {
                id: name.into(),
                name: name.into(),
                net: "A".into(),
                role: "source".into(),
                at: Pt(0, 0),
                l: 1,
                land: None,
                array: false,
            })
            .collect();
        let mut banks = Banks::default();
        assert_eq!(banks.count("A", &pins, &[0, 1]).unwrap(), 2);
        banks
            .0
            .insert("A".into(), Set::from(["U1.3".into(), "U1.4".into()]));
        assert_eq!(banks.count("A", &pins, &[0, 1]).unwrap(), 1);
        for ix in [&[0][..], &[1, 2], &[0, 1, 2]] {
            assert!(banks.count("A", &pins, ix).is_err());
        }
    }
}
