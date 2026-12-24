# Third-Party KiCad Official Library Assets (License-Isolated)

Files placed in `devices/` under this directory are converted from KiCad Official Libraries
(`kicad-symbols`, `kicad-footprints`, `kicad-packages3D`) via `experiments/kicad_lib_import.py`.

- **License**: Creative Commons Attribution-ShareAlike 4.0 International (`CC-BY-SA-4.0`)
  with the **KiCad Library License Exception** (https://www.kicad.org/libraries/license/).
- **Isolation Policy**: All converted KiCad official cards are tagged `"library_tier": "third_party_kicad"`,
  retain explicit `"license"` and `"attribution"` metadata plus `.sha256` sidecars, and are
  strictly segregated from `AI-EDA`'s core engine and `library/certified/devices/`.
