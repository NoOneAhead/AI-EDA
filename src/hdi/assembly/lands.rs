//! Local drawing revisions for board-generated peripheral pads. Never replace
//! logical pins, rated data or authoritative HDI library packages.
use super::*;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Drawing {
    version: String,
    source: String,
    locator: String,
    source_sha256: String,
    scope: String,
    pads_um: Vec<[i32; 4]>,
    paste_um: Vec<[i32; 2]>,
    mask_clearance_um: i32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Drawings {
    schema: String,
    units: String,
    base_sha256: String,
    parts: Map<String, Drawing>,
}

impl Drawing {
    fn update(&self, part: &mut Value, card: &Record) -> Res<()> {
        let n = card.pads_um.len();
        let clear = self.mask_clearance_um;
        require(
            ident(&self.version)
                && self.source.starts_with("https://")
                && self.source_sha256.len() == 64
                && self.source_sha256.bytes().all(|b| b.is_ascii_hexdigit())
                && !self.scope.trim().is_empty()
                && !self.locator.trim().is_empty()
                && (0..=500).contains(&clear)
                && card.mask_clearance_max_um.is_none_or(|v| clear <= v)
                && card.mask_clearance_min_um.is_none_or(|v| clear >= v)
                && card.pth_um.is_empty()
                && card.ep.is_none()
                && card.composite.is_empty()
                && n == self.pads_um.len()
                && n == self.paste_um.len(),
            "incompatible land revision",
        )?;
        let pkg = &mut part["package"];
        pkg["source"]["land_revision"] = json!(self.version);
        for (i, &[x, y, w, h]) in self.pads_um.iter().enumerate() {
            let [pw, ph] = self.paste_um[i];
            let [ox, oy, ow, oh] = card.pads_um[i];
            let label = (i + 1).to_string();
            let pin = &mut pkg["sites"][i];
            // Offsets may change radially. A revision cannot move a pad to a
            // different side, swap ordinals or alter the pin-pitch direction.
            require(
                pin[0] == label
                    && pin[4] == label
                    && pin[3] == json!([ox, oy])
                    && x.signum() == ox.signum()
                    && y.signum() == oy.signum()
                    && u64::from(x.abs_diff(ox)) * 2 < ow as u64
                    && u64::from(y.abs_diff(oy)) * 2 < oh as u64
                    && ((w > h && ow > oh && y == oy) || (w < h && ow < oh && x == ox))
                    && [w, h, pw, ph].into_iter().all(between)
                    && pw <= w
                    && ph <= h,
                "incompatible land offset or stencil",
            )?;
            pin[3] = json!([x, y]);
            let land = &mut pkg["lands"][&label];
            require(
                land["rect"] == true && land["size"] == json!([ow, oh]),
                "stale land revision",
            )?;
            land["size"] = json!([w, h]);
            land["mask"] = json!([w + clear * 2, h + clear * 2]);
            land["paste"] = json!([pw, ph]);
        }
        Ok(())
    }
}

pub(in crate::hdi) fn apply(name: &str, book: &Book, a: &mut Assembly, lib: &Value) -> V {
    overlay(name, book, a, lib, None)
}

/// Indexed parts keep individual geometry cards instead of embedded records.
pub(in crate::hdi) fn apply_imported(
    name: &str,
    book: &Book,
    a: &mut Assembly,
    lib: &Value,
    source: &Value,
) -> V {
    overlay(name, book, a, lib, Some(source))
}

fn overlay(name: &str, book: &Book, a: &mut Assembly, lib: &Value, index: Option<&Value>) -> V {
    let dir = crate::catalog::root()?.join(name);
    let raw = fs::read_to_string(dir.join("lands.json")).map_err(|e| format!("E_LANDS {e}"))?;
    let digest = hash(&raw);
    let b: Drawings = serde_json::from_str(&raw).map_err(|e| format!("E_LANDS {e}"))?;
    let base = fs::read_to_string(dir.join("parts.json")).map_err(|e| format!("E_LANDS {e}"))?;
    require(
        b.schema == "BookLands/1"
            && b.units == "um"
            && b.base_sha256 == hash(&base)
            && fs::read_to_string(dir.join("lands.sha256")).is_ok_and(|s| s.trim() == digest)
            && fs::read_to_string(dir.join("parts.sha256"))
                .is_ok_and(|s| s.trim() == b.base_sha256),
        "land or source card digest",
    )?;
    let original: Book = if let Some(source) = index {
        require(source["book_sha256"] == b.base_sha256, "land index changed")?;
        let mut original = Book {
            schema: b.schema.clone(),
            units: b.units.clone(),
            parts: Map::new(),
            interfaces: Value::Null,
        };
        for mpn in b.parts.keys().filter(|m| a.bom.values().any(|p| p == *m)) {
            let device = crate::catalog::load(mpn, false)?;
            require(
                source["sha256"][mpn] == device.digest && source["parts"][mpn] == device.raw,
                "land catalog source changed",
            )?;
            power::import(&mut original, source, mpn)?;
        }
        original
    } else {
        serde_json::from_str(&base).map_err(|e| format!("E_LANDS {e}"))?
    };
    let mut versions = Map::new();
    for part in &mut a.parts {
        let mpn = text(part, "mpn")?.to_owned();
        if let Some(row) = b.parts.get(&mpn) {
            require(
                lib["entries"][&mpn].is_null()
                    && original.get(&mpn)?.pads_um == book.get(&mpn)?.pads_um,
                "land source or HDI shadow",
            )?;
            row.update(part, original.get(&mpn)?)?;
            versions.insert(mpn, &row.version);
        }
    }
    Ok(json!({"sha256":digest,"versions":versions}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn drawings_cannot_exchange_terminals_or_enlarge_the_stencil() {
        let book = Book::read("precision", "PrecisionParts/1").unwrap();
        let drawings: Drawings =
            serde_json::from_str(include_str!("../../../library/precision/lands.json")).unwrap();
        assert!(!drawings.parts.is_empty());
        for (mpn, mut drawing) in drawings.parts {
            let card = book.get(&mpn).unwrap();
            let mut a = Assembly::default();
            a.add(
                &book,
                "U",
                &mpn,
                Assignment::ordered(&vec![""; card.pads_um.len()]),
            )
            .unwrap();
            let base = &a.parts[0];
            let mut part = base.clone();
            drawing.update(&mut part, card).unwrap();
            assert_eq!(part["bind"], base["bind"]);
            assert_eq!(part["package"]["source"]["land_revision"], drawing.version);
            assert_eq!(
                part["package"]["lands"]["1"]["paste"],
                json!(drawing.paste_um[0])
            );
            part = base.clone();
            part["package"]["sites"][0][4] = json!("2");
            assert!(drawing.update(&mut part, card).is_err());
            drawing.pads_um.swap(0, 1);
            assert!(drawing.update(&mut base.clone(), card).is_err());
            drawing.pads_um.swap(0, 1);
            drawing.paste_um[0][0] = drawing.pads_um[0][2] + 1;
            assert!(drawing.update(&mut base.clone(), card).is_err());
        }
    }
}
