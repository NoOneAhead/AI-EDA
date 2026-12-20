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

// A resistor does not become an ideal voltage source. Validate the
// physical roles and both sides of every branch before admitting the
// separately modelled input net. This check establishes connectivity only.
pub(super) fn feed_paths(d: &Deck, pins: &[Pin], nets: &Map<String, Vec<usize>>) -> Res<()> {
    use crate::erc::Role;
    for (rail, src) in &d.rules.series_feed_from {
        let fail = || format!("E_HDI ERC invalid series feed {src} to {rail}");
        let members = nets.get(rail).ok_or_else(fail)?;
        let upstream = nets.get(src).ok_or_else(fail)?;
        if rail == src
            || rail == &d.ground
            || src == &d.ground
            || d.rules.series_feed_from.contains_key(src)
            || members
                .iter()
                .any(|&i| matches!(pins[i].role.as_str(), "source" | "output"))
            || upstream.iter().any(|&i| pins[i].role == "output")
        {
            return Err(fail());
        }
        let mut source = 0;
        let mut resistors = 0;
        let mut inputs = 0;
        for part in &d.parts {
            let consumes = part.bind.values().any(|n| n == rail);
            let Some(pkg) = &part.package else {
                if consumes {
                    return Err(fail());
                }
                continue;
            };
            let drives = pkg
                .sites
                .iter()
                .any(|p| p.2 == "source" && part.bind.get(&p.0) == Some(src));
            if !consumes && !drives {
                continue;
            }
            let card = crate::catalog::load(&part.mpn, false)?;
            if card.pins.len() != pkg.sites.len() {
                return Err(fail());
            }
            let conductor = card.pins.len() == 2
                && card.pins.iter().all(|(_, role)| *role == Role::Passive)
                && card.package.len() == 5
                && card.package.as_bytes()[1..].iter().all(u8::is_ascii_digit);
            let mut incoming = false;
            for (i, (name, role)) in card.pins.iter().enumerate() {
                let id = (i + 1).to_string();
                let site = pkg
                    .sites
                    .iter()
                    .find(|s| s.0 == id && s.1 == *name)
                    .ok_or_else(fail)?;
                let net = part.bind.get(&id);
                if net == Some(src) && site.2 == "source" {
                    if *role != Role::Passive || card.raw["parameters"]["type"] != "connector" {
                        return Err(fail());
                    }
                    source += 1;
                }
                if net != Some(rail) {
                    continue;
                }
                match (role, site.2.as_str()) {
                    (Role::Passive, "passive") if conductor => {
                        let other = part.bind.get(if i == 0 { "2" } else { "1" });
                        if card.package.starts_with('R') && other == Some(src) {
                            resistors += 1;
                        } else if !card.package.starts_with('C') || other != Some(&d.ground) {
                            return Err(fail());
                        }
                    }
                    (Role::PowerIn, "power")
                        if card.pins.iter().any(|p| matches!(p.1, Role::Source(_))) =>
                    {
                        incoming = true;
                        inputs += 1;
                    }
                    (Role::Input, "input") => (),
                    _ => return Err(fail()),
                }
            }
            if consumes && !conductor && !incoming {
                return Err(fail());
            }
        }
        if source != 1 || resistors == 0 || inputs == 0 {
            return Err(fail());
        }
    }
    Ok(())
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
