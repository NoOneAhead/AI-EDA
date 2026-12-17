use super::*;
use std::cell::RefCell;
thread_local! {static RUN:RefCell<Option<Meter>>=const{RefCell::new(None)};}
const CAPS: [(&str, u64); 10] = [
    ("ms", 60000),
    ("pcb", 48),
    ("simulations", 5000),
    ("physics", 128),
    ("branches", 64),
    ("depth", 6),
    ("actions", 48),
    ("work", 10000000),
    ("output_bytes", 2048),
    ("memory_mib", 256),
];
pub fn validate(v: &Value) -> Res<()> {
    for (k, x) in v.as_object().into_iter().flatten() {
        require(
            CAPS.iter().any(|(name, _)| *name == k)
                && x.as_u64().is_some_and(|n| n <= 1_000_000_000),
            "invalid budget key or amount",
        )?
    }
    Ok(())
}
pub fn limit(h: &Value, name: &str) -> u64 {
    h["budget"][name]
        .as_u64()
        .unwrap_or_else(|| CAPS.iter().find(|(k, _)| *k == name).unwrap().1)
}
pub fn left(h: &Value, name: &str) -> u64 {
    limit(h, name).saturating_sub(uint(&h["used"][name]))
}
pub fn remaining(h: &Value) -> Value {
    let mut v = json!({});
    for (name, _) in CAPS {
        v[name] = json!(left(h, name))
    }
    v
}
struct Meter {
    clock: Instant,
    root: PathBuf,
    remaining: Value,
    used: Value,
}
pub fn begin(root: &Path, h: &Value) {
    RUN.with(|r| {
        *r.borrow_mut() = Some(Meter {
            clock: Instant::now(),
            root: root.into(),
            remaining: remaining(h),
            used: json!({}),
        })
    })
}
pub fn end(h: &mut Value) -> Value {
    let mut m = RUN.with(|r| r.borrow_mut().take().unwrap());
    m.used["ms"] = json!(m.clock.elapsed().as_millis().max(1) as u64);
    for (k, v) in m.used.as_object().unwrap() {
        add(&mut h["used"], k, uint(v))
    }
    m.used
}
pub(crate) fn metered() -> bool {
    RUN.with(|r| r.borrow().is_some())
}
pub fn checkpoint() -> Res<()> {
    spend("work")
}
pub fn spend(name: &str) -> Res<()> {
    RUN.with(|r| {
        let mut active = r.borrow_mut();
        let Some(m) = active.as_mut() else {
            return Ok(());
        };
        if uint(&m.used[name]) >= uint(&m.remaining[name]) {
            return Err(format!("E_BUDGET {name}"));
        }
        add(&mut m.used, name, 1);
        if m.clock.elapsed().as_millis() >= uint(&m.remaining["ms"]) as u128 {
            return Err("E_BUDGET ms".into());
        }
        if (name != "work" || uint(&m.used[name]) % 128 == 1) && m.root.join("stop").exists() {
            return Err("E_BUDGET interrupted".into());
        }
        Ok(())
    })
}

#[test]
fn thread_local_meter_lifetime() {
    let mut h = json!({"budget":{"work":0},"used":{}});
    assert!(!metered());
    begin(Path::new("."), &h);
    assert!(metered());
    assert_eq!(checkpoint().unwrap_err(), "E_BUDGET work");
    end(&mut h);
    assert!(!metered());
}
