# PoE 2 Shade + Eclipse Overlay (prototype)

## v1.2.4 (2026-12-24): app icon + update fix
New Seven Shades app icon on the exe, installer, Start Menu/desktop
shortcuts and tray. In-app update fixed: the app now quits cleanly
before the installer runs (no more Python DLL error). NOTE: updating
TO 1.2.4 from 1.2.3 still uses the old updater — install
`PoE2ShadeOverlay-Setup-1.2.4.exe` manually once from GitHub Releases;
in-app updates are safe from 1.2.4 onward. Stephane's settings remain
the defaults.

## v1.2.3 (2026-12-24): trimmed sound list + Eclipse END sound
READY and Eclipse END alerts share the same 12 sounds: Void Implosion,
Shadow Whisper, Soul Release, Eclipse Shadow Surge, Blade Unsheathe and
Shadow Dissipate, each also reversed with a " (2)" suffix. Stephane's
settings are the defaults for everyone (READY = Shadow Whisper (2),
END = Shadow Dissipate, both volume 0.2): first run seeds his config,
templates and digits; upgrading never overwrites existing settings.
Download `PoE2ShadeOverlay-Setup-1.2.3.exe` from GitHub Releases.

## Download & run — NO Python needed

**Just want to use the overlay? Do NOT install Python.**

1. Download **`PoE2ShadeOverlay-Setup-<version>.exe`** (installer,
   recommended) or the portable **`PoE2ShadeOverlay.exe`** from
   [GitHub Releases](https://github.com/Razzakx/poe2-shade-overlay/releases)
   and run it. No Python, no `build.bat` — GitHub builds both files
   automatically for every release tag.
2. Install **Tesseract OCR** only (free, one time):
   https://github.com/UB-Mannheim/tesseract/wiki — default options,
   no PATH setup needed.
3. Run Path of Exile 2 in **Windowed / Borderless** mode, then
   double-click the exe. SmartScreen warning? **More info → Run anyway**
   (unsigned home-built exe).
4. Settings/calibration: tray icon (bottom-right, check the **^**
   overflow arrow), **F9**, or right-click the overlay. The author's
   settings/calibration are baked in as defaults and seed automatically
   on first run; recalibrate in Settings only if your resolution/UI
   scale differs.

Python is **only** needed for the optional developer paths further
down: running from source (`py overlay.py`) or building the exe
yourself (`build.bat`). If you downloaded the exe, skip every
Python/pip instruction in this README — they do not apply to you.
See `INSTALL.txt` for the full friend-friendly walkthrough.

A small Windows overlay that shows:

- **SHADES: N** — how many Shades you currently have. The Shade buff icon
  moves along the buff bar depending on your other buffs, so instead of
  watching one fixed spot, the overlay searches the whole buff-bar area for
  the icon every frame (OpenCV template matching), then reads the stack
  number on it. No icon found = **SHADES: 0**.
- **ECLIPSE ACTIVE / READY / charging** — Eclipse has **no cooldown**; it's
  ready at full Glory, shown by the yellow bar around its skill icon. The
  skill icon is **grey both while Eclipse is active and while Glory is
  charging** (yellow bar progressing slowly), so grayness can't tell those
  apart. Final logic (priority ACTIVE > READY > charging):
  - **ECLIPSE ACTIVE** (bright purple) — the Eclipse **buff icon** is found
    anywhere in your buff bar (moving template search, same as Shade).
    This is the *only* ACTIVE determinant.
  - **ECLIPSE READY** (gold) — no buff icon, and a (near-)full yellow
    Glory bar around the skill icon. READY indication style is your
    choice (Settings → Colours → **Eclipse READY indication**):
    **Background colour** (default — the whole panel stays in the
    READY colour while ready, or the normal background if "Keep
    READY background colour…" is off) or **Frame around panel** — the panel
    background stays normal and a solid box/frame in your chosen
    **READY frame colour** (default gold) and **thickness** appears
    around the panel edge while READY and disappears otherwise.
  - Both **SHADES** and Eclipse lines are **centred horizontally**
    in the panel, at any width/scale.
  - **ECLIPSE 62%** (dim grey) — no buff icon, partial yellow bar: Glory is
    charging, % estimated from how much of the border is yellow.
  - While ACTIVE, indication style is likewise your choice
    (Settings → Colours → **Eclipse ACTIVE indication**):
    **Background colour** (default — panel stays solid in your
    chosen **ACTIVE background colour**, default deep purple;
    toggle there to turn it off) or **Frame around panel** —
    normal panel background plus a solid frame in your chosen
    **ACTIVE frame colour** (default bright purple) and
    **thickness** while ACTIVE, disappearing otherwise. ACTIVE
    and READY are mutually exclusive, so their frames never
    compete; layout reserves the thicker of the two frames, so
    the panel doesn't jump size between states.
  - The old F7 hotkey timer is legacy/optional — Eclipse has no cooldown
    for it to count. Skill-icon grey/saturation is debug info only.

**Screen-reading only.** It looks at pixels already on your screen. No game
memory, no game files, no input/automation into the game.

> Prototype status: the matching logic passes a synthetic self-test (below),
> and is in daily use in-game. Calibration is resolution/UI-scale
> dependent, so a short recalibration pass may be needed on a
> different setup (Settings → Calibration).

## Settings, tray icon & hotkeys

Everything in this section applies to the downloaded exe — no Python
involved. (Building the exe yourself is optional/developer-only; see
"Optional (developers): build the exe yourself" below Settings.)

**Optional (developers): build the exe yourself.** You can build a
standalone **PoE2ShadeOverlay.exe** from source instead of downloading
it from Releases — Python is needed only for this build step, never
to run the finished exe (Tesseract is still used for OCR if installed;
digit templates work without it).

**Build it (on your Windows PC, one time):**

1. From this zip, copy `overlay.py`, `overlay.spec`, `build.bat`,
   `requirements.txt` (and `fixtures\`) into your existing overlay
   folder — **keep your `config.json`, template PNGs and `digits\`
   exactly as they are**, your calibration carries over. Close any
   running overlay first (tray → Quit) so the exe can be replaced.
2. Double-click **`build.bat`**. It installs the packages + PyInstaller
   and builds for a few minutes. The exe lands in **`dist\PoE2ShadeOverlay.exe`**.
3. Copy `dist\PoE2ShadeOverlay.exe` into your existing overlay folder
   (next to `config.json`, `template.png`, `eclipse_active.png`,
   `digits\`) and double-click it. The exe reads/writes config and
   templates **next to itself**, not in a temp folder — so calibration
   and Settings persist. (You can also leave the exe in `dist\`, but
   then it won't see your calibration; copy config/templates/digits
   next to it if you do.)
4. First launch may show a Windows **SmartScreen** warning ("Windows
   protected your PC") because the exe is unsigned — click
   **More info → Run anyway**. Antivirus may also flag PyInstaller
   exes / the global-hotkey hook as suspicious (false positive; the
   source is `overlay.py`, build it yourself from that). If your AV
   quarantines it, allowlist the exe/folder.

> Honest note: the exe itself could not be built or tested on the
> Linux machine where this was developed (no Windows/Wine there) —
> `build.bat` + `overlay.spec` are provided and the code paths
> (frozen config location, Settings, colours) are self-tested, but
> the first real exe build happens on your PC. If `build.bat` errors,
> send the error text. A windowed exe has no console: normal logs go
> to **`overlay.log`** next to the exe; `PoE2ShadeOverlay.exe --debug`
> (or `--self-test` / `--calibrate ...`) opens a console window and
> still writes `debug\` crops as before.

**System tray icon** — a purple/gold icon in the Windows system tray
(bottom-right, may be under the **^** overflow arrow). **Right-click**
it for Settings / Show-Hide overlay / Toggle click-through / Quit;
**double-click** opens Settings. This always works — even while the
overlay is click-through (right-clicks pass into the game), hidden by
PoE-only visibility, or if global hotkeys fail. To quit, use tray →
Quit (no more Task Manager). Can be turned off in Settings
(restart to apply). Startup prints `[tray]` diagnostics (import,
setup callback, visibility); `py overlay.py --tray-test` runs the
tray icon alone for 30s to diagnose a missing icon. Source runs
need pystray installed: `py -m pip install -r requirements.txt`.

**Settings** — tray icon → **Settings...**, right-click the overlay,
press **F9**, or start with `--settings`. Everything applies **live**
and saves to `config.json`:

- **Only show while Path of Exile 2 is focused** (on by default):
  alt-tab to Discord/browser and the overlay hides; tab back and it
  returns. Settings itself still opens from the tray/F9 while hidden.
- **Show system tray icon** (on by default; restart to apply).
- **Settings theme**: System (follows your Windows light/dark app
  theme) / Light / Dark — switches live.
- **Scale** (font size), **width** in px (0 = auto), **overall
  opacity** (text included), and **background opacity** for the
  panel only (smooth alpha, see below)
- **Colours**: background, Shade text default, Eclipse
  ACTIVE / READY / charging text (colour pickers), **Eclipse ACTIVE
  background** (default deep purple `#5B2A86`) with **Keep ACTIVE
  background colour while Eclipse is active** (on by default — panel
  stays solid in that colour while ACTIVE, background opacity still
  applies, text flips to a contrasting colour if you pick a light
  one), plus **Keep READY
  background colour while Eclipse is ready** (on by default, under
  the Eclipse READY picker): the panel stays in the READY colour
  until Eclipse leaves READY — background opacity still applies,
  and text flips to contrasting black/white when the panel is at
  least half-opaque so it stays readable on bright gold. Off =
  normal background while READY.
- **Eclipse READY indication**: **Background colour** (above) or
  **Frame around panel** — normal panel background plus a solid
  frame/box around the panel edge while READY only, with
  **READY frame colour** picker (default gold `#FFD75E`) and
  **READY frame thickness** slider (1–12 px at scale 1.0, scales
  with overlay size). The frame is drawn at overall opacity, so
  it stays full-strength even at low/zero background opacity;
  layout space for it is reserved while frame style is selected,
  so the panel doesn't jump size when READY starts/stops.
  (ACTIVE has the same choice — see **Eclipse ACTIVE
  indication** below.)
- **Eclipse ACTIVE indication**: **Background colour** (above) or
  **Frame around panel** — normal panel background plus a solid
  frame/box around the panel edge while ACTIVE only, with
  **ACTIVE frame colour** picker (default bright purple
  `#D580FF`) and **ACTIVE frame thickness** slider (1–12 px at
  scale 1.0, scales with overlay size). Same full-strength
  overall-opacity drawing as the READY frame; no text-colour
  flip. With both frame styles on, layout reserves the thicker
  frame so the panel size never jumps between ACTIVE and READY.
- **Shade colour by count**: a picker for each count **0–7**
  (defaults run low = red → high = green), with an on/off toggle
- **Calibration buttons**: buff region, Shade template, Eclipse active
  buff, Eclipse skill icon, and digit templates — same drag-a-box flow
  as `--calibrate` (overlay hides while you drag, then reloads config
  + templates live, no restart)

**Background opacity (smooth):** the overlay is two stacked
windows — a panel window underneath at alpha = overall opacity ×
background opacity, and a text window on top (transparent-keyed, so
only the text pixels show) at alpha = overall opacity. That gives
real, smooth translucency: 1.0 = panel as opaque as overall allows,
0.5 = half-transparent panel with full-strength text, 0 = floating
text only, no panel. Dragging/right-clicking works on the panel area
(clicks fall through the text window onto the panel window) and on
the text itself; at background opacity 0, grab the text. If a text
or READY-frame colour ever exactly equals the key colour
`#010203` it would key out too — pick any other colour. (Non-Windows fallback: single
window, solid panel at overall opacity.)

Right-click also has click-through toggle and Quit. The overlay
**stays where you left it**: its position (`overlay_x`/`overlay_y` in
`config.json`, next to the exe/source) is restored before the window
is shown, saved (debounced) while you drag it, on drag release, and
again on quit (tray Quit / Esc / window close). Resizing in Settings
and PoE-only hide/show do not move it, and a Settings save cannot
clobber a just-dragged position. Startup prints
`[info] restored overlay position x,y` and each save prints
`[info] saved overlay position x,y (reason)` — run `--debug` and
check those lines if it ever lands in the wrong spot. Note: while
click-through is ON,
right-clicks pass into the game — use the **tray icon** (or F9) for
Settings/Quit, or F8 to turn click-through off first.

**F9 reliability:** global hotkeys now register via Win32
`RegisterHotKey` first (no Administrator needed — the old
`keyboard`-package hook silently did nothing without admin, which is
why F9 failed), with the keyboard package as fallback. Startup /
`overlay.log` prints which route each hotkey took, e.g.
`[info] Hotkey F9 (Settings): registered via Win32 RegisterHotKey.`
If another app already owns F9, that line says so and the tray icon
is the route in.

## Default calibration (baked into the program)

The author's calibration lives in **`defaults/`**
(`default_config.json`, `template.png`, `eclipse_active.png`,
`digits/*.png`) and is bundled into the exe. On **first run in an
empty folder**, the overlay seeds `config.json`, the templates and
`digits/` from `defaults/` — so a fresh copy starts with the author's
settings. **Existing files are never overwritten**: recalibration and
Settings changes always win, and deleting `config.json` + restarting
re-seeds from defaults.

To update the baked-in defaults to your current calibration: run
**`capture-defaults.bat`** in your overlay folder (copies your
`config.json`/templates/digits into `defaults/`), then rebuild the exe
with `build.bat`. For GitHub, commit `defaults/` — it is the shared
default on purpose; your personal `config.json` stays gitignored
(see `.gitignore`).

## Sharing with a friend

Your friend does **not** need Python — the exe bundles everything
except Tesseract OCR (free install, linked in `INSTALL.txt`).

1. Copy **`make-share-package.bat`** and **`INSTALL.txt`** from this
   zip into your existing overlay folder (next to your `config.json`).
2. Build the exe first if you haven't: double-click **`build.bat`**
   and wait for `dist\PoE2ShadeOverlay.exe` (or keep the exe you
   already run in the folder).
3. Double-click **`make-share-package.bat`**. It assembles
   `share\PoE2ShadeOverlay\` containing the exe, **your saved
   `config.json`** (your colours, frames, size, position and
   calibration), your template PNGs, your `digits\` templates and
   `INSTALL.txt`, then zips it to **`PoE2ShadeOverlay-share.zip`**
   in your overlay folder. It errors clearly if the exe or
   `config.json` is missing, and warns if templates/digits are.
4. Send your friend that one zip. `INSTALL.txt` inside walks them
   through unzipping, installing Tesseract, borderless/windowed
   mode, SmartScreen "More info → Run anyway", the tray icon
   (including the **^** overflow arrow), Settings (F9/right-click),
   and troubleshooting.

Your settings travel with the package — and since the exe also bundles `defaults/` (see above), even the exe on its own in an empty folder first-run-seeds your calibration. Calibration is
resolution/UI-scale dependent: at the same resolution and UI scale
it may work as-is; otherwise your friend recalibrates from
Settings → Calibration (buff region, Shade icon, Eclipse buff,
Eclipse skill icon, digits 1–7) — `INSTALL.txt` explains how,
including that digit templates from a different UI scale misread
and need recalibrating.

---

## Developer / source notes (optional — exe users can skip)

Everything from here down is for people running from source
(`py overlay.py`), building the exe, or debugging detection.
**Downloaded-exe users: you do not need Python or pip for any of
this.** Your equivalents are Settings → Calibration buttons for
calibration, and `PoE2ShadeOverlay.exe --debug` for debug output.

## Upgrading from an earlier version (IMPORTANT — do NOT start over)

**Do NOT delete your folder, and do NOT re-extract the whole zip over it.**
Your calibration lives in your existing `config.json` and template PNGs
(`template.png`, `eclipse_active.png`, etc.) — re-extracting would wipe
your regions/templates config.

Instead:

1. From the new zip, copy **only `overlay.py`** (and this `README.md` if
   you want it) into your existing overlay folder, replacing the old
   `overlay.py`.
2. **Keep your existing `config.json` and all template PNGs exactly as
   they are.** Existing regions/templates keep working; any new config
   keys are merged in from defaults automatically.
3. Then run only the calibrations you haven't done yet — for Eclipse
   that's typically:
   - `py overlay.py --calibrate eclipse-active` (Eclipse **running**,
     tight box on its buff icon) — required for ACTIVE.
   - `py overlay.py --calibrate eclipse-icon` (any state, tight box on
     the skill icon including the yellow border) — required for
     READY/charging %.
4. No need to redo `buff-region` / `shade-template` if they already work,
   and no need to reinstall Python/packages.
5. **Shade number fix (2026-12-23):** the stack number sits in a black
   strip *under* the Shade icon, not at its bottom-right. The new code
   crops that strip automatically (relative to your template size). If
   your `config.json` still has the old line
   `"number_offset": {"x": 14, "y": 18, "w": 26, "h": 22}` — it is now
   ignored automatically; you may delete that line, nothing else to change.
   IMPORTANT: your `buff_region` box must be tall enough to include the
   number strip under the icons — if SHADES still shows 1, re-run
   `--calibrate buff-region` with a taller box.
6. **Eclipse Glory fix (2026-12-23):** the Glory bar starts at the
   **top, in the middle** of the icon and fills clockwise — Glory % is
   now the contiguous bright-yellow arc from top-centre, anchored on
   real crops (full = 100% READY, ~50% crop = ~53% charging). The
   bronze icon frame no longer counts as Glory (it was inflating % and
   triggering READY early), and READY now requires 100% (see step 8). Old config
   defaults (`eclipse_yellow_hsv_low` [15,80,80]/[15,60,60],
   `eclipse_full_yellow_fraction: 0.65`, `eclipse_full_arc_fraction:
   0.98`, `eclipse_ready_glory_pct: 85`) are **ignored automatically**.
   Your `eclipse-icon` box must be TIGHT around the icon including its
   yellow border — extra margin/keybind label dilutes the arc; if %
   is still way off, re-run `--calibrate eclipse-icon` with a tight box.
7. **Tesseract fix (2026-12-23):** if SHADES was stuck at 1 with
   "tesseract is not installed or it's not in your PATH" despite
   installing it — the installer doesn't add itself to PATH. The
   overlay now auto-detects `C:\Program Files\Tesseract-OCR\tesseract.exe`
   (and the x86 variant). Startup prints `[info] Tesseract OCR: <path>`
   or a warning if truly not found. No config change needed.
8. **Shade digit misreads + Eclipse READY-at-100 (2026-12-23):**
   - OCR is now an ensemble: the number strip is first trimmed to the
     digit(s) (neighbouring buff edges excluded), then 12 preprocessing
     variants (threshold/upscale/padding/psm) vote, weighted by
     Tesseract confidence. Results are cached per unchanged strip, so
     it stays fast. A changed count must also be read **twice in a
     row** before the display changes (`shade_smoothing` /
     `shade_confirm_reads` in config; 0 still shows immediately) —
     that kills one-frame flicker.
   - **Digit-template calibration (reliable path):** if OCR still
     misreads (e.g. 1→7), calibrate each digit once at your UI scale:
     get that exact Shade count up, then
     `py overlay.py --calibrate digit 7` (replace 7 with the count on
     screen) and drag a TIGHT box around just the digit under the
     Shade icon. Repeat for the digits you actually see (likely 1–9;
     add 0 if counts reach 10+). To get each count, let Shades build
     up / decay and calibrate as each number passes. Templates save
     to `digits\<n>.png` and are **preferred over OCR** automatically.
     Note: templates must be cropped on YOUR screen at gameplay scale
     — a template from a differently-sized screenshot won't match.
   - **Eclipse READY only at 100% Glory** (99.5% epsilon internally so
     a full bar triggers; 92% is charging, not READY). Old
     `eclipse_ready_glory_pct` 85/95 in config is auto-ignored.
   - **Max-Shades cap + template floor fix (2026-12-23):** if 1 Shade
     showed as **41** even after calibrating digits 1–6 — calibrated
     templates scored only ~0.46 for the correct digit (old floor was
     0.80, so they never fired) and OCR's confident "41" outvoted "1".
     Now: digit matching is scale-normalised shape comparison with a
     0.35 floor + best-beats-runner-up; `max_shades` defaults to **7**
     and any OCR/template result above it is rejected before voting
     (debug shows `filtered>7[41]`); the number crop is narrow and
     centred under the matched Shade icon (anchored to wherever the
     buff moves in the bar) so neighbouring buffs' numbers stay out,
     and digit isolation keeps only the component centred under the
     Shade icon. Old `digit_template_threshold: 0.8` and the old wide
     `number_offset_frac` in config.json are auto-ignored — **keep
     your config.json and digits\ templates, no recalibration
     needed**, just replace `overlay.py`.
   - **2↔3 swap fix (2026-12-23):** if 2 Shades showed as 3 and 3 as
     2 (all other digits fine) — digit matching stretched every digit
     to the same canvas width and dilated away the left-side pixels
     that separate 2 from 3, compressing all scores. Now matching
     preserves aspect ratio, uses soft grayscale + strict Dice +
     projection profiles, and close calls (margin < 0.05) go to a
     strict pairwise discriminator that only compares where the two
     finalist templates differ. Debug shows `strict[2:.. 3:..]->N`
     and template `sizes[...]` (a digit template much larger than
     ~8x12px may include frame/background — recalibrate 2 and 3
     with a TIGHT box around the digit only). **Replace only
     `overlay.py`**; keep config.json and digits\ templates. If 2/3
     still swap, send `digits\2.png`, `digits\3.png`, and
     `debug\shade_number_crop.png` captured at real 2 and at real 3.
9. **Truncated Shade number crop fix (2026-12-23):** if
   `debug\shade_number_crop.png` showed only the **top half** of the
   digit — the number crop was 22px tall but the digit starts ~12px
   into it and is 12-14px tall, so its bottom was cut off (this also
   caused the 2↔3 swaps: half a digit matches the wrong template).
   Now: measured on the real buff bar (icons y8-76, digits y85-98),
   the crop starts just below the icon (frac y=1.02, h=0.55, ~36px at
   a 66px template) with black padding above and below the digit, and
   that geometry is **enforced in code** - any stale config geometry
   (old frac y=0.94/h=0.34, or a legacy pixel offset under half the
   template tall) is ignored, so no recalibration or config edit is
   needed. Capture also extends 48px **below** your `buff_region`
   box. **Replace only `overlay.py`**; keep config.json and digit
   templates. Restart `py overlay.py --debug` and verify: startup
   prints `PoE2 overlay version: 2026-12-23 shade-crop-full-digit`
   (if it doesn't, the new file didn't replace the old one),
   `debug/shade_number_crop.png` shows the **full digit**, and the
   debug line shows `truncated=False` with crop height ~36, not 22.
10. **PoE-only / dark Settings / background opacity (2026-12-23):**
    replace only `overlay.py`, rebuild the exe with `build.bat` if
    you use it, keep config + templates. New Settings: "Only show
    while Path of Exile 2 is focused" (default ON — if the overlay
    seems to vanish, you alt-tabbed; tray/F9 still open Settings),
    Settings theme System/Light/Dark, and a background-opacity
    slider separate from overall opacity.
11. **Keep READY background colour (2026-12-23):** replace only
    `overlay.py`, rebuild the exe with `build.bat` if you use it,
    keep config + templates (no recalibration; an older config
    without the new key defaults it ON). While Eclipse is READY the
    panel now stays in the READY colour instead of flashing briefly
    and reverting. Toggle: Settings → Colours → **Keep READY
    background colour while Eclipse is ready** (off = brief flash
    only). Startup version should print
12. **Tray icon + F9 fix + ACTIVE background, Darkness bar removed
    (2026-12-23):** replace `overlay.py`, `requirements.txt` and
    `overlay.spec` (new `pystray` dependency for the tray icon),
    keep config + templates, then rebuild the exe with `build.bat`
    (it pip-installs the new requirement) and copy the new exe over
    the old one — close the running overlay first (tray → Quit).
    You get: a system tray icon (right-click Settings / Show-Hide /
    click-through / Quit, double-click Settings) that works while
    click-through or PoE-only hidden; F9/F8/F7 via Win32
    RegisterHotKey (no admin needed, logged at startup); an Eclipse
    ACTIVE background colour picker (default deep purple, solid
    while ACTIVE, toggle in Settings → Colours). The Darkness bar
    is **gone** — toggle, calibration and display removed; old
    `darkness_*` keys in your config.json are ignored automatically
    and dropped on next save. No recalibration needed. Startup
    version should print `2026-12-23 tray-icon`.
13. **Smooth background opacity (2026-12-23):** replace only
    `overlay.py`, keep config + templates, rebuild the exe with
    `build.bat` (close the running overlay first — tray → Quit)
    and copy the new exe over the old one. The pixelated dithered
    panel is gone: background opacity is now smooth true alpha
    (two stacked windows, panel under text). No recalibration,
    no settings change — your existing background-opacity value
    now just renders smoothly. Startup version should print
    `2026-12-23 smooth-bg-alpha`.
14. **Centred text + READY frame option (2026-12-23):** replace
    only `overlay.py`, keep config + templates, **debug first — no
    exe rebuild yet**: run `py overlay.py --debug`. SHADES and
    Eclipse lines are now centred in the panel. New Settings →
    Colours → **Eclipse READY indication**: Background colour
    (existing behaviour) or **Frame around panel** (normal panel +
    solid frame around the edge while READY, with READY frame
    colour + thickness controls). Startup version should print
    `2026-12-23 centred-ready-frame`. Verify centred text, then
    pick Frame style and check the frame appears at READY, panel
    background does not change, and the frame disappears when
    Eclipse goes ACTIVE/charging.
15. **Position persistence (2026-12-23):** replace only `overlay.py`,
    keep config + templates, **debug first — no exe rebuild yet**:
    run `py overlay.py --debug`, drag the overlay somewhere obvious,
    quit via tray, relaunch. It should reappear in the same spot.
    Startup prints `[info] restored overlay position x,y`; dragging
    and quitting print `[info] saved overlay position x,y (...)`.
    Startup version should print `2026-12-23 tray-handler-fix`.
    (Old bug: startup/resize geometry read stale `winfo_x/y` and
    quit saved nothing, so the overlay could revert to an old spot.)
16. **ACTIVE frame option (2026-12-23):** replace only
    `overlay.py`, keep config + templates, **debug first — no
    exe rebuild yet**: run `py overlay.py --debug`. Settings →
    Colours → **Eclipse ACTIVE indication**: Background colour
    (existing behaviour) or **Frame around panel** (normal panel
    + solid frame around the edge while ACTIVE, with ACTIVE
    frame colour + thickness controls, mirroring READY). Startup
    version should print `2026-12-23 active-frame`. Verify the
    frame appears while Eclipse is ACTIVE, panel background does
    not change, and the frame disappears on READY/charging; with
    both frame styles on, panel size should not jump between
    states.
17. **Debug mode:** run `py overlay.py --debug`. Every ~2s it saves crops
   to `debug\` (shade_number_crop.png, shade_number_ocr.png,
   eclipse_icon.png, buff_region.png) and prints shade OCR raw text plus
   Eclipse arc_fraction/arc_inset/glory_pct. Paste those lines / send the
   crops if numbers are still wrong.


---

## 1. Developer only: install Python to run from source (Windows, one time)

> Skip this whole section if you downloaded the exe from Releases —
> you do not need Python. This is only for running `overlay.py`
> directly or building the exe yourself.

1. Install **Python 3.12** from https://www.python.org/downloads/
   - On the first installer screen, tick **"Add python.exe to PATH"**.
2. Unzip this folder somewhere, e.g. `C:\poe2-shade-overlay`.
3. Open **PowerShell** in that folder (Shift+right-click → "Open PowerShell
   window here", or `cd C:\poe2-shade-overlay`) and run:

   ```powershell
   py -m pip install -r requirements.txt
   ```

4. **Tesseract OCR** (reads the Shade stack number — recommended):
   - Install from https://github.com/UB-Mannheim/tesseract/wiki
     (the `tesseract-ocr-w64-setup` installer). It does NOT add itself
     to PATH — that's fine, the overlay auto-detects the standard
     install locations (`C:\Program Files\Tesseract-OCR\` and x86)
     and prints the path it found at startup.
   - Only if you installed it somewhere unusual, set `tesseract_cmd`
     in `config.json` to its full path.
   - No Tesseract? The fallback is digit templates: crop each digit once
     into `digits\0.png` … `digits\9.png` (see Troubleshooting). If neither
     is available and the icon is found but the number can't be read, it
     shows `SHADES: 1` (configurable via `assume_one_if_no_number`).

5. Verify the logic on your machine (no game needed):

   ```powershell
   py overlay.py --self-test
   ```

   You should see `Self-test PASSED`.

## 2. Game settings that matter

- Run PoE 2 in **Windowed** or **Windowed Fullscreen (borderless)**. In
  exclusive fullscreen, Windows may hide always-on-top overlays and screen
  capture can come back black.
- Calibrate at the **resolution + UI scale you actually play at**. If you
  change either later, re-crop the templates (they're pixel-exact).
- Keep the buff bar / skill bar in the same place between calibration and
  play.

## 3. Calibrate (one time, ~5 minutes)

> Exe users: use Settings → Calibration buttons (same drag-a-box
> flow, no Python). The `py overlay.py --calibrate ...` commands
> below are the source/developer equivalents.

Each `--calibrate` command freezes a screenshot of your primary monitor and
lets you drag a box on it. **Get the game into the right state first, then
Alt-Tab to PowerShell and run the command** — the screenshot is taken when
the command starts, so the game state must be on screen at that moment.
Tip: do this in your hideout/town where you can summon Shades safely.

Required calibration (run in order):

```powershell
# 1) Drag a box around your whole buff bar (wide enough for all buffs,
#    tall enough for one icon row + stack numbers). Wider is safer -
#    the Shade and Eclipse buff icons can be anywhere inside it.
py overlay.py --calibrate buff-region

# 2) With Shades ACTIVE, drag a tight box around just the Shade buff icon.
#    Tight is key: don't include neighbouring icons, and try not to include
#    the stack number itself (the number changes, the icon shouldn't).
py overlay.py --calibrate shade-template

# 3) With Eclipse RUNNING, drag a tight box around the Eclipse BUFF icon
#    in your buff bar. This is the sole ACTIVE determinant (the skill icon
#    is grey while charging too, so it can't be used for this).
py overlay.py --calibrate eclipse-active

# 4) Drag a TIGHT box around the Eclipse SKILL icon, INCLUDING the yellow
#    Glory border around it. Any Eclipse state works - the box just tells
#    the overlay where to read the yellow bar for READY/charging %.
#    Don't include neighbouring icons or hotkey letters if you can avoid it.
py overlay.py --calibrate eclipse-icon

# --- Optional legacy fallbacks (skip unless READY/charging struggles)
py overlay.py --calibrate skill-region
py overlay.py --calibrate eclipse-ready
py overlay.py --calibrate eclipse-active-skill
```

Required calibration is steps 1–4. This writes `config.json` (regions)
and `template.png` / `eclipse_active.png` next to `overlay.py`; the
optional steps add legacy template PNGs that are not used for ACTIVE.

### Then check the stack-number position

Shade number crop is `number_offset_frac` in config.json — fractions of the template size, defaulting to the black strip centred under the icon (tuned on a real crop). Only touch it if debug crops show it missing the digits:

"number_offset_frac": {"x": 0.22, "y": 1.02, "w": 0.56, "h": 0.55}
```

The default is the black strip centred under the icon (full digit, with
padding — stale shorter geometry is ignored in code). Only adjust if
your UI scale/layout differs and debug crops miss the digits.

### Eclipse colour tuning (one pass, expected)

Glory % is the **contiguous bright-yellow arc from top-centre,
clockwise** (bar starts at the top, in the middle), anchored
2026-12-23 on real crops: full Glory contiguous arc 0.994 → 100%
READY; ~50% Glory crop 0.522 → ~53% charging; bar erased → 0% (the
bronze frame, V≈50–110, is excluded by the bright-yellow V floor).
Defaults: `eclipse_yellow_hsv_low/high` (`[15,60,120]`–`[35,255,255]`),
`eclipse_full_arc_fraction` (0.99; Glory % = contiguous arc ÷ this),
`eclipse_ready_glory_pct` (100; READY only at full Glory, 99.5 epsilon), `eclipse_active_match_threshold`
(0.80). Legacy keys (`eclipse_full_yellow_fraction`,
`eclipse_border_thickness_frac`, `eclipse_arc_max_inset_frac`,
`eclipse_gray_saturation_threshold`) are debug/compat only.

The `eclipse-icon` box must be TIGHT (icon fills the box, yellow
border included). Extra margin or the keybind label inside the box
shifts the arc centre/ring and dilutes % — that's the first thing to
fix if % is off. Tune: READY early → raise `eclipse_ready_glory_pct`;
full Glory never READY → re-crop tighter, then lower it slightly;
% consistently high/low → adjust `eclipse_full_arc_fraction`. ACTIVE not showing while Eclipse runs
→ re-crop `eclipse-active` tighter / widen `buff-region` / lower
`eclipse_active_match_threshold` to ~0.7. ACTIVE showing when Eclipse
isn't running → raise that threshold / re-crop avoiding neighbours.
Yellow % stuck near 0 → widen the HSV range (lower the S/V floors) or
re-crop `eclipse-icon` tighter around the border. Send a screenshot of
the buff bar + skill icon in each state if it's way off and thresholds
can be fitted.

## 4. Run it

Exe users: double-click `PoE2ShadeOverlay.exe` (no Python).
Source/developer run:

```powershell
py overlay.py
```

- A small always-on-top window shows **SHADES: N** and the Eclipse status:
  **ECLIPSE ACTIVE** in bright purple while it's up, **ECLIPSE READY** in
  gold at full Glory (panel stays gold while ready, unless you turned
  "Keep READY background colour" off in Settings), **ECLIPSE n%**
  dim grey while Glory charges. Colours are `eclipse_active_colour` /
  `eclipse_ready_colour` / `eclipse_charging_colour` in `config.json`.
- **Drag** it anywhere — position is saved as you drag, on release,
  and on quit, and restored on next launch. **Tray icon**
  (bottom-right) right-click for Settings / Show-Hide /
  click-through / Quit, double-click for Settings. **Right-click**
  the overlay or **F9** also opens Settings. **Esc** (while it's
  focused) quits.
- Or run the built **PoE2ShadeOverlay.exe** (see ".exe + Settings"
  above) — same overlay, no Python needed.
- **F7** = legacy manual timer (Eclipse has no cooldown; unused when
  colour detection is calibrated).
- **F8** = toggle click-through (Windows): clicks pass through the overlay
  into the game. Toggle it back off with F8 to drag the window again.
- Capture runs at 20 fps by default (`capture_fps`, Settings slider
  5-30) for fast Shade/Eclipse updates.

Hotkeys, overlay position/scale/opacity, thresholds: all in `config.json`
(see `config.example.json` for a pristine copy).

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| `template.png not found` | Run the two Shade calibration steps (§3, steps 1–2). |
| SHADES always 0, even with Shades up | Template crop too loose/tight, or buff bar moved. Re-crop `shade-template` tightly; make `buff-region` bigger; lower `match_threshold` to ~0.7. |
| Shade digit cut in half in debug/shade_number_crop.png, or `truncated=True` | Stale overlay.py/config geometry. Replace ONLY overlay.py, restart `py overlay.py --debug`, confirm startup version `2026-12-23 shade-crop-full-digit` and crop height ~36 (not 22) with `truncated=False`. No recalibration needed; buff-region already tall enough if numbers are visible in debug/buff_region.png. |
| SHADES shows 1 but you have more | Number isn't being read. Check the startup `[info] Tesseract OCR:` line — if it says not found, install Tesseract (auto-detected in Program Files, PATH not required) or set `tesseract_cmd`. Run `--debug`, check debug/shade_number_crop.png contains the digits (buff_region tall enough?); or add digit templates (below). |
| SHADES flickers / wrong number | Ensemble OCR + 2-read smoothing should handle most. If a digit still consistently misreads (1→7 etc.), calibrate digit templates: `py overlay.py --calibrate digit <n>` with that count up, tight box on the digit. Templates are preferred over OCR (0.35 shape-match floor, best must beat runner-up; results above `max_shades` 7 are rejected, so 41 can never display). Debug prints `templates[...] best=.. margin=.. accepted`, `vote[...]`/`filtered>7[...]` and `accepted=N via ...`. |
| ECLIPSE READY never shows at full Glory | Run `--debug` and check `contiguous_arc` at full Glory (should be ~0.99, glory_pct ~100). If low: re-crop `eclipse-icon` TIGHT incl. border (extra margin dilutes the arc). READY requires 100% Glory (99.5 epsilon) by design — 92% is charging. Old Eclipse config defaults are auto-ignored. |
| ECLIPSE READY shows before full Glory | READY requires 100% Glory (99.5 epsilon). If it still shows early, check debug `glory_pct`/`contiguous_arc` at that moment and send them. |
| ECLIPSE ACTIVE never shows | Buff icon not matching: re-run `eclipse-active` calibration with Eclipse running (tight box), widen `buff-region`, or lower `eclipse_active_match_threshold` to ~0.7. Grey/saturation settings do not affect ACTIVE. |
| Charging shows as ACTIVE | Eclipse buff template false-matching another buff: raise `eclipse_active_match_threshold`, re-crop `eclipse-active` tighter. Note ACTIVE outranks READY, so a false active hides READY. |
| Glory % stuck at 0 / wild | `eclipse-icon` box includes neighbours/background, or yellow HSV misses the bar. Re-crop tight; adjust HSV. |
| Overlay invisible in game | Use Windowed/Borderless, not exclusive fullscreen. |
| Black capture / nothing matches | Same as above; also make sure PoE 2 is on your **primary** monitor (calibration/capture use monitor 1). |
| Overlay disappears when I alt-tab | That's "Only show while Path of Exile 2 is focused" (Settings, on by default). Turn it off there if you want it always on top. Tray icon / F9 opens Settings even while hidden. |
| Background looks dotted/checkered/pixelated | You're on the old build. Replace `overlay.py`, rebuild the exe with `build.bat`, confirm startup version `2026-12-23 smooth-bg-alpha` — background opacity is smooth alpha now. |
| Overlay doesn't stay where I left it | Replace ONLY overlay.py, run `py overlay.py --debug`, confirm version `2026-12-23 tray-handler-fix`. Drag it, quit via tray, relaunch: startup should print `[info] restored overlay position x,y` matching the `[info] saved overlay position x,y (quit)` from the previous run. If they differ, paste both runs' `[info]` lines. Note the exe and source each use the `config.json` next to themselves — running the exe from a different folder than the source means a different saved position. |
| F7/F8/F9 do nothing | Hotkeys register via Win32 RegisterHotKey first (no admin needed); check the startup/`overlay.log` `[info] Hotkey ...` lines — if another app owns the key, it says so. The tray icon always works for Settings/Quit. |
| No tray icon | 1) Click the **^** overflow arrow by the clock — Windows hides new tray icons there. 2) Source run: pystray was added to requirements after the first install, so run `py -m pip install -r requirements.txt` (or `py -m pip install pystray pillow`), then `py overlay.py --debug` and read the `[tray]` lines — they now say exactly what happened (import OK/failed, setup callback, `icon.visible=True`, thread died). 3) Isolate it: `py overlay.py --tray-test` runs only the tray icon for 30s with diagnostics and prints menu clicks. 4) Confirm "Show system tray icon" is on in Settings. Exe builds get pystray via `build.bat` automatically. 5) `ValueError` at MenuItem creation (3-argument lambda) was fixed in `2026-12-23 tray-handler-fix` — named 2-argument handlers; replace only overlay.py and rerun `--tray-test`, expect `[tray] OK`. |
| Can't click the overlay / can't close it | Click-through is ON. Use the tray icon → Settings / Toggle click-through / Quit. |

**Digit templates (reliable OCR alternative):** with a known Shade count
on screen, run `py overlay.py --calibrate digit <n>` and drag a tight box
around just the digit under the Shade icon; repeat for digits 1–9 (and 0
if counts reach 10+), letting Shades build/decay to reach each count.
Saves `digits\<n>.png` at gameplay scale. If any digit templates exist
they are preferred over OCR (OCR remains the fallback for uncalibrated
digits).

## Files

| File | What |
|---|---|
| `overlay.py` | The whole app (detection, calibration, overlay, Settings, self-test) |
| `build.bat` / `overlay.spec` | Build `dist\PoE2ShadeOverlay.exe` (PyInstaller, onefile, windowed) |
| `PoE2ShadeOverlay.exe` | Built program (after build.bat; copy next to config.json) |
| `overlay.log` | Exe log file (windowed build has no console) |
| `config.json` | Your calibration + settings (created/updated by `--calibrate`) |
| `config.example.json` | Pristine config copy to reset from |
| `requirements.txt` | Python packages |
| `template.png` | Your cropped Shade icon (after calibration) |
| `eclipse_ready.png` | Eclipse skill icon crop (optional legacy fallback) |
| `eclipse_active.png` | Eclipse buff icon crop (**required** — sole ACTIVE determinant) |
| `eclipse_active_skill.png` | Grey Eclipse skill icon crop (optional legacy, not used for ACTIVE) |
| `digits\` | Calibrated digit crops (`--calibrate digit <n>`); preferred over OCR |
| `fixtures\eclipse_full_glory.png` / `eclipse_half_glory.png` | Real full- / ~50%-Glory crops used by `--self-test` |

## Limitations (honest list)

- The .exe build (build.bat/overlay.spec) was not built/tested on the
  Linux dev machine (no Windows/Wine); first build is on your PC.
  Settings UI + frozen config paths are self-tested (129 checks).
- Not tested in-game — template/OCR behaviour depends on your resolution,
  UI scale, and the exact icon art. One tuning pass is expected.
- If the Shade icon animates/pulses or has a duration sweep over it, match
  scores will dip; lower `match_threshold` if detection drops out.
- Stack-number OCR on tiny digits is the weakest link; digit templates are
  the reliable fallback if Tesseract misreads.
- Primary monitor only. Multi-monitor offsets aren't handled.
- Eclipse Glory arc thresholds are fitted to a real full-Glory crop
  (2026-12-23); a different UI scale/box tightness may still need a
  small tuning pass (see
  "Eclipse colour tuning"). Glory % is an estimate from the yellow arc
  length around the icon, not an exact readout.
- Background opacity is smooth alpha via two stacked windows on
  Windows (panel window under a transparent-keyed text window);
  that Windows behaviour was not tested on Windows here. PoE-only
  visibility matches the foreground
  window title "Path of Exile 2" on Windows; other platforms always
  show. Tray icon (pystray) and Win32 hotkeys are Windows-only and
  were not tested on Windows here; both degrade gracefully (logged
  warning, overlay keeps running) if unavailable.
- ACTIVE depends entirely on the Eclipse buff-icon template matching in
  the buff bar. If that icon animates/pulses or has a duration sweep,
  match scores may dip — lower `eclipse_active_match_threshold` if ACTIVE
  drops out, raise it if it false-triggers on other buffs.

## v1.2.2 (2026-12-24): release — Stephane's settings are the defaults

First release build. Stephane confirmed everything works in game.
His current settings/calibration (colours, per-Shade colours +
opacities, READY flash/sound, size/opacity/position, buff/Eclipse
regions, all seven auto-hide templates + regions, digit templates
1-7) are baked into `defaults/` and seed automatically on first
run for everyone who downloads it. Existing `config.json`/
templates are never overwritten on upgrade. Maintainer release:
commit, then tag `v1.2.2` and push the tag — GitHub Actions builds
`PoE2ShadeOverlay.exe` + `PoE2ShadeOverlay-Setup-1.2.2.exe` and
attaches both to the GitHub Release. Users download the Setup exe
from Releases; no Python needed (Tesseract only).

Updates: Settings > General > **Check for updates** (or the startup check toggle). If a newer GitHub release exists you're asked **Update now / Later** — nothing downloads or installs without Update now. Update now downloads the Setup installer from GitHub Releases, runs it quietly (settings/calibration preserved), and restarts the app. Any failure opens the Releases page instead.

## v1.1.16-debug (2026-12-24): READY flash/sound ordering fix

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.16-debug`; verify in game BEFORE building/tagging.
In game the READY display hung then appeared with no flash:
synthesis ran on the Tk thread, nothing forced a paint, and
UI-check/debug work starved the flash animation. Now the READY
sound is pre-synthesized at startup/Settings change and cached,
playback+synthesis are fully off-thread, READY text + flash are
painted (update_idletasks) before sound starts, and UI checks /
debug PNG writes pause while the flash runs.

## v1.1.15-debug (2026-12-24): deep READY sounds + outer flash border

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.15-debug`; verify in game BEFORE building/tagging.
READY sound dropdown gains Void Implosion (1.3s suck-in into a
sub burst) and Eclipse Shadow Surge (1.5s dark surge into a low
minor hit), synthesized in code matching the auditioned samples
(no WAV files shipped); volume/Test apply. New READY flash
(default ON): a bright outer glow band flashes around the
existing border/panel a few times then fades when Eclipse
becomes READY; layout reserves the band so nothing jumps.
Settings > Eclipse: flash toggle, Test flash, duration,
thickness and colour sliders/picker. Static READY frame/panel
unchanged underneath.

## v1.1.14-debug (2026-12-24): per-Shade opacity sliders

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.14-debug`; verify in game BEFORE building/tagging.
Settings > Shades: an opacity slider (0.00-1.00, default 1.00)
beside each Shade colour 0-7 (`shade_opacities` in config.json).
Tk text has no alpha, so the colour blends toward the panel
background - 0.00 fades into the panel. Dragging previews that
count on the overlay live; releasing saves. The separate
"Shade text (default)" colour setting is removed: the
Shades = 0 colour is now the fallback/default colour, and an
old `shade_colour` key in config.json is dropped on load.

## v1.1.13-debug (2026-12-24): no digit-0 calibration

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.13-debug`; verify in game BEFORE building/tagging.
Removed the "Calibrate digit 0" option entirely: 0 Shades means
no Shade icon and no zero is displayed. Settings > Calibration,
digit status, startup/debug warnings and `--calibrate digit`
now cover digits 1-7 only (a stray `digits/0.png` is ignored).

## v1.1.12-debug (2026-12-24): digit 7 auto-learns (no pausing)

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.12-debug`; verify in game BEFORE building/tagging.
7 Shades is too brief to pause and calibrate digit 7 by hand, so
missing digit templates now auto-learn: 3 consistent OCR reads of
7 within 15s (mutually similar digit crops, plus a 7-shape check -
wide top bar, no bottom bar - rejecting 1/2 confusions) save
`digits/7.png` automatically and log `AUTO-LEARNED digit 7`.
Never overwrites an existing template; Settings > Calibration
status then shows 7 calibrated. Manual calibration still works.

## v1.1.11-debug (2026-12-24): digit 7 missing (7 showed as 2)

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.11-debug`; verify in game BEFORE building/tagging.
Bundled defaults ship digit templates 1-6 only, so 7 Shades
force-matched the closest template and showed as 2. Settings (F9)
> Calibration now lists calibrated/missing digits 0-7 with a
per-digit "Calibrate digit N" button each; startup and --debug
warn while a needed digit is missing. While templates are
incomplete, OCR arbitrates over a template force-match. Fix:
get 7 Shades up, Settings > Calibration > "Calibrate digit 7",
drag a tight box on the 7 under the Shade icon (or
`py overlay.py --calibrate digit 7`).

## v1.1.10-debug (2026-12-24): pulse/flash removed, frame + drag fixes

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.10-debug`; verify in game BEFORE building/tagging.
READY **pulse/flash removed entirely** (Stephane disliked both):
no Settings toggle/dropdown/Test button, no READY animation, old
`ready_pulse_*` config keys are dropped on load and never written
back. READY sound, colour and frame stay (static while READY).
**Frame/background:** panel padding widened, a configured width is
now the panel width with the frame band added outside it, and the
background window is inset to the panel rect so the background
fits inside the frame instead of sticking out past it.
**Drag fix:** clicking/dragging the overlay takes foreground focus
from PoE 2, so it used to hide mid-drag ("poe-not-focused") and
stay invisible until PoE refocused. While dragging, for 2s after
release, or while the overlay has focus it now stays visible, and
it redraws/lifts on release. v1.1.9 cleanups kept (Shade text
colour on Shades tab, no heuristic controls on Auto-hide).

## v1.1.9-debug (2026-12-24): strong READY pulse/flash + Settings cleanup

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.9-debug`; verify in game BEFORE building/tagging.
READY pulse redesigned (old one barely noticeable): **3 clear
cycles** over the pulse-seconds duration - background blends fully
to the READY colour and goes solid at each peak, frame thickens to
the full reserved band and brightens toward white, panel/text
scale-bounces ~9%, overall opacity boosts at peaks. Settings ->
Eclipse -> **Pulse style** dropdown: **Pulse** (smooth strong
swell) or **Flash** (hard on/off square wave, no fade), plus a
**Test pulse** button that plays the selected style on the overlay
immediately, even with Settings open. Toggle/duration/colours
still apply. Also: Shade text colour moved to the **Shades** tab;
Auto-hide tab heuristic controls/text removed (backend stays
default OFF; calibration buttons/status, template threshold and
check speed remain).

## v1.1.8-debug (2026-12-24): Settings tidy-up

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.8-debug`; verify in game BEFORE building/tagging.
Settings reorganized into tabs: **Display** (size/opacity/colours),
**Eclipse** (READY sound dropdown/volume/Test, pulse, ACTIVE/READY
colours + indication), **Shades** (detection speed, per-count
colours), **Auto-hide** (toggle, thresholds, check speed, live
status, 7 window calibration buttons with calibrated status),
**Calibration** (buff/Shade/Eclipse templates + digit), **General**
(PoE-only, tray, theme, updates/startup, restore defaults). Every
existing setting kept, config unchanged. Window is bigger
(840x880, resizable, scrollable), base font 12pt / headings 14pt,
and text scales proportionally as you resize the window
(clamped 10-20pt base, debounced).

## v1.1.7-debug (2026-12-24): four new READY sounds

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.7-debug`; verify in game BEFORE building/tagging.
Settings -> Eclipse READY alert -> READY sound dropdown now has
eight sounds: Chime, Ding, Low, Whoosh, **Shadow Whisper**,
**Blade Unsheathe**, **Deep Gong**, **Power-Up** (the four
auditioned samples Stephane picked). All synthesized in code,
deterministic, no WAV files shipped; volume slider + Test sound
apply to each. Config values: `shadow_whisper`,
`blade_unsheathe`, `deep_gong`, `power_up`.

## v1.1.5-debug (2026-12-24): faster auto-hide + Shade detection

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.5-debug` and log `speed: capture_fps=20 tick=50ms
ui_check_interval=0.06s ui_hide_confirm=1`; verify in game
BEFORE building/tagging. Stephane confirmed 1.1.4 (F10,
Eclipse, Shade count, inventory auto-hide) but reported ~1s
hide delay.

- **Auto-hide latency ~1s -> ~110ms worst case:** UI check
  0.25s -> 0.06s (Settings slider), hide on the FIRST confident
  template match (show still needs 2 closed reads, anti-flicker),
  and only each template's small search ROI is grabbed - no
  full-screen capture or panel score unless the experimental
  heuristic is on or a region is missing. Synthetic profile:
  ROI match 0.65ms vs full-frame 179ms at 2560x1440.
- **Shade detection faster:** capture 8 -> 20 fps (Settings
  slider 5-30, live), so the 2-read anti-flicker confirm is
  ~50-100ms instead of ~250ms. Grayscale cached template
  matching (15.8ms -> 6.6ms synthetic buff bar), digit
  templates cached instead of re-read from disk every tick,
  deadline scheduling so effective fps matches the setting.
  Debug line logs capture_fps/tick_ms/shade_ms/ui_check_ms.
- **Migration:** exact old defaults (capture_fps 8,
  ui_check_interval_seconds 0.25) in an existing config are
  upgraded on load (logged); tuned values are kept.

## v1.1.4-debug (2026-12-24): template-only auto-hide, F10 persists, whoosh

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.4-debug`; verify in game BEFORE building/tagging.

- **Heuristic auto-hide OFF by default:** Stephane's log showed
  ordinary gameplay scoring ui_score 0.946-0.991 (threshold
  0.60), so the overlay hid permanently and only Settings showed
  it. Auto-hide now triggers ONLY on a calibrated UI template
  match (inventory/stash/tree/map/character/Last Bastion/Hire Units header, tight box on a fixed
  header/title element). No templates calibrated = auto-hide
  does nothing. The heuristic is an explicit Settings opt-in
  ("Experimental: also hide on heuristic panel score", default
  OFF, `ui_heuristic_enabled`); ui_score is still logged.
  Existing configs keep `hide_when_ui_open` as-is and get
  heuristic OFF automatically.
- **F10 force-show persists** until F10 again; PoE focus changes
  never clear it (in game PoE is always foreground, so the old
  focus-clear instantly undid every show). Startup still
  visible/auto. Cycle: auto -> force hide/show -> auto.
- **New READY sound "whoosh":** synthesized filtered-noise sweep
  (generated WAV, no files), volume applies. Sound selection is
  now a **dropdown** in Settings (Chime/Ding/Low/Whoosh), saves
  live, Test plays the selected sound. Default unchanged
  (existing config value wins).

## v1.1.3-debug (2026-12-24): config repair, startup visible, UI auto-hide chain

Debug-first: run `py overlay.py --debug`, startup must say
`1.1.3-debug`; verify in game BEFORE building/tagging.

- **Placeholder-derived config repair:** the 1.1.1 zip overwrote
  `config.json`; re-saving/recalibrating over it left placeholder
  values (`eclipse_icon_region` 1904,1350,72x77 instead of the
  calibrated 1909,1358,62x62, alpha 0.85/bg 1.0 instead of
  0.65/0.75), so full Glory read ~11% charging. On startup, a
  marker-less config with a placeholder signature has ONLY its
  placeholder-valued fields restored from
  `defaults/default_config.json` (each logged, original backed up
  to `config.pre-restore-backup.json`, migration marker stamped).
  Legit custom configs are preserved. Settings -> Calibration ->
  **Restore my default settings** force-restores defaults
  (UI-template calibration preserved).
- **Eclipse arc rescue:** a loose/offset icon box no longer kills
  the full-Glory reading (near-square sub-crop search accepts only
  an essentially complete arc; partial Glory is not inflated).
- **Starts visible:** F10/manual visibility is session-only and
  never saved; overlay always starts visible, PoE-only/UI
  auto-hide resume once PoE 2 is first focused. Toggling F10 back
  from hidden returns to auto; force-show clears on PoE focus.
- **UI auto-hide chain (inventory/stash/tree/map/character/Last Bastion/Hire Units + heuristic):**
  scores only evaluated while PoE 2 is foreground (a dark desktop
  scored 0.884); heuristic is region-max so a right-side inventory
  panel triggers; template files reload on change without
  relaunch; lost search region falls back to full-frame search;
  grayscale template matching; startup logs each UI template's
  file/size/region/status; `--debug` logs `ui check:` scores and
  every visibility change with reason
  (manual/poe/ui/settings/startup); Settings shows live
  ui_score/template scores/reason and per-template calibrated
  status.

## v1.1.1-debug (2026-12-24): READY cue + calibration/Settings fixes

Debug-first: run `py overlay.py --debug`, confirm the startup line
says `1.1.1-debug`, and verify in game BEFORE building/tagging a
release. Fixes: READY pulse argument was dropped in
`apply_overlay_style` (pulse never drawn); READY sound used
`SND_MEMORY|SND_ASYNC` and its WAV bytes were freed before playback
(now sync-in-thread, logged); calibration screenshot raced the
Settings withdraw and the capture tick could re-show the overlay
over the calibration screen (now 400ms settle + tick paused);
Settings was left withdrawn after calibration and reopening only
lifted it (now deiconified/restored on finish AND cancel; Close
button clears the window reference). Debug log lines:
`eclipse transition: X -> ready`, `Eclipse READY cue fired`,
`READY sound: playing/finished`, `READY pulse start`,
`calibration start/finish`, `Settings window opened/closed/reopened`.

## v1.1.0 (2026-12-23): F10, READY sound/pulse, UI auto-hide, updates, installer

- **F10 show/hide** (also tray/right-click Show/Hide): manual override
  beats PoE-only visibility and UI auto-hide until toggled back.
  Settings open always shows the overlay so controls stay reachable.
  F8 = click-through, F9 = Settings.
- **Eclipse READY sound** (Settings → Eclipse READY alert, default ON):
  generated tone (chime/ding/low/whoosh, dropdown), volume slider, Test button. Fires
  once on transition into READY only (2s cooldown), never repeats
  while READY. No sound files; Windows winsound.
- **Eclipse READY pulse** (default ON): frame pulses once (~0.9s,
  slider) on transition into READY, in both bg and frame styles.
- **Hide when a game UI window is open** (default ON): inventory,
  stash, passive tree, atlas/map, character, vendor, settings.
  Heuristic: fraction of sampled screen cells that are flat dark
  panel vs textured world (`ui_panel_score`), threshold default
  0.60, 2-read hysteresis. **Limitation:** very dark flat maps /
  loading screens can false-positive; if it hides during gameplay
  raise Settings → UI panel threshold, if UI windows don't hide it
  lower it. Tune with `py overlay.py --debug`: compare `ui_score`
  with a UI window open vs closed, set threshold between them.
  Optional exact signal: Settings → Calibration → UI template
  (inventory/stash/tree/map/character/Last Bastion/Hire Units header, tight box on a fixed header
  element while that window is open); any template match also hides.
  F10 manual show overrides auto-hide.
- **Update check** (Settings → Updates & startup): queries GitHub
  Releases (`Razzakx/poe2-shade-overlay`), notify + link only, never
  auto-downloads/installs. Optional check-on-startup toggle
  (default off). No release/network = graceful message.
- **Start with Windows** toggle in Settings (HKCU Run key).
- **Installer:** `build-installer.bat` (needs Inno Setup 6, free:
  https://jrsoftware.org/isinfo.php) builds the exe then
  `dist\PoE2ShadeOverlay-Setup-1.1.0.exe` — per-user install,
  Start Menu shortcut, optional desktop shortcut, optional
  start-with-Windows, uninstaller. Existing config/templates in the
  install folder are not overwritten. Portable exe/zip still works.
  Tag the GitHub release `v1.1.0` so update checks compare correctly.

## Releasing (maintainer) — GitHub builds it for you

No local build needed. `.github/workflows/build.yml` runs on
GitHub's Windows runner: installs Python 3.12 + dependencies, runs
`--self-test`, builds `PoE2ShadeOverlay.exe` with PyInstaller
(`overlay.spec`), compiles the Inno Setup installer
(`installer.iss`, version taken from the tag), and attaches both
files to the GitHub Release.

To publish a release:

1. Bump `APP_VERSION` in `overlay.py` (and the default
   `MyAppVersion` in `installer.iss` to match), commit, push.
2. Tag and push the tag:

   ```
   git tag v1.1.0
   git push origin v1.1.0
   ```

   (Use the new version number; the workflow fails on purpose if
   the tag and `APP_VERSION` don't match.)
3. Watch it under the repo's **Actions** tab (a few minutes).
4. When it's green, the **Releases** page has the release with
   `PoE2ShadeOverlay-Setup-<version>.exe` and the portable
   `PoE2ShadeOverlay.exe` attached. Users download the installer —
   no Python, no `build.bat`.

Test build without releasing: Actions tab → **Build** → **Run
workflow**; the exe + installer appear as downloadable artifacts on
that run. `build.bat` / `build-installer.bat` remain as local
fallbacks. If a run goes red, open the failed step in Actions and
read/paste the error — first run especially may surface
Windows-only build issues.
