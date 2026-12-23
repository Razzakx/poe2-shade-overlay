# defaults/ — author's calibration, baked into the program

On first run in an empty folder, the overlay seeds `config.json`,
`template.png`, `eclipse_active.png` and `digits/*.png` from here
(existing user files are never overwritten). The exe bundles this
folder via `overlay.spec` datas.

**Status: Stephane's real calibration** (uploaded 2026-12-23):
`default_config.json` is his saved config, `template.png` (68x66 Shade
icon), `eclipse_active.png` (68x68), `digits/1.png`..`6.png`. To update
them later, either:

1. Run **`capture-defaults.bat`** on his PC (copies his current
   `config.json` → `defaults/default_config.json`, templates and
   `digits/*.png` → `defaults/`), then rebuild the exe (`build.bat`), or
2. Upload his `config.json`, `template.png`, `eclipse_active.png` and
   `digits/*.png` and drop them in here (config renamed to
   `default_config.json`).

For GitHub: commit `defaults/` (this is the shared default,
intentionally public). The personal `config.json` next to the exe
stays gitignored — see `.gitignore`.
