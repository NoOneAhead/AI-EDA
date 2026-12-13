//! Full export attacks. Recompute the manifest digest so we exercise
//! the geometry reader, including its inner-layer connectivity extraction.
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{fs, path::PathBuf, process::Command};
const SIX: &str = include_str!("../examples/coupon6.board");
const EIGHT: &str = include_str!("../examples/coupon8.board");
struct Temp(PathBuf);
impl Temp {
    fn new(name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("aieda050-{}-{name}", std::process::id()));
        fs::create_dir(&root).unwrap();
        Self(root)
    }
    fn run(&self, args: &[&str], ok: bool) -> Value {
        let result = Command::new(env!("CARGO_BIN_EXE_aieda"))
            .args(args)
            .current_dir(&self.0)
            .output()
            .unwrap();
        assert_eq!(
            result.status.success(),
            ok,
            "{args:?} {} {}",
            String::from_utf8_lossy(&result.stdout),
            String::from_utf8_lossy(&result.stderr)
        );
        serde_json::from_slice(if result.stdout.is_empty() {
            &result.stderr
        } else {
            &result.stdout
        })
        .unwrap()
    }
    fn export(&self, s: &str) {
        fs::write(self.0.join("a.board"), s).unwrap();
        assert_eq!(
            self.run(&["export", "a.board", "--out", "out", "--views"], true)["readback"],
            "pass"
        );
    }
    fn tamper(&self, name: &str, edit: impl FnOnce(&str) -> String) -> String {
        let path = self.0.join("out").join(name);
        let old = fs::read_to_string(&path).unwrap();
        let new = edit(&old);
        assert_ne!(old, new);
        let index = self.0.join("out/manifest.json");
        let before = fs::read(&index).unwrap();
        let mut m: Value = serde_json::from_slice(&before).unwrap();
        m["sha256"][name] = json!(format!("{:x}", Sha256::digest(new.as_bytes())));
        fs::write(&path, new).unwrap();
        fs::write(&index, m.to_string()).unwrap();
        let error = self.run(&["verify", "out"], false);
        fs::write(path, old).unwrap();
        fs::write(index, before).unwrap();
        assert_ne!(error["code"], "E_DIGEST");
        error["code"].as_str().unwrap().into()
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap()
    }
}

#[test]
fn reject_inner_damage_even_with_resealed_hashes() {
    let t = Temp::new("inner");
    t.export(SIX);
    t.run(&["verify", "out"], true);
    let file = "In3_Cu.gbr";
    let short = t.tamper(file, |s| {
        s.replace(
            "M02*",
            "D12*\nX10000000Y6000000D02*\nX4000000Y6000000D01*\nM02*",
        )
    });
    assert_eq!(short, "E_SHORT");
    assert_eq!(
        t.tamper(file, |s| s
            .replace("X10000000Y2200000D01*", "X10000000Y4600000D01*")),
        "E_OPEN"
    );
    assert_eq!(
        t.tamper(file, |s| s.replace(
            "M02*",
            "D12*\nX10000000Y6600000D02*\nX5800000Y6600000D01*\nM02*"
        )),
        "E_GAP"
    );
    t.tamper(file, |s| s.replace("L4,Inr", "L3,Inr"));
    t.tamper(file, |s| s.replace("X10000000Y10600000D03*\n", ""));
    t.tamper("PTH.drl", |s| s.replace("X10.000Y10.600", "X10.200Y10.600"));
    assert_eq!(
        t.tamper("stackup.json", |s| {
            let mut v: Value = serde_json::from_str(s).unwrap();
            v["layers"].as_array_mut().unwrap().swap(1, 2);
            v.to_string()
        }),
        "E_STACK"
    );
    assert_eq!(
        t.tamper("quality.json", |s| s.replace("\"vias\":11", "\"vias\":0")),
        "E_REPORT"
    );
    assert_eq!(
        t.tamper("routes.json", |s| s
            .replace("\"gap_um\":200", "\"gap_um\":300")),
        "E_REPORT"
    );
    t.run(&["verify", "out"], true);
    fs::remove_file(t.0.join("out/In4_Cu.gbr")).unwrap();
    t.run(&["verify", "out"], false);
}
#[test]
fn inner_zones_and_views_are_required() {
    let t = Temp::new("zone");
    t.export(EIGHT);
    for i in 1..=8 {
        assert!(t.0.join(format!("out/L{i}.svg")).is_file())
    }
    t.tamper("In4_Cu.gbr", |s| {
        let mut zone = false;
        let mut once = false;
        s.lines()
            .filter(|line| {
                zone |= line.starts_with("G04 AI-EDA zone");
                if zone && !once && line.ends_with("D03*") {
                    once = true;
                    return false;
                }
                true
            })
            .map(|l| format!("{l}\n"))
            .collect()
    });
    t.run(&["verify", "out"], true);
}
#[test]
fn spatial_queries_are_bounded() {
    let t = Temp::new("space");
    fs::write(t.0.join("a.board"), EIGHT).unwrap();
    let space = |v: Value, ok| t.run(&["space", "a.board", &v.to_string()], ok);
    assert_eq!(
        space(json!({"op":"net","net":"V"}), true)["layers"],
        json!([1, 6])
    );
    assert_eq!(
        space(json!({"op":"via","net":"V","at_um":[4000,6000]}), true)["clear"],
        false
    );
    assert!(
        space(json!({"op":"distance","net":"H","other":"V"}), true)["minimum_floor_um"]
            .as_u64()
            .unwrap()
            >= 200
    );
    assert_eq!(
        space(
            json!({"op":"region","net":"V","box_um":[0,0,20000,20000],"pitch_um":1}),
            false
        )["code"],
        "E_QUERY"
    );
    assert_eq!(
        space(
            json!({"op":"region","net":"V","layer":3,"box_um":[0,0,3000,3000]}),
            true
        )["free"],
        0
    );
}
