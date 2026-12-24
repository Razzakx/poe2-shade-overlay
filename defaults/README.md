# defaults/ — author's settings/calibration, baked into the program

On first run in an empty folder, the overlay seeds `config.json`,
`template.png`, `eclipse_active.png`, `eclipse_ready.png`, all
seven `ui_*.png` auto-hide templates and `digits/1.png`..`7.png`
from here (existing user files are NEVER overwritten, including on
upgrade). The exe bundles this folder via `overlay.spec` datas.

**Status: Stephane's current settings** (uploaded 2026-12-24 for
the v1.2.1 release): `default_config.json` is his saved config
(debug flipped off for release; `--debug` still enables it), plus
his Shade/Eclipse templates, seven auto-hide templates and digit
templates 1-7. Settings > General > "Restore my default settings"
restores these (backing up the current config first, preserving
the user's own auto-hide calibration).

For GitHub: commit `defaults/` (this is the shared default,
intentionally public). The personal `config.json`/templates next
to the exe stay gitignored — see `.gitignore`.
