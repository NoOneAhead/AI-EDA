//! Only the parent's original layout may be reused during a live edit.
//! No preview, probed copper, load case or fabrication result is carried over.
use super::*;

pub(in crate::hdi) struct Layout {
    request: Value,
    links: Value,
    library: String,
    solution: Value,
}

pub(in crate::hdi) struct Previous<'a> {
    pub layout: &'a Layout,
    pub hit: bool,
}

impl Layout {
    // Transfer the exact values after packaging. Serializing and parsing a
    // surface estimate can change its last digit and invalidate a receipt.
    pub(in crate::hdi) fn extract(d: &mut Value, library: &str) -> Option<Self> {
        if d["ok"] != true
            || d["solution"]["ok"] != true
            || d.get("thermal_search").is_some()
            || d["variants"].as_array()?.len() != 1
            || !d["request"]["board"].is_object()
            || !d["bypass"].is_array()
        {
            return None;
        }
        Some(Self {
            request: d["request"].take(),
            links: d["bypass"].take(),
            library: library.to_owned(),
            solution: d["solution"].take(),
        })
    }
}

impl Previous<'_> {
    pub(super) fn candidate(
        &mut self,
        plan: &Value,
        bypass: &[(String, String, i32, i32)],
        lib: &Value,
    ) -> Option<Value> {
        let cached = self.layout;
        if cached.request != *plan || cached.library != hash(&lib.to_string()) {
            return None;
        }
        let mut links = bypass.to_vec();
        let analog = compose::analog_links(plan, bypass).ok()?;
        if cached.solution["analog_limits"] != json!(analog) {
            return None;
        }
        links.extend(analog);
        if cached.links != json!(links) {
            return None;
        }
        self.hit = true;
        Some(cached.solution.clone())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn source(case: &str) -> Value {
        let file = format!("output/composition-modules/joint/{case}/package/source.json");
        serde_json::from_slice(&std::fs::read(file).unwrap()).unwrap()
    }

    #[test]
    fn exact_parent_inputs_only_and_no_recovered_layout() {
        let lib = library().unwrap();
        let digest = hash(&lib.to_string());
        let mut d = source("load10");
        let mut child = source("load20");
        assert_ne!(d["mixed_cases"], child["mixed_cases"]);
        assert_ne!(d["solution"]["routes"], child["solution"]["routes"]);
        assert!(Layout::extract(&mut child, &digest).is_none());
        let expected = d["solution"].clone();
        let layout = Layout::extract(&mut d, &digest).unwrap();
        let mut prior = Previous {
            layout: &layout,
            hit: false,
        };
        let mut plan = child["request"].clone();
        let mut links: Vec<(String, String, i32, i32)> = parse(&child["bypass"]).unwrap();
        links.truncate(links.len() - expected["analog_limits"].as_array().unwrap().len());
        assert!(prior.candidate(&plan, &links, &Value::Null).is_none());
        links[0].3 += 1;
        assert!(prior.candidate(&plan, &links, &lib).is_none());
        links[0].3 -= 1;
        let grid = plan["board"]["grid"].take();
        assert!(prior.candidate(&plan, &links, &lib).is_none());
        plan["board"]["grid"] = grid;
        assert!(!prior.hit);
        assert_eq!(prior.candidate(&plan, &links, &lib).unwrap(), expected);
        assert!(prior.hit);
    }

    #[test]
    fn never_skip_a_failed_earlier_option_or_partial_board() {
        let mut d = source("load10");
        d["variants"]
            .as_array_mut()
            .unwrap()
            .insert(0, json!({"ok":false}));
        assert!(Layout::extract(&mut d, "test").is_none());
        d["variants"].as_array_mut().unwrap().remove(0);
        d["solution"]["ok"] = json!(false);
        assert!(Layout::extract(&mut d, "test").is_none());
    }
}
