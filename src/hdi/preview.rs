//! Optional local observation. Never change the design, evidence or MCP stream.
//! Snapshots are provisional unless the caller supplies a revision.
use super::board::{Board, Run};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

struct Spool {
    dir: PathBuf,
    last: Option<Instant>,
    seq: u64,
}

pub(super) fn candidate(phase: &str, force: bool, frame: impl FnOnce() -> Value) {
    static SPOOL: OnceLock<Option<Mutex<Spool>>> = OnceLock::new();
    let Some(spool) = SPOOL.get_or_init(|| {
        let dir = PathBuf::from(std::env::var_os("AIEDA_PREVIEW_DIR")?);
        (dir.is_absolute() && dir.is_dir()).then(|| {
            Mutex::new(Spool {
                dir,
                last: None,
                seq: 0,
            })
        })
    }) else {
        return;
    };
    let Ok(mut s) = spool.lock() else { return };
    if !force
        && s.last
            .is_some_and(|t| t.elapsed() < Duration::from_millis(45))
    {
        return;
    }
    s.last = Some(Instant::now());
    s.seq += 1;
    let mut data = frame();
    data["phase"] = json!(phase);
    data["seq"] = json!(s.seq);
    data["pid"] = json!(std::process::id());
    data["time"] = json!(
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_micros()
    );
    // Bounded ring. Publish only complete JSON; a busy reader may skip a frame.
    let path = s.dir.join(format!("aieda-frame-{:03}.json", s.seq % 160));
    let tmp = path.with_extension(format!("{}.tmp", std::process::id()));
    // Do not follow an unrelated file or symlink at a scratch name.
    use std::io::Write;
    if let Ok(mut file) = std::fs::File::create_new(&tmp) {
        let ok = file.write_all(data.to_string().as_bytes()).is_ok();
        drop(file);
        if !ok || std::fs::rename(&tmp, path).is_err() {
            let _ = std::fs::remove_file(tmp);
        }
    }
}

pub(super) fn routing(b: &Board, runs: &[Run], force: bool) {
    candidate("routing", force, || json!({"board":b.d, "routes":runs}));
}

pub(super) fn design(phase: &str, live: &Value, revision: &Value) {
    candidate(
        phase,
        true,
        || json!({"board":live["board"], "routes":live["routes"], "revision":revision}),
    );
}
