//! Process-specific apertures for paired, symmetric copper extensions.
//! Only the paste changes. The archived component drawing remains authoritative.
use super::*;
type Rect = [i32; 4];

#[derive(Deserialize)]
struct Profile {
    thickness_um: i32,
    edge_loss_um: i32,
    web_um: i32,
    end_margin_um: i32,
    minimum_ratio_pct: i32,
}

fn area(windows: &[Rect]) -> i64 {
    windows
        .iter()
        .map(|[_, _, w, h]| i64::from(*w) * i64::from(*h))
        .sum()
}

impl Profile {
    fn clears(&self, [_, _, w, h]: Rect) -> bool {
        let a = i64::from(w - 2 * self.edge_loss_um);
        let b = i64::from(h - 2 * self.edge_loss_um);
        a > 0
            && b > 0
            && 100 * a * b
                >= 2 * (a + b) * i64::from(self.thickness_um) * i64::from(self.minimum_ratio_pct)
    }

    // Move peripheral apertures in from the tip and preserve their lengths.
    // Use the maximum available central height; derive the central width
    // from area conservation, rejecting fractional micrometres.
    fn candidate(&self, pad: &Land) -> Option<Vec<Rect>> {
        let (tabs, old) = (&pad.extra_copper_um, &pad.paste_windows_um);
        let Pt(w, h) = pad.size;
        let tip = self.end_margin_um;
        let loss = self.edge_loss_um;
        let gap = self.web_um + 2 * loss;
        if tabs.is_empty()
            || old.len() != tabs.len() + 2
            || old.iter().all(|&r| self.clears(r))
            || !pad.vip_um.is_empty()
            || pad.chamfer_um.is_some()
        {
            return None;
        }
        let mut rows = Vec::new();
        let mut limit = h / 2 - tip;
        for &[x, y, a, b] in tabs {
            if !tabs.contains(&[-x, y, a, b])
                || !tabs.contains(&[x, -y, a, b])
                || 2 * y.abs() - b != h
                || 2 * x.abs() + a > w - 2 * tip
                || a <= 2 * loss
            {
                return None;
            }
            let center = y - y.signum() * tip;
            rows.push([x, center, a - 2 * loss, b]);
            limit = limit.min(center.abs() - b / 2 - gap);
        }
        let ch = limit - gap / 2;
        let rem = area(old) - area(&rows);
        if ch <= 0 || ch % 2 != 0 || rem <= 0 || rem % (2 * i64::from(ch)) != 0 {
            return None;
        }
        let cw = i32::try_from(rem / (2 * i64::from(ch))).ok()?;
        if cw > w - 2 * tip || cw % 2 != 0 {
            return None;
        }
        let y = (gap + ch) / 2;
        let mut out = vec![[0, -y, cw, ch], [0, y, cw, ch]];
        out.extend(rows);
        for (i, &r) in out.iter().enumerate() {
            let shape = |[x, y, w, h]: Rect| Shape::rect(Pt(x, y), Pt(w, h));
            if !self.clears(r)
                || out[..i]
                    .iter()
                    .any(|&other| shape(r).too_close(shape(other), gap))
            {
                return None;
            }
        }
        let mut trial = pad.clone();
        trial.paste_windows_um = out.clone();
        (area(&out) == area(old) && trial.check().is_ok()).then_some(out)
    }
}

pub(in crate::hdi) fn adapt(parts: &mut Value) -> V {
    let dir = crate::catalog::root()?.join("process");
    let raw = std::fs::read_to_string(dir.join("stencil.json"))
        .map_err(|e| format!("stencil rule {e}"))?;
    let id = hash(&raw);
    require(
        id == std::fs::read_to_string(dir.join("stencil.sha256"))
            .unwrap_or_default()
            .trim(),
        "stencil rule digest",
    )?;
    let data: Value = serde_json::from_str(&raw).map_err(|e| e.to_string())?;
    let rule: Profile = parse(&data)?;
    require(
        data["schema"] == "CompoundApertures/1"
            && data["unit"] == "um"
            && (1..=500).contains(&rule.thickness_um)
            && (0..=100).contains(&rule.edge_loss_um)
            && (0..=200).contains(&rule.end_margin_um)
            && (80..=500).contains(&rule.web_um)
            && rule.web_um % 2 == 0
            && (1..=100).contains(&rule.minimum_ratio_pct),
        "stencil rule range",
    )?;
    let mut changed = vec![];
    let mut unresolved = vec![];
    for p in parts.as_array_mut().ok_or("missing stencil parts")? {
        let Some(lands) = p
            .get_mut("package")
            .and_then(|v| v.get_mut("lands"))
            .and_then(Value::as_object_mut)
        else {
            continue;
        };
        let mut changes = vec![];
        for (key, v) in lands {
            if !v.get("paste_windows_um").is_some_and(Value::is_array) {
                continue;
            }
            let pad: Land = parse(v)?;
            pad.check()?;
            if pad.paste_windows_um.iter().all(|&r| rule.clears(r)) {
                continue;
            }
            if let Some(windows) = rule.candidate(&pad) {
                changes.push(
                    json!({"land":key,"before":pad.paste_windows_um,"after":windows,
                                   "total_um2":area(&windows)}),
                );
                v["paste_windows_um"] = json!(windows);
            } else {
                changes.push(json!({"land":key,"status":"unresolved"}));
            }
        }
        for change in changes {
            let row = json!({"part":p["id"],"mpn":p["mpn"],"update":change});
            if change["status"] == "unresolved" {
                unresolved.push(row)
            } else {
                changed.push(row)
            }
        }
    }
    Ok(
        json!({"rule_sha256":id,"revision":data["revision"],"changed":changed,
        "unresolved":unresolved,"scope":data["scope"],"qualified":false}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn aperture_extension_preserves_area_and_rejects_stale_geometry() {
        let rule = Profile {
            thickness_um: 110,
            edge_loss_um: 10,
            web_um: 80,
            end_margin_um: 50,
            minimum_ratio_pct: 66,
        };
        let mut pad:Land=parse(&json!({"rect":true,"mask":[1750,2500],"size":[1650,2400],
            "paste":[0,0],"paste_offsets":[],
            "extra_copper_um":[[-250,-1450,250,500],[-250,1450,250,500],[250,-1450,250,500],[250,1450,250,500]],
            "paste_windows_um":[[0,-630,1500,1060],[0,630,1500,1060],[-250,-1530,250,340],
            [-250,1530,250,340],[250,-1530,250,340],[250,1530,250,340]]})).unwrap();
        pad.check().unwrap();
        let fixed = rule.candidate(&pad).unwrap();
        assert_eq!(area(&fixed), area(&pad.paste_windows_um));
        assert!(fixed.iter().all(|&r| rule.clears(r)));
        let mut bad = pad.clone();
        bad.extra_copper_um[1][1] -= 1;
        assert!(rule.candidate(&bad).is_none());
        bad = pad.clone();
        bad.paste_windows_um[0][2] -= 2;
        assert!(rule.candidate(&bad).is_none());
        pad.paste_windows_um = fixed;
        pad.check().unwrap();
        assert!(rule.candidate(&pad).is_none());
    }
}
