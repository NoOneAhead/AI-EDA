use crate::{lang, model::*, route};
use serde_json::{Value, json};

#[derive(Debug)]
pub struct Snapshot {
    pub code: String,
    pub d: Design,
}
impl Snapshot {
    pub fn build(code: String, prev: Option<&Self>) -> Res<Self> {
        let b = lang::parse(&code)?;
        let d = route::solve(b, prev.map(|s| &s.d))?;
        Ok(Self { code, d })
    }
    pub fn summary(&self) -> Value {
        let d = &self.d;
        let b = &d.board;
        json!({"status":"candidate","board":b.name,"parts":b.parts.len(),"nets":b.nets.len(),
            "vias":d.routes.values().map(|v|v.vias.len()).sum::<usize>(),
            "length_um":d.routes.values().map(Route::length).sum::<i32>(),
            "reused_nets":d.reused,"checks":"connectivity+geometry","release":false})
    }
    pub fn inspect(&self, target: Option<&str>) -> Res<Value> {
        let b = &self.d.board;
        if let Some(id) = target {
            if let Some(p) = b.parts.iter().find(|p| p.id == id) {
                let pins: Vec<_> = b
                    .pads
                    .iter()
                    .filter(|t| t.id.split_once('.').unwrap().0 == p.id)
                    .map(|t| json!({"id":t.id,"at_um":[t.at.0,t.at.1],"net":t.net}))
                    .collect();
                let limits: Vec<_> = b
                    .checks
                    .iter()
                    .filter(|(a, z, _)| [a, z].iter().any(|k| k.split('.').next() == Some(id)))
                    .map(|(a, z, max)| {
                        json!({"pins":[a,z],"max_um":max,"actual_um":
                        (b.pad(a).unwrap().at.d2(b.pad(z).unwrap().at) as f64).sqrt()})
                    })
                    .collect();
                return Ok(
                    json!({"id":p.id,"footprint":p.kind,"value":p.value,"angle":p.rot,"pins":pins,"limits":limits}),
                );
            }
            if let Some(pins) = b.nets.get(id) {
                let r = &self.d.routes[id];
                return Ok(
                    json!({"net":id,"pins":pins.iter().map(|i|&b.pads[*i].id).collect::<Vec<_>>(),
                    "vias":r.vias.len(),"segments":r.lines.len(),"length_um":r.length(),
                    "segments_um":r.lines.iter().map(|(a,z,l)|[a.0,a.1,z.0,z.1,*l as i32]).collect::<Vec<_>>(),
                    "vias_um":r.vias.iter().map(|p|[p.0,p.1]).collect::<Vec<_>>()}),
                );
            }
            return Err(format!("E_TARGET unknown reference or net {id}"));
        }
        Ok(
            json!({"board":b.name,"size_um":[b.size.0,b.size.1],"parts":b.parts.iter().map(|p|&p.id).collect::<Vec<_>>(),
            "nets":b.nets.keys().collect::<Vec<_>>(),"pads":b.pads.len(),"checks":b.checks.len()}),
        )
    }

    pub fn patch(&self, changes: &Value) -> Res<String> {
        let changes = changes
            .as_object()
            .filter(|m| !m.is_empty())
            .ok_or("E_PATCH nonempty object needed")?;
        if changes.len() > 128 {
            return Err("E_LIMIT at most 128 edits per patch".into());
        }
        let mut out = String::new();
        let mut replaced = Vec::new();
        for line in self.code.lines() {
            let lhs = line
                .split('#')
                .next()
                .and_then(|s| s.split_once('='))
                .map(|(k, _)| k.trim());
            if let Some(k) = lhs
                && let Some(v) = changes.get(k)
            {
                let rhs = v
                    .as_str()
                    .filter(|s| !s.contains(['\r', '\n', '#']))
                    .ok_or("E_PATCH expected single right-hand side")?;
                if replaced.contains(&k) || k.starts_with("require ") || k.starts_with("rules ") {
                    return Err("E_PATCH ambiguous or unsupported key".into());
                }
                replaced.push(k);
                out.push_str(&format!("{k} = {rhs}"));
            } else {
                out.push_str(line)
            }
            out.push('\n');
        }
        if replaced.len() != changes.len() {
            return Err("E_PATCH unknown assignment".into());
        }
        Ok(out)
    }
}
