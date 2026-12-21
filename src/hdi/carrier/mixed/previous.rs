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
    source: Parent<'a>,
    pub hit: bool,
}

enum Parent<'a> {
    Reuse(&'a Layout),
    // Only an in-process verified parent may supply poses and candidate runs.
    Retain(arrange::Retention<'a>),
}

fn assembly_key(spec: &Value) -> Option<Value> {
    if spec["op"] != "module_assembly" {
        return None;
    }
    let mut key = spec.clone();
    let fields = key.as_object_mut()?;
    fields.remove("access");
    // A signal source and its terminations never enter placement or routing.
    // Rebind the freshly solved fixture in access::bind. Keep any rail screen
    // in the key: load-dependent pad spreading can change actual copper.
    if spec["electrical"]["input"].is_string()
        && spec["electrical"].get("rail_screen").is_none()
        && spec["transfer"].get("rail_screen").is_none()
    {
        fields.remove("electrical");
        fields.remove("transfer");
    }
    Some(key)
}

impl Layout {
    // Transfer the exact values after packaging. Serializing and parsing a
    // surface estimate can change its last digit and invalidate a receipt.
    pub(in crate::hdi) fn extract(d: &mut Value, library: &str) -> Option<Self> {
        if let Some(request) = assembly_key(&d["source"]) {
            if d["ok"] != true
                || d.get("access_recovery").is_some()
                || d.get("contacts").is_some()
                || !d["board"]["probes"].as_array()?.is_empty()
                || d["routes"]
                    .as_array()?
                    .iter()
                    .any(|r| !r["probe"].is_null())
            {
                return None;
            }
            return Some(Self {
                request,
                links: Value::Null,
                library: library.to_owned(),
                solution: d.take(),
            });
        }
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

impl<'a> Previous<'a> {
    pub(in crate::hdi) fn reuse(layout: &'a Layout) -> Self {
        Self {
            source: Parent::Reuse(layout),
            hit: false,
        }
    }

    pub(in crate::hdi) fn retain(design: arrange::Retention<'a>) -> Self {
        Self {
            source: Parent::Retain(design),
            hit: false,
        }
    }

    pub(in crate::hdi) fn retained(&self) -> Option<arrange::Retention<'a>> {
        match self.source {
            Parent::Retain(design) => Some(design),
            Parent::Reuse(_) => None,
        }
    }

    // Reuse only the pre-probe board, before any fixture repair. The
    // complete expanded IR, stock, constraints and library must agree.
    pub(in crate::hdi) fn module(
        &mut self,
        spec: &Value,
        lib: &Value,
        edges: &Value,
    ) -> Option<Value> {
        let Parent::Reuse(cached) = self.source else {
            return None;
        };
        if !cached.links.is_null()
            || &cached.solution["board"]["rules"]["edge"] != edges
            || cached.request != assembly_key(spec)?
            || cached.library != hash(&lib.to_string())
        {
            return None;
        }
        self.hit = true;
        Some(cached.solution.clone())
    }
    pub(super) fn candidate(
        &mut self,
        plan: &Value,
        bypass: &[(String, String, i32, i32)],
        lib: &Value,
    ) -> Option<Value> {
        let Parent::Reuse(cached) = self.source else {
            return None;
        };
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
    fn module_reuse_requires_stock_routes_and_connector_edges() {
        let lib = library().unwrap();
        let key = hash(&lib.to_string());
        let mut d = json!({"source":{"op":"module_assembly","size_um":[28000,32000],"access":{"face":"bottom"}},
            "ok":true,"board":{"probes":[],"rules":{"edge":{"J":[["left",4200,90]]}}},"routes":[{"probe":null}]});
        for changed in ["access_recovery", "contacts"] {
            let mut used = d.clone();
            used[changed] = json!({});
            assert!(Layout::extract(&mut used, &key).is_none());
        }
        let mut tapped = d.clone();
        tapped["routes"][0]["probe"] = json!([[0, 0], 1]);
        assert!(Layout::extract(&mut tapped, &key).is_none());
        let edges = d["board"]["rules"]["edge"].clone();
        let mut spec = d["source"].clone();
        let layout = Layout::extract(&mut d, &key).unwrap();
        let mut prior = Previous::reuse(&layout);
        spec["access"]["face"] = json!("top");
        assert!(prior.module(&spec, &Value::Null, &edges).is_none());
        assert!(prior.module(&spec, &lib, &json!({})).is_none());
        let mut changed = spec.clone();
        changed["size_um"] = json!([30000, 32000]);
        assert!(prior.module(&changed, &lib, &edges).is_none());
        assert!(!prior.hit);
        assert!(prior.module(&spec, &lib, &edges).is_some());
        assert!(prior.hit);
    }

    #[test]
    fn ignore_only_external_signal_loads_without_copper_dependencies() {
        let mut spec = json!({"op":"module_assembly","composition":{"ir":{"nets":["A","B"]}},
            "material":{"copper_um":35},"electrical":{"input":"I","output":"A","load_ohm":1000},
            "transfer":{"output":"A","dc_v":0.5}});
        let first = assembly_key(&spec).unwrap();
        spec["electrical"] = json!({"input":"I","outputs":{"B":{"load_ohm":500}}});
        spec["transfer"] = json!({"outputs":{"B":{"dc_v":0.3}}});
        assert_eq!(assembly_key(&spec).unwrap(), first);
        for key in ["transfer", "electrical"] {
            let mut changed = spec.clone();
            changed[key]["rail_screen"] = json!({"spread":true});
            assert_ne!(assembly_key(&changed).unwrap(), first);
        }
        let mut changed = spec.clone();
        changed["material"]["copper_um"] = json!(70);
        assert_ne!(assembly_key(&changed).unwrap(), first);
        spec["composition"]["ir"]["nets"][1] = json!("C");
        assert_ne!(assembly_key(&spec).unwrap(), first);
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
        let mut prior = Previous::reuse(&layout);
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
