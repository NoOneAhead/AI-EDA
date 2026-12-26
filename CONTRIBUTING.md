# Contributing to AI-EDA

Thank you for your interest in contributing to **AI-EDA**!

AI-EDA is built around deterministic, offline-verifiable hardware design algorithms and strict engineering honesty. Please review the prerequisites, verification workflow, and design principles below before opening a pull request.

## Prerequisites

- **Rust toolchain**: `rustc` / `cargo` `1.88+` (Edition 2024). On Windows, use the MSVC toolchain (`x86_64-pc-windows-msvc` via Visual Studio Build Tools / `vcvars64.bat`).
- **Python**: `3.11+` (for verification scripts, KiCad/EasyEDA/3D exporters, and offline L4 electrical auditing).
- **Optional external verification tools** (never required by the Rust kernel):
  - `kicad-cli` (KiCad 8/9/10) for independent PCB DRC & Schematic ERC cross-checks.
  - `cadquery` (OpenCASCADE) for independent STEP AP214 solid validity checks.
  - `gerbonara` for Gerber round-trip verification.

## Building & Testing

### Rust Kernel

```powershell
# Fast optimized dev build for local iteration
cargo build --profile dev-opt

# Release build (LTO + strip)
cargo build --release

# Run Rust unit and integration tests
cargo test --profile dev-opt --bin aieda
cargo test --profile dev-opt --test cli
```

### Python Exporters, L4 Audit & Commercial Pipeline

```powershell
python experiments/l4_electrical_audit.py --self-test
python -m unittest discover -s experiments -p "test_export_3d.py" -v
python experiments/audit_certified_library.py --self-test
python -m unittest discover -s experiments -p "test_commercial_pipeline.py" -v
```

### Windows x64 Portable Kit Smoke Verification

```powershell
cargo build --release
python experiments/portable.py
```

`portable.py` builds a deterministic ZIP archive twice (asserting byte-identical output), unpacks it into an isolated temporary directory without repo environment variables, and runs the offline CLI acceptance suite.

## Engineering Principles (`AGENTS.md`)

1. **General Algorithms Over Board Hardcoding**: Prefer reusable Rust kernel algorithms, datasheet-backed device cards, and declarative constraints over board-name or refdes special cases.
2. **Strict Engineering Honesty**: Never fabricate passing checks, hide `UNKNOWN` / `provisional` / unmeasured (`measured: false`) statuses, or guess unverified vendor/LCSC part numbers. Preserve real failures, holds, and evidence gaps.
3. **SWD Header Default**: New designs using SWD default to a 1x4 2.54 mm single-row header ordered `1: VTREF (sense only), 2: GND, 3: SWDIO, 4: SWCLK`, unless an explicit locked harness constraint specifies otherwise.
4. **Device Library Provenance**: Certified device cards in `library/certified/devices/` must cite official manufacturer datasheets and match their `.sha256` seals. Unverified or closed-source silicon must remain isolated as `provisional`.
5. **Clean Commits & Zero Local Leaks**: Never commit credentials, local absolute paths, caches (`build/`, `dist/`, `target/`, `__pycache__/`), or unrelated artifacts.

## Pull Request Checklist

- [ ] Code compiles cleanly with `cargo build --profile dev-opt` (and `--release` for kernel changes).
- [ ] New behavior includes both positive and negative unit tests.
- [ ] All relevant Rust and Python test suites pass without skipping or weakening assertions.
- [ ] Documentation and `CHANGELOG.md` reflect real measured results and explicit limitations.
