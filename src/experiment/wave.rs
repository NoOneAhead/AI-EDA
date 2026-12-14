//! Chunk-addressed SI samples. Source files remain untouched, all rows participate in statistics.
use super::*;
use sha2::{Digest, Sha256};
use std::f64::consts::TAU;
use std::io::{BufRead, BufReader, BufWriter, Read, Seek, SeekFrom, Write};
const BLOCK: usize = 8192;
pub(super) fn digest(path: &Path) -> Res<String> {
    let mut h = Sha256::new();
    std::io::copy(&mut fs::File::open(path).map_err(err)?, &mut h).map_err(err)?;
    Ok(format!("{:x}", h.finalize()))
}
#[derive(Default)]
struct Stats {
    mean: f64,
    sum: f64,
    correction: f64,
    m2: f64,
    min: f64,
    max: f64,
    prev: f64,
    t: f64,
    last: f64,
    first: f64,
    high: f64,
    up: usize,
    down: usize,
    lo: f64,
    hi: f64,
    rise: f64,
    fall: f64,
    nr: usize,
    nf: usize,
    clips: usize,
    last_edge: f64,
    single_sample: usize,
    edge_index: usize,
    short: usize,
    interpolated: usize,
    confirmed: usize,
    edge_left: f64,
    edge_right: f64,
    settle: f64,
    entered: Option<f64>,
}
struct Channel {
    gain: f64,
    lo: f64,
    hi: f64,
    range: f64,
    glitch: f64,
}
impl Stats {
    fn sample(&mut self, c: &Channel, i: usize, t: f64, y: f64) {
        // Compensated sum avoids loss of the DC component on large alternating signals.
        let t_sum = self.sum + y;
        self.correction += if self.sum.abs() >= y.abs() {
            (self.sum - t_sum) + y
        } else {
            (y - t_sum) + self.sum
        };
        self.sum = t_sum;
        let diff = y - self.mean;
        self.mean += diff / (i + 1) as f64;
        self.m2 += diff * (y - self.mean);
        if y.abs() >= c.range {
            self.clips += 1
        }
        if i == 0 {
            self.min = y;
            self.max = y;
            self.lo = f64::NAN;
            self.hi = f64::NAN;
            self.last_edge = f64::NAN
        } else {
            self.min = self.min.min(y);
            self.max = self.max.max(y);
            let x = self.prev;
            let dt = t - self.t;
            let cross = |v: f64| self.t + dt * ((v - x) / (y - x));
            let span = c.hi - c.lo;
            let l = c.lo + 0.1 * span;
            let m = c.lo + 0.5 * span;
            let h = c.hi - 0.1 * span;
            if x < l && y >= l {
                self.lo = cross(l)
            }
            if x < h && y >= h && self.lo.is_finite() {
                self.rise += cross(h) - self.lo;
                self.nr += 1;
                self.lo = f64::NAN
            }
            if x > h && y <= h {
                self.hi = cross(h)
            }
            if x > l && y <= l && self.hi.is_finite() {
                self.fall += cross(l) - self.hi;
                self.nf += 1;
                self.hi = f64::NAN
            }
            if (x >= m) != (y >= m) {
                let at = cross(m);
                // Two bracketed crossings imply a width interval. Its lower
                // bound is zero for a single sample, even with uneven spacing.
                if self.last_edge.is_finite() {
                    self.short += usize::from(self.t - self.edge_right < c.glitch);
                    self.confirmed += usize::from(t - self.edge_left < c.glitch);
                    self.interpolated += usize::from(at - self.last_edge < c.glitch);
                }
                self.edge_left = self.t;
                self.edge_right = t;
                if self.last_edge.is_finite() && self.edge_index + 1 == i {
                    self.single_sample += 1
                }
                self.edge_index = i;
                self.last_edge = at;
                if y >= m {
                    if self.up == 0 {
                        self.first = at
                    }
                    self.up += 1;
                    self.last = at;
                    self.high += t - at
                } else {
                    self.down += 1;
                    self.high += at - self.t
                }
            } else if y >= m {
                self.high += dt
            }
        }
        if (y - c.hi).abs() > 0.02 * (c.hi - c.lo) {
            self.settle = t;
            self.entered = None;
        } else if self.entered.is_none() {
            self.entered = Some(t)
        }
        self.prev = y;
        self.t = t
    }
    fn report(&self, c: &Channel, len: usize, start: f64) -> Value {
        let std = (self.m2 / len as f64).max(0.).sqrt();
        let period = (self.up >= 2).then(|| (self.last - self.first) / (self.up - 1) as f64);
        json!({"min":self.min,"max":self.max,"pp":self.max-self.min,"mean":(self.sum+self.correction)/len as f64,"std":std,"rms":self.mean.hypot(std),"ac_rms":std,"clipped_samples":self.clips,"period_s":period,"hz":period.map(|x|1./x),"duty":self.high/(self.t-start),"trigger_s":(self.up>0).then_some(self.first),"rise_s":(self.nr>0).then(||self.rise/self.nr as f64),"fall_s":(self.nf>0).then(||self.fall/self.nf as f64),"overshoot":(self.max-c.hi).max(0.),"undershoot":(c.lo-self.min).max(0.),"settling_to_high_s":self.entered.filter(|t|self.up>0&&*t>=self.first&&*t<self.t).map(|t|t-self.first),"last_outside_high_2pct_s":(self.settle<self.t).then_some(self.settle),"single_sample_excursions":self.single_sample,"short_pulses":self.short,"short_scope":"possible within sampling brackets","confirmed_short_pulses":self.confirmed,"interpolated_short_pulses":self.interpolated,"rising":self.up,"falling":self.down})
    }
}
fn channels(v: &Value) -> Res<Vec<Channel>> {
    let mut seen = BTreeSet::new();
    check((1..=64).contains(&list(v).len()), "1..64 channels")?;
    list(v)
        .iter()
        .map(|p| {
            let name = text(&p["id"])?;
            let lo = num(&p["low"])?;
            let hi = num(&p["high"])?;
            check(
                seen.insert(name) && hi > lo && positive(&p["sigma"])? < 1e100,
                "duplicate channel or invalid levels",
            )?;
            text(&p["net"])?;
            text(&p["unit"])?;
            let gain = n(p, "attenuation", 1.)?;
            let range = n(p, "range", f64::INFINITY)?;
            let glitch = n(p, "min_pulse_s", 0.)?;
            check(
                gain > 0. && range > 0. && glitch >= 0.,
                "channel parameters",
            )?;
            Ok(Channel {
                gain,
                lo,
                hi,
                range,
                glitch,
            })
        })
        .collect()
}
fn source(path: &Path, v: &Value, mut row: impl FnMut(&[f64]) -> Res<()>) -> Res<()> {
    let width = list(&v["channels"]).len() + 1;
    let mut buf = BufReader::with_capacity(1 << 20, fs::File::open(path).map_err(err)?);
    let mut values = vec![0.; width];
    match text(&v["format"])? {
        "json" => {
            let data = read(path)?;
            check(data.is_array(), "JSON sample matrix")?;
            for r in list(&data) {
                check(list(r).len() == width, "JSON width")?;
                for (x, y) in values.iter_mut().zip(list(r)) {
                    *x = num(y)?
                }
                row(&values)?
            }
        }
        "csv" => {
            let mut line = String::new();
            buf.by_ref().take(65537).read_line(&mut line).map_err(err)?;
            let head = std::iter::once(v["axis"].as_str().unwrap_or("time_s"))
                .chain(list(&v["channels"]).iter().map(|c| s(&c["id"])));
            check(
                line.trim()
                    .trim_start_matches('\u{feff}')
                    .split(',')
                    .eq(head),
                "CSV header/order",
            )?;
            loop {
                line.clear();
                if buf.by_ref().take(65537).read_line(&mut line).map_err(err)? == 0 {
                    break;
                }
                check(line.len() <= 65536, "CSV line too long")?;
                let mut it = line.trim().split(',');
                for x in &mut values {
                    *x = it
                        .next()
                        .ok_or("E_LAB CSV short row")?
                        .trim()
                        .parse::<f64>()
                        .map_err(err)?
                }
                check(it.next().is_none(), "CSV extra fields")?;
                row(&values)?
            }
        }
        "f64le" => {
            let implicit = v["implicit_time"] == true;
            let skip = usize::from(implicit);
            let rate = positive(&v["rate_hz"])?;
            let start = n(v, "start_s", 0.)?;
            let mut bytes = vec![0; 8 * (width - skip)];
            let mut i = 0u64;
            while !buf.fill_buf().map_err(err)?.is_empty() {
                buf.read_exact(&mut bytes).map_err(err)?;
                values[0] = start + i as f64 / rate;
                for (k, b) in bytes.as_chunks::<8>().0.iter().enumerate() {
                    values[k + skip] = f64::from_le_bytes(*b)
                }
                row(&values)?;
                i += 1
            }
        }
        _ => return Err(err("format csv/json/f64le")),
    }
    Ok(())
}
fn ingest(path: &Path, v: &Value, to: Option<&Path>) -> Res<Value> {
    let ch = channels(&v["channels"])?;
    let rate = positive(&v["rate_hz"])?;
    let mut writer = to
        .map(|p| fs::File::create(p).map(|f| BufWriter::with_capacity(1 << 20, f)))
        .transpose()
        .map_err(err)?;
    let mut chunks = vec![];
    let mut bytes = Vec::with_capacity(BLOCK * 8 * (1 + ch.len()));
    let mut stats = (0..ch.len()).map(|_| Stats::default()).collect::<Vec<_>>();
    let (mut len, mut start, mut end, mut gaps, mut jitter) = (0, 0., 0., 0, 0f64);
    let mut flush = |b: &mut Vec<u8>| -> Res<()> {
        if !b.is_empty() {
            if let Some(f) = &mut writer {
                f.write_all(b).map_err(err)?
            }
            chunks.push(format!("{:x}", Sha256::digest(&b)));
            b.clear();
        }
        Ok(())
    };
    source(path, v, |row| {
        let t = row[0];
        check(t.is_finite() && t.abs() < 1e20, "invalid time")?;
        if len == 0 {
            start = t
        } else {
            check(t > end, "timestamps must increase")?;
            let dt = (t - end) * rate;
            jitter = jitter.max((dt - 1.).abs());
            if dt > 1.5 {
                gaps += 1
            }
        }
        bytes.extend(t.to_le_bytes());
        for (k, c) in ch.iter().enumerate() {
            let y = row[k + 1] * c.gain;
            check(y.abs() < 1e120, "nonfinite or extreme sample")?;
            stats[k].sample(c, len, t, y);
            bytes.extend(y.to_le_bytes())
        }
        len += 1;
        end = t;
        if len % BLOCK == 0 {
            flush(&mut bytes)?
        }
        Ok(())
    })?;
    flush(&mut bytes)?;
    if let Some(f) = &mut writer {
        f.flush().map_err(err)?
    }
    check(len >= 2, "too few samples")?;
    let mut metrics = json!({});
    for (i, x) in stats.iter().enumerate() {
        metrics[text(&v["channels"][i]["id"])?] = x.report(&ch[i], len, start)
    }
    if v["axis"] == "frequency_hz" {
        check(start >= 0., "negative frequency")?;
        for row in metrics
            .as_object_mut()
            .ok_or("E_LAB frequency series")?
            .values_mut()
        {
            row.as_object_mut().ok_or("E_LAB metric")?.retain(|k, _| {
                matches!(
                    k.as_str(),
                    "mean" | "max" | "min" | "std" | "pp" | "rms" | "clipped_samples"
                )
            })
        }
        return Ok(
            json!({"samples":len,"start_hz":start,"end_hz":end,"metrics":metrics,"chunks":chunks,"block_rows":BLOCK,"axis":"frequency_hz"}),
        );
    }
    let bw = positive(&v["bandwidth_hz"])?;
    Ok(
        json!({"samples":len,"start_s":start,"end_s":end,"gaps":gaps,"irregular":jitter>1e-5,"worst_period_fraction":jitter,"alias_risk":bw*2.>=rate||gaps>0,"metrics":metrics,"chunks":chunks,"block_rows":BLOCK}),
    )
}
pub(super) fn open(path: &Path) -> Res<(String, Value)> {
    let (key, r) = record(path)?;
    check(r["kind"] == "capture", "not a capture")?;
    channels(&r["channels"])?;
    check(
        r["raw_sha256"] == digest(&path.join("source.bin"))?,
        "capture source mismatch",
    )?;
    Ok((key, r))
}
fn capture(q: &Value) -> Res<Value> {
    let input = local(&q["file"])?;
    check(
        fs::metadata(input).map_err(err)?.is_file(),
        "regular file required",
    )?;
    let dst = local(&q["out"])?;
    let kind = s(&q["evidence_source"]);
    check(
        matches!(
            kind,
            "synthetic"
                | "synthetic_fault"
                | "manual_input"
                | "historical_replay"
                | "independent_simulation"
                | "instrument_file"
        ),
        "invalid file evidence; no promotion",
    )?;
    let d = project::bind(q)?;
    let ch = channels(&q["channels"])?;
    check(
        q.get("axis")
            .is_none_or(|a| a == "time_s" || a == "frequency_hz" && q["implicit_time"] != true),
        "time or explicit frequency axis",
    )?;
    for c in list(&q["channels"]) {
        check(
            list(&d.dft["points"])
                .iter()
                .any(|p| p["net"] == c["net"] && c.get("pin").is_none_or(|x| x == &p["pin"]))
                || c["external"] == true,
            "channel not mapped to DFT; mark external explicitly",
        )?
    }
    check(
        q["conditions"].is_object() && q["instrument"].is_object(),
        "conditions and instrument",
    )?;
    text(&q["instrument"]["id"])?;
    text(&q["acquired_at"])?;
    let mut r = json!({"kind":"capture","provenance":d.origin(),"evidence_source":kind,"validation_scope":"file content, declared origin unverified","uncertainty":"per channel sigma after scaling, calibration unverified","raw":"source.bin"});
    for k in [
        "format",
        "axis",
        "channels",
        "conditions",
        "instrument",
        "rate_hz",
        "bandwidth_hz",
        "trigger",
        "implicit_time",
        "start_s",
        "acquired_at",
        "run_id",
    ] {
        if let Some(v) = q.get(k) {
            r[k] = v.clone()
        }
    }
    let tmp = review::stage3(dst)?;
    let result = (|| -> Res<String> {
        let raw = tmp.join("source.bin");
        fs::copy(input, &raw).map_err(err)?;
        r["raw_sha256"] = json!(digest(&raw)?);
        r["index"] = ingest(&raw, &r, Some(&tmp.join("rows.f64")))?;
        if q["op"] == "append" {
            let (key, old) = open(local(&q["previous"])?)?;
            check(
                old["axis"] != "frequency_hz" && r["axis"] != "frequency_hz",
                "append is for time-series only",
            )?;
            check(
                q["previous_sha256"] == key
                    && r["provenance"]["dut"] == old["provenance"]["dut"]
                    && r["channels"] == old["channels"]
                    && r["conditions"] == old["conditions"]
                    && old["instrument"] == r["instrument"]
                    && r["rate_hz"] == old["rate_hz"]
                    && r["evidence_source"] == old["evidence_source"]
                    && num(&r["index"]["start_s"])? > num(&old["index"]["end_s"])?,
                "append discontinuity or stale anchor",
            )?;
            r["previous_sha256"] = json!(key)
        }
        finish(&tmp, dst, &mut r)
    })();
    if result.is_err() {
        let _ = fs::remove_dir_all(&tmp);
    }
    let key = result?;
    Ok(if full(q) {
        r["record"] = json!(key);
        r
    } else {
        json!({"record":key,"samples":r["index"]["samples"],"channels":ch.len(),"first":r["index"]["metrics"][s(&r["channels"][0]["id"])],"gaps":r["index"]["gaps"],"irregular":r["index"]["irregular"],"alias_risk":r["index"]["alias_risk"],"provenance":{"source":r["raw_sha256"],"revision":d.id["revision"]},"evidence_source":kind,"out":dst})
    })
}

fn count(r: &Value) -> Res<usize> {
    let len = r["index"]["samples"].as_u64().ok_or("E_LAB sample count")? as usize;
    check(
        len >= 2 && len.div_ceil(BLOCK) == list(&r["index"]["chunks"]).len(),
        "chunk index",
    )?;
    Ok(len)
}
fn scan(
    path: &Path,
    r: &Value,
    start: usize,
    end: usize,
    mut visit: impl FnMut(&[u8]) -> Res<()>,
) -> Res<()> {
    let len = count(r)?;
    check(start < end && end <= len, "sample window")?;
    let width = (1 + list(&r["channels"]).len()) * 8;
    let mut f = fs::File::open(path.join("rows.f64")).map_err(err)?;
    check(
        f.metadata().map_err(err)?.len() == (len * width) as u64,
        "cache length",
    )?;
    let mut bytes = vec![0; BLOCK * width];
    f.seek(SeekFrom::Start((start / BLOCK * BLOCK * width) as u64))
        .map_err(err)?;
    for block in start / BLOCK..=(end - 1) / BLOCK {
        let base = block * BLOCK;
        let data = &mut bytes[..(len - base).min(BLOCK) * width];
        f.read_exact(data).map_err(err)?;
        check(
            r["index"]["chunks"][block] == format!("{:x}", Sha256::digest(&data)),
            "cache integrity",
        )?;
        for row in data[start.saturating_sub(base) * width..(end - base).min(BLOCK) * width]
            .chunks_exact(width)
        {
            visit(row)?
        }
    }
    Ok(())
}
fn at(row: &[u8], i: usize) -> f64 {
    f64::from_le_bytes(row[i * 8..i * 8 + 8].try_into().unwrap())
}
pub(super) fn channel(r: &Value, id: &str) -> Res<usize> {
    list(&r["channels"])
        .iter()
        .position(|x| x["id"] == id)
        .ok_or_else(|| err("unknown channel"))
}
pub(super) fn window(p: &Path, r: &Value, start: usize, end: usize) -> Res<Vec<Vec<f64>>> {
    check(
        end.saturating_sub(start)
            .saturating_mul(1 + list(&r["channels"]).len())
            <= 1_000_000,
        "query window too large",
    )?;
    let mut rows = vec![];
    scan(p, r, start, end, |row| {
        rows.push((0..row.len() / 8).map(|i| at(row, i)).collect());
        Ok(())
    })?;
    Ok(rows)
}
pub(crate) fn fft(a: &mut [(f64, f64)]) {
    let n = a.len();
    for i in 0..n {
        let j = i.reverse_bits() >> (usize::BITS - n.trailing_zeros());
        if j > i {
            a.swap(i, j)
        }
    }
    let mut m = 2;
    while m <= n {
        let (si, co) = (-TAU / m as f64).sin_cos();
        for block in a.chunks_exact_mut(m) {
            let (mut wr, mut wi) = (1., 0.);
            let (left, right) = block.split_at_mut(m / 2);
            for (x, y) in left.iter_mut().zip(right) {
                let t = (wr * y.0 - wi * y.1, wi * y.0 + wr * y.1);
                *y = (x.0 - t.0, x.1 - t.1);
                *x = (x.0 + t.0, x.1 + t.1);
                (wr, wi) = (wr * co - wi * si, wr * si + wi * co);
            }
        }
        m *= 2
    }
}
fn spectrum(path: &Path, r: &Value, q: &Value) -> Res<Value> {
    let size = q["fft"].as_u64().unwrap_or(4096) as usize;
    let len = count(r)?;
    check(
        (8..=1 << 20).contains(&size) && size.is_power_of_two() && len >= size,
        "FFT size or length",
    )?;
    check(
        r["axis"] != "frequency_hz" && r["index"]["irregular"] == false,
        "irregular times: resample explicitly before FFT",
    )?;
    let id = text(&q["channel"])?;
    let ix = channel(r, id)? + 1;
    let iy = q
        .get("reference")
        .map(|x| channel(r, s(x)).map(|i| i + 1))
        .transpose()?
        .unwrap_or(ix);
    let rate = positive(&r["rate_hz"])?;
    let remove = q["remove_mean"] == true;
    let dc = |i: usize| -> Res<f64> {
        if remove {
            num(&r["index"]["metrics"][text(&r["channels"][i - 1]["id"])?]["mean"])
        } else {
            Ok(0.)
        }
    };
    let (dcx, dcy) = (dc(ix)?, dc(iy)?);
    let rect = match s(&q["window"]) {
        "" | "hann" => false,
        "rect" => true,
        _ => return Err(err("window")),
    };
    let w = (0..size)
        .map(|i| {
            if rect {
                1.
            } else {
                0.5 - 0.5 * (TAU * i as f64 / size as f64).cos()
            }
        })
        .collect::<Vec<_>>();
    let w1 = w.iter().sum::<f64>();
    let w2 = w.iter().map(|x| x * x).sum::<f64>();
    let bins = size / 2 + 1;
    let mut ps = vec![[0.; 4]; bins];
    let mut a = vec![(0., 0.); size];
    let mut b = a.clone();
    let mut i = 0;
    // Use every full window. Include a final overlapping window so the tail is never dropped.
    let blocks = len.div_ceil(size);
    for (start, end) in [(0, len / size * size), (len - size, len)]
        .into_iter()
        .take(1 + usize::from(len % size != 0))
    {
        scan(path, r, start, end, |row| {
            a[i] = ((at(row, ix) - dcx) * w[i], 0.);
            if ix != iy {
                b[i] = ((at(row, iy) - dcy) * w[i], 0.)
            }
            i += 1;
            if i == size {
                fft(&mut a);
                if ix != iy {
                    fft(&mut b)
                }
                for j in 0..bins {
                    let (re, im) = a[j];
                    let (x, y) = if ix == iy { a[j] } else { b[j] };
                    ps[j][0] += re * re + im * im;
                    ps[j][1] += x * x + y * y;
                    ps[j][2] += re * x + im * y;
                    ps[j][3] += im * x - re * y;
                }
                i = 0
            }
            Ok(())
        })?;
    }
    let delta = rate / size as f64;
    let row = |j: usize| {
        let [p, reference, re, im] = ps[j];
        let power = p / blocks as f64;
        let k = if j == 0 || j == size / 2 { 1. } else { 2. };
        json!({"bin":j,"hz":delta*j as f64,"amplitude":k*power.sqrt()/w1,"psd":k*power/(rate*w2),"phase_deg":(ix!=iy&&p>0.&&reference>0.).then(||im.atan2(re).to_degrees()),"gain":(ix!=iy&&reference>0.).then(||re.hypot(im)/reference)})
    };
    let peak = (1..bins)
        .max_by(|&a, &b| ps[a][0].total_cmp(&ps[b][0]))
        .unwrap();
    let harmonics = (2..=8)
        .map(|k| k * peak)
        .take_while(|&j| j < bins)
        .map(row)
        .collect::<Vec<_>>();
    let mut out = json!({"channel":id,"reference":q["reference"],"samples":len,"window":if rect{"rect"}else{"periodic Hann"},"windows":blocks,"removed_dc":[dcx,dcy],"tail_overlap":blocks*size-len,"resolution_hz":delta,"peak":(ps[peak][0]>0.).then(||row(peak)),"alias_risk":r["index"]["alias_risk"],"validation_scope":"linear amplitude, single-sided PSD per Hz; strongest non-DC bin, no interpolation"});
    if full(q) {
        out["harmonics"] = json!(harmonics);
        out["spectrum"] = json!((0..bins).map(row).collect::<Vec<_>>())
    }
    Ok(out)
}
pub(super) fn run(q: &Value) -> Res<Value> {
    if matches!(s(&q["op"]), "append" | "import") {
        return capture(q);
    }
    let p = local(&q["record"])?;
    let (id, mut r) = record(p)?;
    if r["kind"] != "capture" {
        check(q["op"] == "inspect", "expected capture")?;
        return Ok(if full(q) {
            r
        } else {
            json!({"record":id,"kind":r["kind"],"status":r["status"],"scope":r["validation_scope"],"evidence_source":r["evidence_source"],"revision":r["provenance"]["dut"]["revision"]})
        });
    }
    channels(&r["channels"])?;
    let len = count(&r)?;
    let mut out = match s(&q["op"]) {
        "replay" => {
            let raw = p.join("source.bin");
            check(digest(&raw)? == r["raw_sha256"], "source digest")?;
            let mut ix = ingest(&raw, &r, None)?;
            // Reconstruct the historical schema only from newly computed
            // raw-sample statistics. Never copy any recorded index value.
            if r["engine"] == "0.15.0" && r["axis"] != "frequency_hz" {
                for row in ix["metrics"]
                    .as_object_mut()
                    .ok_or("E_LAB metrics")?
                    .values_mut()
                {
                    let m = row.as_object_mut().ok_or("E_LAB metric")?;
                    let old = m
                        .remove("interpolated_short_pulses")
                        .ok_or("E_LAB interpolation")?;
                    m.insert("short_pulses".into(), old);
                    m.remove("confirmed_short_pulses");
                    m.remove("short_scope");
                }
            }
            // Compare exact source-derived binary block hashes and recomputed statistics.
            check(
                parse(&ix.to_string())? == r["index"],
                "recomputed index differs",
            )?;
            scan(p, &r, 0, len, |_| Ok(()))?;
            json!({"status":"reproduced","samples":len,"blocks":list(&ix["chunks"]).len()})
        }
        "spectrum" => spectrum(p, &r, q)?,
        _ if q.get("count").is_some() => {
            let start = q["start"].as_u64().unwrap_or(0) as usize;
            let take = q["count"].as_u64().ok_or("E_LAB count")? as usize;
            let rows = window(p, &r, start, start.saturating_add(take))?;
            if let Some(dt) = q.get("step_s") {
                let dt = positive(dt)?;
                let shift = n(q, "shift_s", 0.)?;
                let first = rows[0][0];
                let last = rows[rows.len() - 1][0];
                let size = ((last - first) / dt).floor() as usize;
                check(
                    size < 1_000_000 / rows[0].len() && take >= 2,
                    "resampling budget",
                )?;
                let mut j = 1;
                let mut data = vec![];
                for i in 0..=size {
                    let t = (first + dt * i as f64).min(last);
                    while j + 1 < take && rows[j][0] < t {
                        j += 1
                    }
                    let (a, b) = (&rows[j - 1], &rows[j]);
                    let w = (t - a[0]) / (b[0] - a[0]);
                    let mut y = vec![t + shift];
                    for k in 1..a.len() {
                        y.push(a[k] + (b[k] - a[k]) * w)
                    }
                    data.push(y)
                }
                json!({"rows":data,"step_s":dt,"shift_s":shift,"scope":"linear interpolation incl gaps, no anti-alias filter","gaps":r["index"]["gaps"]})
            } else {
                json!({"rows":rows,"start":start,"integrity":"requested chunks"})
            }
        }
        _ if full(q) => {
            r["record"] = json!(id);
            return Ok(r);
        }
        _ => {
            let k = q
                .get("channel")
                .map_or_else(|| text(&r["channels"][0]["id"]), text)?;
            channel(&r, k)?;
            json!({"samples":len,"channel":k,"metrics":r["index"]["metrics"][k],"irregular":r["index"]["irregular"],"gaps":r["index"]["gaps"],"alias_risk":r["index"]["alias_risk"],"integrity":"manifest only"})
        }
    };
    out["evidence_source"] = r["evidence_source"].clone();
    out["uncertainty"] = r["uncertainty"].clone();
    out["provenance"] =
        json!({"record":id,"raw":r["raw_sha256"],"revision":r["provenance"]["dut"]["revision"]});
    Ok(out)
}

#[cfg(test)]
mod width_tests {
    use super::*;
    #[test]
    fn archived_v015_capture_replay() {
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("output/v0.15.0/capture");
        let r = run(&json!({"op":"replay","record":path})).unwrap();
        assert_eq!(r["status"], "reproduced");
        assert_eq!(r["samples"], 64);
    }
    #[test]
    fn single_sample_brackets() {
        let mut w = Stats::default();
        let c = Channel {
            gain: 1.,
            lo: 0.,
            hi: 1.,
            range: 10.,
            glitch: 0.0002,
        };
        for (i, y) in [0., 6., 0.].into_iter().enumerate() {
            w.sample(&c, i, i as f64 * 0.001, y)
        }
        assert_eq!((w.short, w.single_sample, w.confirmed), (1, 1, 0));
        let mut z = Stats::default();
        for (i, y) in [0., 6., 0.].into_iter().enumerate() {
            z.sample(&c, i, i as f64 * 0.00008, y)
        }
        assert_eq!((z.short, z.confirmed), (1, 1));
    }
}
