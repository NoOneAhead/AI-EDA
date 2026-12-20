//! Semantic deltas on an immutable, already verified design. Only regenerate
//! moved footprints. Incidence lives in Board::nets and pad.net, additional
//! edges in checks, electrical.links and constraint groups.
use crate::{
    engine::Snapshot,
    footprint, lang,
    model::*,
    place::{self, Placement},
    route,
};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

pub(crate) fn override_source(source: &str, poses: &BTreeMap<String, (Pt, i32)>) -> Res<String> {
    let mut out = String::new();
    for line in source.lines() {
        if let Some((id, _)) = line
            .trim_start_matches('\u{feff}')
            .trim()
            .strip_prefix("pose ")
            .and_then(|s| s.split_once('='))
            && poses.contains_key(id.trim())
        {
            continue;
        }
        out.push_str(line);
        out.push('\n')
    }
    for (id, (at, r)) in poses {
        out.push_str(&format!("pose {id} = {}mm,{}mm,{r}\n", mm(at.0), mm(at.1)))
    }
    if out.len() > crate::lang::SOURCE_BYTES {
        return Err("E_LIMIT pose source too large".into());
    }
    Ok(out)
}
// A replay file describes the actual placement even if other legal optima
// exist for a cold solve. Automatic area, near and rotation rules still apply.
pub fn replay(s: &str, b: &Board) -> Res<String> {
    let positions = b
        .parts
        .iter()
        .filter(|p| !matches!(b.poses[&p.id], Placement::Fixed(_)))
        .map(|p| (p.id.clone(), (p.center, p.rot)))
        .collect();
    override_source(s, &positions)
}
fn validate_moved(b: &Board, changed: &BTreeSet<String>) -> Res<()> {
    let bodies = b
        .parts
        .iter()
        .map(|p| (&p.id, footprint::geometry(p).1))
        .collect::<Vec<_>>();
    for (id, body) in &bodies {
        if !changed.contains(*id) {
            continue;
        }
        let side = |id: &str| {
            let p = b.parts.iter().find(|x| x.id == id).unwrap();
            if p.kind.starts_with("HDR") || p.pattern.as_ref().is_some_and(|x| x.drilled()) {
                ALL
            } else {
                p.face
            }
        };
        if !body.inside(b.size, 0)
            || !b.mech.clear(*body, b.mech.margin, true)
            || b.mech.exclusions.iter().any(|(s, k)| {
                (side(id) == ALL || if side(id) == 1 { *k == 1 } else { *k == 2 })
                    && s.touches(*body)
            })
        {
            return Err(format!("E_EDGE {id}"));
        }
        if b.constraints.blocked(*body, true) {
            return Err(format!("E_KEEP_PLACE {id}"));
        }
        if let Some((n, _)) = bodies.iter().find(|(n, c)| {
            n != id
                && overlaps(side(n), side(id))
                && (c.touches(*body)
                    || c.too_close(
                        *body,
                        b.mech.margin.max(if b.rules.optimize { 900 } else { 0 }),
                    ))
        }) {
            return Err(format!("E_OVERLAP {id} {n}"));
        }
    }
    for p in &b.pads {
        if !changed.contains(p.id.split_once('.').unwrap().0) {
            continue;
        }
        if !p.shape().inside(b.size, b.rules.edge) || !b.mech.clear(p.shape(), b.rules.edge, false)
        {
            return Err(format!("E_EDGE {}", p.id));
        }
        for other in &b.pads {
            let gap = if other.net == p.net {
                b.rules.gap
            } else {
                b.gap(&p.net).max(b.gap(&other.net))
            };
            if p.id != other.id
                && overlaps(p.layers(), other.layers())
                && p.shape().too_close(other.shape(), gap)
            {
                return Err(format!("E_GAP {} {}", p.id, other.id));
            }
        }
    }
    for (a, z, max) in &b.checks {
        if b.pad(a)?.at.d2(b.pad(z)?.at) > i64::from(*max).pow(2) {
            return Err(format!("E_DISTANCE {a} {z} max_um={max}"));
        }
    }
    Ok(())
}
// Keep existing locks and explicit poses. Move only an automatic neighbour
// responsible for an actual conflict. Every trial rechecks all touched parts.
fn legalize(b: &mut Board, seen: &mut BTreeSet<String>, source: &str, budget: &mut usize) -> bool {
    let Err(cause) = validate_moved(b, seen) else {
        return true;
    };
    if *budget == 0 {
        return false;
    }
    let mut words = cause.split_whitespace();
    if !matches!(words.next(), Some("E_OVERLAP" | "E_GAP")) {
        return false;
    }
    let Some(id) = words.nth(1).and_then(|s| s.split('.').next()) else {
        return false;
    };
    if seen.contains(id)
        || !matches!(b.poses.get(id), Some(Placement::Auto(..)))
        || source.lines().any(|s| {
            s.trim()
                .strip_prefix("pose ")
                .and_then(|s| s.split_once('='))
                .is_some_and(|(name, _)| name.trim() == id)
        })
    {
        return false;
    }
    let Some(i) = b.parts.iter().position(|p| p.id == id) else {
        return false;
    };
    let origin = b.parts[i].center;
    let pads = b
        .pads
        .iter()
        .enumerate()
        .filter(|(_, p)| p.id.split_once('.').is_some_and(|(n, _)| n == id))
        .map(|(k, p)| (k, p.at))
        .collect::<Vec<_>>();
    let g = b.rules.grid;
    seen.insert(id.to_owned());
    let mut shifts = vec![];
    for x in -8..=8 {
        for y in -8..=8 {
            let v = Pt(x * g, y * g);
            if x != 0 || y != 0 {
                shifts.push((v.d2(Pt(0, 0)), v))
            }
        }
    }
    shifts.sort_unstable();
    for (_, v) in shifts {
        if *budget == 0 {
            break;
        }
        let at = origin.plus(v);
        if place::validate_lock(&b.parts[i], &b.poses[id], at, b.parts[i].rot).is_err() {
            continue;
        }
        *budget -= 1;
        b.parts[i].center = at;
        for &(k, p) in &pads {
            b.pads[k].at = p.plus(v)
        }
        if legalize(b, seen, source, budget) {
            return true;
        }
    }
    seen.remove(id);
    b.parts[i].center = origin;
    for (k, p) in pads {
        b.pads[k].at = p
    }
    false
}
fn tuple(v: &Value) -> Res<Pt> {
    let a = v
        .as_array()
        .filter(|a| a.len() == 2)
        .ok_or("E_EDIT at_um needs [x,y]")?;
    let n = |v: &Value| {
        v.as_i64()
            .filter(|n| (0..=200000).contains(n))
            .map(|n| n as i32)
            .ok_or("E_EDIT expected integer micrometres")
    };
    Ok(Pt(n(&a[0])?, n(&a[1])?))
}
impl Snapshot {
    pub fn edit(&self, edits: &Value) -> Res<Self> {
        let list = edits
            .as_array()
            .filter(|v| (1..=128).contains(&v.len()))
            .ok_or("E_EDIT expected 1..128 edits")?;
        let mut b = self.d.board.clone();
        let mut poses = BTreeMap::new();
        let mut values = json!({});
        let mut seen = BTreeSet::new();
        for (index, e) in list.iter().enumerate() {
            let mut change = || -> Res<()> {
                let id = e["id"].as_str().ok_or("E_EDIT need id")?;
                let fields = e.as_object().unwrap();
                if fields.len() < 2
                    || fields
                        .keys()
                        .any(|k| !matches!(k.as_str(), "id" | "at_um" | "rot" | "value"))
                    || !seen.insert(id.to_owned())
                {
                    return Err("E_EDIT invalid keys or duplicate id".into());
                }
                let p = b
                    .parts
                    .iter_mut()
                    .find(|p| p.id == id)
                    .ok_or_else(|| format!("E_TARGET {id}"))?;
                if let Some(v) = e.get("value") {
                    if b.electrical.devices.contains_key(id) {
                        return Err(
                            "E_EDIT change a device via patch to keep the MPN consistent".into(),
                        );
                    }
                    if !matches!(p.kind.as_str(), "R0805" | "C0805") {
                        return Err("E_EDIT value requires a discrete R0805/C0805".into());
                    }
                    p.value = lang::quoted(&v.to_string())?;
                    let line = self
                        .code
                        .lines()
                        .find_map(|s| {
                            s.split('#')
                                .next()?
                                .split_once('=')
                                .filter(|(k, _)| k.trim() == id)
                                .map(|(_, rhs)| rhs)
                        })
                        .ok_or("E_EDIT use scoped patch for module values")?;
                    let ops = line.split_once('|').ok_or("E_EDIT missing placement")?.1;
                    values[id] = json!(format!("part(\"{}\", \"{}\") |{ops}", p.kind, p.value));
                }
                if e.get("at_um").is_some() || e.get("rot").is_some() {
                    let at = e.get("at_um").map(tuple).transpose()?.unwrap_or(p.center);
                    let rot = match e.get("rot") {
                        Some(x) => x
                            .as_i64()
                            .and_then(|r| i32::try_from(r).ok())
                            .ok_or("E_ROTATION integer")?,
                        None => p.rot,
                    };
                    place::validate_lock(p, &b.poses[id], at, rot)?;
                    if at != at.snap(b.rules.grid) {
                        return Err(format!("E_GRID {id} expected {}um grid", b.rules.grid));
                    }
                    p.center = at;
                    p.rot = rot;
                    let pads = footprint::geometry(p).0;
                    place::validate(&pads, &b.rules)?;
                    for pin in pads {
                        let old = b
                            .pads
                            .iter_mut()
                            .find(|q| q.id == pin.id)
                            .ok_or("E_EDIT terminal missing")?;
                        old.at = pin.at;
                        old.size = pin.size;
                    }
                    poses.insert(id.to_owned(), (at, rot));
                }
                Ok(())
            };
            (change)().map_err(|e| format!("edit {index}: {e}"))?
        }
        let values_changed = values.as_object().is_some_and(|m| !m.is_empty());
        let source = if values_changed {
            self.patch(&values)?
        } else {
            self.code.clone()
        };
        let code = override_source(&source, &poses)?;
        let mut mode = "local";
        if values_changed {
            // A value can change ERC (bias, pull-up, bypass). Rerun logic,
            // retaining geometry only when every placement edge is unchanged.
            let logic = lang::compile(&code, true)?;
            logic.electrical.enforce()?;
            if b.electrical.links != logic.electrical.links {
                b = lang::parse(&code)?;
                mode = "relayout";
            } else {
                b.electrical = logic.electrical;
                mode = "logic"
            }
        }
        if !legalize(&mut b, &mut seen, &code, &mut 96) {
            b = lang::parse(&code)?;
            mode = "relayout"
        }
        if self.d.board.electrical.models != b.electrical.models {
            return Err("E_DEVICE model changed during value edit, reload source".into());
        }
        b.electrical.enforce()?;
        let mut d = route::solve(b, Some(&self.d))?;
        d.work.mode = if d.reused == 0 && d.work.ripped > 0 {
            "global_reroute"
        } else {
            mode
        };
        d.work.moved = seen.len();
        Ok(Self { code, d })
    }
    pub fn diff(&self, old: &Self) -> Value {
        let b = &self.d.board;
        let prior = &old.d.board;
        let parts = b
            .parts
            .iter()
            .filter(|p| !prior.parts.contains(p))
            .map(|p| &p.id)
            .collect::<Vec<_>>();
        let nets = self
            .d
            .routes
            .iter()
            .filter(|(n, r)| {
                old.d.routes.get(*n) != Some(*r)
                    || b.width(n) != prior.width(n)
                    || b.gap(n) != prior.gap(n)
                    || b.nets[*n].iter().map(|&i| &b.pads[i].id).ne(prior
                        .nets
                        .get(*n)
                        .into_iter()
                        .flatten()
                        .map(|&i| &prior.pads[i].id))
            })
            .map(|(n, _)| n)
            .collect::<Vec<_>>();
        let measure = |d: &Design| d.routes.values().map(Route::length).sum::<i32>();
        let vias = |d: &Design| d.routes.values().map(|r| r.vias.len() as i32).sum::<i32>();
        json!({"parts":parts,"nets":nets,"removed_parts":prior.parts.iter().filter(|p|!b.poses.contains_key(&p.id)).map(|p|&p.id).collect::<Vec<_>>(),
          "removed_nets":prior.nets.keys().filter(|n|!b.nets.contains_key(*n)).collect::<Vec<_>>(),
          "fill":self.d.fill!=old.d.fill||self.d.regions!=old.d.regions,"rules":b.stack!=prior.stack||b.rules!=prior.rules||b.constraints!=prior.constraints||b.checks!=prior.checks,
          "electrical":b.electrical!=prior.electrical,"length_um":measure(&self.d)-measure(&old.d),"vias":vias(&self.d)-vias(&old.d)})
    }
    pub fn cost(&self) -> Value {
        let w = &self.d.work;
        let mut cost = json!({"mode":w.mode,"cached_zones":w.cached_zones,"plane_taps":w.plane_taps,"trimmed":w.trimmed,"improved":w.improved,"moved":w.moved,"reused":self.d.reused,"total":self.d.routes.len(),"searches":w.rerouted.len(),"nodes":w.expanded,"attempts":w.attempts,"ripped":w.ripped,"fill_reused":w.fill_reused,"cached_rows":w.cached_rows,"spliced":w.spliced,"same_segments":w.same_segments});
        if w.mode != "full" {
            cost["rows"] = json!(
                self.d.scan.rows.len() + self.d.regions.iter().map(|z| z.rows.len()).sum::<usize>()
            );
        }
        cost
    }
}
// The project API shares one error channel with text edits. Decode only
// the typed declaration records built by the module compiler.
fn declaration_error(msg: &str) -> Option<Value> {
    let (code, context) = msg.split_once(' ')?;
    let (field, hint) = match code {
        "E_MODULE_PARAM" => (
            "parameter",
            "Use set with the instance id, parameter name and one declared value. Preview the change before committing.",
        ),
        "E_MODULE_PORT" => (
            "binding",
            "Check bind against the declared ports. Correct the listed net or vector and preview the change.",
        ),
        _ => return None,
    };
    let detail: Value = serde_json::from_str(context).ok()?;
    let id = detail["id"].as_str()?;
    let name = detail["field"].as_str()?;
    let why = detail["reason"].as_str()?;
    let location = format!("{id}.{name}");
    let mut result = json!({"status":"error","code":code,"location":location,
        "error":format!("{code} {location} {why}"),"hint":hint});
    result[field] = detail;
    Some(result)
}
pub fn error(msg: &str) -> Value {
    if let Some(report) = declaration_error(msg) {
        return report;
    }
    let code = msg
        .split_whitespace()
        .find(|s| s.starts_with("E_"))
        .unwrap_or("E_ARGUMENT");
    let hint = match code {
        "E_STALE" => "Inspect current revision and rebase",
        "E_MODULE" => "Check the catalog pins and bind each pad once by name or number",
        "E_MODULE_MODEL" if msg.contains(" VCC to GND ") => {
            "Check both pads. Use a resistor with verified DC tolerance and standard P70 data, or declare a bypass on its actual supply pin"
        }
        "E_MODULE_MODEL" if msg.contains(" rail path ") => {
            "Follow the stated path from VCC. Use two-pad resistors and private junctions, with the last pad on GND"
        }
        "E_MODULE_MODEL" if msg.contains("peripheral") => {
            "Check the indicated passive and its nets against the peripheral model. Bind one termination across the physical bus and at most one supported direction bias"
        }
        "E_MODULE_MODEL" if msg.contains("rail_screen thermal_vias") => {
            "Use zero or one to four return vias with spread enabled on a four-layer board"
        }
        "E_MODULE_MODEL" if msg.contains(" series feed ") => {
            "Use two-pad resistors with verified standard P70 data and an initial tolerance for every branch"
        }
        "E_MODULE_MODEL" => {
            "Check the grounded connector fixture, catalog models, supply rails and declared ports"
        }
        "E_MODULE_UNRESOLVED" => {
            "Interior behavior remains unbounded. Inspect the declared limits, model conditioning and initial component tolerances."
        }
        "E_MODULE_LIMIT" => {
            "Check source bias, loads and feedback against the reported limit before rerouting"
        }
        "E_AUTO" if msg.ends_with("courtyards cannot separate") => {
            "The two expanded bodies cannot separate on either axis. Enlarge one side of size_mm or use smaller packages. The area and routing may require additional space."
        }
        "E_AUTO" if msg.ends_with("courtyard area exceeds board") => {
            "Increase size_mm or use smaller packages. Each minimum fixes the other dimension. These necessary area bounds do not guarantee a layout."
        }
        "E_AUTO" if msg.contains("exhausted geometric candidates") => {
            "Check the listed part's edge and proximity requirements. Enlarge size_mm or select a smaller compatible package."
        }
        "E_MODULE_ACCESS" if msg.contains("cover all") => {
            "Check the fixture drawing against the declared board size and contact faces. No test point centre remains inside the edge limit"
        }
        "E_MODULE_ACCESS" => {
            "Use connected net names, top, bottom or both, and outer face exclusions in micrometres. Keep mandatory power and module contacts"
        }
        "E_MODULE_BOARD" if msg.contains("copper_um") => {
            "Use matching copper_um for both faces without laminate_entry, or a compatible four-layer stack. Omit both fields for the default stack"
        }
        "E_MODULE_BOARD" => {
            "Set layers to 2 or 4 and size_mm to two dimensions between 12 and 200 mm"
        }
        "E_MODULE_POWER" if msg.contains(" series feed input_min_v=") => {
            "Compare the input range with both limits. For undervoltage, reduce feed resistance or load. For overvoltage, reduce the source or change the regulator. Recheck dropout, dissipation and copper drop at both supply endpoints."
        }
        "E_MODULE_POWER" if msg.contains(" series feed ") => {
            "Connect the private regulator input through parallel resistors to one external DC supply. Keep signal drivers and other loads off this junction."
        }
        "E_MODULE_POWER" if msg.contains(" standard_p70_w=") => {
            "Check maximum rail voltage and initial resistance tolerance. Raise resistance or use a verified part rated for the computed DC load"
        }
        "E_MODULE_POWER" if msg.contains(" tie=") => {
            "Bind both listed device pins to the same non-NC net required by the component card"
        }
        "E_MODULE_POWER" if msg.contains("conflicting") => {
            "Keep one source for this rail. Give independent outputs distinct nets even at equal voltage"
        }
        "E_MODULE_POWER" if msg.contains("upstream supply") => {
            "Trace each regulator input to an external supply and remove supply loops"
        }
        "E_MODULE_POWER" => {
            "Check supply and ground connector roles against the device supply_mv range"
        }
        "E_MODULE_NET" if msg.contains("series junction") => {
            "Bind exactly two resistor pads to a private intermediate net. Keep it separate from carrier signals and other branches"
        }
        "E_MODULE_SAMPLE" => {
            "Set identical channel parameters with pass_hz < stop_hz <= rate_hz/2. Recheck frame timing and the filter"
        }
        "E_MODULE_SCHEDULE" => {
            "Check common SPI dividers. Reduce channels per schedule or lower rate_hz and verify stop_hz and the filter again"
        }
        "E_MODULE_NET" if msg.contains("receive bus") => {
            "Distribute complete ADC pairs over distinct clock/data pairs, one or two pairs per bus"
        }
        "E_MODULE_NET" if msg.contains("SCLK and SDATA") => {
            "Match both SCLK and SDATA to one host bus and keep CS nets distinct"
        }
        "E_MODULE_NET" => {
            "Check bind at the indicated terminal, including drivers, grounds and explicit NCs"
        }
        "E_MODULE_BYPASS" => {
            "Bind a matching capacitor from the supply to GND and set bypass to the power pin"
        }
        "E_PLANE_ACCESS" => "Check clearances and through-via access to plane",
        "E_REFERENCE" => "Inspect projected reference coverage and return stitching",
        "E_ROUTE" | "E_BUDGET" | "E_TIMEOUT" | "E_CONGESTION" => {
            "Inspect net endpoints and congestion, move obstacles or try another variant"
        }
        "E_GRID" | "E_EDGE" | "E_AREA" | "E_OVERLAP" | "E_KEEP_PLACE" => {
            "Inspect courtyard, allowed region and grid before moving"
        }
        "E_GAP" | "E_KEEP_ROUTE" => "Separate conflicting shapes or reroute outside keepouts",
        "E_ERC_BYPASS" | "E_BYPASS_ROUTE" | "E_DISTANCE" => {
            "Inspect supply, return, assigned capacitor and local path"
        }
        "E_CONSTRAINT" | "E_DIFF" => "Check paired nets, spacing and path lengths",
        _ if code.starts_with("E_ERC") => "Run erc and inspect reported terminals and rail sources",
        _ => "Check the referenced declaration, identifiers and units",
    };
    let location = msg
        .split_once(": ")
        .filter(|(h, _)| h.starts_with("line ") || h.starts_with("edit "))
        .map(|p| p.0);
    let field = |k: &str| msg.split_whitespace().find_map(|s| s.strip_prefix(k));
    let count = |key: &str| field(key).and_then(|v| v.parse::<usize>().ok());
    let target = field("terminal=")
        .or_else(|| field("unresolved="))
        .or_else(|| field("net="))
        .or_else(|| field("nets="))
        .or_else(|| {
            msg.split_whitespace().find(|s| {
                s.contains('.') && s.as_bytes().first().is_some_and(u8::is_ascii_alphabetic)
            })
        });
    let mut result = json!({"status":"error","error":msg,"code":code,"location":location.or(target),"hint":hint});
    if code == "E_AUTO"
        && let (Some(tried), Some(attempts)) = (
            field("tried=").and_then(|n| n.parse::<usize>().ok()),
            field("attempts=").and_then(|n| n.parse::<usize>().ok()),
        )
    {
        result["placement"] = json!({"tried":tried,"attempts":attempts});
        if msg.ends_with("courtyards cannot separate") {
            result["placement"]["pair"] = json!({"face":field("face="),"refs":[field("terminal="),field("peer=")],
               "short_um":[count("short_um="),count("other_um=")],"edge_um":count("edge_um="),
               "available_um":count("span_um="),"min_long_side_um":count("long_floor_um=")});
        }
        if msg.ends_with("courtyard area exceeds board") {
            result["placement"]["capacity"] = json!({
                "face":field("face="),"parts":count("parts="),
                "edge_um":count("edge_um="),
                "required_um2":count("body_um2="),"available_um2":count("usable_um2="),
                "min_width_at_current_height_um":count("width_floor_um="),
                "min_height_at_current_width_um":count("height_floor_um=")
            });
        }
    }
    if matches!(code, "E_MODULE_SCHEDULE" | "E_MODULE_SAMPLE") {
        for name in [
            "rate_hz",
            "pass_hz",
            "stop_hz",
            "nyquist_hz",
            "channels",
            "max_rate_hz",
            "common_sclk_hz",
            "min_slot_ns",
        ] {
            if let Some(n) = field(&format!("{name}="))
                .and_then(|v| v.parse::<f64>().ok())
                .filter(|v| v.is_finite())
            {
                result["sampling"][name] = json!(n);
            }
        }
    }
    if code == "E_MODULE_POWER"
        && let (Some(a), Some(b), Some(net), Some(other)) = (
            field("terminal="),
            field("tie="),
            field("net="),
            field("peer_net="),
        )
    {
        result["tie"] = json!({"terminals":[a,b],"nets":[net,other]});
    }
    if code == "E_MODULE_POWER" && msg.contains(" series feed input_min_v=") {
        result["feed"] = json!({"net":field("net=")});
        for key in [
            "input_min_v",
            "input_max_v",
            "required_min_v",
            "required_max_v",
        ] {
            if let Some(n) = field(&format!("{key}="))
                .and_then(|v| v.parse::<f64>().ok())
                .filter(|v| v.is_finite())
            {
                result["feed"][key] = json!(n);
            }
        }
    }
    if code == "E_MODULE_POWER" && field("standard_p70_w=").is_some() {
        for key in ["rail_max_v", "demand_w", "standard_p70_w"] {
            if let Some(n) = field(&format!("{key}="))
                .and_then(|s| s.parse::<f64>().ok())
                .filter(|x| x.is_finite())
            {
                result["stress"][key] = json!(n);
            }
        }
    }
    if code == "E_MODULE_LIMIT"
        && let Some((context, tail)) = msg.split_once(" outside ")
        && let Some((key, x)) = context
            .split_whitespace()
            .next_back()
            .and_then(|s| s.split_once('='))
        && let Ok(value) = x.parse::<f64>()
        && value.is_finite()
        && let Some(limits) = tail.split_whitespace().next()
        && let Ok([lo, hi]) = serde_json::from_str::<[Option<f64>; 2]>(limits)
    {
        let mut reading = json!({"metric":key,"actual":value,"range":[lo,hi]});
        if let Some((metric, f)) = key.split_once('@')
            && let Some(hz) = f.strip_suffix("Hz").and_then(|v| v.parse::<f64>().ok())
        {
            reading["metric"] = json!(metric);
            reading["hz"] = json!(hz);
        }
        if field("basis=") == Some("standard_p70") && key.starts_with("power_w:") {
            reading["basis"] = json!("standard_p70");
            result["hint"] = json!(
                "Reduce dissipation, change the circuit or choose a part rated for this load in standard mode. Recheck film temperature and derating."
            );
        }
        result["violation"] = reading;
    }
    if matches!(code, "E_MODULE_LIMIT" | "E_MODULE_MODEL")
        && let Some(mask) = count("corner=")
        && field("low=").is_some()
        && field("high=").is_some()
    {
        let ids = |k| {
            field(k)
                .unwrap_or("")
                .split(',')
                .filter(|id| !id.is_empty())
                .collect::<Vec<_>>()
        };
        result["corner"] = json!({"mask":mask,"low":ids("low="),"high":ids("high=")});
        if let Some(id) = field("flip=")
            && let Some(y) = field("alternate=")
                .and_then(|v| v.parse::<f64>().ok())
                .filter(|v| v.is_finite())
        {
            result["corner"]["largest_step"] = json!({"id":id,"alternate":y});
            result["hint"] = json!(
                "Inspect the indicated R/C tolerance, then change the component or network and rerun. The alternate flips one endpoint only."
            );
        }
    }
    if code == "E_MODULE_LIMIT"
        && let Some(values) = field("interior=")
    {
        let mut point = json!({});
        for pair in values.split(',') {
            if let Some((id, num)) = pair.split_once(':')
                && let Ok(x) = num.parse::<f64>()
                && x.is_finite()
            {
                point[id] = json!(x);
            }
        }
        result["interior"] = json!({"values_si":point,"unspecified":"nominal"});
        if let Some(cost) = count("evaluations=") {
            result["interior"]["evaluations"] = json!(cost);
        }
        result["hint"] = json!(
            "Recheck the interior values in ohms and farads. Change the network or component specification and rerun the interval check."
        );
    }
    if let Some(v) = field("frontier=") {
        result["near_frontier"] = json!(v.split(',').filter(|s| !s.is_empty()).collect::<Vec<_>>());
    }
    if let Some(v) = field("unresolved=") {
        result["conflicts"] = json!(v.split(',').collect::<Vec<_>>());
    }
    if count("attempts=").is_some() || count("nodes=").is_some() {
        result["cost"] =
            json!({"attempts":count("attempts="),"nodes":count("nodes="),"ripped":count("ripped=")})
    }
    result
}
