# PoE 2 Shade + Eclipse Overlay (prototype)

A small Windows overlay that shows:

- **SHADES: N** — how many Shades you currently have. The Shade buff icon
  moves along the buff bar depending on your other buffs, so instead of
  watching one fixed spot, the overlay searches the whole buff-bar area for
  the icon every frame (OpenCV template matching), then reads the stack
  number on it. No icon found = **SHADES: 0**.
- **ECLIPSE ACTIVE / READY / cooldown** — three states, in priority order:
  - **ECLIPSE ACTIVE** (bright purple) while Eclipse is up, detected by
    finding the Eclipse buff icon anywhere in your buff bar (it moves like
    the Shade buff), and/or an active-state Eclipse skill icon.
  - **ECLIPSE READY** (gold, flashes the moment it becomes ready) when your
    Eclipse skill icon is in its ready state (template-matched in your
    skill-bar area, ready icon vs greyed/cooldown icon).
  - **Eclipse: cooldown** (dim grey; with a countdown like `Eclipse: 3.2s`
    when the timer fallback is running).
  - ACTIVE detection is optional: skip its calibration and you get
    READY/cooldown only, exactly as before. Skip the ready/cooldown
    calibration too and a hotkey timer is the fallback: press **F7** when
    you cast Eclipse and it counts down your configured cooldown, then
    shows ECLIPSE READY.

**Screen-reading only.** It looks at pixels already on your screen. No game
memory, no game files, no input/automation into the game.

> Prototype status: the matching logic passes a synthetic self-test (below),
> but it has **not** been tested in-game. Expect one calibration/tuning pass
> on your PC — that's normal for template matching, and the steps below walk
> through it.

---

## 1. Install (Windows, one time)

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
     (the `tesseract-ocr-w64-setup` installer).
   - If the overlay can't find it, set `tesseract_cmd` in `config.json` to
     e.g. `"C:\\Program Files\\Tesseract-OCR\\tesseract.exe"`.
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

Each `--calibrate` command freezes a screenshot of your primary monitor and
lets you drag a box on it. **Get the game into the right state first, then
Alt-Tab to PowerShell and run the command** — the screenshot is taken when
the command starts, so the game state must be on screen at that moment.
Tip: do this in your hideout/town where you can summon Shades safely.

Run these in order:

```powershell
# 1) Drag a box around your whole buff bar (wide enough for all buffs,
#    tall enough for one icon row + stack numbers). Wider is safer -
#    the Shade icon can be anywhere inside it.
py overlay.py --calibrate buff-region

# 2) With Shades ACTIVE, drag a tight box around just the Shade buff icon.
#    Tight is key: don't include neighbouring icons, and try not to include
#    the stack number itself (the number changes, the icon shouldn't).
py overlay.py --calibrate shade-template

# 3) Drag a box around your skill bar area containing the Eclipse icon.
py overlay.py --calibrate skill-region

# 4) With Eclipse READY (bright/full-colour icon), tight box on its icon.
py overlay.py --calibrate eclipse-ready

# 5) Cast Eclipse, and while it's greyed/on cooldown, tight box again.
#    (Optional but recommended - ready-vs-greyed comparison is much more
#    reliable than ready-template-only. Re-run until you catch it greyed.)
py overlay.py --calibrate eclipse-cooldown

# 6) With Eclipse ACTIVE, tight box around the Eclipse BUFF icon in your
#    buff bar. This is what makes "ECLIPSE ACTIVE" show. Don't include the
#    duration number/sweep if you can avoid it - the icon art is what
#    matches. Skip this and ACTIVE simply never shows (READY/cooldown only).
py overlay.py --calibrate eclipse-active

# 7) OPTIONAL, only if the Eclipse skill icon itself looks different while
#    active: with Eclipse ACTIVE, tight box around the Eclipse SKILL icon.
#    Either step 6 or 7 alone is enough; both = belt and braces.
py overlay.py --calibrate eclipse-active-skill
```

This writes `config.json` (regions) and `template.png`, `eclipse_ready.png`,
`eclipse_cooldown.png`, `eclipse_active.png` (and optionally
`eclipse_active_skill.png`) icon crops next to `overlay.py`.

### Then check the stack-number position

Open `config.json` and look at `number_offset`. It's the rectangle where the
stack number is read, **relative to the Shade icon's top-left corner**:

```json
"number_offset": {"x": 14, "y": 18, "w": 26, "h": 22}
```

The default assumes the number sits at the icon's bottom-right. If your
number is elsewhere (e.g. bottom-left, or centred under the icon), adjust
`x`/`y` so the box covers just the digits, and widen `w` if you can have
2-digit Shade counts. Also set your real Eclipse cooldown for the timer
fallback:

```json
"cooldown_seconds": 10.0
```

## 4. Run it

```powershell
py overlay.py
```

- A small always-on-top window shows **SHADES: N** and the Eclipse status:
  **ECLIPSE ACTIVE** in bright purple while it's up, **ECLIPSE READY** in
  gold (flashes the moment it becomes ready), dim grey on cooldown.
  Colours are `eclipse_active_colour` / `eclipse_ready_colour` /
  `eclipse_cooldown_colour` in `config.json`.
- **Drag** it anywhere. **Esc** (while it's focused) quits.
- **F7** = start the Eclipse timer fallback (press when you cast Eclipse).
  Only used if Eclipse templates are missing/unmatched.
- **F8** = toggle click-through (Windows): clicks pass through the overlay
  into the game. Toggle it back off with F8 to drag the window again.
- Capture runs at 8 fps by default (`capture_fps` in config) to keep CPU
  low — plenty for buff/cooldown watching.

Hotkeys, overlay position/scale/opacity, thresholds: all in `config.json`
(see `config.example.json` for a pristine copy).

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| `template.png not found` | Run the two Shade calibration steps (§3, steps 1–2). |
| SHADES always 0, even with Shades up | Template crop too loose/tight, or buff bar moved. Re-crop `shade-template` tightly; make `buff-region` bigger; lower `match_threshold` to ~0.7. |
| SHADES shows 1 but you have more | Number isn't being read. Check `number_offset` covers the digits; confirm Tesseract is installed / `tesseract_cmd` set; or add digit templates (below). |
| SHADES flickers / wrong number | OCR struggling with tiny digits. Enlarge `number_offset` slightly, or use digit templates. Raising `match_threshold` won't help the number. |
| ECLIPSE READY never shows | Re-crop `eclipse-ready` tightly; check `skill-region` actually contains the icon; lower `eclipse_match_threshold` to ~0.7. |
| ECLIPSE READY shows during cooldown | Calibrate `eclipse-cooldown` too (step 5) so it can tell greyed from ready; raise `eclipse_match_threshold` to ~0.85. |
| ECLIPSE ACTIVE never shows | Calibrate `eclipse-active` (step 6) with Eclipse actually up; make sure `buff-region` covers where the buff appears; lower `eclipse_active_match_threshold` to ~0.7. |
| ECLIPSE ACTIVE shows when it shouldn't | Your active crop probably matches another buff/skill icon. Re-crop tighter (icon art only), or raise `eclipse_active_match_threshold` to ~0.85. Note ACTIVE outranks READY, so a false active hides READY. |
| Overlay invisible in game | Use Windowed/Borderless, not exclusive fullscreen. |
| Black capture / nothing matches | Same as above; also make sure PoE 2 is on your **primary** monitor (calibration/capture use monitor 1). |
| F7/F8 do nothing | The `keyboard` package sometimes needs PowerShell run as Administrator for global hotkeys. Template detection doesn't need hotkeys at all. |

**Digit templates (OCR alternative):** take a screenshot with a known Shade
count (`py overlay.py --screenshot` saves `screenshot.png`), crop each digit
tightly in Paint/your editor, and save as `digits\0.png` … `digits\9.png`.
Same UI scale as gameplay. The overlay tries Tesseract first, then these.

## Files

| File | What |
|---|---|
| `overlay.py` | The whole app (detection, calibration, overlay, self-test) |
| `config.json` | Your calibration + settings (created/updated by `--calibrate`) |
| `config.example.json` | Pristine config copy to reset from |
| `requirements.txt` | Python packages |
| `template.png` | Your cropped Shade icon (after calibration) |
| `eclipse_ready.png` / `eclipse_cooldown.png` | Your Eclipse skill icon crops |
| `eclipse_active.png` | Your Eclipse buff icon crop (optional, for ACTIVE) |
| `eclipse_active_skill.png` | Active-state Eclipse skill icon crop (optional) |
| `digits\` | Optional digit crops for the OCR fallback |

## Limitations (honest list)

- Not tested in-game — template/OCR behaviour depends on your resolution,
  UI scale, and the exact icon art. One tuning pass is expected.
- If the Shade icon animates/pulses or has a duration sweep over it, match
  scores will dip; lower `match_threshold` if detection drops out.
- Stack-number OCR on tiny digits is the weakest link; digit templates are
  the reliable fallback if Tesseract misreads.
- Primary monitor only. Multi-monitor offsets aren't handled.
- Eclipse "ready" detection is only as good as the two icon crops; if the
  ready/cooldown icons look near-identical, rely on the F7 timer instead.
- ECLIPSE ACTIVE needs its own calibration (step 6 and/or 7); without it,
  ACTIVE never shows. If the Eclipse buff icon has a duration sweep or
  pulsing animation over it, match scores will dip as it counts down —
  lower `eclipse_active_match_threshold`, crop the part of the icon the
  sweep covers last, or use the active skill-icon template (step 7).
