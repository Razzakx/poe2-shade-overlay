#!/usr/bin/env python3
"""
PoE 2 Shade + Eclipse overlay (screen-reading only).

What it does
------------
* Watches a calibrated buff-bar region of your screen, finds the Shade buff
  icon wherever it sits in that region (OpenCV template matching), and reads
  the stack number next to/on the icon (Tesseract OCR if installed, else
  optional digit templates in ./digits/). Icon not found  ->  SHADES: 0.
* Eclipse has NO cooldown: it is ready at full Glory, shown by a yellow
  bar around the Eclipse skill icon. The skill icon is grey BOTH while
  Eclipse is active and while Glory is charging, so grayness cannot tell
  those apart. Final logic:
    - ECLIPSE ACTIVE: Eclipse buff icon template found anywhere in the
      buff-bar region (moving template search, like Shade).
    - Else ECLIPSE READY: full/near-full yellow bar around the calibrated
      Eclipse skill icon.
    - Else charging: partial yellow around the skill icon, shown as
      ECLIPSE n% (Glory estimate).
  Priority: ACTIVE > READY > charging. A legacy hotkey timer remains
  available but is NOT an Eclipse cooldown.
* Shows both in a small always-on-top, draggable Tkinter window.

What it does NOT do
-------------------
No game memory reading, no game file access, no input/automation into the
game. It only looks at pixels already on your screen, like you do.

Usage
-----
    python overlay.py --self-test          # headless synthetic test, no game
    python overlay.py --screenshot         # save screenshot.png for reference
    # Required calibration:
    python overlay.py --calibrate buff-region
    python overlay.py --calibrate shade-template
    python overlay.py --calibrate eclipse-active  # buff icon, Eclipse running
    python overlay.py --calibrate eclipse-icon    # skill icon incl. yellow border
    python overlay.py --calibrate ui-inventory  # optional UI-window template
    python overlay.py --calibrate digit 7  # tight box on digit 7 (digits 1-7 only; 0 Shades shows no icon)
    # Optional legacy fallbacks:
    python overlay.py --calibrate skill-region
    python overlay.py --calibrate eclipse-ready
    python overlay.py --calibrate eclipse-active-skill
    python overlay.py                      # run the overlay
    python overlay.py --settings           # run + open Settings (tray / F9 / right-click)

Packaged as PoE2ShadeOverlay.exe (PyInstaller, see build.bat), config.json,
template PNGs and digits/ are read from NEXT TO THE EXE, not from
PyInstaller's temp extraction folder - copy the exe into your existing
calibrated folder and everything carries over. On first run in an
empty folder, config.json/templates/digits are seeded from the
bundled defaults/ (author's calibration); existing files are never
overwritten.

See README.md for the full Windows setup + calibration walkthrough.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import queue
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

def app_base_dir(frozen=None, executable=None, source_file=None) -> Path:
    """Folder holding config.json / templates / digits/.

    Frozen (PyInstaller .exe): the folder the EXE sits in, so copying
    PoE2ShadeOverlay.exe into an existing calibrated folder carries the
    calibration over. NEVER sys._MEIPASS (PyInstaller's temp extraction
    dir - config saved there would vanish on exit).
    From source: the folder containing overlay.py.
    Args are injectable for the self-test.
    """
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        exe = executable if executable is not None else sys.executable
        return Path(exe).resolve().parent
    src = source_file if source_file is not None else __file__
    return Path(src).resolve().parent


def resource_dir(frozen=None, meipass=None) -> Path:
    """Read-only bundled resources (fixtures/ for --self-test).

    Frozen onefile builds extract datas to sys._MEIPASS; from source the
    fixtures sit next to overlay.py.
    """
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        bundled = meipass if meipass is not None else getattr(
            sys, "_MEIPASS", None)
        if bundled:
            return Path(bundled)
    return app_base_dir(frozen=False)


BASE_DIR = app_base_dir()
CONFIG_PATH = BASE_DIR / "config.json"


def fixture_path(name: str) -> Path:
    """Fixture lookup: next to exe/source first, then bundled resources."""
    local = BASE_DIR / "fixtures" / name
    if local.exists():
        return local
    return resource_dir() / "fixtures" / name


# --- Default calibration seeding -------------------------------------
# defaults/ holds the author's calibration baked into the program:
# default_config.json, template.png, eclipse_active.png, digits/*.png
# (captured on Stephane's PC by capture-defaults.bat, or uploaded).
# Bundled into the exe via overlay.spec datas (extracted to _MEIPASS);
# from source it sits next to overlay.py. On first run, any of
# config.json / templates / digits/ MISSING next to the exe/source are
# seeded from defaults/. Existing user files are NEVER overwritten,
# so recalibration and settings changes always win over the defaults.
DEFAULT_SEED_FILES = {
    "default_config.json": "config.json",
    "template.png": "template.png",
    "eclipse_active.png": "eclipse_active.png",
    "eclipse_ready.png": "eclipse_ready.png",
    "eclipse_cooldown.png": "eclipse_cooldown.png",
    "eclipse_active_skill.png": "eclipse_active_skill.png",
    "ui_inventory.png": "ui_inventory.png",
    "ui_stash.png": "ui_stash.png",
    "ui_tree.png": "ui_tree.png",
    "ui_map.png": "ui_map.png",
    "ui_character.png": "ui_character.png",
    "ui_last_bastion.png": "ui_last_bastion.png",
    "ui_hire_units.png": "ui_hire_units.png",
    }


def defaults_dir(base_dir=None, frozen=None, meipass=None) -> Path:
    """Folder holding bundled default calibration.

    A defaults/ folder next to the exe/source wins (capture-defaults.bat
    writes there, and a source run should use it immediately); otherwise
    the copy bundled into the frozen exe under _MEIPASS. Args injectable
    for the self-test.
    """
    base = Path(base_dir) if base_dir is not None else BASE_DIR
    local = base / "defaults"
    if (local / "default_config.json").exists():
        return local
    bundled = resource_dir(frozen=frozen, meipass=meipass) / "defaults"
    if bundled.exists():
        return bundled
    return local


def seed_defaults(base_dir=None, defaults=None, log=print) -> list:
    """Copy missing config/templates/digits from defaults/ (first run).

    Never overwrites an existing file. Returns list of seeded paths
    relative to base_dir (e.g. ["config.json", "digits/3.png"]).
    """
    base = Path(base_dir) if base_dir is not None else BASE_DIR
    src_dir = Path(defaults) if defaults is not None else defaults_dir(base)
    seeded = []
    if not src_dir.is_dir():
        return seeded
    pairs = [(src_dir / src, base / dst)
             for src, dst in DEFAULT_SEED_FILES.items()]
    digits_src = src_dir / "digits"
    if digits_src.is_dir():
        pairs += [(f, base / "digits" / f.name)
                  for f in sorted(digits_src.glob("*.png"))]
    for src, dst in pairs:
        if not src.is_file() or dst.exists():
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
        except OSError as exc:
            log(f"[warn] could not seed {dst.name} from defaults: {exc}")
            continue
        rel = dst.relative_to(base).as_posix()
        seeded.append(rel)
        log(f"[info] seeded {rel} from bundled defaults "
            f"(first run - delete it and restart to re-seed)")
    return seeded


# Bump on every shipped fix; printed at startup so it's obvious whether
# the newest overlay.py is actually the one running (2026-12-23: a stale
# copy kept producing the old 38x22 truncated number crop).
APP_VERSION = "1.2.4"
OVERLAY_VERSION = "1.2.4 (2026-12-24)"
# Settings window tabs, in display order (1.1.8 tidy-up).
SETTINGS_SECTIONS = ("Display", "Eclipse", "Shades", "Auto-hide",
                     "Calibration", "General")
# Settings text scales with window size (1.1.8): 12pt base at the
# default 840x880, clamped so it never gets tiny or absurd.
SETTINGS_BASE_W, SETTINGS_BASE_H = 840, 880


def settings_font_scale(width, height) -> float:
    """Proportional Settings font scale, clamped 0.8x-1.7x."""
    try:
        scale = min(float(width) / SETTINGS_BASE_W,
                    float(height) / SETTINGS_BASE_H)
    except (TypeError, ValueError, ZeroDivisionError):
        return 1.0
    return max(0.8, min(1.7, scale))


def settings_font_sizes(width, height) -> dict:
    """(base, heading, tab) pt sizes for a Settings window size."""
    scale = settings_font_scale(width, height)
    return {"scale": scale,
            "base": max(10, min(20, round(12 * scale))),
            "heading": max(12, min(24, round(14 * scale))),
            "tab": max(10, min(20, round(12 * scale)))}
GITHUB_REPO = "Razzakx/poe2-shade-overlay"
UPDATE_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"

DEFAULT_CONFIG = {
    # Config migration marker. defaults/default_config.json carries
    # config_version 3 + calibration_profile; a config without it
    # that still holds placeholder/code-default values is repaired
    # from defaults/ on startup (see repair_placeholder_config).
    "config_version": 0,
    "calibration_profile": "",
    # --- Shade buff -------------------------------------------------------
    # Buff-bar rectangle on screen (pixels, top-left origin). Calibrate this.
    "buff_region": {"x": 0, "y": 0, "w": 900, "h": 90},
    "shade_template": "template.png",          # cropped Shade icon
    "match_threshold": 0.80,                   # 0..1, lower = more lenient
    # Stack-number crop as FRACTIONS of the matched template's w/h.
    # Real Shade buff (Stephane's crop, 2026-12-23): icon on top, white
    # stack number centred in a black strip UNDER the icon. So the crop
    # starts just below the icon, narrow and centred under it so
    # neighbouring buffs' numbers (buffs move as they appear/expire)
    # stay outside the crop. Anchored to the matched icon, never fixed.
    # Scales with whatever size template he cropped.
    # Measured on Stephane's real buff_region.png (2026-12-23, 1017x116):
    # icons y8-76, stack digits y85-98 (14px tall, e.g. "3" x424-431
    # under the Shade icon at x392-460, "4" x520-528 under x488-556).
    # His template is 68x66 matched at y=8, so the digit strip is at
    # offset y=77..90 from match top = frac 1.17..1.36. Crop y=1.02
    # (just below the icon) h=0.55 gives rows 75..111 at his scale:
    # digit at crop rows 10..23 with black padding above AND below.
    # The old y=0.94/h=0.34 crop was 38x22 and clipped the digit's
    # bottom half; geometry is now also ENFORCED in number_crop() so
    # a stale config.json cannot reintroduce the truncated crop.
    "number_offset_frac": {"x": 0.22, "y": 1.02, "w": 0.56, "h": 0.55},
    # Extra pixels captured BELOW buff_region each frame so the number
    # strip under the icons is read even if the calibrated buff-region
    # box ends at the icons. Template search still uses buff_region.
    "buff_capture_extra_below_px": 48,
    # Legacy pixel offset (pre-2026-12-23). Only honoured if changed from
    # the old default {14,18,26,22}; that old default pointed inside the
    # icon's bottom-right and never saw the number, so it is ignored.
    "number_offset": {"x": 14, "y": 18, "w": 26, "h": 22},
    # Debug: save number crops + print OCR/Eclipse values (or --debug).
    "debug": False,
    # If the icon is found but no number can be read, assume 1 Shade
    # (many games hide the "1"). Set false to show "?" instead.
    "assume_one_if_no_number": True,
    "digits_dir": "digits",                    # optional 1.png..7.png (preferred over OCR if present)
    # Shape-match floor for calibrated digits. Stephane's real crops
    # scored only 0.46 for the CORRECT digit under the old 0.80 floor
    # (template auto-trim vs runtime strip scale/binarisation mismatch),
    # so templates never fired and OCR's "41" won. Matching is now
    # scale-normalised shape comparison; 0.35 + best-beats-runner-up
    # accepts his crops. Old 0.80 in config.json is auto-ignored.
    "digit_template_threshold": 0.35,
    # Hard plausibility cap: Stephane cannot have more than 7 Shades.
    # OCR/template results above this (e.g. OCR reading "41" for "1")
    # are rejected outright, never displayed.
    "max_shades": 7,
    # Shade smoothing: a changed count must be read twice in a row before
    # the display changes (kills one-frame OCR flicker; at 20 fps the
    # delay is ~50-100ms, was ~250ms at 8 fps). 0/absent still shows
    # immediately. Toggle off if unwanted.
    "shade_smoothing": True,
    "shade_confirm_reads": 2,
    "tesseract_cmd": "",                       # e.g. C:\\Program Files\\Tesseract-OCR\\tesseract.exe

    # --- Eclipse skill (Glory-based, NO cooldown) -------------------------
    "skill_name": "Eclipse",
    "skill_region": {"x": 0, "y": 900, "w": 900, "h": 120},
    # Tight box around the Eclipse skill icon INCLUDING its yellow Glory
    # border. w/h = 0 means "not calibrated yet" (colour detection off).
    # Calibrate: python overlay.py --calibrate eclipse-icon
    "eclipse_icon_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    # Yellow Glory-bar detection (OpenCV HSV: H 0-179, S/V 0-255).
    # Measured on Stephane's real crops (2026-12-23): the Glory bar core
    # is BRIGHT yellow (V ~200-255, H 15-35), while the icon's bronze/gold
    # frame is much darker (V ~50-110, H ~19-20, S 80-160). The V floor of
    # 120 separates bar from frame; the earlier [15,60,60] floor counted
    # the frame itself as Glory, inflating % and triggering READY early.
    # Old defaults [15,80,80] / [15,60,60] in existing config.json files
    # are auto-ignored (see load_config).
    "eclipse_yellow_hsv_low": [15, 60, 120],
    "eclipse_yellow_hsv_high": [35, 255, 255],
    # Border band for the legacy yellow_fraction debug value only.
    "eclipse_border_thickness_frac": 0.18,
    # Glory is measured as the CONTIGUOUS clockwise arc of bright yellow
    # around the icon, starting at TOP-CENTRE (Stephane, 2026-12-23: the
    # bar starts at the top, in the middle, and progresses clockwise -
    # the earlier top-right start was wrong and skewed %). Anchored on
    # real crops: full Glory contiguous arc = 0.994, ~50% Glory crop =
    # 0.522. Glory % = contiguous_arc / this value.
    "eclipse_full_arc_fraction": 0.99,
    # Legacy key (old band-fraction default 0.65). Kept for config
    # compatibility; the old default is auto-ignored. Use
    # eclipse_full_arc_fraction to tune now.
    "eclipse_full_yellow_fraction": 0.65,
    # Perimeter insets searched for the Glory frame, as a fraction of
    # icon size (frame sits a few px inside a tight calibration box).
    "eclipse_arc_max_inset_frac": 0.10,
    # READY only at (essentially) full Glory: default 100. Internally a
    # 99.5% epsilon is applied so a complete bar reliably triggers despite
    # anti-aliasing; 92% is still charging, never READY.
    "eclipse_ready_glory_pct": 100.0,
    # Legacy/debug only: icon interior mean saturation (0-255) below this
    # is reported as is_gray in diagnostics. It does NOT determine ACTIVE:
    # the skill icon is grey both while Eclipse is active and while Glory
    # charges. Kept so existing config.json files remain compatible.
    "eclipse_gray_saturation_threshold": 45.0,
    # REQUIRED for ACTIVE: Eclipse buff icon crop. Searched anywhere in
    # buff_region each frame. Calibrate with Eclipse running:
    #   python overlay.py --calibrate eclipse-active
    "eclipse_active_template": "eclipse_active.png",
    # Optional legacy template fallbacks (not used for ACTIVE).
    "eclipse_ready_template": "eclipse_ready.png",
    "eclipse_cooldown_template": "eclipse_cooldown.png",  # legacy name
    "eclipse_match_threshold": 0.80,
    "eclipse_active_skill_template": "eclipse_active_skill.png",
    "eclipse_active_match_threshold": 0.80,
    # Eclipse label colours per state.
    "eclipse_active_colour": "#D580FF",    # bright purple
    "eclipse_ready_colour": "#FFD75E",     # gold
    # Keep the overlay panel in the READY colour for as long as
    # Eclipse stays READY (Settings toggle, default ON). Turn it off
    # for the normal background while READY (no flash/pulse - both
    # were removed in 1.1.10 at Stephane's request).
    # READY only - ACTIVE/charging backgrounds are unchanged.
    "keep_ready_bg_colour": True,
    # READY indication style (Settings -> Colours): "bg" = panel
    # background changes to the READY colour (keep toggle
    # above); "frame" = panel background stays normal and a solid
    # box/frame is drawn around the panel edge while READY.
    "eclipse_ready_style": "bg",
    "ready_frame_colour": "#FFD75E",      # gold
    "ready_frame_thickness": 4,           # px at scale 1.0 (slider)
    # READY flash (1.1.15, Stephane wants to try it, default ON):
    # bright outer glow band AROUND the existing border/panel,
    # flashing a few times then fading on transition INTO ready.
    # Layout reserves the band while enabled so nothing jumps.
    "ready_flash_enabled": True,
    "ready_flash_seconds": 1.2,
    "ready_flash_colour": "#FFF3A0",
    "ready_flash_thickness": 8,           # px at scale 1.0 (slider)
    # Eclipse ACTIVE panel background (Settings colour picker):
    # while Eclipse is ACTIVE the panel stays solid in this colour
    # (default deep purple) until Eclipse leaves ACTIVE, mirroring
    # the READY background behaviour. Toggle off for the normal
    # background while active. Background opacity still applies.
    "eclipse_active_bg_colour": "#5B2A86",
    "keep_active_bg_colour": True,
    # ACTIVE indication style (Settings -> Colours), mirroring
    # READY: "bg" = panel background changes to the ACTIVE colour
    # (keep toggle above); "frame" = panel background stays normal
    # and a solid box/frame is drawn around the panel edge while
    # ACTIVE.
    "eclipse_active_style": "bg",
    "active_frame_colour": "#D580FF",     # bright purple
    "active_frame_thickness": 4,          # px at scale 1.0 (slider)
    "eclipse_charging_colour": "#9a9ab0",  # dim grey
    "eclipse_cooldown_colour": "#9a9ab0",  # legacy alias of charging colour
    # Legacy optional hotkey timer. Eclipse has no cooldown, so this is
    # only a manual countdown if you want one; unused when colour
    # detection is calibrated.
    "cooldown_seconds": 10.0,
    "cooldown_hotkey": "f7",
    "clickthrough_hotkey": "f8",

    # --- Overlay window ---------------------------------------------------
    "capture_fps": 20,                         # Settings slider 5-30 (1.1.5: was 8)
    "overlay_x": 40,
    "overlay_y": 40,
    "overlay_scale": 1.0,                      # font scale (Settings slider)
    "overlay_width": 0,                        # px; 0 = auto-size to text
    "overlay_alpha": 0.85,                     # overall window opacity 0.2..1.0
    # Background opacity SEPARATE from overall opacity (Settings slider).
    # Smooth true alpha via two stacked windows on Windows: a
    # background window at alpha = overall * bg_opacity under a
    # transparent-keyed text window at alpha = overall.
    # 0 = floating text only, 1 = panel as opaque as overall allows.
    "overlay_bg_opacity": 1.0,
    "overlay_bg_colour": "#101018",
    "click_through": False,
    "settings_hotkey": "f9",                   # also: right-click overlay
    # Only show the overlay while Path of Exile 2 is the foreground
    # window (Settings toggle, default ON). The overlay's own windows
    # (overlay / Settings / calibration) still count as "show" so
    # right-click and F9 stay usable. Non-Windows: always show.
    "only_show_in_poe": True,
    # F10 manual show/hide (also tray Show/Hide). Manual choice
    # overrides PoE-only + UI-window auto-hide until toggled back;
    # Settings open always shows so controls stay reachable.
    "visibility_hotkey": "f10",
    # Eclipse READY sound cue: generated WAV tone (winsound, no files),
    # only on transition INTO ready, with cooldown. Default ON.
    "ready_sound_enabled": True,
    "ready_sound_volume": 0.5,       # 0..1
    "ready_sound": "shadow_whisper",  # 1.2.3: six sounds, each
    # also reversed with a _2 suffix (see READY_SOUND_LABELS)
    "ready_sound_cooldown_seconds": 2.0,
    # Eclipse END sound cue: same 12 choices as READY (1.2.3),
    # own toggle/volume, fires once when Eclipse ACTIVE ends
    # (-> charging/ready), with cooldown. Default Soul Release.
    "eclipse_end_sound_enabled": True,
    "eclipse_end_sound_volume": 0.35,  # 0..1
    "eclipse_end_sound": "soul_release",
    "eclipse_end_sound_cooldown_seconds": 2.0,
    # Hide while a large game UI window is open (inventory, stash,
    # passive tree, atlas/map, character, vendor, settings).
    # 1.1.4: calibrated templates are the ONLY default trigger.
    # Stephane's in-game log showed the flat-dark-panel heuristic
    # scoring 0.946-0.991 during ordinary gameplay (threshold
    # 0.60), hiding the overlay permanently; it is now an
    # explicit opt-in experimental toggle, default OFF. ui_score
    # is still computed/logged for tuning. With no calibrated
    # templates and heuristic off, auto-hide does nothing.
    "hide_when_ui_open": True,
    "ui_heuristic_enabled": False,   # experimental, opt-in only
    "ui_panel_threshold": 0.60,      # heuristic score 0..1 to hide
    # Asymmetric hysteresis (1.1.5): hide on the FIRST confident
    # template match, show only after 2 closed reads (anti-flicker
    # on close, no delay on open). ui_confirm_reads = show-confirm.
    "ui_confirm_reads": 2,
    "ui_hide_confirm_reads": 1,
    # 1.1.5: was 0.25s (with 2 confirm reads + 8fps tick that was
    # the ~1s inventory-hide delay Stephane reported).
    "ui_check_interval_seconds": 0.06,
    "ui_template_threshold": 0.85,
    "ui_search_margin_px": 24,
    "ui_inventory_template": "ui_inventory.png",
    "ui_inventory_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    "ui_stash_template": "ui_stash.png",
    "ui_stash_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    "ui_tree_template": "ui_tree.png",
    "ui_tree_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    "ui_map_template": "ui_map.png",
    "ui_map_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    # 1.1.7: character sheet + Last Bastion / Hire Units windows.
    "ui_character_template": "ui_character.png",
    "ui_character_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    "ui_last_bastion_template": "ui_last_bastion.png",
    "ui_last_bastion_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    "ui_hire_units_template": "ui_hire_units.png",
    "ui_hire_units_region": {"x": 0, "y": 0, "w": 0, "h": 0},
    # Update check (GitHub Releases, notify only, never auto-install).
    "check_updates_on_startup": False,
    # Start with Windows (HKCU Run key; Settings toggle, Windows only).
    "start_with_windows": False,
    # Settings window theme: "system" follows the Windows app theme
    # (AppsUseLightTheme), or force "light" / "dark".
    "settings_theme": "system",
    # System tray icon (Windows): right-click for Settings /
    # Show-Hide / click-through / Quit, double-click for Settings.
    # Works while the overlay is click-through or PoE-only hidden,
    # and when global hotkeys fail. Restart to apply a change.
    "show_tray_icon": True,

    # Shade label colours per count (Settings pickers). Defaults
    # run low=red -> high=green. No separate default colour
    # (1.1.14): the Shades = 0 colour IS the fallback/default.
    "shade_colours_enabled": True,
    "shade_colours": {
        "0": "#808080", "1": "#ff4444", "2": "#ff7722", "3": "#ffaa00",
        "4": "#ffdd33", "5": "#bbdd33", "6": "#66dd44", "7": "#00ff66",
    },
    # 1.1.14: per-count Shade text opacity (Settings slider beside
    # each colour picker). Tk text has no alpha, so the colour is
    # blended toward the panel background: 1.0 = full colour,
    # 0.0 = panel colour (invisible against the panel).
    "shade_opacities": {
        "0": 1.0, "1": 1.0, "2": 1.0, "3": 1.0,
        "4": 1.0, "5": 1.0, "6": 1.0, "7": 1.0,
    },
}


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

# --- Placeholder-config repair / restore defaults --------------------
# 2026-12-24: a zip wrongly shipped the developer placeholder
# config.json over Stephane's. He then re-saved from Settings /
# recalibrated the Eclipse icon loosely, producing a config that is
# placeholder-DERIVED but no longer matches the exact placeholder:
# eclipse_icon_region {1904,1350,72,77} (his calibrated box is
# {1909,1358,62,62}), overlay_alpha 0.85 + overlay_bg_opacity 1.0
# (code defaults; his are 0.65 / 0.75). The loose 72x77 box shifts
# the Glory-arc centre/ring so full Glory read ~11% / charging.
# 1904/1350/72/77 appears nowhere in code/config.example - it is a
# hand-dragged box saved over placeholder values. Repair rule:
# config lacks the migration marker AND shows a placeholder
# signature -> restore ONLY fields still equal to known
# placeholder/code-default values (or missing) from
# defaults/default_config.json. Legit custom values are preserved.
CONFIG_MIGRATION_VERSION = 3
CALIBRATION_PROFILE = "stephane-defaults-v1"
KNOWN_BAD_ECLIPSE_ICON_REGIONS = (
    {"x": 0, "y": 0, "w": 0, "h": 0},
    {"x": 1904, "y": 1350, "w": 72, "h": 77},
)
# field -> placeholder/code-default values that may be restored
PLACEHOLDER_VALUES = {
    "buff_region": ({"x": 0, "y": 0, "w": 900, "h": 90},),
    "skill_region": ({"x": 0, "y": 900, "w": 900, "h": 120},),
    "eclipse_icon_region": KNOWN_BAD_ECLIPSE_ICON_REGIONS,
    "overlay_x": (40,), "overlay_y": (40,),
    "overlay_scale": (1.0,), "overlay_width": (0, 0.0),
    "overlay_alpha": (0.85,), "overlay_bg_opacity": (1.0,),
    "overlay_bg_colour": ("#101018",),
    "eclipse_ready_colour": ("#FFD75E",),
    "keep_ready_bg_colour": (True,),
    "eclipse_ready_style": ("bg",),
    "ready_frame_colour": ("#FFD75E",),
    "ready_frame_thickness": (4, 4.0),
    "eclipse_active_style": ("bg",),
    "active_frame_thickness": (4, 4.0),
    "eclipse_charging_colour": ("#9a9ab0",),
    "eclipse_cooldown_colour": ("#9a9ab0",),
    "shade_colours": ({"0": "#808080", "1": "#ff4444", "2": "#ff7722",
                       "3": "#ffaa00", "4": "#ffdd33", "5": "#bbdd33",
                       "6": "#66dd44", "7": "#00ff66"},),
    "debug": (False,),
}
# Fields filled from defaults when MISSING in a signature config
# (absence = placeholder never had them; load_config would otherwise
# fill generic code defaults, e.g. shade colours / frame style).
RESTORE_IF_MISSING = tuple(PLACEHOLDER_VALUES) + (
    "eclipse_active_colour", "eclipse_active_bg_colour",
    "keep_active_bg_colour", "active_frame_colour",
    "shade_colours_enabled", "only_show_in_poe",
    "settings_theme", "show_tray_icon")
TRANSIENT_VISIBILITY_KEYS = (
    "manual_visibility", "overlay_visible", "visibility",
    "hidden", "f10_hidden", "manual_hidden", "startup_visible")
# READY pulse/flash removed entirely in 1.1.10 (Stephane disliked
# both): old config keys are dropped on load and never written back.
OBSOLETE_CONFIG_KEYS = ("ready_pulse_enabled", "ready_pulse_seconds",
                        "ready_pulse_style",
                        # 1.1.14: separate Shade default colour removed;
                        # Shades = 0 colour is the fallback.
                        "shade_colour")


def _placeholder_signature(user: dict) -> list:
    """Placeholder-derived evidence in a marker-less config."""
    hits = []
    if user.get("eclipse_icon_region") in KNOWN_BAD_ECLIPSE_ICON_REGIONS:
        hits.append("eclipse_icon_region")
    if (user.get("overlay_alpha") == 0.85
            and user.get("overlay_bg_opacity", 1.0) == 1.0):
        hits.append("overlay_alpha+overlay_bg_opacity")
    if user.get("buff_region") == {"x": 0, "y": 0, "w": 900, "h": 90}:
        hits.append("buff_region")
    if (user.get("overlay_scale", 1.0) == 1.0
            and user.get("overlay_width", 0) in (0, 0.0)
            and user.get("overlay_bg_colour", "#101018") == "#101018"):
        hits.append("overlay_scale+width+bg_colour")
    return hits


def repair_placeholder_config(path: Path = CONFIG_PATH,
                              defaults=None, log=print) -> list:
    """Restore placeholder-derived fields from calibrated defaults.

    Returns list of restored field names ([] = nothing restored).
    Backs the original up to config.pre-restore-backup.json before
    writing, logs every restored field, stamps the migration
    marker so it runs once. A legit custom config (calibrated icon
    region, own opacity, ...) shows no signature and is preserved
    (marker stamped only)."""
    try:
        if not path.exists():
            return []
        user = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(user, dict):
            return []
        try:
            version = int(user.get("config_version", 0) or 0)
        except (TypeError, ValueError):
            version = 0
        if version >= CONFIG_MIGRATION_VERSION:
            return []
        src_dir = (Path(defaults) if defaults is not None
                   else defaults_dir(path.parent))
        src = src_dir / "default_config.json"
        calibrated = {}
        if src.is_file():
            calibrated = json.loads(src.read_text(encoding="utf-8"))
        hits = _placeholder_signature(user)
        # Need real evidence: the known-bad icon box alone, or any
        # two placeholder groups. One coincidental value (e.g. a
        # user who genuinely likes alpha 0.85) never triggers it.
        signature = ("eclipse_icon_region" in hits and len(hits) >= 2) \
            or len(hits) >= 3
        restored = []
        if signature and calibrated:
            for field, bad_values in PLACEHOLDER_VALUES.items():
                if field not in calibrated:
                    continue
                if field not in user or user.get(field) in bad_values:
                    if user.get(field) != calibrated[field]:
                        log(f"[warn] restoring {field}: "
                            f"{user.get(field)!r} -> "
                            f"{calibrated[field]!r} "
                            f"(placeholder-derived config)")
                        user[field] = calibrated[field]
                        restored.append(field)
            for field in RESTORE_IF_MISSING:
                if field not in user and field in calibrated:
                    user[field] = calibrated[field]
                    if field not in restored:
                        restored.append(field)
                        log(f"[warn] restoring {field}: missing -> "
                            f"{calibrated[field]!r} "
                            f"(placeholder-derived config)")
        user["config_version"] = CONFIG_MIGRATION_VERSION
        if restored:
            user["calibration_profile"] = CALIBRATION_PROFILE
            backup = path.parent / "config.pre-restore-backup.json"
            shutil.copyfile(path, backup)
            log(f"[warn] config.json was placeholder-derived "
                f"(signature: {', '.join(hits)}); restored "
                f"{len(restored)} field(s) from "
                f"defaults/default_config.json; original backed up "
                f"to {backup.name}")
        # Stamp marker (also for legit configs: migration done,
        # never re-examine their values again).
        path.write_text(json.dumps(user, indent=2), encoding="utf-8")
        return restored
    except Exception as exc:
        log(f"[warn] placeholder-config repair skipped: {exc}")
        return []


def repair_stale_shipped_config(path: Path = CONFIG_PATH,
                                defaults=None) -> bool:
    """Back-compat wrapper: True if any field was restored."""
    return bool(repair_placeholder_config(path, defaults=defaults))


def repair_ui_calibration(path: Path = CONFIG_PATH, defaults=None,
                          log=print) -> list:
    """1.2.2: fill zero/missing UI auto-hide regions from defaults.

    An install folder carried over from an older release can hold a
    config.json with ui_*_region = 0x0 (never calibrated then).
    Seeding never overwrites config, so the shipped templates had
    no search region and auto-hide silently never fired. Only
    zero/missing regions are filled; real calibrations untouched.
    """
    try:
        if not path.exists():
            return []
        user = json.loads(path.read_text(encoding="utf-8"))
        src_dir = (Path(defaults) if defaults is not None
                   else defaults_dir(path.parent))
        src = src_dir / "default_config.json"
        if not src.is_file():
            return []
        calibrated = json.loads(src.read_text(encoding="utf-8"))
        filled = []
        for name in ("inventory", "stash", "tree", "map", "character",
                     "last_bastion", "hire_units"):
            key = f"ui_{name}_region"
            region = user.get(key) or {}
            try:
                ok = int(region.get("w", 0)) > 0 and int(region.get("h", 0)) > 0
            except (TypeError, ValueError, AttributeError):
                ok = False
            if not ok and calibrated.get(key):
                user[key] = calibrated[key]
                user[f"ui_{name}_template"] = calibrated.get(
                    f"ui_{name}_template", f"ui_{name}.png")
                filled.append(key)
        if filled:
            if user.get("hide_when_ui_open") is None:
                user["hide_when_ui_open"] = True
            backup = path.parent / "config.pre-ui-repair-backup.json"
            shutil.copyfile(path, backup)
            path.write_text(json.dumps(user, indent=2), encoding="utf-8")
            log(f"[info] auto-hide calibration repaired from defaults: "
                f"{filled} (backup {backup.name})")
        return filled
    except Exception as exc:
        log(f"[warn] UI calibration repair skipped: {exc}")
        return []


def restore_default_settings(path: Path = CONFIG_PATH,
                             defaults=None, log=print) -> dict:
    """Force-restore Stephane's defaults (Settings button).

    Backs current config up to config.pre-restore-backup.json,
    copies defaults/default_config.json over config.json, and
    re-copies the default templates/digits. Returns the loaded
    config dict. Raises OSError if defaults are missing."""
    src_dir = (Path(defaults) if defaults is not None
               else defaults_dir(path.parent))
    src = src_dir / "default_config.json"
    if not src.is_file():
        raise OSError(f"defaults not found: {src}")
    if path.exists():
        backup = path.parent / "config.pre-restore-backup.json"
        shutil.copyfile(path, backup)
        log(f"[info] restore defaults: previous config backed up "
            f"to {backup.name}")
    preserved = {}
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            for name in UI_TEMPLATE_NAMES:
                for suffix in ("template", "region"):
                    key = f"ui_{name}_{suffix}"
                    if key in old:
                        preserved[key] = old[key]
        except Exception:
            preserved = {}
    shutil.copyfile(src, path)
    if preserved:
        # UI-template calibration is the user's, not part of the
        # baked defaults - restoring settings must not wipe it
        # (region loss made calibrated templates silently unready).
        merged = json.loads(path.read_text(encoding="utf-8"))
        merged.update(preserved)
        path.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        log(f"[info] restore defaults: preserved UI calibration "
            f"keys {sorted(preserved)}")
    for name in ("template.png", "eclipse_active.png"):
        f = src_dir / name
        if f.is_file():
            shutil.copyfile(f, path.parent / name)
    # Auto-hide templates: fill in any missing from defaults, but
    # never overwrite a user's own recalibrated UI templates.
    for name in DEFAULT_SEED_FILES:
        if name.startswith("ui_") or name == "eclipse_ready.png":
            f, dst = src_dir / name, path.parent / name
            if f.is_file() and not dst.exists():
                shutil.copyfile(f, dst)
    digits_src = src_dir / "digits"
    if digits_src.is_dir():
        (path.parent / "digits").mkdir(parents=True, exist_ok=True)
        for f in sorted(digits_src.glob("*.png")):
            shutil.copyfile(f, path.parent / "digits" / f.name)
    log("[info] restore defaults: config/templates/digits restored "
        "from defaults/ (icon_region/alpha/bg are Stephane's "
        "calibrated values)")
    return load_config(path)


def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if path.exists():
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
            for _transient in TRANSIENT_VISIBILITY_KEYS:
                if _transient in user:
                    # F10/manual visibility is session-only and must
                    # never persist across launches (1.1.3).
                    print(f"[info] ignoring saved {_transient}="
                          f"{user.pop(_transient)!r} in config.json "
                          f"(overlay always starts visible)")
            for key, value in user.items():
                if isinstance(value, dict) and isinstance(cfg.get(key), dict):
                    cfg[key].update(value)
                else:
                    cfg[key] = value
        except Exception as exc:  # keep running on defaults, but say so
            print(f"[warn] could not parse {path}: {exc} - using defaults")
    # Darkness bar was scrapped 2026-12-23: silently drop its keys
    # from older config.json files (they are ignored, and will not
    # be written back on the next save).
    for _obsolete in OBSOLETE_CONFIG_KEYS + (
                      "hide_in_town", "town_template", "town_region",
                      "town_match_threshold", "town_confirm_reads",
                      "town_search_margin_px",
                      "town_check_interval_seconds",
                      "show_darkness_bar", "darkness_region",
                      "darkness_orientation", "darkness_colour",
                      "darkness_max_value", "darkness_hsv_low",
                      "darkness_hsv_high"):
        cfg.pop(_obsolete, None)
    # Auto-ignore superseded Eclipse defaults from older config.json
    # files (2026-12-23 Glory-arc fix): the old HSV floors missed the
    # bar's anti-aliased pixels and the old 0.65 was a border-band
    # fraction that made full Glory read ~28%. If the user's values are
    # exactly those old defaults, replace with current defaults; any
    # value they actually tuned is left alone. They may delete those
    # lines from config.json, but don't have to.
    if cfg.get("eclipse_yellow_hsv_low") in ([15, 80, 80], [15, 60, 60]):
        cfg["eclipse_yellow_hsv_low"] = list(
            DEFAULT_CONFIG["eclipse_yellow_hsv_low"])
    if cfg.get("eclipse_yellow_hsv_high") == [40, 255, 255]:
        cfg["eclipse_yellow_hsv_high"] = list(
            DEFAULT_CONFIG["eclipse_yellow_hsv_high"])
    if cfg.get("eclipse_full_yellow_fraction") == 0.65:
        cfg["eclipse_full_arc_fraction"] = DEFAULT_CONFIG[
            "eclipse_full_arc_fraction"]
    # 2026-12-23 top-centre/bright-bar fix: old full-arc 0.98 and READY
    # threshold 85% (which fired early) are superseded defaults.
    if cfg.get("eclipse_full_arc_fraction") == 0.98:
        cfg["eclipse_full_arc_fraction"] = DEFAULT_CONFIG[
            "eclipse_full_arc_fraction"]
    if cfg.get("eclipse_ready_glory_pct") in (85.0, 95.0):
        cfg["eclipse_ready_glory_pct"] = DEFAULT_CONFIG[
            "eclipse_ready_glory_pct"]
    # 2026-12-23 Shade-count fix: old digit-template floor 0.80 never
    # fired on real calibrated crops (correct digit scored 0.46), so
    # OCR's implausible "41" won. Superseded default is auto-ignored;
    # calibration/templates in the user's folder are untouched.
    _frac = cfg.get("number_offset_frac") or {}
    try:
        _frac_ok = (float(_frac.get("y", 0)) >= 1.0
                    and float(_frac.get("h", 0)) >= 0.50)
    except (TypeError, ValueError):
        _frac_ok = False
    if not _frac_ok:
        # ANY superseded geometry (old y=0.94/h=0.34 truncated the digit
        # to its top half, 38x22 crop, 2026-12-23) is replaced, not just
        # exact old-default dicts: a partial/hand-edited config must not
        # keep the clipped crop alive. Calibration/templates untouched.
        cfg["number_offset_frac"] = dict(
            DEFAULT_CONFIG["number_offset_frac"])
    if cfg.get("digit_template_threshold") == 0.80:
        cfg["digit_template_threshold"] = DEFAULT_CONFIG[
            "digit_template_threshold"]
    # 1.1.5 speed: exact old shipped defaults (8 fps capture,
    # 0.25s UI check) are upgraded - together with the old
    # 2-read hide confirm they caused the ~1s auto-hide delay
    # and ~250ms Shade lag. Any other value was tuned by the
    # user and is kept (Settings sliders adjust live).
    if cfg.get("capture_fps") == 8:
        cfg["capture_fps"] = DEFAULT_CONFIG["capture_fps"]
        print("[info] capture_fps 8 (old default) -> 20 "
              "(1.1.5 faster Shade detection; Settings slider "
              "5-30 to change)")
    if cfg.get("ui_check_interval_seconds") == 0.25:
        cfg["ui_check_interval_seconds"] = DEFAULT_CONFIG[
            "ui_check_interval_seconds"]
        print("[info] ui_check_interval_seconds 0.25 (old "
              "default) -> 0.06 (1.1.5 faster auto-hide)")
    # 1.2.3: sound list trimmed to six sounds + reversed (2)
    # versions; migrate removed choices to the new defaults.
    cfg["ready_sound"] = ready_sound_name(cfg)
    cfg["eclipse_end_sound"] = eclipse_end_sound_name(cfg)
    return cfg


def save_config(cfg: dict, path: Path = CONFIG_PATH) -> None:
    """Write config.json atomically (temp file + replace).

    Position is saved on drag/quit, so a crash or Task-Manager kill
    mid-write must not leave a truncated config.json behind (that
    would lose calibration AND position on next launch).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    cfg = {k: v for k, v in cfg.items()
           if k not in TRANSIENT_VISIBILITY_KEYS
           and k not in OBSOLETE_CONFIG_KEYS}
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# --- Overlay position persistence -------------------------------------
# The in-memory position (OverlayPositionSaver.position) is the single
# source of truth while running. Tk's winfo_x()/winfo_y() lag behind
# geometry() calls and read as the pre-map default at startup, so
# reading them back (the old drag-release save, and apply_style's
# resize geometry) could silently restore/save the WRONG spot - the
# overlay then "forgot" where it was left. Position is therefore
# tracked explicitly: restored from config before the window is
# shown, updated on every drag/<Configure>, saved debounced while
# moving, on drag release, and again on quit.

def _sanitize_overlay_coord(value, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        coord = int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return default
    # Negative is legitimate (monitor left of / above the primary);
    # only reject absurd values from a hand-edited/corrupt config.
    if not -30000 <= coord <= 30000:
        return default
    return coord


def overlay_position_from_config(cfg: dict) -> tuple[int, int]:
    """Saved overlay (x, y) from config, sanitised (default 40,40)."""
    return (_sanitize_overlay_coord(cfg.get("overlay_x"), 40),
            _sanitize_overlay_coord(cfg.get("overlay_y"), 40))


def format_overlay_geometry(x, y, width=None, height=None) -> str:
    """Tk geometry string with correctly signed coordinates.

    f"+{x}+{y}" breaks for negative x/y (multi-monitor): "+-120+50"
    is parsed by Tk as an offset from the RIGHT edge, not x=-120.
    """
    pos = f"{int(x):+d}{int(y):+d}"
    if width is None or height is None:
        return pos
    return f"{int(width)}x{int(height)}{pos}"


def parse_geometry_position(spec) -> Optional[tuple[int, int]]:
    """(x, y) from a Tk geometry string like '300x80-120+50'."""
    if not spec or not isinstance(spec, str):
        return None
    match = re.search(r"([+-]\d+)([+-]\d+)$", spec.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def record_overlay_position(cfg: dict, x, y) -> bool:
    """Write (x, y) into cfg in-memory; True if it changed.

    Settings saves serialise this same cfg dict, so keeping the
    position current in cfg is what stops a Settings save from
    clobbering a just-dragged position with a stale one.
    """
    pos = (_sanitize_overlay_coord(x, 40),
           _sanitize_overlay_coord(y, 40))
    changed = (cfg.get("overlay_x"), cfg.get("overlay_y")) != pos
    cfg["overlay_x"], cfg["overlay_y"] = pos
    return changed


def save_overlay_position(cfg: dict, x, y, path: Path = CONFIG_PATH,
                          saver=None) -> tuple[int, int]:
    """Record (x, y) in cfg and persist the whole config to disk."""
    record_overlay_position(cfg, x, y)
    (saver or save_config)(cfg, path)
    return cfg["overlay_x"], cfg["overlay_y"]


class OverlayPositionSaver:
    """Authoritative overlay position + debounced/quit persistence.

    scheduler/canceller/saver/logger are injectable for the
    self-test; in run_overlay they are root.after / root.after_cancel
    / save_config / print.
    """

    def __init__(self, cfg: dict, position=None, path: Path = CONFIG_PATH,
                 saver=None, scheduler=None, canceller=None,
                 delay_ms: int = 400, logger=None):
        self.cfg = cfg
        if position is None:
            position = overlay_position_from_config(cfg)
        self.position = (_sanitize_overlay_coord(position[0], 40),
                         _sanitize_overlay_coord(position[1], 40))
        record_overlay_position(cfg, *self.position)
        self.last_saved = self.position
        self.path = path
        self.saver = saver
        self.scheduler = scheduler
        self.canceller = canceller
        self.delay_ms = delay_ms
        self.logger = logger or print
        self._pending = None

    def sync_to_config(self) -> None:
        """Make cfg carry the live position (Settings before-save)."""
        record_overlay_position(self.cfg, *self.position)

    def note(self, x, y, schedule: bool = True) -> bool:
        """Track a move (drag/<Configure>); save debounced."""
        pos = (_sanitize_overlay_coord(x, self.position[0]),
               _sanitize_overlay_coord(y, self.position[1]))
        if pos == self.position:
            return False
        self.position = pos
        self.sync_to_config()
        if schedule:
            self.schedule_save()
        return True

    def schedule_save(self) -> None:
        if self.scheduler is None:
            return
        self._cancel_pending()
        self._pending = self.scheduler(
            self.delay_ms, lambda: self.flush("move (debounced)"))

    def _cancel_pending(self) -> None:
        if self._pending is not None and self.canceller is not None:
            try:
                self.canceller(self._pending)
            except Exception:
                pass  # already fired / window going away
        self._pending = None

    def flush(self, reason: str = "move", force: bool = False) -> bool:
        """Persist now if the position changed (or force, e.g. quit)."""
        self._cancel_pending()
        if not force and self.position == self.last_saved:
            return False
        try:
            save_overlay_position(self.cfg, *self.position,
                                  path=self.path, saver=self.saver)
        except Exception as exc:
            self.logger(f"[warn] could not save overlay position "
                        f"{self.position[0]},{self.position[1]}: {exc}")
            return False
        self.last_saved = self.position
        self.logger(f"[info] saved overlay position "
                    f"{self.position[0]},{self.position[1]} ({reason})")
        return True


def is_hex_colour(value) -> bool:
    """'#rrggbb' (or '#rgb') check - config colours must never crash Tk."""
    if not isinstance(value, str) or not value.startswith("#"):
        return False
    digits = value[1:]
    return len(digits) in (3, 6) and all(
        c in "0123456789abcdefABCDEF" for c in digits)


def _hex_to_rgb(colour):
    digits = colour[1:]
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))


def blend_colour(colour, background, opacity) -> str:
    """`colour` at `opacity` over `background`, as '#rrggbb'.

    Tk canvas text has no per-item alpha, so per-Shade opacity
    (1.1.14) is faked by blending the text colour toward the
    panel background. Invalid colours pass through unchanged.
    """
    if not is_hex_colour(colour) or not is_hex_colour(background):
        return colour
    alpha = clamp01(opacity)
    fg = _hex_to_rgb(colour)
    bg = _hex_to_rgb(background)
    mixed = tuple(round(bg[i] + (fg[i] - bg[i]) * alpha)
                  for i in range(3))
    return "#%02x%02x%02x" % mixed


def shade_opacity_for_count(cfg: dict, count) -> float:
    """Per-count Shade text opacity 0..1 (default 1.0, junk-safe)."""
    opacities = cfg.get("shade_opacities")
    if not isinstance(opacities, dict):
        return 1.0
    return clamp01(opacities.get(str(count), 1.0))


def shade_colour_for_count(cfg: dict, count, panel_bg=None) -> str:
    """Shade label colour for a count (per-number colours if enabled).

    The count's opacity (shade_opacities, default 1.0) blends the
    colour toward the panel background (`panel_bg`, else the
    configured normal panel colour)."""
    # Fallback/default is the Shades = 0 colour (1.1.14: the old
    # separate shade_colour setting was removed).
    default = (cfg.get("shade_colours") or {}).get("0")
    if not is_hex_colour(default):
        default = DEFAULT_CONFIG["shade_colours"]["0"]
    if count is None or not cfg.get("shade_colours_enabled", True):
        return default
    per_count = cfg.get("shade_colours") or {}
    colour = per_count.get(str(count))
    if not is_hex_colour(colour):
        return default
    background = panel_bg if is_hex_colour(panel_bg) else \
        cfg.get("overlay_bg_colour", "#101018")
    return blend_colour(colour, background,
                        shade_opacity_for_count(cfg, count))


def overlay_font_sizes(cfg: dict) -> tuple[int, int]:
    """(shade, eclipse) font sizes from overlay_scale, clamped sane."""
    try:
        scale = float(cfg.get("overlay_scale", 1.0))
    except (TypeError, ValueError):
        scale = 1.0
    scale = min(3.0, max(0.4, scale))
    return max(8, int(28 * scale)), max(8, int(18 * scale))


# --------------------------------------------------------------------------
# PoE-only visibility / Settings theme / background opacity (pure logic)
# --------------------------------------------------------------------------

# Window titles that count as "us" for PoE-only visibility, so the
# overlay does not hide itself the moment you click it / open Settings.
OWN_WINDOW_TITLES = ("poe2 shade / eclipse overlay",
                     "poe2 overlay settings",
                     "poe2 overlay calibration")


def foreground_title_is_poe(title) -> bool:
    """True if a foreground window title looks like Path of Exile 2."""
    if not title or not isinstance(title, str):
        return False
    return "path of exile 2" in title.strip().lower()


def overlay_should_show(cfg: dict, foreground_title,
                        platform: Optional[str] = None) -> bool:
    """PoE-only visibility decision (pure; platform injectable for tests).

    Toggle off or non-Windows -> always show. On Windows with the
    toggle on: show only when PoE 2 (or one of our own windows, so
    right-click / F9 Settings stay usable) is in the foreground.
    """
    if not cfg.get("only_show_in_poe", True):
        return True
    if (platform if platform is not None else sys.platform) != "win32":
        return True
    title = (foreground_title or "").strip().lower()
    if foreground_title_is_poe(title):
        return True
    return any(own in title for own in OWN_WINDOW_TITLES)



# --- UI-window auto-hide / READY cue / updates (pure logic) ----------
# UI heuristic: PoE panels (inventory/stash/tree/atlas/character/
# vendor) are large flat dark rectangles covering much of the screen;
# the game world is textured. Sample a grid of cells (skipping top
# buff strip and bottom HUD), score = fraction of cells that are dark
# AND low-variance. Conservative default threshold + hysteresis.
# Limitation: very dark flat areas (dark maps, loading) can score
# high; --debug prints ui_score open vs closed for tuning, and
# optional calibrated header templates give a precise second signal.

def ui_panel_threshold(cfg: dict) -> float:
    try:
        v = float(cfg.get("ui_panel_threshold", 0.60))
    except (TypeError, ValueError):
        v = 0.60
    return min(0.95, max(0.20, v))


def ui_confirm_reads(cfg: dict) -> int:
    try:
        v = int(cfg.get("ui_confirm_reads", 2))
    except (TypeError, ValueError):
        v = 2
    return min(5, max(1, v))


def ui_hide_confirm_reads(cfg: dict) -> int:
    try:
        v = int(cfg.get("ui_hide_confirm_reads", 1))
    except (TypeError, ValueError):
        v = 1
    return min(5, max(1, v))


def capture_fps(cfg: dict) -> float:
    """Capture rate, clamped 5-30 (Settings slider). Default 20."""
    try:
        v = float(cfg.get("capture_fps", 20))
    except (TypeError, ValueError):
        v = 20.0
    return min(30.0, max(5.0, v))


def tick_interval_ms(cfg: dict) -> int:
    return max(1, int(round(1000.0 / capture_fps(cfg))))


def ui_check_interval(cfg: dict) -> float:
    """Seconds between UI auto-hide checks, clamped 0.03-0.50."""
    try:
        v = float(cfg.get("ui_check_interval_seconds", 0.06))
    except (TypeError, ValueError):
        v = 0.06
    return min(0.50, max(0.03, v))


def ui_template_threshold(cfg: dict) -> float:
    try:
        v = float(cfg.get("ui_template_threshold", 0.85))
    except (TypeError, ValueError):
        v = 0.85
    return min(0.99, max(0.50, v))


def ui_heuristic_enabled(cfg: dict) -> bool:
    """Experimental heuristic opt-in; missing key = OFF (migration).

    Existing configs (pre-1.1.4) have hide_when_ui_open but no
    ui_heuristic_enabled: they keep auto-hide ON, template-only.
    Only an explicit True enables heuristic hiding."""
    return cfg.get("ui_heuristic_enabled") is True


def ui_window_open(cfg: dict, ui_score, template_scores) -> tuple:
    """(ui_open, trigger) single source for auto-hide detection.

    Default: ONLY a calibrated template match >= threshold.
    Heuristic score triggers only if explicitly enabled.
    No calibrated templates + heuristic off -> never open."""
    scores = template_scores or {}
    present = [(n, v) for n, v in scores.items() if v is not None]
    if present:
        name, best = max(present, key=lambda kv: kv[1])
        if best >= ui_template_threshold(cfg):
            return True, f"template:{name}"
    if ui_heuristic_enabled(cfg) and ui_score is not None:
        try:
            if float(ui_score) >= ui_panel_threshold(cfg):
                return True, "heuristic"
        except (TypeError, ValueError):
            pass
    return False, "none"


def _panel_cell_fraction(gray) -> float:
    """Fraction of sampled cells that look like flat dark panel."""
    import numpy as np
    rows, cols = 14, 24
    ch, cw = gray.shape[0] // rows, gray.shape[1] // cols
    if ch < 4 or cw < 4:
        return 0.0
    cells = gray[:rows * ch, :cols * cw].reshape(rows, ch, cols, cw)
    means = cells.mean(axis=(1, 3))
    stds = cells.std(axis=(1, 3))
    panel = ((means < 80) & (stds < 42)) | ((means < 120) & (stds < 18))
    return float(panel.mean())


def ui_panel_score(frame_bgr) -> float:
    """0..1 flat-dark-panel score, max over screen regions.

    1.1.3: inventory is a RIGHT-side panel, stash is left+right,
    tree/atlas are full-screen. A whole-screen average dilutes a
    right-half inventory panel to ~0.5 (below the 0.60 threshold,
    so it never hid), while a dark desktop/PowerShell scored 0.88
    (meaningless - score is now only evaluated/applied while PoE 2
    is foreground). Score = max(full, left half, right half,
    centre) so any large panel region triggers, while textured
    gameplay stays low in every region."""
    try:
        import numpy as np
        frame = np.asarray(frame_bgr)
        if frame.ndim != 3 or frame.shape[0] < 40 or frame.shape[1] < 40:
            return 0.0
        gray = frame[:, :, :3].astype("float32").mean(axis=2)
        h, w = gray.shape
        # Skip top 8% (buffs) and bottom 14% (orbs/skill bar).
        gray = gray[int(h * 0.08):int(h * 0.86), :]
        regions = (gray, gray[:, :w // 2], gray[:, w // 2:],
                   gray[:, w // 4:3 * w // 4])
        return max(_panel_cell_fraction(r) for r in regions)
    except Exception:
        return 0.0


UI_TEMPLATE_NAMES = ("inventory", "stash", "tree", "map",
                     "character", "last_bastion", "hire_units")


def ui_template_ready(cfg: dict, name: str, template) -> bool:
    """True if a calibrated UI template image is loaded.

    1.1.3: a missing/zero search region no longer makes the
    template silently unready (that left ui_template_score=None
    forever after calibration if the region key was lost) - the
    search falls back to the full frame instead."""
    if template is None:
        return False
    try:
        th, tw = template.shape[:2]
    except Exception:
        return False
    return tw > 0 and th > 0


def ui_template_status(cfg: dict, base_dir=None) -> dict:
    """Per-template calibrated status for Settings/logging.

    {name: {file, exists, region, calibrated, label}} - calibrated
    means template file present AND a non-zero search region."""
    base = Path(base_dir) if base_dir is not None else BASE_DIR
    status = {}
    for name in UI_TEMPLATE_NAMES:
        filename = cfg.get(f"ui_{name}_template", f"ui_{name}.png")
        region = cfg.get(f"ui_{name}_region") or {}
        exists = (base / filename).is_file()
        try:
            rw, rh = int(region.get("w", 0)), int(region.get("h", 0))
        except (TypeError, ValueError):
            rw = rh = 0
        calibrated = bool(exists and rw > 0 and rh > 0)
        label = ("calibrated" if calibrated else
                 "template saved, region missing (full-screen search)"
                 if exists else "not calibrated")
        status[name] = {"file": filename, "exists": exists,
                        "region": region, "calibrated": calibrated,
                        "label": label}
    return status


_gray_template_cache = {}


def _gray_template(template_bgr):
    """Cached grayscale copy of a template (converted once, not
    every tick - 1.1.5 speed). Keyed by id + shape + corner/centre
    sample so a reloaded template never serves a stale gray."""
    import cv2
    if template_bgr.ndim != 3:
        return template_bgr
    h, w = template_bgr.shape[:2]
    sample = (template_bgr[0, 0].tobytes()
              + template_bgr[-1, -1].tobytes()
              + template_bgr[h // 2, w // 2].tobytes())
    key = id(template_bgr)
    hit = _gray_template_cache.get(key)
    if hit is not None and hit[0] == template_bgr.shape \
            and hit[1] == sample:
        return hit[2]
    gray = cv2.cvtColor(template_bgr, cv2.COLOR_BGR2GRAY)
    if len(_gray_template_cache) > 32:
        _gray_template_cache.clear()
    _gray_template_cache[key] = (template_bgr.shape, sample, gray)
    return gray


def _gray_image(image_bgr):
    import cv2
    return cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY) \
        if image_bgr.ndim == 3 else image_bgr


def ui_template_best_match(image_bgr, template_bgr):
    """Grayscale template match score (UI headers may tint/hover).

    Returns Match or None. Grayscale TM_CCOEFF_NORMED is less
    sensitive to colour animation than the colour match."""
    import cv2
    if image_bgr is None or template_bgr is None:
        return None
    ih, iw = image_bgr.shape[:2]
    th, tw = template_bgr.shape[:2]
    if tw > iw or th > ih or tw == 0 or th == 0:
        return None
    result = cv2.matchTemplate(_gray_image(image_bgr),
                               _gray_template(template_bgr),
                               cv2.TM_CCOEFF_NORMED)
    _min, max_val, _min_loc, max_loc = cv2.minMaxLoc(result)
    return Match(score=float(max_val), x=int(max_loc[0]),
                 y=int(max_loc[1]), w=int(tw), h=int(th))


def ui_template_scores(frame_bgr, templates: dict, cfg: dict,
                       origin=(0, 0), early_exit: bool = False) -> dict:
    """{name: score|None} for each calibrated UI template.

    Searches the calibrated expanded region (absolute screen
    coords; origin = frame's top-left screen coord), falling back
    to the full frame when the region is missing/invalid/too
    small for the template. Pure/headless-testable."""
    scores = {}
    if frame_bgr is None:
        return {name: None for name in UI_TEMPLATE_NAMES}
    fh, fw = frame_bgr.shape[:2]
    ox, oy = int(origin[0]), int(origin[1])
    for name in UI_TEMPLATE_NAMES:
        template = templates.get(f"ui_{name}")
        if not ui_template_ready(cfg, name, template):
            scores[name] = None
            continue
        region = cfg.get(f"ui_{name}_region") or {}
        crop = None
        try:
            rx, ry = int(region["x"]) - ox, int(region["y"]) - oy
            rw, rh = int(region["w"]), int(region["h"])
            x0, y0 = max(0, rx), max(0, ry)
            x1, y1 = min(fw, rx + rw), min(fh, ry + rh)
            if x1 - x0 >= template.shape[1] and \
                    y1 - y0 >= template.shape[0]:
                crop = frame_bgr[y0:y1, x0:x1]
        except (KeyError, TypeError, ValueError):
            crop = None
        match = ui_template_best_match(
            crop if crop is not None else frame_bgr, template)
        scores[name] = None if match is None else match.score
        if early_exit and scores[name] is not None and \
                scores[name] >= ui_template_threshold(cfg):
            # Early exit (1.1.5): already hiding; remaining scores
            # stay None this check (full-frame fallback is ~180ms
            # per template at 2560x1440, ROI match is <1ms).
            for rest in UI_TEMPLATE_NAMES:
                scores.setdefault(rest, None)
            break
    return scores


def _ui_region_valid(cfg: dict, name: str, template) -> bool:
    region = cfg.get(f"ui_{name}_region") or {}
    try:
        return (int(region["w"]) >= template.shape[1]
                and int(region["h"]) >= template.shape[0])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def ui_needs_full_frame(cfg: dict, templates: dict) -> bool:
    """True only if a full-screen grab is actually required:
    heuristic enabled, or a ready template has no valid search
    region. Otherwise each template ROI is grabbed directly
    (1.1.5 - full 2560x1440 grab + panel score every check was
    a big chunk of the ~1s hide delay)."""
    if ui_heuristic_enabled(cfg):
        return True
    for name in UI_TEMPLATE_NAMES:
        template = templates.get(f"ui_{name}")
        if ui_template_ready(cfg, name, template) and \
                not _ui_region_valid(cfg, name, template):
            return True
    return False


def ui_template_scores_roi(grab_fn, templates: dict, cfg: dict) -> dict:
    """{name: score|None} grabbing ONLY each template's search
    region via grab_fn(region_dict) -> BGR frame. No full-screen
    capture. Early-exits on the first confident match."""
    scores = {}
    for name in UI_TEMPLATE_NAMES:
        template = templates.get(f"ui_{name}")
        if not ui_template_ready(cfg, name, template) or \
                not _ui_region_valid(cfg, name, template):
            scores[name] = None
            continue
        frame = grab_fn(dict(cfg[f"ui_{name}_region"]))
        match = ui_template_best_match(frame, template)
        scores[name] = None if match is None else match.score
        if scores[name] is not None and \
                scores[name] >= ui_template_threshold(cfg):
            for rest in UI_TEMPLATE_NAMES:
                scores.setdefault(rest, None)
            break
    return scores


def expanded_search_region(selection: dict, margin_px,
                           screen_w=None, screen_h=None) -> dict:
    """Calibration box expanded by margin, clamped to screen."""
    try:
        margin = max(0, int(margin_px))
    except (TypeError, ValueError):
        margin = 24
    x, y = int(selection["x"]) - margin, int(selection["y"]) - margin
    w = int(selection["w"]) + 2 * margin
    h = int(selection["h"]) + 2 * margin
    if x < 0:
        w += x; x = 0
    if y < 0:
        h += y; y = 0
    if screen_w is not None:
        w = min(w, max(0, int(screen_w) - x))
    if screen_h is not None:
        h = min(h, max(0, int(screen_h) - y))
    return {"x": x, "y": y, "w": max(0, w), "h": max(0, h)}


@dataclass
class UiHideTracker:
    """Asymmetric hysteresis (1.1.5): hide on first confident open
    read (hide_confirm_reads=1), show after N closed reads."""
    hidden: bool = False
    consecutive_open: int = 0
    consecutive_closed: int = 0
    last_score: Optional[float] = None

    def reset(self) -> bool:
        self.hidden = False
        self.consecutive_open = self.consecutive_closed = 0
        self.last_score = None
        return self.hidden

    def update(self, ui_open, confirm_reads: int = 2,
               score: Optional[float] = None,
               hide_confirm_reads: int = 1) -> bool:
        if ui_open is None:
            return self.reset()
        confirm = min(5, max(1, int(confirm_reads or 2)))
        hide_confirm = min(5, max(1, int(hide_confirm_reads or 1)))
        self.last_score = score
        if ui_open:
            self.consecutive_open += 1
            self.consecutive_closed = 0
            if self.consecutive_open >= hide_confirm:
                self.hidden = True
        else:
            self.consecutive_closed += 1
            self.consecutive_open = 0
            if self.consecutive_closed >= confirm:
                self.hidden = False
        return self.hidden

    @property
    def state(self) -> str:
        return "hidden-ui-open" if self.hidden else "visible"


@dataclass
class ReadyTransitionTracker:
    """Fire the READY sound once on transition INTO ready."""
    was_ready: bool = False
    last_fired: float = -1e9

    def update(self, display, now: float, cfg: dict) -> dict:
        ready = display == "ready"
        fired = {"sound": False, "flash": False}
        if ready and not self.was_ready:
            try:
                cooldown = max(0.0, float(cfg.get(
                    "ready_sound_cooldown_seconds", 2.0)))
            except (TypeError, ValueError):
                cooldown = 2.0
            if now - self.last_fired >= cooldown:
                fired["sound"] = bool(cfg.get("ready_sound_enabled", True))
                fired["flash"] = bool(cfg.get("ready_flash_enabled", True))
                if fired["sound"] or fired["flash"]:
                    self.last_fired = now
        self.was_ready = ready
        return fired


@dataclass
class EclipseEndTransitionTracker:
    """Fire the Eclipse END sound once when ACTIVE ends.

    Only ACTIVE -> charging/ready counts (Eclipse actually ended).
    ACTIVE -> unknown does not fire (detection loss, not an end),
    and charging/ready without a preceding ACTIVE never fires.
    Cooldown suppresses flicker re-fires.
    """
    was_active: bool = False
    last_fired: float = -1e9

    def update(self, display, now: float, cfg: dict) -> bool:
        fired = False
        if (self.was_active and display in ("charging", "ready")
                and cfg.get("eclipse_end_sound_enabled", True)):
            try:
                cooldown = max(0.0, float(cfg.get(
                    "eclipse_end_sound_cooldown_seconds", 2.0)))
            except (TypeError, ValueError):
                cooldown = 2.0
            if now - self.last_fired >= cooldown:
                fired = True
                self.last_fired = now
        self.was_active = display == "active"
        return fired


# 1.2.3: only these six sounds remain, each also reversed.
# Reversed keys carry a _2 suffix and labels a " (2)" suffix.
_BASE_SOUNDS = [
    ("void_implosion", "Void Implosion"),          # 1.3s
    ("shadow_whisper", "Shadow Whisper"),          # 0.9s
    ("soul_release", "Soul Release"),              # 1.3s
    ("eclipse_shadow_surge", "Eclipse Shadow Surge"),  # 1.5s
    ("blade_unsheathe", "Blade Unsheathe"),        # 0.6s
    ("shadow_dissipate", "Shadow Dissipate"),      # 1.2s
]
READY_SOUNDS = {}
for _k, _label in _BASE_SOUNDS:
    READY_SOUNDS[_k] = []        # synthesized in code below
    READY_SOUNDS[_k + "_2"] = []  # reversed samples of the above

# Settings dropdowns: config value -> label (order = menu order).
# The same 12 options serve READY and Eclipse END alerts.
READY_SOUND_LABELS = {}
for _k, _label in _BASE_SOUNDS:
    READY_SOUND_LABELS[_k] = _label
    READY_SOUND_LABELS[_k + "_2"] = _label + " (2)"
ECLIPSE_END_SOUND_LABELS = dict(READY_SOUND_LABELS)


def _sound_name(cfg: dict, key: str, fallback: str) -> str:
    # Accept labels too ("Shadow Whisper" / "power-up" -> config key).
    name = (str(cfg.get(key, fallback)).strip().lower()
            .replace(" ", "_").replace("-", "_")
            .replace("(", "").replace(")", ""))
    return name if name in READY_SOUNDS else fallback


def ready_sound_name(cfg: dict) -> str:
    return _sound_name(cfg, "ready_sound", "shadow_whisper")


def eclipse_end_sound_name(cfg: dict) -> str:
    return _sound_name(cfg, "eclipse_end_sound", "soul_release")


def _synth_ready_samples(name: str, sample_rate: int):
    """Raw float samples for synthesized READY sounds, or None.

    Deterministic (fixed noise seeds): same bytes every run, no
    external files. Caller peak-normalises and applies volume."""
    import math
    import random
    if name.endswith("_2"):
        base = _synth_ready_samples(name[:-2], sample_rate)
        return list(reversed(base)) if base is not None else None
    if name == "shadow_whisper":
        # Dark breathy swell: noise through a low, slowly opening
        # lowpass (300 -> 1300 -> 350 Hz), slow attack, long tail,
        # plus a quiet sub sine gliding down underneath.
        rng = random.Random(20261225)
        dur, n = 0.9, int(sample_rate * 0.9)
        lp = hp_avg = phase = 0.0
        raw = []
        for i in range(n):
            t = i / max(1, n - 1)
            sweep = math.sin(math.pi * min(1.0, t * 1.15)) ** 2
            cutoff = 300 + 1000 * sweep
            alpha = 1 - math.exp(-2 * math.pi * cutoff / sample_rate)
            lp += alpha * (rng.uniform(-1, 1) - lp)
            hp_avg += 0.0015 * (lp - hp_avg)
            env = (math.sin(math.pi * t ** 0.8) ** 2)
            freq = 110 - 28 * t
            phase += 2 * math.pi * freq / sample_rate
            raw.append(env * (1.6 * (lp - hp_avg)
                              + 0.35 * math.sin(phase)))
        return raw
    if name == "blade_unsheathe":
        # Metallic shing: bright noise scrape sweeping up, with
        # inharmonic steel partials gliding up and ringing out.
        rng = random.Random(20261226)
        dur, n = 0.6, int(sample_rate * 0.6)
        lp = hp_avg = 0.0
        phases = [0.0, 0.0, 0.0, 0.0]
        bases = [2900.0, 4350.0, 5870.0, 7420.0]
        gains = [0.55, 0.38, 0.26, 0.16]
        raw = []
        for i in range(n):
            t = i / max(1, n - 1)
            sec = i / sample_rate
            cutoff = 1800 + 6500 * t
            alpha = 1 - math.exp(-2 * math.pi * cutoff / sample_rate)
            lp += alpha * (rng.uniform(-1, 1) - lp)
            hp_avg += 0.01 * (lp - hp_avg)
            scrape = (lp - hp_avg) * math.exp(-7 * sec) * min(1.0, sec / 0.02)
            ring = 0.0
            for k in range(4):
                freq = bases[k] * (1.0 + 0.18 * t)
                phases[k] += 2 * math.pi * freq / sample_rate
                ring += gains[k] * math.sin(phases[k]) * math.exp(
                    -(5 + 3 * k) * sec)
            raw.append(1.3 * scrape + ring)
        return raw
    if name == "void_implosion":
        # Sample 6: quiet inward suck (pitch + noise cutoff fall,
        # swelling) collapsing at ~0.85s into a deep sub burst.
        rng = random.Random(20261227)
        dur, n = 1.3, int(sample_rate * 1.3)
        lp = phase = burst_phase = 0.0
        raw = []
        for i in range(n):
            sec = i / sample_rate
            if sec < 0.85:
                t = sec / 0.85
                freq = 320.0 * (0.12 ** t)          # 320 -> ~38 Hz
                phase += 2 * math.pi * freq / sample_rate
                cutoff = 2400.0 * (0.06 ** t) + 120
                alpha = 1 - math.exp(-2 * math.pi * cutoff / sample_rate)
                lp += alpha * (rng.uniform(-1, 1) - lp)
                env = 0.08 + 0.92 * t ** 2.2
                raw.append(env * (0.85 * math.sin(phase) + 1.5 * lp))
            else:
                t = (sec - 0.85) / 0.45
                freq = 74.0 * (0.42 ** t)           # 74 -> ~31 Hz
                burst_phase += 2 * math.pi * freq / sample_rate
                alpha = 1 - math.exp(-2 * math.pi * 500 / sample_rate)
                lp += alpha * (rng.uniform(-1, 1) - lp)
                env = math.exp(-4.2 * t)
                raw.append(env * (1.25 * math.sin(burst_phase)
                                  + 0.55 * math.sin(2 * burst_phase)
                                  + 0.8 * lp * math.exp(-7 * t)))
        return raw
    if name == "eclipse_shadow_surge":
        # Sample 8: dark sub/noise surge rising ~1.0s into a low
        # D-minor hit (73/87/110 Hz) with long decay.
        rng = random.Random(20261228)
        dur, n = 1.5, int(sample_rate * 1.5)
        lp = 0.0
        phases = [0.0, 0.0, 0.0]
        raw = []
        for i in range(n):
            sec = i / sample_rate
            if sec < 1.0:
                t = sec
                freqs = [36.7 * (2.0 ** t), 43.7 * (2.0 ** t),
                         55.0 * (2.0 ** t)]
                cutoff = 180 + 1500 * t ** 2
                alpha = 1 - math.exp(-2 * math.pi * cutoff / sample_rate)
                lp += alpha * (rng.uniform(-1, 1) - lp)
                env = 0.06 + 0.94 * t ** 2
                v = 1.1 * lp
                for k in range(3):
                    phases[k] += 2 * math.pi * freqs[k] / sample_rate
                    v += (0.55 - 0.13 * k) * math.sin(phases[k])
                raw.append(env * v)
            else:
                t = sec - 1.0
                alpha = 1 - math.exp(-2 * math.pi * 700 / sample_rate)
                lp += alpha * (rng.uniform(-1, 1) - lp)
                v = 0.7 * lp * math.exp(-6 * t)
                for k, freq in enumerate((73.4, 87.3, 110.0)):
                    phases[k] += 2 * math.pi * freq / sample_rate
                    v += (0.95 - 0.22 * k) * math.sin(phases[k]) * \
                        math.exp(-(3.2 + 0.9 * k) * t)
                raw.append(v)
        return raw
    if name == "shadow_dissipate":
        # End sample 2: breathy noise through a closing lowpass
        # (1400 -> 180 Hz) over a sub falling 83 -> 57 Hz, 1.2s.
        rng = random.Random(20261229)
        dur, n = 1.2, int(sample_rate * 1.2)
        lp = hp_avg = phase = 0.0
        raw = []
        for i in range(n):
            t = i / max(1, n - 1)
            cutoff = 1400.0 * (0.13 ** t) + 60
            alpha = 1 - math.exp(-2 * math.pi * cutoff / sample_rate)
            lp += alpha * (rng.uniform(-1, 1) - lp)
            hp_avg += 0.0015 * (lp - hp_avg)
            freq = 83.0 * (0.69 ** t)
            phase += 2 * math.pi * freq / sample_rate
            env = min(1.0, t / 0.08) * (1.0 - t) ** 1.2
            raw.append(env * (1.7 * (lp - hp_avg)
                              + 0.55 * math.sin(phase)))
        return raw
    if name == "soul_release":
        # End sample 5: ghostly high tones (392/523/659 Hz)
        # gliding down ~28% and fading, quiet sub underneath, 1.3s.
        dur, n = 1.3, int(sample_rate * 1.3)
        bases = [392.0, 523.3, 659.3, 104.0]
        gains = [0.65, 0.85, 0.5, 0.45]
        phases = [0.0] * len(bases)
        raw = []
        for i in range(n):
            t = i / max(1, n - 1)
            glide = 1.0 - 0.28 * t
            env = min(1.0, t / 0.07) * (1.0 - t) ** 1.25
            v = 0.0
            for k in range(len(bases)):
                phases[k] += 2 * math.pi * bases[k] * glide / sample_rate
                trem = 1.0 + 0.18 * math.sin(
                    2 * math.pi * 5.5 * i / sample_rate + k)
                v += gains[k] * trem * math.sin(phases[k])
            raw.append(env * v)
        return raw
    return None


def make_tone_wav_bytes(sound: str = "shadow_whisper", volume: float = 0.5,
                        sample_rate: int = 22050) -> bytes:
    """Generated 16-bit mono WAV (no external files); volume 0..1."""
    import io
    import math
    import struct
    import wave
    vol = min(1.0, max(0.0, float(volume)))
    frames = bytearray()
    _name = ready_sound_name({"ready_sound": sound})
    _raw = _synth_ready_samples(_name, sample_rate)
    if _raw is not None:
        peak = max((abs(v) for v in _raw), default=0.0) or 1.0
        for v in _raw:
            frames += struct.pack(
                "<h", int(32767 * vol * 0.9 * v / peak))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2)
        wav.setframerate(sample_rate); wav.writeframes(bytes(frames))
    return buf.getvalue()


_ready_sound_thread = None
_ready_sound_cache = {}
_ready_sound_cache_lock = threading.Lock()


def _ready_sound_bytes(name, volume):
    """Cached WAV bytes for (sound, volume); synth once only.

    1.1.16: synthesis is a pure-Python loop (35-65ms for the deep
    sounds) and used to run on the Tk thread inside
    play_ready_sound, delaying the READY repaint + flash first
    frame. Callers now only ever hit this from a worker thread
    (prewarm / play), and repeat plays are a dict lookup."""
    key = (name, round(float(volume), 3))
    with _ready_sound_cache_lock:
        data = _ready_sound_cache.get(key)
    if data is None:
        data = make_tone_wav_bytes(name, volume)
        with _ready_sound_cache_lock:
            _ready_sound_cache[key] = data
    return data


def _prewarm_sound(name, volume, label) -> None:
    """Synthesize a configured sound off-thread, ahead of need
    (startup + Settings sound change), so the transition tick
    never pays synthesis cost."""
    def _warm():
        try:
            _ready_sound_bytes(name, volume)
            print(f"[info] {label} sound pre-synthesized: {name}")
        except Exception as exc:
            print(f"[warn] {label} sound prewarm failed: {exc}")
    threading.Thread(target=_warm, daemon=True).start()


def prewarm_ready_sound(cfg: dict) -> None:
    _prewarm_sound(ready_sound_name(cfg),
                   clamp01(cfg.get("ready_sound_volume", 0.5), 0.5),
                   "READY")


def prewarm_eclipse_end_sound(cfg: dict) -> None:
    _prewarm_sound(eclipse_end_sound_name(cfg),
                   clamp01(cfg.get("eclipse_end_sound_volume", 0.35),
                           0.35),
                   "Eclipse END")


_eclipse_end_sound_thread = None
_sound_play_lock = threading.Lock()


def _play_sound(name, volume, label, thread_attr,
                _player=None, _winsound=None) -> bool:
    """Play generated tone via winsound (Windows); False elsewhere.

    BUG FIXED 1.1.1/1.1.2: SND_MEMORY|SND_ASYNC returned immediately
    and the WAV bytes (a local) were freed before/during playback,
    so the chime was silent/truncated. Play with SND_MEMORY only
    (synchronous is the default - winsound has NO SND_SYNC constant,
    referencing it raised AttributeError in 1.1.1) on a daemon
    thread: the closure keeps bytes alive, Tk tick never blocks.
    _player(data)->None / _winsound injectable for self-tests.
    Playback is serialized so READY and Eclipse END never overlap.
    """
    print(f"[info] {label} sound: playing {name} volume={volume:.2f}")
    if volume <= 0.0:
        print(f"[warn] {label} sound volume is 0 - raise the slider")
    if _player is None and _winsound is None and sys.platform != "win32":
        print(f"[warn] {label} sound: winsound is Windows-only, skipped")
        return False
    try:
        def _play():
            try:
                # Synthesis (if not prewarmed/cached) happens HERE,
                # on the worker thread - never on the Tk thread.
                data = _ready_sound_bytes(name, volume)
                with _sound_play_lock:
                    if _player is not None:
                        _player(data)
                    else:
                        ws = _winsound
                        if ws is None:
                            import winsound as ws
                        # SND_MEMORY only: synchronous by default.
                        # winsound has no SND_SYNC attribute.
                        ws.PlaySound(data, ws.SND_MEMORY)
                print(f"[info] {label} sound: finished OK")
            except Exception as exc:
                print(f"[warn] {label} sound failed: {exc}")

        thread = threading.Thread(target=_play, daemon=True)
        globals()[thread_attr] = thread
        thread.start()
        return True
    except Exception as exc:
        print(f"[warn] {label} sound failed: {exc}")
        return False


def play_ready_sound(cfg: dict, _player=None, _winsound=None) -> bool:
    return _play_sound(
        ready_sound_name(cfg),
        clamp01(cfg.get("ready_sound_volume", 0.5), 0.5),
        "READY", "_ready_sound_thread",
        _player=_player, _winsound=_winsound)


def play_eclipse_end_sound(cfg: dict, _player=None,
                           _winsound=None) -> bool:
    return _play_sound(
        eclipse_end_sound_name(cfg),
        clamp01(cfg.get("eclipse_end_sound_volume", 0.35), 0.35),
        "Eclipse END", "_eclipse_end_sound_thread",
        _player=_player, _winsound=_winsound)


def parse_version(value):
    """'v1.2.3' -> (1,2,3); junk -> ()."""
    nums = re.findall(r"\d+", str(value or ""))
    return tuple(int(n) for n in nums[:4])


def version_is_newer(latest, current=APP_VERSION) -> bool:
    a, b = parse_version(latest), parse_version(current)
    if not a:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def check_for_update(fetcher=None, current=APP_VERSION) -> dict:
    """Query GitHub latest release (check only; install is prompted).

    fetcher(url)->dict injectable for tests. Returns dict with
    status: update|current|error, latest, url, message, and the
    installer asset (asset_url/asset_name) when published."""
    try:
        if fetcher is None:
            import urllib.request
            req = urllib.request.Request(
                UPDATE_API_URL,
                headers={"Accept": "application/vnd.github+json",
                         "User-Agent": f"PoE2ShadeOverlay/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        else:
            data = fetcher(UPDATE_API_URL)
        tag = str(data.get("tag_name") or data.get("name") or "")
        url = str(data.get("html_url") or RELEASES_URL)
        asset = pick_installer_asset(data.get("assets") or [])
        if not parse_version(tag):
            return {"status": "error", "latest": tag, "url": url,
                    "message": "No published release found yet."}
        if version_is_newer(tag, current):
            return {"status": "update", "latest": tag, "url": url,
                    "asset_url": asset.get("browser_download_url", ""),
                    "asset_name": asset.get("name", ""),
                    "message": f"Update available: {tag} "
                               f"(you have {current})."}
        return {"status": "current", "latest": tag, "url": url,
                "message": f"Up to date ({current}; latest {tag})."}
    except Exception as exc:
        return {"status": "error", "latest": "", "url": RELEASES_URL,
                "message": f"Update check failed: {exc}"}


def pick_installer_asset(assets) -> dict:
    """Pick the Setup installer asset from a GitHub release."""
    for a in assets or []:
        name = str(a.get("name") or "")
        if name.lower().endswith(".exe") and "setup" in name.lower():
            return a
    return {}


def download_update_installer(url, dest_dir=None, opener=None):
    """Download installer to temp dir. Returns Path. Raises on error."""
    import tempfile
    name = str(url).rstrip("/").rsplit("/", 1)[-1] or "PoE2ShadeOverlay-Setup.exe"
    if not name.lower().endswith(".exe"):
        name += ".exe"
    dest = Path(dest_dir or tempfile.gettempdir()) / name
    if opener is None:
        import urllib.request
        req = urllib.request.Request(
            url, headers={"User-Agent": f"PoE2ShadeOverlay/{APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
    else:
        data = opener(url)
    if not data or len(data) < 100000:  # installer is MBs; reject junk
        raise OSError("downloaded installer looks invalid (too small)")
    dest.write_bytes(data)
    return dest


def installer_command(path):
    """Inno Setup quiet install command (run by the update helper).

    1.2.4: /NOCLOSEAPPLICATIONS - never let Inno force-close the
    running onefile exe. Force-closing it mid-extraction left the
    relaunched copy unable to load python312.dll from its _MEI temp
    folder ("Failed to load Python DLL ... _MEI...\\python312.dll").
    The helper waits for this process to exit cleanly first, runs
    the installer, then relaunches the installed exe itself; the
    installer's [Run] entry is skipifsilent so it cannot relaunch
    anything mid-install. Existing config/templates are untouched.
    """
    return [str(path), "/SILENT", "/SUPPRESSMSGBOXES",
            "/NORESTART", "/NOCLOSEAPPLICATIONS", "/NORESTARTAPPLICATIONS"]


def update_helper_script(installer_path, exe_path, pid) -> str:
    """Batch helper: wait for overlay exit -> install -> relaunch.

    Detached from the overlay so it survives the overlay quitting.
    Waits for our PID, then until no PoE2ShadeOverlay.exe remains
    (onefile bootloader parent + child both gone, _MEI temp fully
    cleaned), capped ~60s so a stuck process cannot hang forever.
    """
    inst = str(installer_path).replace('"', "")
    exe = str(exe_path).replace('"', "")
    flags = " ".join(installer_command(inst)[1:])
    return (
        "@echo off\r\n"
        "setlocal\r\n"
        f'set "PID={int(pid)}"\r\n'
        f'set "INSTALLER={inst}"\r\n'
        f'set "EXE={exe}"\r\n'
        "set /a TRIES=0\r\n"
        ":waitpid\r\n"
        'tasklist /FI "PID eq %PID%" /NH 2>nul | find "%PID%" >nul\r\n'
        "if errorlevel 1 goto waitimage\r\n"
        "set /a TRIES+=1\r\n"
        "if %TRIES% GEQ 120 goto install\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        "goto waitpid\r\n"
        ":waitimage\r\n"
        "set /a TRIES=0\r\n"
        ":waitimage_loop\r\n"
        'tasklist /FI "IMAGENAME eq PoE2ShadeOverlay.exe" /NH 2>nul '
        '| find /I "PoE2ShadeOverlay.exe" >nul\r\n'
        "if errorlevel 1 goto install\r\n"
        "set /a TRIES+=1\r\n"
        "if %TRIES% GEQ 60 goto install\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        "goto waitimage_loop\r\n"
        ":install\r\n"
        # Small settle delay so _MEI temp cleanup finishes.
        "timeout /t 2 /nobreak >nul\r\n"
        f'"%INSTALLER%" {flags}\r\n'
        'if exist "%EXE%" start "" "%EXE%"\r\n'
        'del "%~f0"\r\n'
    )


def launch_update_helper(installer_path, exe_path=None, pid=None,
                         popen_fn=None, write_fn=None):
    """Write + spawn the detached update helper. Returns helper Path."""
    import tempfile
    exe = exe_path or sys.executable
    script = update_helper_script(installer_path, exe,
                                  os.getpid() if pid is None else pid)
    helper = Path(tempfile.gettempdir()) / "poe2-overlay-update.bat"
    if write_fn is not None:
        write_fn(helper, script)
    else:
        helper.write_text(script, encoding="ascii", errors="replace")
    cmd = ["cmd", "/c", "start", "", "/min", str(helper)]
    if popen_fn is not None:
        popen_fn(cmd)
    else:
        import subprocess
        flags = 0
        if sys.platform == "win32":
            flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        subprocess.Popen(cmd, close_fds=True, creationflags=flags)
    return helper


def perform_update(result, prompt_fn, download_fn=None, run_fn=None,
                   open_fn=None, quit_fn=None) -> str:
    """Prompt Update now/Later; only on Update now download+run.

    Returns: later|installing|fallback. Any failure opens the
    GitHub Releases page (fallback) instead of installing."""
    if not prompt_fn(result):
        return "later"
    try:
        if not result.get("asset_url"):
            raise OSError("no installer asset in release")
        path = (download_fn or download_update_installer)(
            result["asset_url"])
        # 1.2.4: detached helper waits for us to quit cleanly, then
        # installs, then relaunches. Never run Inno against the live
        # onefile exe (python312.dll _MEI failure).
        if run_fn is not None:
            run_fn(installer_command(path))
        else:
            launch_update_helper(path)
    except Exception as exc:
        print(f"[warn] update install failed, opening Releases: {exc}")
        if open_fn is not None:
            open_fn(result.get("url") or RELEASES_URL)
        else:
            __import__("webbrowser").open(result.get("url") or RELEASES_URL)
        return "fallback"
    print("[info] update helper launched; quitting cleanly - helper "
          "waits for exit, installs silently, then relaunches "
          "(config/templates preserved)")
    if quit_fn is not None:
        quit_fn()
    return "installing"


def prompt_and_maybe_update(result, parent=None, quit_fn=None,
                            status_fn=None):
    """Tk prompt: Update now / Later. Download runs in a thread."""
    from tkinter import messagebox
    if result.get("status") != "update":
        return "later"
    def _prompt(_r):
        return messagebox.askyesno(
            "PoE2 Overlay update",
            result["message"] + "\n\nUpdate now? The installer will "
            "download from GitHub and run; your settings/calibration "
            "are preserved and the app restarts.\n\n"
            "Yes = Update now    No = Later", parent=parent)
    def _work():
        if status_fn:
            status_fn("Downloading update...")
        outcome = perform_update(result, _prompt, quit_fn=quit_fn)
        if status_fn and outcome != "installing":
            status_fn("Update postponed." if outcome == "later"
                      else "Update failed - opened GitHub Releases.")
    # Prompt on Tk thread, download off it: ask first synchronously.
    if not _prompt(result):
        if status_fn:
            status_fn("Update postponed.")
        return "later"
    result2 = dict(result)
    threading.Thread(
        target=lambda: perform_update(
            result2, lambda _r: True, quit_fn=quit_fn),
        daemon=True).start()
    if status_fn:
        status_fn("Downloading update...")
    return "installing"



AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "PoE2ShadeOverlay"


def autostart_command(executable=None, frozen=None) -> str:
    exe = executable or sys.executable
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    if is_frozen:
        return f'"{exe}"'
    return f'"{exe}" "{BASE_DIR / "overlay.py"}"'


def get_start_with_windows() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as k:
            winreg.QueryValueEx(k, AUTOSTART_NAME)
            return True
    except Exception:
        return False


def set_start_with_windows(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY) as k:
            if enabled:
                winreg.SetValueEx(k, AUTOSTART_NAME, 0, winreg.REG_SZ,
                                  autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception as exc:
        print(f"[warn] start-with-Windows change failed: {exc}")
        return False


def get_foreground_window_title() -> str:
    """Foreground window title via Win32 (ctypes); '' elsewhere/on error."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value or ""
    except Exception:
        return ""


def windows_apps_use_light_theme():
    """Windows app theme: True = light, False = dark, None = unknown.

    Reads HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\
    Personalize\\AppsUseLightTheme (1 = light, 0 = dark).
    """
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes"
                r"\Personalize") as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return bool(int(value))
    except Exception:
        return None


def resolve_settings_theme(cfg: dict, system_light=None) -> str:
    """'light' or 'dark' from cfg settings_theme + Windows theme.

    system_light injectable for tests; None (unknown/non-Windows)
    falls back to light, Tk's default look.
    """
    choice = str(cfg.get("settings_theme", "system")).strip().lower()
    if choice in ("light", "dark"):
        return choice
    if system_light is None:
        system_light = windows_apps_use_light_theme()
    return "light" if system_light is None or system_light else "dark"


SETTINGS_PALETTES = {
    "light": {"bg": "#f0f0f0", "fg": "#111111", "muted": "#444444",
              "entry_bg": "#ffffff", "button_bg": "#e1e1e1",
              "active_bg": "#cce4f7", "trough": "#d6d6d6",
              "select": "#ffffff"},
    "dark": {"bg": "#1e1e24", "fg": "#e8e8f0", "muted": "#a8a8b8",
             "entry_bg": "#2a2a33", "button_bg": "#33333f",
             "active_bg": "#3d4a6b", "trough": "#141419",
             "select": "#3d4a6b"},
}


def clamp01(value, default=1.0) -> float:
    try:
        return min(1.0, max(0.0, float(value)))
    except (TypeError, ValueError):
        return default


def safe_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def overlay_alphas(cfg: dict) -> dict:
    """Smooth window alphas for the two-window overlay (pure).

    Text window alpha = overall opacity. Background window alpha =
    overall * background opacity, so the two sliders compose the
    way the old single window behaved (overall faded everything,
    background opacity faded only the panel) - but now as real
    per-window alpha instead of a pixelated dither.
    """
    try:
        overall = min(1.0, max(0.2, float(cfg.get("overlay_alpha", 0.85))))
    except (TypeError, ValueError):
        overall = 0.85
    bg_opacity = clamp01(cfg.get("overlay_bg_opacity", 1.0))
    return {"overall": overall, "text_alpha": overall,
            "bg_opacity": bg_opacity,
            "bg_alpha": overall * bg_opacity}


def _valid_colour(value, fallback: str) -> str:
    return value if is_hex_colour(value) else fallback


def _eclipse_indication_style(cfg: dict, key: str) -> str:
    """Normalised indication style for a config key: "bg"/"frame"."""
    style = str(cfg.get(key, "bg")).strip().lower()
    return style if style in ("bg", "frame") else "bg"


def eclipse_ready_style(cfg: dict) -> str:
    """Normalised READY indication style: "bg" or "frame"."""
    return _eclipse_indication_style(cfg, "eclipse_ready_style")


def eclipse_active_style(cfg: dict) -> str:
    """Normalised ACTIVE indication style: "bg" or "frame"."""
    return _eclipse_indication_style(cfg, "eclipse_active_style")


def _frame_thickness_px(cfg: dict, style: str, thickness_key: str) -> int:
    """Effective frame thickness in px (scale-aware) for one state.

    Config value is px at overlay scale 1.0; it scales with the
    font scale so the frame stays proportional when resized.
    Returns 0 when that state's style is not "frame".
    """
    if style != "frame":
        return 0
    try:
        scale = min(3.0, max(0.4, float(cfg.get("overlay_scale", 1.0))))
    except (TypeError, ValueError):
        scale = 1.0
    try:
        thickness = float(cfg.get(thickness_key, 4))
    except (TypeError, ValueError):
        thickness = 4.0
    return min(36, max(1, int(round(thickness * scale))))


def ready_frame_thickness_px(cfg: dict) -> int:
    """READY frame thickness px (0 unless READY style is "frame")."""
    return _frame_thickness_px(cfg, eclipse_ready_style(cfg),
                               "ready_frame_thickness")


def active_frame_thickness_px(cfg: dict) -> int:
    """ACTIVE frame thickness px (0 unless ACTIVE style is "frame")."""
    return _frame_thickness_px(cfg, eclipse_active_style(cfg),
                               "active_frame_thickness")


def reserved_frame_thickness_px(cfg: dict) -> int:
    """Layout space reserved for a frame on every side.

    The MAX of the READY/ACTIVE frame thicknesses (each 0 unless
    that state's style is "frame"), reserved whether or not a
    frame is currently visible, so the panel never jumps size
    when Eclipse changes state. 0 when both styles are "bg"
    (panel geometry exactly as before frames existed).
    """
    return max(ready_frame_thickness_px(cfg),
               active_frame_thickness_px(cfg))


def ready_flash_thickness_px(cfg: dict) -> int:
    """Outer READY-flash band thickness px (0 when disabled).

    Reserved in layout while enabled (default ON, 1.1.15) so the
    bright band sits AROUND the existing border/panel and the
    panel never jumps when the flash fires."""
    if not cfg.get("ready_flash_enabled", True):
        return 0
    try:
        scale = min(3.0, max(0.4, float(cfg.get("overlay_scale", 1.0))))
    except (TypeError, ValueError):
        scale = 1.0
    try:
        thickness = float(cfg.get("ready_flash_thickness", 8))
    except (TypeError, ValueError):
        thickness = 8.0
    return min(40, max(2, int(round(thickness * scale))))


def ready_flash_seconds(cfg: dict) -> float:
    try:
        return min(4.0, max(0.3, float(
            cfg.get("ready_flash_seconds", 1.2))))
    except (TypeError, ValueError):
        return 1.2


def ready_flash_intensity(elapsed, duration) -> float:
    """Flash envelope 0..1: 3 bright flashes, each decaying.

    Peaks (1.0) at the start of each third of the duration,
    decaying toward 0 before the next; 0 outside [0, duration).
    Pure, so the envelope is self-testable headless."""
    try:
        elapsed = float(elapsed); duration = float(duration)
    except (TypeError, ValueError):
        return 0.0
    if duration <= 0 or elapsed < 0 or elapsed >= duration:
        return 0.0
    import math
    phase = (elapsed / duration * 3.0) % 1.0
    return math.exp(-3.2 * phase)



def overlay_panel_style(cfg: dict, eclipse_display=None) -> dict:
    """Panel background + READY/ACTIVE frame for the Eclipse state.

    Each state has an indication style (Settings -> Colours):
    "bg" (default) recolours the panel; "frame" keeps the panel
    background NORMAL (no colour change, no text flip)
    and draws a solid frame/box around the panel edge for as long
    as that state lasts (frame_visible/frame_colour/
    frame_thickness in the result), disappearing otherwise.

    READY "bg" + keep_ready_bg_colour ON: panel stays in the
    READY colour until Eclipse leaves READY, at the user's
    background opacity. READY "bg" + keep OFF: normal background
    (static - pulse/flash removed in 1.1.10).
    ACTIVE "bg" + keep_active_bg_colour ON (default): solid
    panel in the ACTIVE background colour while active.
    ACTIVE and READY are mutually exclusive (display priority
    ACTIVE > READY), so their frames/panels never compete.
    frame_reserved_thickness is the layout reservation (max of
    the two frame thicknesses); a thinner frame is drawn centred
    in that reserved band.
    """
    normal_bg = _valid_colour(cfg.get("overlay_bg_colour"), "#101018")
    ready_bg = _valid_colour(cfg.get("eclipse_ready_colour"), "#FFD75E")
    active_bg = _valid_colour(cfg.get("eclipse_active_bg_colour"),
                              "#5B2A86")
    bg_opacity = clamp01(cfg.get("overlay_bg_opacity", 1.0))
    reserved = reserved_frame_thickness_px(cfg)
    hidden_frame = {"frame_visible": False,
                    "frame_colour": _valid_colour(
                        cfg.get("ready_frame_colour"), "#FFD75E"),
                    "frame_thickness": reserved,
                    "frame_reserved_thickness": reserved}

    def shown_frame(colour, thickness):
        return {"frame_visible": True, "frame_colour": colour,
                "frame_thickness": thickness,
                "frame_reserved_thickness": reserved}

    if eclipse_display == "active" and \
            eclipse_active_style(cfg) == "frame":
        return {"bg": normal_bg, "bg_opacity": bg_opacity,
                "ready_panel": False, "active_panel": False,
                "coloured_panel": False,
                **shown_frame(
                    _valid_colour(cfg.get("active_frame_colour"),
                                  "#D580FF"),
                    active_frame_thickness_px(cfg))}
    if eclipse_display == "active" and cfg.get(
            "keep_active_bg_colour", True):
        return {"bg": active_bg, "bg_opacity": bg_opacity,
                "ready_panel": False, "active_panel": True,
                "coloured_panel": True, **hidden_frame}
    if eclipse_display == "ready" and eclipse_ready_style(cfg) == "frame":
        return {"bg": normal_bg, "bg_opacity": bg_opacity,
                "ready_panel": False, "active_panel": False,
                "coloured_panel": False,
                **shown_frame(
                    _valid_colour(cfg.get("ready_frame_colour"),
                                  "#FFD75E"),
                    ready_frame_thickness_px(cfg))}
    if eclipse_display == "ready" and cfg.get(
            "keep_ready_bg_colour", True):
        return {"bg": ready_bg, "bg_opacity": bg_opacity,
                "ready_panel": True, "active_panel": False,
                "coloured_panel": True, **hidden_frame}
    return {"bg": normal_bg, "bg_opacity": bg_opacity,
            "ready_panel": False, "active_panel": False,
            "coloured_panel": False, **hidden_frame}


def colour_luminance(bg) -> float:
    """Perceived brightness 0..255 of a hex colour (0 if invalid)."""
    if not is_hex_colour(bg):
        return 0.0
    digits = bg[1:]
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    r, g, b = (int(digits[i:i + 2], 16) for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b


def contrast_text_colour(bg) -> str:
    """Black or white text, whichever reads better on `bg`."""
    if not is_hex_colour(bg):
        return "#ffffff"
    # Bright gold (#FFD75E) -> black text; deep purple -> white.
    return "#000000" if colour_luminance(bg) > 150 else "#ffffff"


def panel_text_colour(cfg: dict, eclipse_display=None):
    """Text colour override while a READY/ACTIVE panel shows, or None.

    Only when the panel is at least half-opaque (bg opacity >= 0.5):
    below that the text mostly floats over the game, so the user's
    chosen Shade/Eclipse colours stay in charge. At/above half:
    a bright panel (READY gold, or a light ACTIVE colour the user
    picked) flips text to black; a mid-brightness panel flips to
    white; a dark panel (default deep-purple ACTIVE) needs no flip
    - the existing light text colours already read well on it, so
    per-count Shade colours survive while Eclipse is active.
    """
    panel = overlay_panel_style(cfg, eclipse_display)
    if not panel.get("coloured_panel") or panel["bg_opacity"] < 0.5:
        return None
    luminance = colour_luminance(panel["bg"])
    if luminance > 150:
        return "#000000"
    if luminance < 80:
        return None
    return "#ffffff"


# Backwards-compatible alias (READY was the first coloured panel).
ready_panel_text_colour = panel_text_colour


# Colour keyed out as fully transparent on the Windows text window,
# so only the text pixels show and the smooth-alpha background
# window underneath provides the panel. Chosen near-black and
# unlikely to be a text colour; if a label colour ever equals it,
# that text would key out too.
TRANSPARENT_KEY_COLOUR = "#010203"


def compute_overlay_layout(shade_w, shade_h, skill_w, skill_h,
                           cfg: dict) -> dict:
    """Overlay canvas geometry from measured text sizes (pure).

    Two rows: SHADES line, Eclipse line under it, BOTH centred
    horizontally in the panel (shade_x == skill_x == centre_x ==
    width/2, text anchored "center"). Configured overlay_width
    (0 = auto) wins over the natural text width; centring follows
    whatever width results, so resizing/scale keeps text centred.

    Frame styles reserve the MAX READY/ACTIVE frame thickness
    on every side (panel inset inside the frame) whether or not
    a frame is currently visible, so the panel does not jump
    size when Eclipse changes state. Both styles "bg" reserves
    nothing. 1.1.10: padding widened (pad_x 14->18, pad_y 3->6
    at scale 1.0) and a configured overlay_width is the PANEL
    width - the frame band is added outside it instead of eating
    into it, so the background fits inside the frame properly
    (Stephane: frame was too small for the background).
    """
    try:
        scale = min(3.0, max(0.4, float(cfg.get("overlay_scale", 1.0))))
    except (TypeError, ValueError):
        scale = 1.0
    pad_x = max(10, int(18 * scale))
    pad_y = max(4, int(6 * scale))
    frame_t = reserved_frame_thickness_px(cfg)
    # 1.1.15: outer READY-flash band reserved OUTSIDE the frame.
    flash_t = ready_flash_thickness_px(cfg)
    inset = flash_t + frame_t
    natural_w = max(shade_w, skill_w) + 2 * pad_x + 2 * inset
    try:
        width = int(cfg.get("overlay_width", 0) or 0)
    except (TypeError, ValueError):
        width = 0
    width = width + 2 * inset if width > 0 else natural_w
    # Never narrower than the frame itself plus a sliver of panel.
    width = max(width, 2 * inset + 8)
    height = inset + pad_y + shade_h + skill_h + pad_y + inset
    centre_x = width / 2
    return {"width": int(width), "height": int(height),
            "pad_x": pad_x, "pad_y": pad_y,
            "centre_x": centre_x,
            "shade_x": centre_x, "skill_x": centre_x,
            "frame_thickness": frame_t,
            "flash_thickness": flash_t,
            "panel_x0": inset, "panel_y0": inset,
            "panel_x1": int(width) - inset,
            "panel_y1": int(height) - inset,
            "shade_y": inset + pad_y + shade_h // 2,
            "skill_y": inset + pad_y + shade_h + skill_h // 2}

def region_tuple(region: dict) -> tuple[int, int, int, int]:
    return int(region["x"]), int(region["y"]), int(region["w"]), int(region["h"])


# --------------------------------------------------------------------------
# Core detection (pure functions on numpy arrays - headless-testable)
# --------------------------------------------------------------------------

@dataclass
class Match:
    score: float
    x: int
    y: int
    w: int
    h: int


def template_best_match(image_bgr, template_bgr) -> Optional[Match]:
    """Best template match regardless of threshold (debug scores).

    None only when matching is impossible (missing/oversized
    template). UI auto-hide uses the raw score so --debug can
    show ui_template_score for UI-window template tuning."""
    import cv2

    if image_bgr is None or template_bgr is None:
        return None
    ih, iw = image_bgr.shape[:2]
    th, tw = template_bgr.shape[:2]
    if tw > iw or th > ih or tw == 0 or th == 0:
        return None
    # Grayscale (1.1.5): ~2.4x faster than colour on the buff bar
    # (measured 15.8ms -> 6.6ms synthetic 1017x164); template gray
    # is cached. Icon shape/luminance still discriminates.
    result = cv2.matchTemplate(_gray_image(image_bgr),
                               _gray_template(template_bgr),
                               cv2.TM_CCOEFF_NORMED)
    _min, max_val, _min_loc, max_loc = cv2.minMaxLoc(result)
    return Match(score=float(max_val), x=int(max_loc[0]),
                 y=int(max_loc[1]), w=int(tw), h=int(th))


def find_template(image_bgr, template_bgr, threshold: float) -> Optional[Match]:
    """Best template match in `image_bgr`, or None if below `threshold`.

    This is what makes the moving buff icon a non-issue: we search the whole
    buff-bar region every frame instead of watching one fixed spot.
    """
    match = template_best_match(image_bgr, template_bgr)
    if match is None or match.score < threshold:
        return None
    return match


def crop_relative(image_bgr, box: Match, offset: dict):
    """Crop `offset` (relative to matched icon top-left) out of the region."""
    x0 = max(0, box.x + int(offset["x"]))
    y0 = max(0, box.y + int(offset["y"]))
    x1 = min(image_bgr.shape[1], x0 + int(offset["w"]))
    y1 = min(image_bgr.shape[0], y0 + int(offset["h"]))
    if x1 <= x0 or y1 <= y0:
        return None
    return image_bgr[y0:y1, x0:x1]


OLD_NUMBER_OFFSET = {"x": 14, "y": 18, "w": 26, "h": 22}


def number_crop(image_bgr, match: Match, cfg: dict):
    """Crop the stack-number strip under the matched Shade icon.

    Uses number_offset_frac (fractions of template w/h) so it works at any
    template size. A legacy pixel number_offset is honoured only if the
    user actually changed it from the old (broken) default.
    """
    legacy = cfg.get("number_offset") or {}
    if legacy and {k: int(legacy.get(k, -1)) for k in "xywh"} != OLD_NUMBER_OFFSET:
        # Honour a legacy pixel offset ONLY if it can contain the full
        # digit: starts at/below the icon bottom and is at least half
        # the template tall. A stale {w:38,h:22}-style offset clipped
        # the digit's bottom half (2026-12-23) and is ignored.
        try:
            if (int(legacy["y"]) >= match.h
                    and int(legacy["h"]) >= round(0.50 * match.h)):
                return crop_relative(image_bgr, match, legacy)
        except (KeyError, TypeError, ValueError):
            pass
    frac = cfg.get("number_offset_frac") or DEFAULT_CONFIG["number_offset_frac"]
    # Enforced geometry, whatever config says: crop starts at/below the
    # icon bottom (digit strip is under the icon: measured frac
    # 1.17..1.36 at Stephane's scale) and is >=0.50 template-heights
    # tall, so the full digit + padding below always fits.
    offset = {"x": round(frac["x"] * match.w),
              "y": max(round(1.02 * match.h), round(frac["y"] * match.h)),
              "w": max(8, round(frac["w"] * match.w)),
              "h": max(round(0.55 * match.h), round(frac["h"] * match.h))}
    return crop_relative(image_bgr, match, offset)


def number_crop_truncated(crop_bgr) -> bool:
    """True if bright digit pixels touch the crop's bottom edge.

    Stephane's debug crop (2026-12-23) showed the top half of "5"
    with bright pixels in the very last row - the digit continues
    below the crop. A fully captured digit has black padding below
    it, so bright pixels (>=150) in the bottom 2 rows, away from the
    side edges, mean truncation: buff-region too short / crop clipped.
    """
    import cv2
    import numpy as np

    if crop_bgr is None or crop_bgr.size == 0 or crop_bgr.shape[0] < 4:
        return False
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    centre = gray[-2:, max(0, w // 5):max(w // 5 + 1, w - w // 5)]
    return bool((centre > 150).sum() >= 2)


def isolate_number_crop(crop_bgr, max_shades=7):
    """Trim the number strip to the digit(s) themselves.

    The raw crop is ~54px wide for a ~8px digit, so neighbouring buff
    edges / frame lines at the sides confuse OCR (Stephane 2026-12-23:
    1->7, 2->3, 3->2, 4->1, 5->4). Keep only bright connected components
    that look like digits (tall enough, not frame-wide) near the centre;
    a 2-digit count keeps both components. Falls back to the centre
    46% of the width when no component qualifies.
    """
    import cv2
    import numpy as np

    if crop_bgr is None or crop_bgr.size == 0:
        return None
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    _t, bw = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)
    h, w = bw.shape
    n, _labels, stats, centroids = cv2.connectedComponentsWithStats(bw, 8)
    comps = []
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        cx = centroids[i][0]
        if ch < max(5, min(12, h * 0.35)) or cw > w * 0.45 or area < 4:
            continue  # too short / frame line / speck
        if not (w * 0.18 <= cx <= w * 0.82):
            continue  # neighbouring buff edge, not the centred number
        comps.append((x, y, cw, ch))
    if comps:
        # Keep components at least half the tallest height (digits share
        # a height; stray marks usually don't).
        tallest = max(c[3] for c in comps)
        comps = [c for c in comps if c[3] >= tallest * 0.55]
        if max_shades is not None and int(max_shades) < 10 and len(comps) > 1:
            # Single-digit count: the real digit is centred under the
            # Shade icon; anything else is a neighbouring buff's number
            # or frame artefact. Keep only the centremost component.
            comps = [min(comps, key=lambda c: abs(c[0] + c[2] / 2 - w / 2))]
        x0 = min(c[0] for c in comps); x1 = max(c[0] + c[2] for c in comps)
        y0 = min(c[1] for c in comps); y1 = max(c[1] + c[3] for c in comps)
        pad = 2
        return crop_bgr[max(0, y0 - pad):min(h, y1 + pad),
                        max(0, x0 - pad):min(w, x1 + pad)]
    cx0 = int(w * 0.27); cx1 = int(w * 0.73)  # centre 46%
    return crop_bgr[:, cx0:cx1]


def _ocr_variant_image(isolated_bgr, threshold, upscale, pad, invert=True,
                       close=False):
    import cv2
    import numpy as np

    gray = cv2.cvtColor(isolated_bgr, cv2.COLOR_BGR2GRAY)
    if threshold is None:
        img = gray
    else:
        _t, img = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)
    if close:
        img = cv2.morphologyEx(img, cv2.MORPH_CLOSE,
                               np.ones((2, 2), np.uint8))
    big = cv2.resize(img, None, fx=upscale, fy=upscale,
                     interpolation=cv2.INTER_CUBIC)
    if threshold is not None:
        _t, big = cv2.threshold(big, 127, 255, cv2.THRESH_BINARY)
    if invert:
        big = cv2.bitwise_not(big)
    border = 255 if invert else 0
    return cv2.copyMakeBorder(big, pad, pad, pad, pad,
                              cv2.BORDER_CONSTANT, value=border)


def ocr_variants(isolated_bgr):
    """(name, image, psm) ensemble. Varied threshold/upscale/padding/psm
    so a digit shape that fools one variant (1->7 etc.) is outvoted."""
    specs = []
    for thr in (70, 110, 160):
        for up in (4, 8):
            specs.append((f"thr{thr}x{up}", thr, up, 20, True, False, 8))
    specs += [
        ("thr110x6psm10", 110, 6, 20, True, False, 10),
        ("thr110x6psm13", 110, 6, 12, True, False, 13),
        ("thr110x6psm7", 110, 6, 20, True, False, 7),
        ("grayx6psm8", None, 6, 20, True, False, 8),
        ("thr110x6close", 110, 6, 20, True, True, 8),
        ("thr90x6wob", 90, 6, 20, False, False, 8),  # white-on-black
    ]
    return [(name, _ocr_variant_image(isolated_bgr, thr, up, pad, inv, cl),
             psm)
            for name, thr, up, pad, inv, cl, psm in specs]


def preprocess_for_ocr(crop_bgr, max_shades=7):
    """Single representative preprocessing (debug image / compatibility):
    isolate digits, threshold, upscale, black-on-white with border."""
    isolated = isolate_number_crop(crop_bgr, max_shades)
    if isolated is None or isolated.size == 0:
        return None
    import cv2
    import numpy as np
    gray = cv2.cvtColor(isolated, cv2.COLOR_BGR2GRAY)
    if not (gray > 90).any():
        return None
    return _ocr_variant_image(isolated, 110, 6, 16, True, False)


def _plausible_shades(value, max_shades) -> bool:
    """True if `value` could be a real Shade count (0..max_shades)."""
    if value is None:
        return False
    try:
        value = int(value)
    except (TypeError, ValueError):
        return False
    if max_shades is None:
        return value >= 0
    return 0 <= value <= int(max_shades)


def _vote_ocr_results(results, max_shades=7):
    """Majority vote over [(name, value_or_None, confidence)].

    Implausible values (> max_shades, e.g. OCR reading "41" for a real
    "1" when max is 7) are discarded BEFORE voting - confidence
    weighting previously let 41@73 beat 1@44. Multi-digit reads are
    also penalised when max_shades is single-digit (they are filtered
    anyway in that case, this covers larger caps). Weighted by clamped
    confidence; ties break toward the value seen first. Returns
    (winner_or_None, {value: weight}) for plausible values only."""
    weights: dict = {}
    order: list = []
    for _name, value, conf in results:
        if not _plausible_shades(value, max_shades):
            continue
        value = int(value)
        w = 1.0 + max(0.0, min(float(conf or 0), 100.0)) / 100.0
        if max_shades is not None and len(str(value)) > len(str(int(max_shades))):
            w *= 0.25  # multi-digit read vs single-digit cap: distrust
        if value not in weights:
            order.append(value)
        weights[value] = weights.get(value, 0.0) + w
    if not weights:
        return None, {}
    winner = max(order, key=lambda v: weights[v])
    return winner, weights


_OCR_CACHE: dict = {}


TESSERACT_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
)


def find_tesseract(tesseract_cmd: str = "") -> str:
    """Locate Tesseract: config path, PATH, then standard Windows
    install locations (UB-Mannheim installer doesn't add PATH)."""
    if tesseract_cmd and Path(tesseract_cmd).exists():
        return tesseract_cmd
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in TESSERACT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    return tesseract_cmd or ""


def ocr_digits_debug(crop_bgr, tesseract_cmd: str = "", max_shades=7):
    """(value or None, debug_text) - ensemble OCR with majority vote.

    Results are cached on the isolated crop's pixels: the number strip
    is pixel-identical frame to frame while the count is unchanged, so
    the 12-variant ensemble only actually runs when the count changes.
    """
    try:
        import pytesseract
    except ImportError:
        return None, "<pytesseract not installed>"
    resolved = find_tesseract(tesseract_cmd)
    if resolved:
        pytesseract.pytesseract.tesseract_cmd = resolved
    isolated = isolate_number_crop(crop_bgr, max_shades)
    if isolated is None or isolated.size == 0:
        return None, "<no number crop>"
    import cv2
    gray = cv2.cvtColor(isolated, cv2.COLOR_BGR2GRAY)
    if not (gray > 90).any():
        return None, "<no bright digit pixels in crop>"
    cache_key = (isolated.shape, hash(isolated.tobytes()), max_shades)
    if cache_key in _OCR_CACHE:
        value, raw = _OCR_CACHE[cache_key]
        return value, raw + " (cached)"
    results, raws = [], []
    for name, image, psm in ocr_variants(isolated):
        try:
            data = pytesseract.image_to_data(
                image,
                config=f"--psm {psm} -c tessedit_char_whitelist=0123456789",
                output_type=pytesseract.Output.DICT)
        except Exception as exc:
            return None, f"<tesseract error: {exc}>"
        best_value, best_conf = None, -1.0
        for text, conf in zip(data.get("text", []), data.get("conf", [])):
            digits = "".join(ch for ch in str(text) if ch.isdigit())
            try:
                conf_f = float(conf)
            except (TypeError, ValueError):
                conf_f = -1.0
            if digits and len(digits) <= 3 and conf_f > best_conf:
                best_value, best_conf = int(digits), conf_f
        results.append((name, best_value, best_conf))
        raws.append(f"{name}={best_value}@{best_conf:.0f}")
    winner, weights = _vote_ocr_results(results, max_shades)
    vote = ",".join(f"{v}:{weights[v]:.1f}" for v in sorted(weights))
    filtered = sorted({int(v) for _n, v, _c in results
                       if v is not None
                       and not _plausible_shades(v, max_shades)})
    raw = f"vote[{vote}]"
    if filtered:
        raw += f" filtered>{max_shades}{filtered}"
    raw += f" winner={winner} " + " ".join(raws)
    if len(_OCR_CACHE) > 64:
        _OCR_CACHE.clear()
    _OCR_CACHE[cache_key] = (winner, raw)
    return winner, raw


def ocr_digits(crop_bgr, tesseract_cmd: str = "",
               max_shades=7) -> Optional[int]:
    """Read an integer with Tesseract. Returns None if unavailable/no digits."""
    return ocr_digits_debug(crop_bgr, tesseract_cmd, max_shades)[0]


def _binarise(image_bgr):
    import cv2
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    _t, bw = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)
    return cv2.cvtColor(bw, cv2.COLOR_GRAY2BGR)


def digit_templates_present(digits_dir: Path) -> list:
    if not digits_dir.is_dir():
        return []
    return [d for d in "0123456789" if (digits_dir / f"{d}.png").exists()]


def expected_digit_templates(max_shades=7) -> list:
    """Digit templates a Shade count can need: 1..max_shades.

    0 Shades = icon absent and no zero is displayed, so there is
    deliberately no digit-0 template/calibration (1.1.13). Bundled
    defaults only ship 1-6, so 7 auto-learns (1.1.12).
    """
    try:
        top = int(max_shades)
    except (TypeError, ValueError):
        top = 7
    return [str(d) for d in range(1, max(0, min(9, top)) + 1)]


def missing_digit_templates(digits_dir: Path, max_shades=7) -> list:
    present = set(digit_templates_present(digits_dir))
    return [d for d in expected_digit_templates(max_shades)
            if d not in present]


def digit_template_status(digits_dir: Path, max_shades=7) -> dict:
    _expected = expected_digit_templates(max_shades)
    present = [d for d in digit_templates_present(digits_dir)
               if d in _expected]
    missing = missing_digit_templates(digits_dir, max_shades)
    missing_needed = list(missing)
    return {"present": present, "missing": missing,
            "missing_needed": missing_needed,
            "label": (f"Calibrated: {' '.join(present) or 'none'}"
                      f"  |  Missing: {' '.join(missing) or 'none'}")}


def _trim_bright(image_bgr):
    """Crop to bright-pixel bbox (digit shape), or None if no bright px."""
    import cv2
    import numpy as np

    if image_bgr is None or image_bgr.size == 0:
        return None
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    ys, xs = np.where(gray > 90)
    if len(xs) == 0:
        return None
    return image_bgr[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def _normalise_digit_soft(image_bgr, w: int = 20, h: int = 28):
    """Soft (grayscale 0..1) digit on a common canvas, aspect preserved.

    Calibrated templates are auto-trimmed (+1px) at calibration time
    while the runtime candidate comes from the number strip, so raw
    sizes/padding differ. Trimming both to the bright bbox removes
    scale/padding. Aspect ratio is PRESERVED (height normalised,
    width scaled proportionally, centred): the old version stretched
    every digit to the full 20x28 canvas, so a narrow "1" became as
    wide as a "3" and all scores compressed into 0.57-0.79, swapping
    2<->3 in-game (real 2: 2:0.77 3:0.79; real 3: 2:0.79 3:0.75).
    Soft grayscale keeps anti-aliased edge pixels, which carry much
    of the shape at ~8x12px.
    """
    import cv2
    import numpy as np

    trimmed = _trim_bright(image_bgr)
    if trimmed is None:
        return None
    gray = cv2.cvtColor(trimmed, cv2.COLOR_BGR2GRAY).astype(np.float32)
    soft = np.clip((gray - 30.0) / 180.0, 0.0, 1.0)
    th, tw = soft.shape
    nw = max(1, min(w, int(round(tw * h / max(1, th)))))
    resized = cv2.resize(soft, (nw, h), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((h, w), dtype=np.float32)
    x0 = (w - nw) // 2
    canvas[:, x0:x0 + nw] = resized
    return canvas


def _normalise_digit(image_bgr, w: int = 20, h: int = 28):
    """Binarised aspect-preserved digit (see _normalise_digit_soft)."""
    soft = _normalise_digit_soft(image_bgr, w, h)
    return None if soft is None else soft > 0.5


def _digit_shape_score(template_bgr, candidate_bgr) -> float:
    """0..1 shape similarity, discriminative at tiny digit sizes.

    Mix of strict Dice (no dilation forgiveness on the main term),
    a small dilation-tolerant term for 1px shifts, ink-weighted
    grayscale difference, and row/column projection-profile
    difference. 2 vs 3 differ exactly in the left-side pixels
    (2: diagonal to lower-left + flat base; 3: right-side bumps,
    left notch) - strict/weighted terms punish those mismatches
    instead of dilating them away, so margins widen.
    """
    import cv2
    import numpy as np

    a = _normalise_digit_soft(template_bgr)
    b = _normalise_digit_soft(candidate_bgr)
    if a is None or b is None or not a.any() or not b.any():
        return 0.0
    ab, bb = a > 0.5, b > 0.5
    if not ab.any() or not bb.any():
        return 0.0
    dice = 2.0 * (ab & bb).sum() / (ab.sum() + bb.sum())
    kernel = np.ones((3, 3), np.uint8)
    a_dil = cv2.dilate(ab.astype(np.uint8), kernel) > 0
    b_dil = cv2.dilate(bb.astype(np.uint8), kernel) > 0
    tol = 0.5 * ((ab & b_dil).sum() / ab.sum()
                 + (bb & a_dil).sum() / bb.sum())
    weight = np.maximum(a, b) + 0.05
    wgray = 1.0 - float((weight * np.abs(a - b)).sum() / weight.sum())
    prof_a = np.concatenate([a.mean(axis=1), a.mean(axis=0)])
    prof_b = np.concatenate([b.mean(axis=1), b.mean(axis=0)])
    proj = max(0.0, 1.0 - 2.0 * float(np.abs(prof_a - prof_b).mean()))
    return float(0.35 * dice + 0.15 * tol + 0.35 * wgray + 0.15 * proj)


def _strict_digit_scores(candidate_bgr, templates: dict) -> dict:
    """Pairwise discriminator for close calls (e.g. 2 vs 3).

    Compares the candidate against each finalist template ONLY where
    the finalists differ from each other (weight = |A-B| plus a small
    ink base), at aspect-preserved soft-grayscale resolution with no
    dilation. Pixels both templates share cannot separate them, so
    they are (nearly) ignored; the discriminative zones decide.
    Returns {digit: score 0..1}.
    """
    import numpy as np

    cand = _normalise_digit_soft(candidate_bgr)
    if cand is None:
        return {}
    soft = {d: _normalise_digit_soft(t) for d, t in templates.items()}
    soft = {d: v for d, v in soft.items() if v is not None}
    if len(soft) < 2:
        return {}
    vals = list(soft.values())
    weight = np.abs(vals[0] - vals[1])
    for v in vals[2:]:
        weight = np.maximum(weight, np.abs(vals[0] - v))
    weight = weight + 0.15 * np.maximum.reduce(vals) + 0.01
    scores = {}
    for d, tmpl in soft.items():
        diff = float((weight * np.abs(cand - tmpl)).sum() / weight.sum())
        prof_c = np.concatenate([cand.mean(axis=1), cand.mean(axis=0)])
        prof_t = np.concatenate([tmpl.mean(axis=1), tmpl.mean(axis=0)])
        proj = float(np.abs(prof_c - prof_t).mean())
        scores[d] = float(1.0 - 0.8 * diff - 0.4 * proj)
    return scores


def _candidate_digit_crops(crop_bgr):
    """Digit component crops in the number strip, left to right.

    Bright connected components near the centre, tall enough to be a
    digit, not frame-wide. Falls back to the isolated crop as a
    single candidate when no component qualifies.
    """
    import cv2

    if crop_bgr is None or crop_bgr.size == 0:
        return []
    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    _t, bw = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)
    h, w = bw.shape
    n, _labels, stats, centroids = cv2.connectedComponentsWithStats(bw, 8)
    comps = []
    for i in range(1, n):
        x, y, cw, ch, area = stats[i]
        cx = centroids[i][0]
        if ch < max(5, min(12, h * 0.35)) or cw > w * 0.45 or area < 4:
            continue
        if not (w * 0.20 <= cx <= w * 0.80):
            continue
        comps.append((x, y, cw, ch))
    if comps:
        tallest = max(c[3] for c in comps)
        comps = [c for c in comps if c[3] >= tallest * 0.55]
        comps.sort()
        # Merge overlapping/adjacent fragments of one digit (e.g. the
        # dot/stem split), keep genuinely separate digits apart.
        merged = []
        for comp in comps:
            if merged and comp[0] < merged[-1][0] + merged[-1][2] * 0.5:
                x0 = merged[-1][0]
                y0 = min(merged[-1][1], comp[1])
                x1 = max(merged[-1][0] + merged[-1][2], comp[0] + comp[2])
                y1 = max(merged[-1][1] + merged[-1][3], comp[1] + comp[3])
                merged[-1] = (x0, y0, x1 - x0, y1 - y0)
            else:
                merged.append(comp)
        return [(x, crop_bgr[y:y + ch, x:x + cw]) for x, y, cw, ch in merged]
    isolated = isolate_number_crop(crop_bgr)
    return [(0, isolated)] if isolated is not None and isolated.size else []


def _accept_template_scores(scores: dict, threshold: float = 0.35,
                            max_shades=7):
    """(digit_or_None, best_digit, best_score, margin, reason).

    Accept the best-scoring calibrated digit if it clears the floor
    AND beats the runner-up. Digits that cannot be a count on their
    own when max_shades is single-digit (8/9 with max 7) are excluded
    from candidacy. Stephane's real case: {1:0.46, 4:0.44, ...} at
    real 1 Shade -> accepts 1 (old 0.80 floor rejected everything).
    """
    candidates = {d: s for d, s in scores.items()
                  if max_shades is None or int(max_shades) >= 10
                  or int(d) <= int(max_shades)}
    if not candidates:
        return None, None, 0.0, 0.0, "no-plausible-template"
    ranked = sorted(candidates.items(), key=lambda kv: kv[1], reverse=True)
    best_digit, best_score = ranked[0]
    runner = ranked[1][1] if len(ranked) > 1 else 0.0
    margin = best_score - runner
    if best_score < threshold:
        return None, best_digit, best_score, margin, "below-floor"
    if margin <= 0:
        return None, best_digit, best_score, margin, "tie"
    return best_digit, best_digit, best_score, margin, "accepted"


_digit_template_cache = {}


def load_digit_templates(digits_dir: Path, present=None) -> dict:
    """Calibrated digit templates, cached by file mtimes (1.1.5:
    previously re-read from disk on EVERY tick)."""
    import cv2
    if present is None:
        present = digit_templates_present(digits_dir)
    stamp = []
    for d in present:
        try:
            stamp.append((d, (digits_dir / f"{d}.png").stat().st_mtime))
        except OSError:
            stamp.append((d, None))
    key = str(digits_dir)
    hit = _digit_template_cache.get(key)
    if hit is not None and hit[0] == tuple(stamp):
        return hit[1]
    templates = {}
    for d in present:
        tmpl = cv2.imread(str(digits_dir / f"{d}.png"),
                          cv2.IMREAD_COLOR)
        if tmpl is not None:
            templates[d] = tmpl
    _digit_template_cache[key] = (tuple(stamp), templates)
    return templates


def _digit_template_read(crop_bgr, digits_dir: Path,
                         threshold: float = 0.35, max_shades=7):
    """(value_or_None, debug_text, best_value_or_None).

    Scale-normalised shape matching of each digit component against
    calibrated templates. `best_value` is the best-scoring plausible
    reading even if not accepted (fallback if OCR is also rejected).
    """
    import cv2

    if crop_bgr is None:
        return None, "", None
    present = digit_templates_present(digits_dir)
    if not present:
        return None, "", None
    templates = load_digit_templates(digits_dir, present)
    if not templates:
        return None, "", None
    candidates = _candidate_digit_crops(crop_bgr)
    if not candidates:
        return None, "templates[no-candidate]", None
    # A multi-digit reading cannot be plausible if max is single-digit;
    # in that case only the centremost component is the real digit
    # (extra components are frame/neighbour artefacts).
    if max_shades is not None and int(max_shades) < 10 and len(candidates) > 1:
        centre = crop_bgr.shape[1] / 2.0
        candidates = [min(candidates,
                          key=lambda xc: abs(xc[0] + xc[1].shape[1] / 2 - centre))]
    digits, best_digits, debug_parts = [], [], []
    size_text = " ".join(
        f"{d}:{templates[d].shape[1]}x{templates[d].shape[0]}"
        for d in sorted(templates))
    all_accepted = True
    for _x, cand in candidates:
        scores = {d: _digit_shape_score(t, cand)
                  for d, t in templates.items()}
        score_text = " ".join(f"{d}:{scores[d]:.2f}" for d in sorted(scores))
        accepted, best, best_score, margin, reason = \
            _accept_template_scores(scores, threshold, max_shades)
        strict_text = ""
        # Close call (2<->3 swapped at margins 0.01-0.02 in-game):
        # re-decide between the top two finalists with the strict
        # discriminative-zone comparison, no dilation forgiveness.
        plausible = {d: v for d, v in scores.items()
                     if max_shades is None or int(max_shades) >= 10
                     or int(d) <= int(max_shades)}
        if (accepted is not None and margin < 0.05
                and len(plausible) >= 2):
            ranked = sorted(plausible.items(), key=lambda kv: kv[1],
                            reverse=True)
            finalists = {d: templates[d] for d, _v in ranked[:2]}
            strict = _strict_digit_scores(cand, finalists)
            if len(strict) == 2:
                s_ranked = sorted(strict.items(), key=lambda kv: kv[1],
                                  reverse=True)
                s_best, s_score = s_ranked[0]
                s_margin = s_score - s_ranked[1][1]
                strict_text = (
                    " strict[" + " ".join(
                        f"{d}:{strict[d]:.2f}" for d in sorted(strict))
                    + f"]->{s_best}")
                if s_margin > 0.01:
                    accepted = best = s_best
                    margin = s_margin
                    reason = "accepted-strict"
        debug_parts.append(
            f"templates[{score_text}] best={best} margin={margin:.2f} "
            f"{reason}{strict_text}")
        if best is not None:
            best_digits.append(best)
        if accepted is None:
            all_accepted = False
        else:
            digits.append(accepted)
    debug = " ".join(debug_parts) + f" sizes[{size_text}]"
    best_value = int("".join(best_digits)) if best_digits else None
    if not _plausible_shades(best_value, max_shades):
        best_value = None
    if all_accepted and digits:
        value = int("".join(digits))
        if _plausible_shades(value, max_shades):
            return value, debug, best_value
        return None, debug + f" rejected>{max_shades}", best_value
    return None, debug, best_value


def digit_template_digits_debug(crop_bgr, digits_dir: Path,
                                threshold: float = 0.35, max_shades=7):
    """(value or None, debug_text) matching calibrated digit templates."""
    value, debug, _best = _digit_template_read(
        crop_bgr, digits_dir, threshold, max_shades)
    return value, debug


def digit_template_digits(crop_bgr, digits_dir: Path,
                          threshold: float = 0.35,
                          max_shades=7) -> Optional[int]:
    """Match user-calibrated digit crops (digits/1.png ... 7.png)."""
    return digit_template_digits_debug(
        crop_bgr, digits_dir, threshold, max_shades)[0]


def _looks_like_digit_seven(crop_bgr) -> bool:
    """Shape sanity for auto-learning 7 (1.1.12).

    A game-font 7 is a wide top bar with a diagonal down-left and
    essentially no bottom bar. That rejects the two dangerous OCR
    confusions: 1 (narrow, ink all the way down the stem) and 2
    (heavy bottom bar). Conservative: failing only delays learning.
    """
    import cv2
    import numpy as np

    trimmed = _trim_bright(crop_bgr)
    if trimmed is None:
        return False
    gray = cv2.cvtColor(trimmed, cv2.COLOR_BGR2GRAY)
    ink = gray > 90
    h, w = ink.shape
    if h < 6 or w < 4 or not ink.any():
        return False
    if not (0.35 <= w / h <= 1.05):
        return False
    total = float(ink.sum())
    top = ink[:max(1, int(round(h * 0.25)))]
    bottom = ink[int(h * 0.8):]
    # Top bar: a good share of the ink, spanning most of the width.
    if top.sum() / total < 0.22:
        return False
    top_cols = np.where(top.any(axis=0))[0]
    if len(top_cols) == 0 or (top_cols.max() - top_cols.min() + 1) < 0.7 * w:
        return False
    # No bottom bar (2/3/5/6/8/9/0 all have one; 7 does not).
    if bottom.sum() / total > 0.18:
        return False
    return True


class DigitAutoLearner:
    """Auto-learn a missing digit template from OCR (1.1.12).

    Stephane cannot pause the game at 7 Shades to calibrate by hand,
    so while a needed digit template is missing, consistent OCR
    reads of that digit are collected: 3 reads within 15s whose
    digit crops are mutually similar (>=0.80 shape score), with the
    7-shape sanity check for digit 7. The medoid crop is then saved
    as digits/<digit>.png. Never overwrites an existing template.
    """

    def __init__(self, required: int = 3, window_seconds: float = 15.0,
                 similarity: float = 0.80):
        self.required = max(2, int(required))
        self.window = float(window_seconds)
        self.similarity = float(similarity)
        self._pending: dict = {}   # digit str -> [(time, crop)]

    def pending_count(self, digit) -> int:
        return len(self._pending.get(str(digit), []))

    def observe(self, digit, crop_bgr, digits_dir: Path, now=None,
                ocr_value=None, best_template=None):
        """(saved_path_or_None, status_text) for one OCR read."""
        import time as _time

        digit = str(digit)
        if ocr_value is None or int(ocr_value) != int(digit):
            return None, "auto-learn: OCR did not read the digit"
        target = Path(digits_dir) / f"{digit}.png"
        if target.exists():
            self._pending.pop(digit, None)
            return None, f"auto-learn: digit {digit} already calibrated"
        if crop_bgr is None or getattr(crop_bgr, "size", 0) == 0:
            return None, "auto-learn: no crop"
        # Reduce a number strip to its centremost digit component.
        cand = crop_bgr
        if crop_bgr.shape[1] > crop_bgr.shape[0] * 1.6:
            comps = _candidate_digit_crops(crop_bgr)
            if comps:
                centre = crop_bgr.shape[1] / 2.0
                cand = min(comps, key=lambda xc: abs(
                    xc[0] + xc[1].shape[1] / 2 - centre))[1]
        trimmed = _trim_bright(cand)
        if trimmed is None or trimmed.shape[0] < 6 or trimmed.shape[1] < 3:
            return None, "auto-learn: crop too small/empty"
        if digit == "7" and not _looks_like_digit_seven(cand):
            self._pending.pop(digit, None)
            return None, ("auto-learn: crop does not look like 7 "
                          "(shape check), not learning")
        now = _time.monotonic() if now is None else float(now)
        cluster = [(t, c) for t, c in self._pending.get(digit, [])
                   if now - t <= self.window]
        # Keep only crops similar to this one; a dissimilar crop
        # starts a fresh cluster (different digit/artefact).
        cluster = [(t, c) for t, c in cluster
                   if _digit_shape_score(c, cand) >= self.similarity]
        cluster.append((now, cand.copy()))
        self._pending[digit] = cluster
        if len(cluster) < self.required:
            return None, (f"auto-learn digit {digit}: "
                          f"{len(cluster)}/{self.required} consistent "
                          f"OCR reads")
        # Medoid: crop most similar to the others, saved trimmed
        # with 1px black padding like manual calibration.
        crops = [c for _t, c in cluster]
        medoid = max(crops, key=lambda c: sum(
            _digit_shape_score(c, o) for o in crops))
        import cv2
        import numpy as np

        img = _trim_bright(medoid)
        img = cv2.copyMakeBorder(img, 1, 1, 1, 1,
                                 cv2.BORDER_CONSTANT, value=(0, 0, 0))
        Path(digits_dir).mkdir(parents=True, exist_ok=True)
        if target.exists():      # raced with manual calibration
            self._pending.pop(digit, None)
            return None, f"auto-learn: digit {digit} already calibrated"
        tmp = Path(digits_dir) / f".{digit}.autolearn.tmp.png"
        if not cv2.imwrite(str(tmp), img):
            return None, f"auto-learn: could not write {tmp}"
        tmp.replace(target)
        _digit_template_cache.pop(str(digits_dir), None)
        self._pending.pop(digit, None)
        return target, (f"AUTO-LEARNED digit {digit} template from "
                        f"{len(cluster)} consistent OCR reads -> "
                        f"{target} (no manual calibration needed)")


_DIGIT_AUTO_LEARNER = DigitAutoLearner()


class ShadeSmoother:
    """Require N consecutive identical reads before changing the display.

    Kills one-frame OCR flicker (e.g. a single 7 among 1s). At
    20 fps with N=2 a real change shows after ~50-100ms. Absent
    (0) and the
    first read display immediately; absent also resets state.
    """

    def __init__(self, enabled: bool = True, confirm_reads: int = 2):
        self.enabled = enabled
        self.confirm = max(1, int(confirm_reads))
        self.displayed: Optional[int] = None
        self._pending: Optional[int] = None
        self._pending_n = 0

    def update(self, count: Optional[int]) -> Optional[int]:
        if not self.enabled or count is None or count == 0:
            self.displayed = count
            self._pending, self._pending_n = None, 0
            return count
        if self.displayed in (None, 0) or count == self.displayed:
            self.displayed = count
            self._pending, self._pending_n = None, 0
            return count
        if count == self._pending:
            self._pending_n += 1
        else:
            self._pending, self._pending_n = count, 1
        if self._pending_n >= self.confirm:
            self.displayed = count
            self._pending, self._pending_n = None, 0
        return self.displayed


@dataclass
class ShadeReading:
    count: Optional[int]
    match: Optional[Match] = None
    number_crop: object = None        # numpy array or None
    ocr_raw: str = ""
    source: str = ""                   # ocr / digit-templates / assume-one / absent
    truncated: bool = False            # digit clipped at crop bottom


def read_shade_detailed(buff_region_bgr, shade_template_bgr, cfg: dict,
                        ocr_fn: Optional[Callable] = None) -> ShadeReading:
    match = find_template(buff_region_bgr, shade_template_bgr,
                          float(cfg["match_threshold"]))
    if match is None:
        return ShadeReading(count=0, source="absent")
    crop = number_crop(buff_region_bgr, match, cfg)
    truncated = number_crop_truncated(crop)
    number, raw, source = None, "", ""
    if truncated:
        raw = ("WARNING shade number crop truncated (digit touches crop "
               "bottom) - buff-region too short, recalibrate buff-region "
               "taller (~30px below the buff icons)")
    max_shades = cfg.get("max_shades", 7)
    best_template = None
    if crop is not None:
        # Calibrated digit templates are the reliable path - prefer
        # them over OCR when present. Implausible results (>max_shades,
        # e.g. OCR "41" for real "1" with max 7) are never accepted.
        digits_dir = BASE_DIR / cfg["digits_dir"]
        missing_needed = missing_digit_templates(digits_dir, max_shades)
        if missing_needed:
            raw = (raw + " " if raw else "") + (
                f"WARNING missing digit templates "
                f"{','.join(missing_needed)} - a real "
                f"{'/'.join(missing_needed)} may read as another digit "
                f"(7 as 2); calibrate digit "
                f"{missing_needed[0]} (Settings > Calibration)")
        if digit_templates_present(digits_dir):
            number, raw_t, best_template = _digit_template_read(
                crop, digits_dir,
                float(cfg.get("digit_template_threshold", 0.35)),
                max_shades)
            raw = (raw + " " if raw else "") + raw_t
            if number is not None and not missing_needed:
                source = "digit-templates"
                raw += f" accepted={number} via digit-templates"
            elif number is not None:
                # 1.1.11 OCR sanity: template set incomplete, so an
                # accepted template may be a force-match (7->2). Hold
                # as fallback, let OCR arbitrate; OCR wins on
                # disagreement, template kept if OCR unreadable.
                best_template = number
                number = None
                raw += (f" template={best_template} held pending OCR "
                        f"(missing {','.join(missing_needed)})")
        if number is None and ocr_fn is not None:
            candidate = ocr_fn(crop)
            if _plausible_shades(candidate, max_shades):
                number, source = int(candidate), "ocr_fn"
            elif candidate is not None:
                raw = (raw + " " if raw else "") + \
                    f"ocr_fn={candidate} rejected>{max_shades}"
        if number is None:
            ocr_number, ocr_raw = ocr_digits_debug(
                crop, cfg.get("tesseract_cmd", ""), max_shades)
            raw = (raw + " " if raw else "") + ocr_raw
            if _plausible_shades(ocr_number, max_shades):
                number, source = int(ocr_number), "ocr"
                raw += f" accepted={number} via ocr"
                if missing_needed and best_template is not None \
                        and int(best_template) != number:
                    raw += (f" (OCR overrode template "
                            f"{best_template}; missing digit "
                            f"{','.join(missing_needed)})")
        if (number is not None and source in ("ocr", "ocr_fn")
                and str(number) in missing_needed
                and not truncated):
            # 1.1.12 auto-learn: Stephane cannot pause at 7 Shades
            # to calibrate, so 3 consistent OCR reads of a missing
            # digit save its template automatically (guarded by
            # crop similarity + the 7-shape check; never overwrites).
            _saved, _learn = _DIGIT_AUTO_LEARNER.observe(
                number, crop, digits_dir, ocr_value=number,
                best_template=best_template)
            raw = (raw + " " if raw else "") + _learn
            if _saved is not None:
                print(f"[info] {_learn}")
                source = "ocr+auto-learned"
        if number is None and _plausible_shades(best_template, max_shades):
            # OCR also rejected/unreadable: best template shape wins
            # over assume-one.
            number, source = int(best_template), "digit-templates-best"
            raw += f" accepted={number} via best-template"
    if number is None and cfg.get("assume_one_if_no_number", True):
        return ShadeReading(1, match, crop,
                            (raw + " " if raw else "") + "accepted=1 via assume-one",
                            "assume-one", truncated)
    return ShadeReading(number, match, crop, raw, source, truncated)


def read_shade_count(buff_region_bgr, shade_template_bgr, cfg: dict,
                     ocr_fn: Optional[Callable] = None) -> Optional[int]:
    """Number of active Shades. 0 = icon absent. None = icon present but the
    stack number couldn't be read (and assume_one_if_no_number is off)."""
    return read_shade_detailed(buff_region_bgr, shade_template_bgr, cfg,
                               ocr_fn).count


def eclipse_state(skill_region_bgr, ready_template_bgr, cooldown_template_bgr,
                  threshold: float) -> str:
    """'ready', 'cooldown', or 'unknown' from icon template matching.

    With both templates calibrated, whichever matches better wins - that
    handles the greyed-out / sweep state. With only the ready template,
    a match means ready and no match means not-ready (reported 'cooldown').
    With neither, 'unknown' and the hotkey timer takes over.
    """
    ready = (find_template(skill_region_bgr, ready_template_bgr, threshold)
             if ready_template_bgr is not None else None)
    cooling = (find_template(skill_region_bgr, cooldown_template_bgr, threshold)
               if cooldown_template_bgr is not None else None)
    if ready is not None and cooling is not None:
        return "ready" if ready.score >= cooling.score else "cooldown"
    if ready is not None:
        return "ready"
    if cooling is not None:
        return "cooldown"
    if ready_template_bgr is not None:
        return "cooldown"  # ready icon calibrated but not on screen
    return "unknown"


@dataclass
class EclipseColour:
    state: str                 # 'ready' | 'charging' (never 'active')
    glory_pct: float           # estimated Glory 0-100 (arc-based)
    yellow_fraction: float     # yellow / border-band pixels (debug only)
    mean_saturation: float     # icon interior, 0-255 (debug only)
    is_gray: bool              # debug only - does NOT determine ACTIVE
    arc_fraction: float = 0.0  # yellow perimeter arc / full perimeter
    arc_inset: int = -1        # inset (px) where the frame was found
    contiguous_arc_fraction: float = 0.0  # arc from top-centre, clockwise


def _perimeter_points(w: int, h: int, d: int):
    """Rectangle perimeter at inset d, ordered clockwise starting at
    TOP-CENTRE (right along the top first) - where the Glory bar starts
    and the direction it fills, per Stephane 2026-12-23."""
    cx = w // 2
    pts = [(x, d) for x in range(cx, w - d)]                  # top, right
    pts += [(w - 1 - d, y) for y in range(d + 1, h - d)]      # right, down
    pts += [(x, h - 1 - d) for x in range(w - 2 - d, d - 1, -1)]  # bottom
    pts += [(d, y) for y in range(h - 2 - d, d - 1, -1)]      # left, up
    pts += [(x, d) for x in range(d + 1, cx)]                 # top, left
    return pts


def _glory_arc_once(yellow) -> float:
    """Contiguous clockwise bright-yellow arc from top-centre."""
    import numpy as np
    h, w = yellow.shape
    if h < 8 or w < 8 or not yellow.any():
        return 0.0
    ys, xs = np.nonzero(yellow)
    dx = (xs - (w - 1) / 2.0) / (w / 2.0)
    dy = (ys - (h - 1) / 2.0) / (h / 2.0)
    cheb = np.maximum(np.abs(dx), np.abs(dy))
    ring = (cheb >= 0.72) & (cheb <= 1.02)
    if not ring.any():
        return 0.0
    ang = (np.degrees(np.arctan2(dy[ring], dx[ring])) + 90.0) % 360.0
    bins = np.zeros(360, dtype=bool)
    bins[ang.astype(int) % 360] = True
    run, gap = 0, 0
    for hit in bins:
        if hit:
            run += gap + 1
            gap = 0
        else:
            gap += 1
            if gap > 7:
                break
    return run / 360.0


def _glory_arc(yellow, cfg: dict):
    """Measure the bright-yellow Glory arc around the icon.

    Bar starts at TOP-CENTRE, fills clockwise; contiguous run
    from start (7-degree gap tolerance) is the Glory measure.
    Anchors: full = 0.994, ~50% = 0.522, erased = 0.000.

    1.1.3 misaligned-crop rescue: a loose/offset calibration box
    (Stephane's 72x77 box around a 62x62 icon) shifts the ring
    centre so full Glory read ~0-11%. If the tight reading is low
    but there is clearly a lot of bright yellow (full-bar amount),
    search near-square sub-crops for one whose arc is essentially
    complete and accept ONLY that (>=0.95); partial readings are
    never inflated by the search. Primary fix is still the
    correct calibrated region (config repair).
    Returns (contiguous_fraction, inset, contiguous_fraction)."""
    arc = _glory_arc_once(yellow)
    if arc >= 0.90:
        return float(arc), -1, float(arc)
    h, w = yellow.shape
    if h < 24 or w < 24 or float(yellow.mean()) < 0.035:
        return float(arc), -1, float(arc)
    best, best_inset = arc, -1
    for top in range(0, 13, 3):
        for bottom in range(0, 13, 3):
            hh = h - top - bottom
            if hh < 0.75 * h:
                continue
            for left in range(0, 13, 3):
                for right in range(0, 13, 3):
                    ww = w - left - right
                    if ww < 0.75 * w or not (0.90 <= ww / hh <= 1.11):
                        continue
                    sub = yellow[top:h - bottom or None,
                                 left:w - right or None]
                    cand = _glory_arc_once(sub)
                    if cand > best:
                        best, best_inset = cand, top
    if best >= 0.95:
        return float(best), int(best_inset), float(best)
    return float(arc), -1, float(arc)


def classify_eclipse_icon(icon_bgr, cfg: dict) -> Optional[EclipseColour]:
    """Classify READY vs charging from the Eclipse skill icon's Glory bar.

    Eclipse is Glory-based, not cooldown-based:
    * (near-)full yellow border -> READY
    * partial/no yellow -> charging, with Glory % estimate

    This NEVER returns 'active'. The skill icon is grey both while Eclipse
    is active and while Glory charges (with the yellow bar progressing
    slowly), so grayness cannot distinguish them. ACTIVE is determined
    solely by the Eclipse buff icon in the buff bar (eclipse_is_active).
    mean_saturation/is_gray are kept as debug info only.

    The yellow bar is measured as the contiguous clockwise arc
    around the icon starting at top-centre. Border-band yellow_fraction is kept
    as a debug value only - on the real icon the thin bar is ~18% of a
    thick band at full Glory, which is why band math never hit READY.
    """
    import cv2
    import numpy as np

    if icon_bgr is None or icon_bgr.size == 0:
        return None
    h, w = icon_bgr.shape[:2]
    if h < 8 or w < 8:
        return None
    hsv = cv2.cvtColor(icon_bgr, cv2.COLOR_BGR2HSV)
    low = np.array(cfg.get("eclipse_yellow_hsv_low", [15, 60, 120]),
                   dtype=np.uint8)
    high = np.array(cfg.get("eclipse_yellow_hsv_high", [35, 255, 255]),
                    dtype=np.uint8)
    yellow = cv2.inRange(hsv, low, high) > 0

    frac = float(cfg.get("eclipse_border_thickness_frac", 0.18))
    t = max(1, int(round(min(h, w) * frac)))
    border = np.ones((h, w), dtype=bool)
    if h > 2 * t and w > 2 * t:
        border[t:-t, t:-t] = False
    yellow_fraction = float(yellow[border].mean()) if border.any() else 0.0

    interior_sat = hsv[t:-t, t:-t, 1] if h > 2 * t and w > 2 * t else hsv[:, :, 1]
    mean_sat = float(interior_sat.mean())
    is_gray = mean_sat < float(cfg.get("eclipse_gray_saturation_threshold", 45.0))

    arc_fraction, arc_inset, contiguous = _glory_arc(yellow, cfg)
    full_arc = max(0.05, float(cfg.get("eclipse_full_arc_fraction", 0.99)))
    glory_pct = min(100.0, arc_fraction / full_arc * 100.0)
    ready_pct = float(cfg.get("eclipse_ready_glory_pct", 100.0))

    # NOTE: is_gray deliberately does not affect state. Grey + half yellow
    # can be active-with-retained-Glory OR charging; only the buff icon
    # decides ACTIVE (see eclipse_is_active / resolve_eclipse_display).
    # READY only at full Glory (default 100) with a 99.5 epsilon so a
    # complete bar triggers despite anti-aliasing. 92% stays charging.
    if glory_pct >= min(ready_pct, 99.5):
        state = "ready"
    else:
        state = "charging"
    return EclipseColour(state=state, glory_pct=glory_pct,
                         yellow_fraction=yellow_fraction,
                         mean_saturation=mean_sat, is_gray=is_gray,
                         arc_fraction=arc_fraction, arc_inset=arc_inset,
                         contiguous_arc_fraction=contiguous)


def eclipse_is_active(buff_region_bgr, active_buff_template_bgr,
                      threshold: float) -> bool:
    """True iff Eclipse is active: its buff icon found anywhere in the
    buff-bar region (moving template search, like Shade).

    This is the ONLY determinant of ACTIVE. The skill icon is grey both
    while Eclipse is active and while Glory charges, so skill-icon
    grayness/templates are not used. If the buff template is None (not
    calibrated yet), returns False - calibrate eclipse-active."""
    if active_buff_template_bgr is None:
        return False
    return find_template(buff_region_bgr, active_buff_template_bgr,
                         threshold) is not None


def resolve_eclipse_display(is_active: bool, detected: str,
                            timer_remaining: Optional[float]) -> str:
    """Final Eclipse display state. Priority: ACTIVE > READY > charging.

    `is_active` comes solely from the Eclipse buff icon in the buff bar.
    `detected` is 'ready'/'charging' from Glory-bar colour analysis, or
    'ready'/'cooldown'/'unknown' from the legacy template fallback
    ('cooldown' is treated as charging - Eclipse has no cooldown);
    `timer_remaining` is the legacy hotkey timer (None = never started),
    consulted only when detection is 'unknown'. Returns one of
    'active', 'ready', 'charging', 'unknown'.
    """
    if is_active:
        return "active"
    if detected == "ready":
        return "ready"
    if detected in ("charging", "cooldown"):
        return "charging"
    if timer_remaining is None:
        return "unknown"
    return "ready" if timer_remaining <= 0 else "charging"


@dataclass
class CooldownTimer:
    """Hotkey fallback: press the hotkey when you cast, counts down."""
    duration: float = 10.0
    started_at: Optional[float] = field(default=None)

    def start(self, now: Optional[float] = None) -> None:
        self.started_at = time.monotonic() if now is None else now

    def remaining(self, now: Optional[float] = None) -> Optional[float]:
        if self.started_at is None:
            return None
        now = time.monotonic() if now is None else now
        return max(0.0, self.duration - (now - self.started_at))

    def is_ready(self, now: Optional[float] = None) -> bool:
        rem = self.remaining(now)
        return rem is not None and rem <= 0.0


# --------------------------------------------------------------------------
# Screen capture (mss) - imported lazily so --self-test needs no display
# --------------------------------------------------------------------------

def grab_region(sct, region: dict):
    """Capture a screen rectangle as a BGR numpy array."""
    import numpy as np

    x, y, w, h = region_tuple(region)
    shot = sct.grab({"left": x, "top": y, "width": w, "height": h})
    frame = np.asarray(shot)          # BGRA
    return frame[:, :, :3].copy()     # BGR


def load_template(filename: str, base_dir=None):
    import cv2

    base = Path(base_dir) if base_dir is not None else BASE_DIR
    path = base / filename
    if not path.exists():
        # 1.2.2: fall back to bundled defaults (frozen _MEIPASS or
        # installed defaults/) so auto-hide works even if seeding
        # was blocked / an old install left templates missing.
        alt = defaults_dir(base) / Path(filename).name
        if alt.exists():
            path = alt
        else:
            return None
    # imread fails on non-ASCII Windows paths; decode via bytes.
    try:
        import numpy as np
        data = np.fromfile(str(path), dtype=np.uint8)
        return cv2.imdecode(data, cv2.IMREAD_COLOR)
    except Exception:
        return cv2.imread(str(path), cv2.IMREAD_COLOR)


def load_ui_templates(cfg: dict, base_dir=None, log=print) -> dict:
    """Load all UI templates, logging each one's status.

    1.1.3: previously silent - a missing file / lost region left
    ui_template_score=None with no clue which link broke."""
    base = Path(base_dir) if base_dir is not None else BASE_DIR
    templates, status = {}, ui_template_status(cfg, base)
    for name in UI_TEMPLATE_NAMES:
        filename = cfg.get(f"ui_{name}_template", f"ui_{name}.png")
        templates[f"ui_{name}"] = load_template(filename, base)
        tpl = templates[f"ui_{name}"]
        size = (f"{tpl.shape[1]}x{tpl.shape[0]}" if tpl is not None
                else "MISSING")
        log(f"[info] UI template {name}: {filename} {size} "
            f"region={status[name]['region']} "
            f"status={status[name]['label']}")
    return templates


# --------------------------------------------------------------------------
# Calibration helpers
# --------------------------------------------------------------------------

CALIBRATE_TARGETS = {
    # "digit" handled specially: --calibrate digit <1-7> -> digits/<n>.png
    "buff-region": ("buff_region", None),
    "skill-region": ("skill_region", None),
    "eclipse-icon": ("eclipse_icon_region", None),
    "shade-template": (None, "shade_template"),
    "eclipse-ready": (None, "eclipse_ready_template"),
    "eclipse-cooldown": (None, "eclipse_cooldown_template"),
    "eclipse-active": (None, "eclipse_active_template"),
    "eclipse-active-skill": (None, "eclipse_active_skill_template"),
    # UI-window templates: save template + expanded search region;
    # any match hides overlay (see hide_when_ui_open).
    "ui-inventory": ("ui_inventory_region", "ui_inventory_template"),
    "ui-stash": ("ui_stash_region", "ui_stash_template"),
    "ui-tree": ("ui_tree_region", "ui_tree_template"),
    "ui-map": ("ui_map_region", "ui_map_template"),
    "ui-character": ("ui_character_region", "ui_character_template"),
    "ui-last-bastion": ("ui_last_bastion_region",
                        "ui_last_bastion_template"),
    "ui-hire-units": ("ui_hire_units_region", "ui_hire_units_template"),
}


def take_screenshot(path: Path = BASE_DIR / "screenshot.png") -> Path:
    import cv2
    import mss

    with mss.mss() as sct:
        monitor = sct.monitors[1]  # primary monitor
        import numpy as np
        frame = np.asarray(sct.grab(monitor))[:, :, :3]
    cv2.imwrite(str(path), frame)
    print(f"Saved {path} ({frame.shape[1]}x{frame.shape[0]}). "
          "Open it to see your buff/skill bar coordinates.")
    return path


def calibrate(target: str, digit: Optional[str] = None) -> None:
    """Fullscreen screenshot + drag-a-box. Saves region or template crop.

    Run this while PoE 2 shows the state you want to capture. Required:
    buff-region (whole buff bar), shade-template (Shades active),
    eclipse-active (Eclipse RUNNING, tight box on its buff icon - this is
    the sole ACTIVE determinant), eclipse-icon (any state, tight box on
    the skill icon including the yellow Glory border). Others are optional
    legacy fallbacks. The screenshot is frozen first, so you can take your
    time dragging the box.
    """
    import cv2
    import mss
    import numpy as np
    import tkinter as tk
    from PIL import Image, ImageTk

    cfg = load_config()
    with mss.mss() as sct:
        monitor = sct.monitors[1]
        frame = np.asarray(sct.grab(monitor))[:, :, :3].copy()  # BGR
    height, width = frame.shape[:2]

    print(f"[info] calibration window: target={target} digit={digit} "
          f"screenshot={width}x{height} - drag a box, Esc cancels")
    root = tk.Tk()
    root.title("PoE2 Overlay Calibration")
    root.attributes("-fullscreen", True)
    root.attributes("-topmost", True)
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    photo = ImageTk.PhotoImage(Image.fromarray(rgb))
    canvas = tk.Canvas(root, width=width, height=height,
                       highlightthickness=0, cursor="crosshair")
    canvas.pack()
    canvas.create_image(0, 0, anchor="nw", image=photo)
    canvas.create_text(
        width // 2, 30, fill="yellow",
        font=("Segoe UI", 16, "bold"),
        text=(f"Drag a TIGHT box around digit {digit} under the Shade icon"
              if target == "digit" else
              "Drag a TIGHT box around a FIXED header/title element "
              "of this UI window (only visible while it is open)"
              if target.startswith("ui-") else
              f"Drag a box for: {target}") + "   (Esc to cancel)")

    start: dict = {}
    rect_id = [None]
    selection: dict = {}

    def on_press(event):
        start["x"], start["y"] = event.x, event.y
        if rect_id[0]:
            canvas.delete(rect_id[0])
        rect_id[0] = canvas.create_rectangle(event.x, event.y, event.x, event.y,
                                             outline="lime", width=2)

    def on_drag(event):
        if rect_id[0]:
            canvas.coords(rect_id[0], start["x"], start["y"], event.x, event.y)

    def on_release(event):
        if "x" not in start:
            return
        x0, x1 = sorted((start["x"], event.x))
        y0, y1 = sorted((start["y"], event.y))
        selection.update(x=x0, y=y0, w=x1 - x0, h=y1 - y0)
        root.destroy()

    root.focus_force()
    canvas.focus_set()
    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)
    def _cancel(_e=None):
        print("[info] calibration cancelled (Esc)")
        root.destroy()

    root.bind("<Escape>", _cancel)
    canvas.bind("<Escape>", _cancel)
    root.mainloop()

    if not selection or selection["w"] < 4 or selection["h"] < 4:
        print("[info] calibration cancelled (no box dragged).")
        return
    print(f"[info] calibration selection: {selection}")

    if target == "digit":
        crop = frame[selection["y"]:selection["y"] + selection["h"],
                     selection["x"]:selection["x"] + selection["w"]]
        # Trim to the digit itself: keep only bright component(s) near
        # the box centre (frame/background pixels at the edges make
        # templates look alike and caused 2<->3 swaps), then bbox+1px.
        import numpy as _np
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        _t, bw = cv2.threshold(gray, 90, 255, cv2.THRESH_BINARY)
        _n, _lab, _stats, _cent = cv2.connectedComponentsWithStats(bw, 8)
        _h, _w = bw.shape
        _keep = [i for i in range(1, _n)
                 if _stats[i][3] >= max(5, _h * 0.35)
                 and _w * 0.20 <= _cent[i][0] <= _w * 0.80]
        if _keep:
            _ys, _xs = _np.where(_np.isin(_lab, _keep))
        else:
            _ys, _xs = _np.where(gray > 90)
        if len(_xs):
            crop = crop[max(0, _ys.min() - 1):_ys.max() + 2,
                        max(0, _xs.min() - 1):_xs.max() + 2]
        if crop.shape[1] > 24 or crop.shape[0] > 32:
            print(f"  [warn] digit template is {crop.shape[1]}x"
                  f"{crop.shape[0]}px - larger than a typical ~8x12 "
                  "digit; it may include frame/background. Recalibrate "
                  "with a TIGHT box around the digit only.")
        out_dir = BASE_DIR / cfg.get("digits_dir", "digits")
        out_dir.mkdir(exist_ok=True)
        out = out_dir / f"{digit}.png"
        cv2.imwrite(str(out), crop)
        _still = missing_digit_templates(
            out_dir, cfg.get("max_shades", 7))
        print(f"Saved digit template {out} ({crop.shape[1]}x{crop.shape[0]} "
              f"px). Digit templates are preferred over OCR. "
              + (f"Still missing: {','.join(_still)} - calibrate each "
                 f"with that many Shades up."
                 if _still else
                 "All digits 1-7 calibrated."))
        return
    region_key, template_key = CALIBRATE_TARGETS[target]
    if target.startswith("ui-"):
        crop = frame[selection["y"]:selection["y"] + selection["h"],
                     selection["x"]:selection["x"] + selection["w"]]
        out = BASE_DIR / cfg.get(template_key, f"{target}.png")
        cv2.imwrite(str(out), crop)
        cfg[region_key] = expanded_search_region(
            selection, cfg.get("ui_search_margin_px", 24),
            screen_w=width, screen_h=height)
        save_config(cfg)
        print(f"Saved UI template {out} ({selection['w']}x"
              f"{selection['h']} px) and {region_key}="
              f"{cfg[region_key]} to {CONFIG_PATH}. With 'Hide when "
              "UI window open' ON, a match hides the overlay. "
              "Restart/reopen: startup log must list this template "
              "as calibrated; --debug ui check shows its score "
              "open vs closed. Template must be a TIGHT box on a "
              "FIXED header/title element only - if the open "
              "score stays low, recalibrate tighter (exclude "
              "items, currency, or text that changes) or lower "
              "Settings -> UI template threshold.")
    elif region_key:
        cfg[region_key] = selection
        save_config(cfg)
        print(f"Saved {region_key} = {selection} to config.json")
    else:
        crop = frame[selection["y"]:selection["y"] + selection["h"],
                     selection["x"]:selection["x"] + selection["w"]]
        out = BASE_DIR / cfg[template_key]
        cv2.imwrite(str(out), crop)
        print(f"Saved template {out} ({selection['w']}x{selection['h']} px). "
              "Tight crops match best - avoid including neighbouring icons "
              "or the stack number itself.")


# --------------------------------------------------------------------------
# Overlay window
# --------------------------------------------------------------------------

def set_click_through(window, enabled: bool) -> bool:
    """Windows only: let mouse clicks pass through the overlay."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x00080000, 0x00000020
        if enabled:
            style |= WS_EX_LAYERED | WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, style)
        return True
    except Exception as exc:
        print(f"[warn] click-through toggle failed: {exc}")
        return False


# --------------------------------------------------------------------------
# System tray icon + global hotkeys
# --------------------------------------------------------------------------
# The tray icon is the always-available control surface: it works
# while the overlay is click-through (right-clicks pass into the
# game), while PoE-only visibility has it hidden, and when global
# hotkeys fail. pystray runs its own thread; menu clicks only put
# action strings on a queue that the Tk main loop polls, so no Tk
# call ever happens off the main thread.

TRAY_MENU_SPEC = (
    ("Settings...", "settings", True),        # default = double-click
    ("Show/Hide overlay (F10)", "toggle_visibility", False),
    ("Toggle click-through", "toggle_clickthrough", False),
    (None, None, False),                      # separator
    ("Quit", "quit", False),
)


def tray_menu_spec() -> list:
    """[(label, action, is_default)] for the tray menu (pure)."""
    return list(TRAY_MENU_SPEC)


def make_tray_handlers(action_queue) -> dict:
    """Named (icon, item) handlers for pystray MenuItems.

    pystray validates menu actions with inspect.signature and
    only accepts callables taking exactly 0 or 2 parameters.
    The previous `lambda _icon, _item, a=action: ...` has THREE
    parameters (the default-arg capture counts), so MenuItem
    raised ValueError and no tray icon was ever created
    (Stephane 2026-12-23 traceback). Named two-argument
    functions closing over the queue pass the check.
    """
    def _tray_settings(icon, item):
        action_queue.put("settings")

    def _tray_toggle_visibility(icon, item):
        action_queue.put("toggle_visibility")

    def _tray_toggle_clickthrough(icon, item):
        action_queue.put("toggle_clickthrough")

    def _tray_quit(icon, item):
        action_queue.put("quit")

    return {
        "settings": _tray_settings,
        "toggle_visibility": _tray_toggle_visibility,
        "toggle_clickthrough": _tray_toggle_clickthrough,
        "quit": _tray_quit,
    }


def dispatch_tray_action(action, handlers: dict) -> bool:
    """Run the handler for a tray action string; False if unknown."""
    handler = handlers.get(action)
    if not callable(handler):
        return False
    handler()
    return True


def drag_visibility_active(dragging, drag_until, now,
                           overlay_focused: bool = False) -> bool:
    """True while dragging, in the post-drag grace window, or
    while the overlay itself has focus (1.1.10 drag fix).

    Clicking the overlay to drag it takes foreground focus away
    from PoE 2, so the PoE-only check hid it mid-drag (it moved
    but was invisible until the character moved / PoE refocused).
    """
    if dragging or overlay_focused:
        return True
    try:
        return float(now) < float(drag_until or 0.0)
    except (TypeError, ValueError):
        return False


def visibility_decision(auto_show, manual_visibility,
                        settings_open: bool = False,
                        ui_hidden: bool = False,
                        startup_visible: bool = False,
                        dragging: bool = False):
    """Single-source show/hide decision -> (show, reason).

    Priority: Settings open > dragging/recently dragged/overlay
    focused (never hide mid-drag) > F10 manual > startup-visible
    (until PoE 2 first focused, so the overlay never starts
    hidden) > PoE-only auto AND not UI-hidden. Reason is logged
    on change so "why is it hidden/shown" is answerable."""
    if settings_open:
        return True, "settings-open"
    if dragging:
        return True, "dragging"
    if manual_visibility is not None:
        return bool(manual_visibility), (
            "manual-show" if manual_visibility else "manual-hide")
    if startup_visible:
        return True, "startup-visible"
    if not auto_show:
        return False, "poe-not-focused"
    if ui_hidden:
        return False, "ui-window-open"
    return True, "auto-visible"


def resolve_overlay_visibility(auto_show, manual_visibility,
                               settings_open: bool = False,
                               ui_hidden: bool = False,
                               startup_visible: bool = False,
                               dragging: bool = False) -> bool:
    return visibility_decision(
        auto_show, manual_visibility, settings_open=settings_open,
        ui_hidden=ui_hidden, startup_visible=startup_visible,
        dragging=dragging)[0]


def initial_visibility_state(cfg: dict) -> dict:
    """Session visibility at launch: ALWAYS visible (1.1.3).

    F10/manual state is session-only; any saved visibility keys
    in cfg are ignored (load_config strips them). startup_visible
    keeps the overlay up until PoE 2 is first focused, then
    PoE-only + UI auto-hide take over."""
    return {"manual_visibility": None, "overlay_visible": True,
            "startup_visible": True, "ui_hidden": False,
            "window_shown": False, "visibility_reason": "startup"}


def next_manual_visibility(manual_visibility, currently_visible):
    """F10/tray toggle state machine.

    Auto visible -> force hide. Auto hidden (PoE/UI) -> force
    show. Force hide -> back to auto (None). Force show -> force
    hide. 1.1.4: force-show PERSISTS until F10 again (never
    cleared by PoE focus changes - that made F10 useless in
    game, where PoE is always the foreground window)."""
    if manual_visibility is False:
        return None
    if manual_visibility is True:
        return False
    return False if currently_visible else True


def make_tray_icon_image(size: int = 64):
    """Tray icon: Stephane's Seven Shades icon (icon.png, bundled
    in the exe / next to overlay.py), resized; programmatic
    purple-orb fallback if the file is missing/unreadable."""
    from PIL import Image, ImageDraw
    for cand in (resource_dir() / "icon.png", BASE_DIR / "icon.png"):
        try:
            if cand.is_file():
                return Image.open(cand).convert("RGBA").resize(
                    (size, size), Image.LANCZOS)
        except Exception:
            pass

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    m = max(2, size // 16)
    draw.ellipse([m, m, size - m - 1, size - m - 1],
                 fill=(88, 28, 160, 255),          # purple orb
                 outline=(255, 215, 94, 255),      # gold ring
                 width=max(2, size // 16))
    cx = cy = size // 2
    r = max(4, size // 5)
    draw.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r),
                  (cx - r, cy)], fill=(255, 215, 94, 255))
    return img


# Keep a module-level reference so the icon/thread can never be
# garbage-collected while the overlay runs.
_TRAY_ICON_REF = None
_TRAY_THREAD_REF = None


def _load_pystray(importer=None):
    """Import pystray with loud diagnostics. Returns module or None.

    Stephane 2026-12-23: "tray icon doesn't work, nothing appears"
    with no visible error. Most likely pystray simply was not
    installed in his source environment (requirements.txt gained
    pystray after his original pip install, and upgrade steps said
    copy only overlay.py). Never fail silently again: exact error
    + exact fix command, every time.
    """
    try:
        module = importer() if importer is not None else __import__("pystray")
    except Exception as exc:
        print(f"[tray] ERROR: pystray import failed: "
              f"{type(exc).__name__}: {exc}")
        print("[tray] Fix (source run):  py -m pip install pystray pillow")
        print("[tray] Or install everything:  "
              "py -m pip install -r requirements.txt")
        print("[tray] Then restart:  py overlay.py --debug")
        print("[tray] Overlay still runs; right-click/F9 for Settings, "
              "Task Manager to quit.")
        return None
    version = getattr(module, "__version__", "unknown")
    backend = getattr(module, "__name__", "pystray")
    print(f"[tray] pystray import OK (module={backend}, "
          f"version={version})")
    return module


def start_tray_icon(action_queue, cfg: dict, pystray_module=None,
                    wait_seconds: float = 1.5):
    """Start the Windows tray icon; returns the icon or None.

    Root-cause fix (2026-12-23): the previous code called
    icon.run_detached() with no setup callback. On the pystray
    Windows backend that can create the message loop without ever
    making the icon visible (visible is only flipped by the setup
    callback / Icon.run), so NOTHING appeared and no error was
    printed. Now: dedicated thread running icon.run(setup=...),
    setup explicitly sets icon.visible = True and logs it, thread
    exceptions are logged with traceback, a module-level reference
    keeps the icon alive, and startup waits briefly to confirm the
    setup callback actually fired.
    """
    global _TRAY_ICON_REF, _TRAY_THREAD_REF
    if not cfg.get("show_tray_icon", True):
        print("[tray] disabled in config (show_tray_icon=false). "
              "Enable: Settings -> Show system tray icon, restart.")
        return None
    pystray = pystray_module if pystray_module is not None \
        else _load_pystray()
    if pystray is None:
        return None
    try:
        tray_handlers = make_tray_handlers(action_queue)
        items = []
        for label, action, is_default in tray_menu_spec():
            if label is None:
                items.append(pystray.Menu.SEPARATOR)
            else:
                items.append(pystray.MenuItem(
                    label, tray_handlers[action],
                    default=is_default))
        icon = pystray.Icon("PoE2ShadeOverlay", make_tray_icon_image(),
                            "PoE2 Shade / Eclipse overlay",
                            pystray.Menu(*items))
        print("[tray] icon object created; starting tray thread "
              "(icon.run with visible=True setup callback)...")
    except Exception as exc:
        import traceback
        print(f"[tray] ERROR: could not create tray icon: "
              f"{type(exc).__name__}: {exc}")
        traceback.print_exc()
        print("[tray] Overlay still runs; right-click/F9 for Settings.")
        return None

    setup_fired = threading.Event()
    tray_failed = threading.Event()

    def _setup(tray_icon):
        # Runs on the tray thread once the backend is ready.
        # THIS is what makes the icon appear on Windows.
        try:
            tray_icon.visible = True
            print(f"[tray] setup callback fired; "
                  f"icon.visible={getattr(tray_icon, 'visible', '?')} "
                  f"- icon should now be in the system tray "
                  f"(bottom-right; check the ^ overflow arrow).")
        except Exception as exc:
            import traceback
            print(f"[tray] ERROR setting icon.visible=True: "
                  f"{type(exc).__name__}: {exc}")
            traceback.print_exc()
        finally:
            setup_fired.set()

    def _run():
        try:
            icon.run(setup=_setup)
            print("[tray] tray thread exited (icon.run returned).")
        except Exception as exc:
            import traceback
            print(f"[tray] ERROR: tray thread died: "
                  f"{type(exc).__name__}: {exc}")
            traceback.print_exc()
            tray_failed.set()
            setup_fired.set()  # unblock startup wait

    thread = threading.Thread(target=_run, daemon=True,
                              name="poe2-tray")
    _TRAY_ICON_REF = icon
    _TRAY_THREAD_REF = thread
    thread.start()
    print(f"[tray] tray thread started (alive={thread.is_alive()}); "
          f"waiting up to {wait_seconds:.1f}s for setup callback...")
    if setup_fired.wait(timeout=max(0.0, wait_seconds)) \
            and not tray_failed.is_set():
        print("[tray] OK: tray icon is up. Right-click it for "
              "Settings / Show-Hide / click-through / Quit; "
              "double-click opens Settings. If you cannot see it, "
              "click the ^ arrow by the clock (overflow) - Windows "
              "hides new tray icons there by default.")
    elif tray_failed.is_set():
        print("[tray] FAILED: tray thread died (see traceback "
              "above). Paste all [tray] lines back for diagnosis.")
    else:
        print("[tray] WARNING: setup callback did not fire within "
              f"{wait_seconds:.1f}s (thread alive={thread.is_alive()}). "
              "Icon may still appear, or the backend is stuck. "
              "Check the ^ overflow arrow by the clock, and paste "
              "all [tray] lines back for diagnosis.")
    return icon


def run_tray_test(seconds: float = 30.0) -> int:
    """--tray-test: tray icon alone, no overlay/game needed.

    Prints every [tray] diagnostic and any menu clicks, so a
    missing icon can be diagnosed in isolation.
    """
    import queue as _queue
    print(f"[tray] tray-test mode ({seconds:.0f}s): starting tray "
          f"icon only. Look bottom-right by the clock, click the "
          f"^ overflow arrow if needed, right-click the purple/gold "
          f"icon and pick a menu item. Ctrl+C to stop early.")
    actions = _queue.Queue()
    icon = start_tray_icon(actions, {"show_tray_icon": True})
    if icon is None:
        print("[tray] tray-test FAILED: icon did not start "
              "(see [tray] lines above).")
        return 1
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            try:
                action = actions.get(timeout=0.5)
                print(f"[tray] menu click received: {action!r} "
                      f"(tray menu works)")
                if action == "quit":
                    break
            except _queue.Empty:
                pass
    except KeyboardInterrupt:
        print("[tray] tray-test interrupted.")
    stop_tray_icon(icon)
    print("[tray] tray-test done.")
    return 0


def stop_tray_icon(icon) -> None:
    global _TRAY_ICON_REF
    if icon is not None:
        try:
            icon.stop()
            print("[tray] tray icon stopped.")
        except Exception as exc:
            print(f"[tray] tray icon stop failed: {exc}")
    if _TRAY_ICON_REF is icon:
        _TRAY_ICON_REF = None


def parse_hotkey_vk(name):
    """Windows virtual-key code for a hotkey name, or None.

    Supports F1-F24, a-z, 0-9 and a few named keys - everything the
    overlay config uses (f7/f8/f9 by default).
    """
    if not isinstance(name, str):
        return None
    key = name.strip().lower()
    if len(key) >= 2 and key[0] == "f" and key[1:].isdigit():
        num = int(key[1:])
        return 0x70 + num - 1 if 1 <= num <= 24 else None
    if len(key) == 1 and (key.isalpha() or key.isdigit()):
        return ord(key.upper())
    return {"escape": 0x1B, "esc": 0x1B, "space": 0x20,
            "tab": 0x09, "enter": 0x0D, "return": 0x0D}.get(key)


class Win32HotkeyListener:
    """Global hotkeys via Win32 RegisterHotKey (ctypes, no deps).

    The `keyboard` package's low-level hook often silently does
    nothing unless the process runs as Administrator (especially
    when the game is elevated / focused) - that is why F9 failed.
    RegisterHotKey is the OS-supported route and needs no admin.
    A dedicated thread registers the keys and pumps messages;
    callbacks must be thread-safe (queue / Tk root.after).
    """

    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012
    MOD_NOREPEAT = 0x4000

    def __init__(self, bindings):
        # bindings: [(key_name, callback, label)]
        self.bindings = []
        for index, (name, callback, label) in enumerate(bindings):
            vk = parse_hotkey_vk(name)
            if vk is not None:
                self.bindings.append(
                    {"id": index + 1, "name": name, "vk": vk,
                     "callback": callback, "label": label})
        self.results = {}          # key_name -> True/False registered
        self._ready = threading.Event()
        self._thread = None
        self._thread_id = None

    def start(self, timeout: float = 3.0) -> dict:
        if sys.platform != "win32" or not self.bindings:
            return {}
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="poe2-hotkeys")
        self._thread.start()
        self._ready.wait(timeout)
        return dict(self.results)

    def stop(self) -> None:
        if sys.platform != "win32" or not self._thread_id:
            return
        try:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(
                self._thread_id, self.WM_QUIT, 0, 0)
        except Exception:
            pass

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()
        registered = []
        for binding in self.bindings:
            ok = bool(user32.RegisterHotKey(
                None, binding["id"], self.MOD_NOREPEAT, binding["vk"]))
            self.results[binding["name"]] = ok
            if ok:
                registered.append(binding)
        self._ready.set()
        if not registered:
            return

        class _Point(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

        class _Msg(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND),
                        ("message", wintypes.UINT),
                        ("wParam", wintypes.WPARAM),
                        ("lParam", wintypes.LPARAM),
                        ("time", wintypes.DWORD),
                        ("pt", _Point)]

        by_id = {b["id"]: b for b in registered}
        msg = _Msg()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == self.WM_HOTKEY:
                    binding = by_id.get(int(msg.wParam))
                    if binding is not None:
                        try:
                            binding["callback"]()
                        except Exception as exc:
                            print(f"[warn] hotkey {binding['name']} "
                                  f"handler failed: {exc}")
        finally:
            for binding in registered:
                try:
                    user32.UnregisterHotKey(None, binding["id"])
                except Exception:
                    pass


def register_global_hotkeys(bindings):
    """Register [(key_name, callback, label)] global hotkeys.

    Windows: Win32 RegisterHotKey first (no admin needed); any key
    that fails there (e.g. another app owns it) falls back to the
    `keyboard` package hook. Every outcome is logged so --debug /
    overlay.log shows exactly which route each key took.
    Returns (listener_or_None, keyboard_handles, results_dict).
    """
    results = {}
    listener = None
    remaining = list(bindings)
    if sys.platform == "win32":
        listener = Win32HotkeyListener(bindings)
        win_results = listener.start()
        remaining = []
        for name, callback, label in bindings:
            if win_results.get(name):
                results[name] = "win32"
                print(f"[info] Hotkey {str(name).upper()} ({label}): "
                      "registered via Win32 RegisterHotKey.")
            else:
                remaining.append((name, callback, label))
                print(f"[warn] Hotkey {str(name).upper()} ({label}): "
                      "Win32 RegisterHotKey failed (another app may "
                      "own it) - trying keyboard-package fallback.")
    keyboard_handles = []
    if remaining:
        try:
            import keyboard
        except Exception as exc:
            for name, _cb, label in remaining:
                results[name] = None
                print(f"[warn] Hotkey {str(name).upper()} ({label}): "
                      f"unavailable ({exc}). Use the tray icon / "
                      "right-click menu instead.")
        else:
            for name, callback, label in remaining:
                try:
                    keyboard_handles.append(
                        keyboard.add_hotkey(name, callback))
                    results[name] = "keyboard"
                    print(f"[info] Hotkey {str(name).upper()} ({label}): "
                          "registered via keyboard package (note: "
                          "this hook may need Administrator to fire "
                          "while the game is focused).")
                except Exception as exc:
                    results[name] = None
                    print(f"[warn] Hotkey {str(name).upper()} ({label}): "
                          f"keyboard fallback failed ({exc}). Use "
                          "the tray icon / right-click menu instead.")
    return listener, keyboard_handles, results



def _window_position(root, position=None) -> tuple[int, int]:
    """Authoritative (x, y): explicit position wins, then the
    requested geometry string, then winfo (which lags geometry()
    and is wrong before the window first maps)."""
    if position is not None:
        return int(position[0]), int(position[1])
    try:
        parsed = parse_geometry_position(root.geometry())
    except Exception:
        parsed = None
    if parsed is not None:
        return parsed
    return root.winfo_x(), root.winfo_y()


def sync_background_window(root, bg_window, width, height,
                           panel_bg, bg_alpha, position=None,
                           offset_x: int = 0, offset_y: int = 0) -> bool:
    """Sync the smooth-alpha background window under the text window.

    Panel rect inside the text window (offset by the reserved
    frame band, 1.1.10, so the background fits INSIDE the frame
    instead of extending past its outer edge), panel colour, window
    alpha = overall * background opacity (real per-window alpha,
    no dither). Hidden entirely at alpha 0 (floating text), and
    never shown while the text window is withdrawn (PoE-only /
    calibration hide both). Only touches Tk when something
    actually changed, so the 8fps tick does not churn geometry or
    z-order. Returns True if the background window is in use.

    BUG FIXED 1.1.2: alpha is re-applied on EVERY sync, even when
    the cached state tuple is unchanged. Windows/Tk can drop or
    reset a layered window's alpha (hide/show, focus, DWM) while
    our cache still says "already applied", leaving the panel
    dimmed until a move/settings change altered the tuple.
    """
    if bg_window is None:
        return False
    try:
        if bg_alpha <= 0.0:
            if getattr(bg_window, "_sync_state", None) != "hidden":
                bg_window.withdraw()
                bg_window._sync_state = "hidden"
            return True
        x, y = _window_position(root, position)
        x, y = x + int(offset_x), y + int(offset_y)
        state = (int(width), int(height), int(x), int(y),
                 panel_bg, round(float(bg_alpha), 4))
        if getattr(bg_window, "_sync_state", None) == state:
            # State unchanged, but alpha may have drifted/reset
            # underneath us - re-assert it every tick (cheap).
            bg_window.attributes("-alpha", float(bg_alpha))
            return True
        bg_window.configure(bg=panel_bg)
        bg_window.attributes("-alpha", float(bg_alpha))
        bg_window.attributes("-topmost", True)
        bg_window.geometry(format_overlay_geometry(x, y, width, height))
        if root.state() != "withdrawn":
            bg_window.deiconify()
            # Background directly under text, both above the game.
            bg_window.lift()
            root.lift()
        bg_window._sync_state = state
        return True
    except Exception as exc:
        print(f"[warn] background window sync failed: {exc}")
        return False


def apply_overlay_style(root, canvas, items: dict, cfg: dict,
                        eclipse_display=None,
                        bg_window=None,
                        position=None) -> None:
    """Apply size/opacity/colours from cfg to the overlay, live.

    Smooth background opacity via two stacked windows (Windows):
    `root` is the text window - transparent-colour keyed so only
    text pixels show, window alpha = overall opacity. `bg_window`
    sits directly underneath at the same position/size, filled
    with the panel colour at alpha = overall * background
    opacity (real alpha, no dither/pixelation). Background
    opacity 0 hides the background window: floating text only.
    Clicks on the panel area land on the background window (the
    keyed text window lets them through), clicks on text land on
    the text window; both are bound for drag/right-click.

    Fallback (non-Windows, no bg_window, or transparent key
    unavailable): single window, solid panel rectangle at overall
    opacity - smooth, just no separate background opacity.

    While Eclipse is READY/ACTIVE and the matching keep-background
    toggle is on, the panel stays in that state's background
    colour (same background opacity) until Eclipse leaves the
    state; text flips to a contrasting colour when needed (bright
    panel) and the panel is at least half-opaque. READY toggle
    off = normal background. READY/ACTIVE style "frame" instead
    keeps the normal panel (no text flip) and draws a solid frame
    rectangle around the panel edge on the TEXT canvas (alpha =
    overall opacity, so the frame stays full-strength even at
    low/zero background opacity; layout reserves the max frame
    thickness so nothing jumps, and a thinner frame is centred
    in that reserved band).
    Both text lines are centred horizontally in the panel.
    """
    import tkinter.font as tkfont

    panel = overlay_panel_style(cfg, eclipse_display)
    bg = panel["bg"]
    alphas = overlay_alphas(cfg)
    bg_alpha = alphas["overall"] * panel["bg_opacity"]
    ready_text = panel_text_colour(cfg, eclipse_display)
    shade_size, skill_size = overlay_font_sizes(cfg)
    root.attributes("-alpha", alphas["text_alpha"])
    keyed = False
    if bg_window is not None and sys.platform == "win32":
        try:
            root.attributes("-transparentcolor", TRANSPARENT_KEY_COLOUR)
            keyed = True
        except Exception:
            keyed = False
    if not keyed:
        try:
            root.attributes("-transparentcolor", "")
        except Exception:
            pass
        if bg_window is not None:
            try:
                bg_window.withdraw()
                bg_window._sync_state = "hidden"
            except Exception:
                pass
    canvas_bg = TRANSPARENT_KEY_COLOUR if keyed else bg
    root.configure(bg=canvas_bg)
    canvas.configure(bg=canvas_bg)

    fonts = {"shade": tkfont.Font(family="Segoe UI", size=shade_size,
                                  weight="bold"),
             "skill": tkfont.Font(family="Segoe UI", size=skill_size,
                                  weight="bold")}
    sizes = {}
    for name, font in fonts.items():
        text = canvas.itemcget(items[name], "text")
        sizes[name] = (font.measure(text), font.metrics("linespace"))
        canvas.itemconfig(items[name], font=font)
    layout = compute_overlay_layout(
        sizes["shade"][0], sizes["shade"][1],
        sizes["skill"][0], sizes["skill"][1], cfg)
    width, height = layout["width"], layout["height"]
    root._overlay_layout = layout  # drag moves bg panel rect too
    canvas.configure(width=width, height=height)
    if keyed:
        # Panel is the background window; no rectangle on the text
        # canvas (it would key out or cover the smooth alpha).
        canvas.itemconfig(items["panel"], state="hidden")
    else:
        canvas.itemconfig(items["panel"], state="normal", fill=bg)
    # Panel inset inside the reserved frame thickness (max of
    # READY/ACTIVE frames; 0 in background styles = full-bleed
    # panel, as before).
    canvas.coords(items["panel"], layout["panel_x0"], layout["panel_y0"],
                  layout["panel_x1"], layout["panel_y1"])
    # READY/ACTIVE frame: outline rectangle on the text canvas,
    # centred in the reserved band (inset by half its thickness
    # plus any slack vs the thicker other-state frame) so the
    # stroke sits fully inside the window, never clipped, around
    # the panel edge.
    frame_item = items.get("frame")
    if frame_item is not None:
        if panel.get("frame_visible") and panel.get("frame_thickness"):
            t = panel["frame_thickness"]
            reserved = panel.get("frame_reserved_thickness", t)
            inset = (layout.get("flash_thickness", 0)
                     + max(0, reserved - t) / 2 + t / 2)
            canvas.itemconfig(frame_item, state="normal", fill="",
                              outline=panel["frame_colour"], width=t)
            canvas.coords(frame_item, inset, inset,
                          width - inset, height - inset)
            canvas.tag_raise(frame_item)
        else:
            canvas.itemconfig(frame_item, state="hidden")
    # READY flash (1.1.15): bright outer band AROUND the existing
    # border, in the reserved flash band. Intensity from the
    # envelope; colour blends toward white at peaks and the stroke
    # thins as it fades. Static frame/panel underneath unchanged.
    flash_item = items.get("flash")
    if flash_item is not None:
        _flash_t = layout.get("flash_thickness", 0)
        _started = getattr(root, "_ready_flash_started", None)
        _intensity = 0.0
        if _flash_t and _started is not None:
            _intensity = ready_flash_intensity(
                time.monotonic() - _started, ready_flash_seconds(cfg))
        if _flash_t and _intensity > 0.03:
            _w = max(2, int(round(_flash_t * (0.45 + 0.55 * _intensity))))
            _colour = blend_colour(
                "#ffffff",
                _valid_colour(cfg.get("ready_flash_colour"), "#FFF3A0"),
                _intensity)
            _inset = _flash_t / 2
            canvas.itemconfig(flash_item, state="normal", fill="",
                              outline=_colour, width=_w)
            canvas.coords(flash_item, _inset, _inset,
                          width - _inset, height - _inset)
            canvas.tag_raise(flash_item)
        else:
            canvas.itemconfig(flash_item, state="hidden")
    # Both lines centred horizontally in the panel.
    for _name in ("shade", "skill"):
        canvas.itemconfig(items[_name], anchor="center")
    canvas.coords(items["shade"], layout["shade_x"], layout["shade_y"])
    canvas.coords(items["skill"], layout["skill_x"], layout["skill_y"])
    # Coloured READY/ACTIVE panel: contrasting text when needed
    # (gold-on-gold is unreadable). Otherwise restore the colours
    # set_text last chose, so toggling a keep-bg option off in
    # Settings recolours immediately, not next capture tick.
    preferred = dict(getattr(root, "_preferred_text_colours", {}))
    # 1.1.14: Shade colour depends on count + per-count opacity
    # blended toward THIS panel bg, so recompute it here (Settings
    # slider moves preview live via _shade_preview_count, without
    # waiting for the next capture tick / matching count).
    _preview = getattr(root, "_shade_preview_count", None)
    if _preview is not None:
        preferred["shade"] = shade_colour_for_count(
            dict(cfg, shade_colours_enabled=True), _preview,
            panel_bg=bg)
    elif hasattr(root, "_shade_count"):
        preferred["shade"] = shade_colour_for_count(
            cfg, root._shade_count, panel_bg=bg)
    for name in ("shade", "skill"):
        if ready_text is not None:
            canvas.itemconfig(items[name], fill=ready_text)
        elif name in preferred:
            canvas.itemconfig(items[name], fill=preferred[name])
    # Resize WITHOUT moving: use the authoritative position, never
    # winfo_x()/winfo_y() (stale before first map / while withdrawn /
    # just after a drag - that reset the overlay to the wrong spot
    # on startup and after PoE-only hide/show).
    pos_x, pos_y = _window_position(root, position)
    root.geometry(format_overlay_geometry(pos_x, pos_y, width, height))
    if keyed:
        # Background = panel rect INSIDE the frame band (1.1.10),
        # not the full window: it must not stick out past the frame.
        sync_background_window(
            root, bg_window,
            layout["panel_x1"] - layout["panel_x0"],
            layout["panel_y1"] - layout["panel_y0"],
            bg, bg_alpha, position=(pos_x, pos_y),
            offset_x=layout["panel_x0"], offset_y=layout["panel_y0"])


def apply_settings_theme(win, theme: str) -> None:
    """Colour every widget in the Settings window light/dark, live.

    Colour-picker buttons keep their chosen-colour background
    (tagged _keep_bg); everything else takes the palette.
    """
    palette = SETTINGS_PALETTES.get(theme, SETTINGS_PALETTES["light"])

    def contrast_fg(hex_colour):
        try:
            r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
        except Exception:
            return palette["fg"]
        return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 \
            else "#ffffff"

    def walk(widget):
        cls = widget.winfo_class()
        try:
            if cls in ("Toplevel", "Frame", "Canvas"):
                widget.configure(bg=palette["bg"])
            elif cls == "Label":
                widget.configure(bg=palette["bg"], fg=palette["fg"])
            elif cls == "Button":
                if getattr(widget, "_keep_bg", False):
                    widget.configure(
                        fg=contrast_fg(str(widget.cget("bg"))),
                        activebackground=widget.cget("bg"))
                else:
                    widget.configure(bg=palette["button_bg"],
                                     fg=palette["fg"],
                                     activebackground=palette["active_bg"],
                                     activeforeground=palette["fg"])
            elif cls in ("Checkbutton", "Radiobutton"):
                widget.configure(bg=palette["bg"], fg=palette["fg"],
                                 activebackground=palette["bg"],
                                 activeforeground=palette["fg"],
                                 selectcolor=palette["select"])
            elif cls == "Scale":
                widget.configure(bg=palette["bg"], fg=palette["fg"],
                                 troughcolor=palette["trough"],
                                 activebackground=palette["active_bg"],
                                 highlightthickness=0)
            elif cls == "Spinbox":
                widget.configure(bg=palette["entry_bg"],
                                 fg=palette["fg"],
                                 fieldbackground=palette["entry_bg"],
                                 insertbackground=palette["fg"],
                                 buttonbackground=palette["button_bg"])
            elif cls == "Menubutton":
                widget.configure(bg=palette["button_bg"],
                                 fg=palette["fg"],
                                 activebackground=palette["active_bg"],
                                 activeforeground=palette["fg"])
            elif cls == "Scrollbar":
                widget.configure(bg=palette["button_bg"],
                                 troughcolor=palette["trough"],
                                 activebackground=palette["active_bg"])
        except Exception:
            pass
        for child in widget.winfo_children():
            walk(child)

    walk(win)

def settings_reopen_action(exists: bool, viewable: bool) -> str:
    """What opening Settings must do with an existing window.

    BUG FIXED 1.1.1: calibration withdraw()s Settings and never
    restored it; reopening only lift()ed the withdrawn window,
    which does not show it - Settings was unreachable until
    relaunch. Withdrawn-but-alive must deiconify()."""
    if not exists:
        return "create"
    return "lift" if viewable else "deiconify"


@dataclass
class CalibrationSession:
    """Calibration in-flight state: tick must not re-show the
    overlay over the calibration screen, and finishing/cancelling
    ALWAYS restores Settings (it was withdrawn for the screenshot).
    """
    active: bool = False
    target: str = ""
    settings_was_open: bool = False

    def start(self, target: str, settings_was_open: bool) -> bool:
        if self.active:
            return False          # already calibrating; ignore clicks
        self.active = True
        self.target = str(target)
        self.settings_was_open = bool(settings_was_open)
        return True

    def finish(self) -> dict:
        restore = {"restore_settings": self.settings_was_open,
                   "target": self.target}
        self.active = False
        self.target = ""
        self.settings_was_open = False
        return restore


def open_settings_window(root, cfg: dict, apply_style, launch_calibration,
                         before_save=None, get_ui_status=None,
                         on_restore_defaults=None):
    """Settings UI: size/opacity, colours, per-Shade colours, calibration.

    Every change applies live and saves to config.json next to the
    exe/source. Opened via tray icon, right-click menu, F9, or --settings.
    """
    import tkinter as tk
    from tkinter import colorchooser

    existing = getattr(root, "_settings_win", None)
    if existing is not None:
        try:
            action = settings_reopen_action(
                bool(existing.winfo_exists()),
                bool(existing.winfo_viewable()))
        except Exception:
            action = "create"
        if action in ("lift", "deiconify"):
            try:
                if action == "deiconify":
                    existing.deiconify()   # withdrawn by calibration
                existing.lift()
                existing.focus_force()
                print(f"[info] Settings window reopened ({action})")
                return existing
            except Exception as exc:
                print(f"[warn] Settings reopen failed ({exc}); "
                      "creating a fresh window")
        root._settings_win = None   # stale/destroyed reference

    win = tk.Toplevel(root)
    root._settings_win = win
    print("[info] Settings window opened")
    win.title("PoE2 Overlay Settings")
    win.attributes("-topmost", True)
    win.resizable(True, True)
    win.minsize(720, 620)
    win.geometry("840x880")
    # Bigger, readable text (1.1.8): bump Tk's named fonts, which
    # every Settings widget uses by default. Absolute sizes, so
    # reopening Settings never compounds. Headings/tabs set their
    # own larger fonts below.
    try:
        import tkinter.font as _tkfont
        for _fname, _size in (("TkDefaultFont", 12),
                              ("TkTextFont", 12),
                              ("TkMenuFont", 12),
                              ("TkHeadingFont", 13)):
            _tkfont.nametofont(_fname).configure(size=_size)
    except Exception:
        pass
    # 1.1.8 tidy-up: tab bar over a scrollable body. One frame per
    # section; only the selected tab is gridded. Plain tk widgets
    # (not ttk) so apply_settings_theme colours everything.
    tab_bar = tk.Frame(win)
    tab_bar.pack(side="top", fill="x", padx=6, pady=(6, 0))
    body = tk.Frame(win)
    body.pack(side="top", fill="both", expand=True)
    canvas = tk.Canvas(body, width=790, height=780, highlightthickness=0)
    scrollbar = tk.Scrollbar(body, orient="vertical",
                             command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    holder = tk.Frame(canvas)
    canvas.create_window((0, 0), window=holder, anchor="nw")
    holder.bind("<Configure>", lambda _e: canvas.configure(
        scrollregion=canvas.bbox("all")))
    win.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(
        -1 if e.delta > 0 else 1, "units"))
    sections = {}
    for _name in SETTINGS_SECTIONS:
        _frame = tk.Frame(holder)
        _frame.grid(row=0, column=0, sticky="nw")
        _frame.grid_columnconfigure(0, minsize=350)
        _frame.grid_columnconfigure(1, minsize=300)
        _frame.grid_remove()
        sections[_name] = _frame
    tab_buttons = {}
    active_tab = {"name": None}
    font_state = {"tab": 12, "heading": 14, "scale": 1.0,
                  "after": None}
    heading_labels = []

    def show_section(name):
        for _n, _f in sections.items():
            if _n == name:
                _f.grid()
            else:
                _f.grid_remove()
        for _n, _b in tab_buttons.items():
            _b.config(font=("Segoe UI", font_state["tab"],
                            "bold" if _n == name else "normal"),
                      relief="sunken" if _n == name else "raised")
        active_tab["name"] = name
        canvas.yview_moveto(0)
        win.update_idletasks()
        canvas.configure(scrollregion=canvas.bbox("all"))

    for _name in SETTINGS_SECTIONS:
        _btn = tk.Button(tab_bar, text=_name, padx=12, pady=6,
                         command=lambda n=_name: show_section(n))
        _btn.pack(side="left", padx=2)
        tab_buttons[_name] = _btn
    inner = sections["General"]

    def persist():
        # Sync live state (overlay position) into cfg first, so a
        # Settings save can never clobber a just-dragged position
        # with the stale one cfg was loaded with.
        if before_save is not None:
            try:
                before_save()
            except Exception:
                pass
        try:
            save_config(cfg)
        except Exception as exc:
            print(f"[warn] could not save config: {exc}")

    def changed(save=True):
        apply_style()
        if save:
            persist()

    row = 0

    def heading(text):
        nonlocal row
        _lbl = tk.Label(inner, text=text,
                        font=("Segoe UI", font_state["heading"], "bold"))
        _lbl.grid(row=row, column=0, columnspan=3, sticky="w",
                  padx=10, pady=(12, 4))
        heading_labels.append(_lbl)
        row += 1

    def slider(label, key, lo, hi, resolution, fmt="{:.2f}"):
        nonlocal row
        tk.Label(inner, text=label).grid(row=row, column=0, sticky="w",
                                       padx=10)
        var = tk.DoubleVar(value=safe_float(cfg.get(key, lo), lo))
        value_label = tk.Label(inner, text=fmt.format(var.get()), width=6)
        value_label.grid(row=row, column=2, padx=(0, 10))

        def on_slide(_value):
            cfg[key] = round(float(var.get()), 3)
            value_label.config(text=fmt.format(var.get()))
            changed(save=False)          # live preview, save on release

        scale = tk.Scale(inner, from_=lo, to=hi, resolution=resolution,
                         orient="horizontal", length=290, variable=var,
                         showvalue=False, command=on_slide)
        scale.grid(row=row, column=1, sticky="ew", pady=4)
        scale.bind("<ButtonRelease-1>", lambda _e: persist())
        row += 1
        return var

    def colour_row(label, get, set_):
        nonlocal row
        tk.Label(inner, text=label).grid(row=row, column=0, sticky="w",
                                       padx=10)
        button = tk.Button(inner, text=get(), bg=get(), width=16,
                           relief="groove")
        button._keep_bg = True   # theme must not repaint the swatch
        button.grid(row=row, column=1, sticky="w", pady=4)

        def pick():
            _rgb, hex_colour = colorchooser.askcolor(
                color=get(), parent=win, title=label)
            if hex_colour:
                set_(hex_colour)
                button.config(text=hex_colour, bg=hex_colour)
                changed()

        button.config(command=pick)
        row += 1
        return button

    # Controls below are created in their original order but each
    # block is routed into its tab; row counters resume per tab.
    _section_rows = {name: 0 for name in SETTINGS_SECTIONS}
    _current_section = ["General"]

    def section(name):
        nonlocal inner, row
        _section_rows[_current_section[0]] = row
        _current_section[0] = name
        inner = sections[name]
        row = _section_rows[name]

    section("General")
    heading("Visibility")
    poe_only = tk.BooleanVar(value=bool(cfg.get("only_show_in_poe", True)))

    def toggle_poe_only():
        cfg["only_show_in_poe"] = bool(poe_only.get())
        changed()

    tk.Checkbutton(
        inner, text="Only show overlay while Path of Exile 2 is focused",
        variable=poe_only, command=toggle_poe_only).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    tk.Label(inner, text="F10 = show/hide overlay. Overlay always "
                         "starts visible; F10 is session-only and "
                         "persists until you press F10 again (focus "
                         "changes never clear it). Cycle: auto -> "
                         "force hide/show -> auto. Settings open "
                         "always shows. F8 click-through, F9 Settings.",
             wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    section("Auto-hide")
    heading("Hide when a game window is open")
    hide_ui = tk.BooleanVar(value=bool(cfg.get("hide_when_ui_open", True)))

    def toggle_hide_ui():
        cfg["hide_when_ui_open"] = bool(hide_ui.get())
        print(f"[info] setting hide_when_ui_open={cfg['hide_when_ui_open']}")
        changed()

    tk.Checkbutton(
        inner, text="Hide overlay when a game UI window is open "
                    "(inventory/stash/tree/map/character/Last Bastion/Hire Units)",
        variable=hide_ui, command=toggle_hide_ui).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    tk.Label(inner, text="Calibrate each window below with it open "
                         "(tight box on its fixed header).",
             wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    slider("UI template threshold", "ui_template_threshold",
           0.50, 0.99, 0.01)
    # 1.1.5 speed sliders (apply live, no restart).
    section("Shades")
    heading("Detection speed")
    slider("Capture FPS (Shade/Eclipse speed)", "capture_fps",
           5, 30, 1, fmt="{:.0f}")
    section("Auto-hide")
    slider("UI check interval s (lower = faster hide)",
           "ui_check_interval_seconds", 0.03, 0.50, 0.01)
    # Live auto-hide readout (tuning): last ui_score / template
    # scores / visibility reason from the running overlay.
    ui_status_label = tk.Label(inner, text="UI auto-hide: (waiting)",
                               wraplength=660, justify="left")
    ui_status_label.grid(row=row, column=0, columnspan=3,
                         sticky="w", padx=10)
    row += 1

    def _poll_ui_status():
        try:
            if not win.winfo_exists():
                return
            if get_ui_status is not None:
                ui_status_label.config(text=get_ui_status())
            win.after(500, _poll_ui_status)
        except Exception:
            pass

    win.after(200, _poll_ui_status)
    _status = ui_template_status(cfg)
    tk.Label(inner, text="UI templates: " + "; ".join(
        f"{n}={_status[n]['label']}" for n in UI_TEMPLATE_NAMES),
        wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    # READY sound (pulse/flash removed in 1.1.10)
    section("Eclipse")
    heading("Eclipse READY alert")
    sound_on = tk.BooleanVar(value=bool(cfg.get("ready_sound_enabled", True)))

    def toggle_sound():
        cfg["ready_sound_enabled"] = bool(sound_on.get())
        print(f"[info] setting ready_sound_enabled={cfg['ready_sound_enabled']}")
        changed()

    tk.Checkbutton(inner, text="Play sound when Eclipse becomes READY",
                   variable=sound_on, command=toggle_sound).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    slider("READY sound volume", "ready_sound_volume", 0.0, 1.0, 0.05)
    tk.Label(inner, text="READY sound").grid(row=row, column=0,
                                             sticky="w", padx=10)
    # Dropdown: label shown, config
    # value (e.g. shadow_whisper) saved live via reverse map.
    _sound_labels = READY_SOUND_LABELS
    _label_to_key = {v: k for k, v in _sound_labels.items()}
    sound_var = tk.StringVar(
        value=_sound_labels[ready_sound_name(cfg)])

    def choose_sound(_selected=None):
        cfg["ready_sound"] = _label_to_key.get(
            sound_var.get(), "shadow_whisper")
        print(f"[info] setting ready_sound={cfg['ready_sound']}")
        prewarm_ready_sound(cfg)
        persist()

    sound_menu = tk.OptionMenu(
        inner, sound_var, *_sound_labels.values(),
        command=choose_sound)
    sound_menu.grid(row=row, column=1, sticky="w")
    tk.Button(inner, text="Test sound",
              command=lambda: play_ready_sound(cfg)).grid(
        row=row, column=2, sticky="w", padx=(0, 10))
    row += 1
    # READY flash (1.1.15): bright outer border around existing border.
    flash_on = tk.BooleanVar(
        value=bool(cfg.get("ready_flash_enabled", True)))

    def toggle_flash():
        cfg["ready_flash_enabled"] = bool(flash_on.get())
        print(f"[info] setting ready_flash_enabled="
              f"{cfg['ready_flash_enabled']}")
        changed()

    tk.Checkbutton(
        inner, text="Flash bright border around overlay when "
                    "Eclipse becomes READY",
        variable=flash_on, command=toggle_flash).grid(
        row=row, column=0, columnspan=2, sticky="w", padx=10)

    def test_flash():
        trigger = getattr(root, "_trigger_ready_flash", None)
        if trigger is not None:
            # Test even if toggle off: temporarily enable.
            was = cfg.get("ready_flash_enabled", True)
            cfg["ready_flash_enabled"] = True
            try:
                trigger()
            finally:
                cfg["ready_flash_enabled"] = was
        else:
            root._ready_flash_started = time.monotonic()
            apply_style()

    tk.Button(inner, text="Test flash", command=test_flash).grid(
        row=row, column=2, sticky="w", padx=(0, 10))
    row += 1
    slider("READY flash duration s", "ready_flash_seconds",
           0.3, 3.0, 0.1)
    slider("READY flash thickness px", "ready_flash_thickness",
           2, 16, 1, fmt="{:.0f}")
    colour_row("READY flash colour",
               lambda: cfg.get("ready_flash_colour", "#FFF3A0"),
               lambda c: cfg.__setitem__("ready_flash_colour", c))
    # Eclipse END sound: same 12 choices as READY (1.2.3).
    heading("Eclipse END alert")
    end_sound_on = tk.BooleanVar(
        value=bool(cfg.get("eclipse_end_sound_enabled", True)))

    def toggle_end_sound():
        cfg["eclipse_end_sound_enabled"] = bool(end_sound_on.get())
        print(f"[info] setting eclipse_end_sound_enabled="
              f"{cfg['eclipse_end_sound_enabled']}")
        changed()

    tk.Checkbutton(inner, text="Play sound when Eclipse ends",
                   variable=end_sound_on,
                   command=toggle_end_sound).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    slider("Eclipse END sound volume", "eclipse_end_sound_volume",
           0.0, 1.0, 0.05)
    tk.Label(inner, text="Eclipse END sound").grid(
        row=row, column=0, sticky="w", padx=10)
    _end_labels = ECLIPSE_END_SOUND_LABELS
    _end_label_to_key = {v: k for k, v in _end_labels.items()}
    end_sound_var = tk.StringVar(
        value=_end_labels[eclipse_end_sound_name(cfg)])

    def choose_end_sound(_selected=None):
        cfg["eclipse_end_sound"] = _end_label_to_key.get(
            end_sound_var.get(), "soul_release")
        print(f"[info] setting eclipse_end_sound="
              f"{cfg['eclipse_end_sound']}")
        prewarm_eclipse_end_sound(cfg)
        persist()

    tk.OptionMenu(inner, end_sound_var, *_end_labels.values(),
                  command=choose_end_sound).grid(
        row=row, column=1, sticky="w")
    tk.Button(inner, text="Test end sound",
              command=lambda: play_eclipse_end_sound(cfg)).grid(
        row=row, column=2, sticky="w", padx=(0, 10))
    row += 1
    # Updates + autostart
    section("General")
    heading("Updates & startup")
    tk.Label(inner, text=f"Version {APP_VERSION}").grid(
        row=row, column=0, sticky="w", padx=10)
    update_status = tk.Label(inner, text="", wraplength=380,
                             justify="left")
    update_status.grid(row=row, column=1, sticky="w")
    update_url = {"url": RELEASES_URL}

    def _check_update():
        print("[info] update check started (Settings button)")
        update_status.config(text="Checking...")
        def _work():
            result = check_for_update()
            print(f"[info] update check result: {result['status']} "
                  f"{result['message']}")
            def _show():
                update_status.config(text=result["message"])
                update_url["url"] = result["url"]
                if result["status"] == "update":
                    prompt_and_maybe_update(
                        result, parent=win,
                        quit_fn=lambda: root.after(0, root.destroy),
                        status_fn=lambda t: update_status.config(text=t))
            try:
                win.after(0, _show)
            except Exception:
                pass
        threading.Thread(target=_work, daemon=True).start()

    tk.Button(inner, text="Check for updates",
              command=_check_update).grid(row=row, column=2, sticky="w",
                                          padx=(0, 10))
    row += 1
    tk.Button(inner, text="Open GitHub Releases",
              command=lambda: __import__("webbrowser").open(
                  update_url["url"])).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    startup_check = tk.BooleanVar(
        value=bool(cfg.get("check_updates_on_startup", False)))

    def toggle_startup_check():
        cfg["check_updates_on_startup"] = bool(startup_check.get())
        print(f"[info] setting check_updates_on_startup={cfg['check_updates_on_startup']}")
        persist()

    tk.Checkbutton(inner, text="Check for updates on startup "
                               "(asks Update now / Later; never auto-installs)",
                   variable=startup_check,
                   command=toggle_startup_check).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    autostart_var = tk.BooleanVar(
        value=get_start_with_windows() if sys.platform == "win32"
        else bool(cfg.get("start_with_windows", False)))

    def toggle_autostart():
        cfg["start_with_windows"] = bool(autostart_var.get())
        print(f"[info] setting start_with_windows="
              f"{cfg['start_with_windows']}")
        if sys.platform == "win32":
            ok = set_start_with_windows(cfg["start_with_windows"])
            print(f"[info] start-with-Windows registry update ok={ok}")
        persist()

    tk.Checkbutton(inner, text="Start with Windows",
                   variable=autostart_var, command=toggle_autostart).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    tray_var = tk.BooleanVar(value=bool(cfg.get("show_tray_icon", True)))

    def toggle_tray():
        cfg["show_tray_icon"] = bool(tray_var.get())
        persist()
        print("[info] Tray icon setting saved - restart the overlay "
              "to apply.")

    tk.Checkbutton(
        inner, text="Show system tray icon (restart to apply)",
        variable=tray_var, command=toggle_tray).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    tk.Label(inner, text="Settings theme").grid(
        row=row, column=0, sticky="w", padx=10)
    theme_var = tk.StringVar(
        value=str(cfg.get("settings_theme", "system")).lower()
        if str(cfg.get("settings_theme", "system")).lower()
        in ("system", "light", "dark") else "system")

    def choose_theme():
        cfg["settings_theme"] = theme_var.get()
        apply_settings_theme(win, resolve_settings_theme(cfg))
        persist()

    theme_frame = tk.Frame(inner)
    theme_frame.grid(row=row, column=1, columnspan=2, sticky="w")
    for label, value in (("System", "system"), ("Light", "light"),
                         ("Dark", "dark")):
        tk.Radiobutton(theme_frame, text=label, value=value,
                       variable=theme_var,
                       command=choose_theme).pack(side="left")
    row += 1

    section("Display")
    heading("Overlay size & opacity")
    slider("Scale (font size)", "overlay_scale", 0.5, 2.5, 0.05)
    slider("Width px (0 = auto)", "overlay_width", 0, 700, 10,
           fmt="{:.0f}")
    slider("Overall opacity (incl. text)", "overlay_alpha", 0.2, 1.0, 0.05)
    slider("Background opacity (panel only)", "overlay_bg_opacity",
           0.0, 1.0, 0.0625)

    heading("Colours")
    colour_row("Background",
               lambda: cfg.get("overlay_bg_colour", "#101018"),
               lambda c: cfg.__setitem__("overlay_bg_colour", c))
    section("Eclipse")
    heading("Eclipse colours & indication")
    colour_row("Eclipse ACTIVE",
               lambda: cfg.get("eclipse_active_colour", "#D580FF"),
               lambda c: cfg.__setitem__("eclipse_active_colour", c))
    colour_row("Eclipse ACTIVE background",
               lambda: cfg.get("eclipse_active_bg_colour", "#5B2A86"),
               lambda c: cfg.__setitem__(
                   "eclipse_active_bg_colour", c))
    keep_active_bg = tk.BooleanVar(
        value=bool(cfg.get("keep_active_bg_colour", True)))

    def toggle_keep_active_bg():
        cfg["keep_active_bg_colour"] = bool(keep_active_bg.get())
        changed()

    tk.Checkbutton(
        inner,
        text="Keep ACTIVE background colour while Eclipse is active",
        variable=keep_active_bg,
        command=toggle_keep_active_bg).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    tk.Label(inner, text="Eclipse ACTIVE indication").grid(
        row=row, column=0, sticky="w", padx=10)
    active_style_var = tk.StringVar(value=eclipse_active_style(cfg))

    def choose_active_style():
        cfg["eclipse_active_style"] = active_style_var.get()
        changed()

    active_style_frame = tk.Frame(inner)
    active_style_frame.grid(row=row, column=1, columnspan=2, sticky="w")
    for label, value in (("Background colour", "bg"),
                         ("Frame around panel", "frame")):
        tk.Radiobutton(active_style_frame, text=label, value=value,
                       variable=active_style_var,
                       command=choose_active_style).pack(side="left")
    row += 1
    colour_row("ACTIVE frame colour",
               lambda: cfg.get("active_frame_colour", "#D580FF"),
               lambda c: cfg.__setitem__("active_frame_colour", c))
    slider("ACTIVE frame thickness px", "active_frame_thickness",
           1, 12, 1, fmt="{:.0f}")
    colour_row("Eclipse READY",
               lambda: cfg.get("eclipse_ready_colour", "#FFD75E"),
               lambda c: cfg.__setitem__("eclipse_ready_colour", c))
    keep_ready_bg = tk.BooleanVar(
        value=bool(cfg.get("keep_ready_bg_colour", True)))

    def toggle_keep_ready_bg():
        cfg["keep_ready_bg_colour"] = bool(keep_ready_bg.get())
        changed()

    tk.Checkbutton(
        inner,
        text="Keep READY background colour while Eclipse is ready "
             "(off = normal background)",
        variable=keep_ready_bg,
        command=toggle_keep_ready_bg).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    tk.Label(inner, text="Eclipse READY indication").grid(
        row=row, column=0, sticky="w", padx=10)
    ready_style_var = tk.StringVar(value=eclipse_ready_style(cfg))

    def choose_ready_style():
        cfg["eclipse_ready_style"] = ready_style_var.get()
        changed()

    ready_style_frame = tk.Frame(inner)
    ready_style_frame.grid(row=row, column=1, columnspan=2, sticky="w")
    for label, value in (("Background colour", "bg"),
                         ("Frame around panel", "frame")):
        tk.Radiobutton(ready_style_frame, text=label, value=value,
                       variable=ready_style_var,
                       command=choose_ready_style).pack(side="left")
    row += 1
    colour_row("READY frame colour",
               lambda: cfg.get("ready_frame_colour", "#FFD75E"),
               lambda c: cfg.__setitem__("ready_frame_colour", c))
    slider("READY frame thickness px", "ready_frame_thickness",
           1, 12, 1, fmt="{:.0f}")
    colour_row("Eclipse charging",
               lambda: cfg.get("eclipse_charging_colour", "#9a9ab0"),
               lambda c: (cfg.__setitem__("eclipse_charging_colour", c),
                          cfg.__setitem__("eclipse_cooldown_colour", c)))

    section("Shades")
    heading("Shade colour by count")
    enabled = tk.BooleanVar(value=bool(cfg.get("shade_colours_enabled", True)))

    def toggle_enabled():
        cfg["shade_colours_enabled"] = bool(enabled.get())
        changed()

    tk.Checkbutton(inner, text="Use a different colour per Shade count",
                   variable=enabled, command=toggle_enabled).grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    if not isinstance(cfg.get("shade_colours"), dict):
        cfg["shade_colours"] = dict(DEFAULT_CONFIG["shade_colours"])
    if not isinstance(cfg.get("shade_opacities"), dict):
        cfg["shade_opacities"] = dict(DEFAULT_CONFIG["shade_opacities"])
    tk.Label(inner, text="Opacity slider beside each colour: "
                         "1.00 = full colour, 0.00 = fades into "
                         "the panel. Dragging previews that count "
                         "on the overlay.",
             wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    for count in range(0, int(cfg.get("max_shades", 7)) + 1):
        # Colour picker + per-count opacity slider on one row.
        tk.Label(inner, text=f"Shades = {count}").grid(
            row=row, column=0, sticky="w", padx=10)

        def _raw_colour(n=count):
            colour = (cfg.get("shade_colours") or {}).get(str(n))
            return colour if is_hex_colour(colour) else \
                DEFAULT_CONFIG["shade_colours"].get(str(n), "#e8e8ff")

        def _blended(n=count):
            return shade_colour_for_count(
                dict(cfg, shade_colours_enabled=True), n)

        button = tk.Button(inner, text=_raw_colour(), bg=_blended(),
                           width=16, relief="groove")
        button._keep_bg = True   # theme must not repaint the swatch
        button.grid(row=row, column=1, sticky="w", pady=4)

        def pick(n=count, btn=button, raw=_raw_colour,
                 blended=_blended):
            _rgb, hex_colour = colorchooser.askcolor(
                color=raw(), parent=win, title=f"Shades = {n}")
            if hex_colour:
                cfg["shade_colours"][str(n)] = hex_colour
                btn.config(text=hex_colour, bg=blended())
                root._shade_preview_count = n
                changed()
                root._shade_preview_count = None
                apply_style()

        button.config(command=pick)
        opacity_frame = tk.Frame(inner)
        opacity_frame.grid(row=row, column=2, sticky="w",
                           padx=(0, 10))
        opacity_var = tk.DoubleVar(
            value=shade_opacity_for_count(cfg, count))
        opacity_label = tk.Label(
            opacity_frame, text=f"{opacity_var.get():.2f}", width=5)

        def on_opacity(_value, n=count, var=opacity_var,
                       lbl=opacity_label, btn=button,
                       blended=_blended):
            cfg["shade_opacities"][str(n)] = round(
                clamp01(var.get()), 3)
            lbl.config(text=f"{var.get():.2f}")
            btn.config(bg=blended())
            root._shade_preview_count = n
            changed(save=False)   # live preview, save on release

        def end_opacity(_event, n=count):
            root._shade_preview_count = None
            persist()
            apply_style()         # back to the real current count

        opacity_scale = tk.Scale(
            opacity_frame, from_=0.0, to=1.0, resolution=0.01,
            orient="horizontal", length=170, variable=opacity_var,
            showvalue=False, command=on_opacity)
        opacity_scale.pack(side="left")
        opacity_scale.bind("<ButtonRelease-1>", end_opacity)
        opacity_label.pack(side="left")
        row += 1

    section("Calibration")
    heading("Calibration (drag a box on a frozen screenshot)")
    tk.Label(inner, text="Get PoE 2 into the right state first, then click. "
                       "The overlay hides while you drag.",
             wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    buttons = [
        ("Buff region", "buff-region", None),
        ("Shade template (Shades up)", "shade-template", None),
        ("Eclipse active buff (Eclipse running)", "eclipse-active", None),
        ("Eclipse skill icon (incl. yellow border)", "eclipse-icon", None),
    ]
    for label, target, digit in buttons:
        tk.Button(inner, text=label, anchor="w",
                  command=lambda t=target, d=digit: launch_calibration(t, d)
                  ).grid(row=row, column=0, columnspan=3, sticky="ew",
                         padx=10, pady=1)
        row += 1
    # The 7 auto-hide window templates live on the Auto-hide tab,
    # each with its calibrated status next to the button.
    section("Auto-hide")
    heading("Window calibration")
    tk.Label(inner, text="Open the window in game first, then click "
                         "and drag a tight box on its FIXED header.",
             wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    _ui_labels = {"inventory": "Inventory", "stash": "Stash",
                  "tree": "Passive tree", "map": "Map / atlas",
                  "character": "Character",
                  "last_bastion": "Last Bastion",
                  "hire_units": "Hire Units"}
    _ui_status_now = ui_template_status(cfg)
    for _name in UI_TEMPLATE_NAMES:
        _target = "ui-" + _name.replace("_", "-")
        tk.Button(inner, text=f"Calibrate {_ui_labels[_name]} header",
                  anchor="w",
                  command=lambda t=_target: launch_calibration(t, None)
                  ).grid(row=row, column=0, columnspan=2, sticky="ew",
                         padx=10, pady=1)
        tk.Label(inner, text=_ui_status_now[_name]["label"]).grid(
            row=row, column=2, sticky="w", padx=(0, 10))
        row += 1
    section("Calibration")
    def _restore_defaults():
        from tkinter import messagebox
        if not messagebox.askyesno(
                "Restore my default settings",
                "Restore Stephane's saved settings/calibration from "
                "defaults/?\nCurrent config is backed up to "
                "config.pre-restore-backup.json. UI-template "
                "calibration is preserved.", parent=win):
            return
        try:
            if on_restore_defaults is not None:
                on_restore_defaults()
            else:
                cfg.clear()
                cfg.update(restore_default_settings())
                apply_style()
        except Exception as exc:
            messagebox.showerror("Restore failed", str(exc), parent=win)
            return
        # Rebuild Settings so every control shows restored values.
        on_close()
        open_settings_window(root, cfg, apply_style, launch_calibration,
                             before_save=before_save,
                             get_ui_status=get_ui_status,
                             on_restore_defaults=on_restore_defaults)

    section("General")
    heading("Defaults")
    tk.Button(inner, text="Restore my default settings",
              anchor="w", command=_restore_defaults).grid(
        row=row, column=0, columnspan=3, sticky="ew", padx=10, pady=4)
    row += 1
    section("Calibration")
    heading("Shade digit templates (1-7)")
    _dstatus = digit_template_status(
        BASE_DIR / cfg.get("digits_dir", "digits"),
        cfg.get("max_shades", 7))
    tk.Label(inner, text=_dstatus["label"]
             + ("  -  7 missing: 7 Shades may show as 2!"
                if "7" in _dstatus["missing"] else ""),
             wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    tk.Label(inner, text="Missing digits auto-learn: just play - "
                         "3 consistent OCR reads of e.g. 7 Shades save "
                         "digits/7.png automatically, no pausing to "
                         "calibrate. Manual option: get that many "
                         "Shades up, click its button, drag a tight "
                         "box on the number under the Shade icon. "
                         "(No digit 0: 0 Shades = icon absent, "
                         "no zero is displayed.)",
             wraplength=660, justify="left").grid(
        row=row, column=0, columnspan=3, sticky="w", padx=10)
    row += 1
    _digit_btns = tk.Frame(inner)
    _digit_btns.grid(row=row, column=0, columnspan=3, sticky="w",
                     padx=10, pady=2)
    for _d in expected_digit_templates(cfg.get("max_shades", 7)):
        _ok = _d in _dstatus["present"]
        tk.Button(
            _digit_btns,
            text=f"{chr(10003) if _ok else chr(10007)} "
                 f"Calibrate digit {_d}",
            command=lambda d=_d: launch_calibration("digit", d),
        ).pack(side="left", padx=2, pady=2)
    row += 1

    def on_close():
        # Clear the reference FIRST so F9/tray can always reopen,
        # and drop the global MouseWheel binding (it outlived the
        # window and errored on scroll after Close).
        if getattr(root, "_settings_win", None) is win:
            root._settings_win = None
        try:
            win.unbind_all("<MouseWheel>")
        except Exception:
            pass
        print("[info] Settings window closed")
        win.destroy()

    tk.Button(tab_bar, text="Close", padx=12, pady=6,
              command=on_close).pack(side="right", padx=2)
    show_section("Display")

    win.protocol("WM_DELETE_WINDOW", on_close)

    # Text scales with window size: debounced Configure handler
    # rescales named fonts, headings, tabs, slider lengths, wrap
    # widths and column minimums; body stays scrollable.
    _wrap_labels = []
    _scales = []

    def _collect(widget):
        try:
            if widget.winfo_class() == "Label" and \
                    int(widget.cget("wraplength") or 0) > 0:
                _wrap_labels.append(
                    (widget, int(widget.cget("wraplength"))))
            elif widget.winfo_class() == "Scale":
                _scales.append((widget, int(widget.cget("length"))))
        except Exception:
            pass
        for _child in widget.winfo_children():
            _collect(_child)

    _collect(holder)

    def _apply_font_scale():
        font_state["after"] = None
        try:
            if not win.winfo_exists():
                return
            sizes = settings_font_sizes(win.winfo_width(),
                                        win.winfo_height())
            if abs(sizes["scale"] - font_state["scale"]) < 0.02:
                return
            font_state.update(sizes)
            import tkinter.font as _tkfont
            for _fname in ("TkDefaultFont", "TkTextFont",
                           "TkMenuFont"):
                _tkfont.nametofont(_fname).configure(
                    size=sizes["base"])
            _tkfont.nametofont("TkHeadingFont").configure(
                size=sizes["base"] + 1)
            for _lbl in heading_labels:
                _lbl.config(font=("Segoe UI", sizes["heading"],
                                  "bold"))
            for _n, _b in tab_buttons.items():
                _b.config(font=("Segoe UI", sizes["tab"],
                                "bold" if _n == active_tab["name"]
                                else "normal"))
            for _lbl, _base in _wrap_labels:
                _lbl.config(wraplength=int(_base * sizes["scale"]))
            for _sc, _base in _scales:
                _sc.config(length=int(_base * sizes["scale"]))
            for _f in sections.values():
                _f.grid_columnconfigure(
                    0, minsize=int(350 * sizes["scale"]))
                _f.grid_columnconfigure(
                    1, minsize=int(300 * sizes["scale"]))
            win.update_idletasks()
            canvas.configure(scrollregion=canvas.bbox("all"))
        except Exception:
            pass

    def _on_resize(event):
        if event.widget is not win:
            return
        if font_state["after"] is not None:
            try:
                win.after_cancel(font_state["after"])
            except Exception:
                pass
        font_state["after"] = win.after(120, _apply_font_scale)

    win.bind("<Configure>", _on_resize)
    # Apply System/Light/Dark to every widget just built (live-switch
    # via the theme radios above re-runs this).
    apply_settings_theme(win, resolve_settings_theme(cfg))
    return win


def run_overlay(cfg: dict, open_settings_on_start: bool = False) -> None:
    import mss
    import tkinter as tk

    print(f"[info] PoE2 overlay version: {OVERLAY_VERSION}")

    templates = {}

    ui_template_mtimes = {}

    def reload_templates():
        templates["shade"] = load_template(cfg["shade_template"])
        templates["ready"] = load_template(cfg["eclipse_ready_template"])
        templates["cooldown"] = load_template(
            cfg["eclipse_cooldown_template"])
        templates["active"] = load_template(cfg["eclipse_active_template"])
        templates.update(load_ui_templates(cfg))
        for _n in UI_TEMPLATE_NAMES:
            _f = BASE_DIR / cfg.get(f"ui_{_n}_template", f"ui_{_n}.png")
            ui_template_mtimes[_n] = (_f.stat().st_mtime
                                      if _f.exists() else None)

    def reload_ui_templates_if_changed():
        # Calibration subprocess may save a template while we run;
        # pick it up without relaunch (mtime check per UI tick).
        changed = False
        for _n in UI_TEMPLATE_NAMES:
            _f = BASE_DIR / cfg.get(f"ui_{_n}_template", f"ui_{_n}.png")
            _mtime = _f.stat().st_mtime if _f.exists() else None
            if _mtime != ui_template_mtimes.get(_n):
                changed = True
        if changed:
            print("[info] UI template file(s) changed on disk - "
                  "reloading config + templates")
            _debug = cfg.get("debug")
            cfg.update(load_config())
            if _debug:
                cfg["debug"] = True
            reload_templates()

    reload_templates()
    if templates["shade"] is None:
        print(f"[warn] {cfg['shade_template']} not found next to the "
              "program. Right-click the overlay (or press "
              f"{cfg.get('settings_hotkey', 'f9').upper()}) or the tray "
              "icon -> Settings -> "
              "Calibration, or run --calibrate buff-region / "
              "shade-template. See README.md.")
    icon_region = cfg.get("eclipse_icon_region") or {}
    colour_enabled = int(icon_region.get("w", 0)) > 0 and int(icon_region.get("h", 0)) > 0
    if templates["active"] is not None:
        print("[info] Eclipse ACTIVE detection on (buff icon search in "
              "buff bar).")
    else:
        print("[warn] Eclipse buff template not calibrated - ACTIVE will "
              "never show. With Eclipse running, calibrate: "
              "python overlay.py --calibrate eclipse-active")
    if colour_enabled:
        print("[info] Eclipse READY/charging detection on (yellow Glory "
              f"bar around skill icon, region={icon_region}, "
              f"ready at glory>={min(float(cfg.get('eclipse_ready_glory_pct', 100.0)), 99.5)}%).")
    else:
        print("[info] Eclipse icon not calibrated - Glory-bar detection "
              "off. Calibrate (tight box incl. yellow border): "
              "python overlay.py --calibrate eclipse-icon")
        if templates["ready"] is None:
            print("[info] No legacy Eclipse template either - READY/"
                  "charging will use the legacy "
                  f"{cfg['cooldown_hotkey'].upper()} timer only. "
                  "Eclipse has no cooldown; calibrate eclipse-icon instead.")

    tess = find_tesseract(cfg.get("tesseract_cmd", ""))
    if tess:
        print(f"[info] Tesseract OCR: {tess}")
    else:
        print("[warn] Tesseract OCR not found (checked PATH and "
              "C:\\Program Files\\Tesseract-OCR) - Shade number will "
              "fall back to digit templates / assume-one. Install it or "
              "set tesseract_cmd in config.json.")
    smoother = ShadeSmoother(bool(cfg.get("shade_smoothing", True)),
                             int(cfg.get("shade_confirm_reads", 2)))
    _digit_status = digit_template_status(
        BASE_DIR / cfg["digits_dir"], cfg.get("max_shades", 7))
    present_digits = _digit_status["present"]
    if present_digits:
        print(f"[info] Digit templates calibrated for: "
              f"{''.join(present_digits)} (preferred over OCR)")
    if _digit_status["missing_needed"]:
        _miss = ",".join(_digit_status["missing_needed"])
        print(f"[warn] Digit template(s) MISSING: {_miss} - "
              f"{'7 Shades may show as 2. ' if '7' in _digit_status['missing_needed'] else ''}"
              f"Just play: 3 consistent OCR reads auto-learn the "
              f"missing digit (no need to pause at 7 Shades). "
              f"Manual option: Settings (F9) > Calibration > "
              f"'Calibrate digit "
              f"{_digit_status['missing_needed'][0]}'.")
    timer = CooldownTimer(duration=float(cfg["cooldown_seconds"]))
    # Restore the last position BEFORE the window is ever shown, and
    # track it explicitly from here on (see OverlayPositionSaver).
    restored_position = overlay_position_from_config(cfg)
    record_overlay_position(cfg, *restored_position)
    state = {"click_through": bool(cfg.get("click_through", False)),
             "was_ready": False, "dragging": False, "drag_until": 0.0,
             "eclipse_display": None,
             "hidden_poe_only": False,
             **initial_visibility_state(cfg),
             "ui_tracker": UiHideTracker(),
             "ui_score": None, "ui_template_score": None,
             "ui_template_scores": {}, "last_ui_log": 0.0,
             "last_tick_ms": 0.0, "shade_ms": 0.0, "ui_check_ms": 0.0,
             "last_ui_check": 0.0,
             "ready_tracker": ReadyTransitionTracker(),
             "eclipse_end_tracker": EclipseEndTransitionTracker(),
             "calibration": CalibrationSession(),
             "prev_eclipse_display": None,
             "tray_icon": None, "hotkey_listener": None,
             "keyboard_handles": [], "quitting": False,
             "position_saver": None,
             # <Configure> only counts once startup geometry is in
             # and the window is actually viewable (pre-map/withdrawn
             # configures can report 0,0 and must not overwrite the
             # restored position).
             "position_tracking_ready": False}

    root = tk.Tk()
    root.withdraw()  # stay hidden until restored geometry is applied
    root.title("PoE2 Shade / Eclipse overlay")
    root.overrideredirect(True)                 # borderless
    root.attributes("-topmost", True)
    root.geometry(format_overlay_geometry(*restored_position))
    # Smooth background opacity: two stacked windows. bg_window is
    # the panel (real per-window alpha = overall * bg opacity);
    # root is the text window on top, transparent-keyed on Windows
    # so only text pixels show. Created first so it starts below.
    bg_window = tk.Toplevel(root)
    bg_window.withdraw()
    bg_window.title("PoE2 Shade / Eclipse overlay background")
    bg_window.overrideredirect(True)
    bg_window.attributes("-topmost", True)
    bg_window.geometry(format_overlay_geometry(*restored_position))
    # Authoritative position tracker: debounced save while moving,
    # immediate save on drag release / quit (see quit_app).
    position_saver = OverlayPositionSaver(
        cfg, restored_position,
        scheduler=root.after, canceller=root.after_cancel)
    state["position_saver"] = position_saver
    # Last-resort save if the interpreter exits without quit_app
    # (no-op after a normal quit, which already flushed).
    atexit.register(lambda: position_saver.flush("exit"))
    bg_window.configure(
        bg=_valid_colour(cfg.get("overlay_bg_colour"), "#101018"))
    # Canvas overlay: panel rect (single-window fallback only),
    # READY/ACTIVE frame rect (hidden unless frame style + state), and
    # Shade/Eclipse text BOTH centred in the panel (anchor
    # "center", x = panel centre from compute_overlay_layout).
    canvas = tk.Canvas(root, highlightthickness=0, bd=0)
    canvas.pack(fill="both", expand=True)
    items = {
        "panel": canvas.create_rectangle(0, 0, 10, 10, outline=""),
        "flash": canvas.create_rectangle(0, 0, 10, 10, fill="",
                                         outline="", state="hidden"),
        "frame": canvas.create_rectangle(0, 0, 10, 10, fill="",
                                         outline="", state="hidden"),
        "shade": canvas.create_text(14, 10, anchor="center",
                                    text="SHADES: -"),
        "skill": canvas.create_text(
            14, 40, anchor="center",
            text=f"{cfg['skill_name'].upper()}: -"),
    }

    root._preferred_text_colours = {}

    def set_text(name, text, colour):
        # Remember the chosen colour: apply_overlay_style may override
        # it with contrasting text on the READY panel, and restores
        # this colour when Eclipse leaves READY / the toggle goes off.
        root._preferred_text_colours[name] = colour
        canvas.itemconfig(items[name], text=text, fill=colour)

    def apply_style():
        apply_overlay_style(root, canvas, items, cfg,
                            eclipse_display=state.get("eclipse_display"),
                            bg_window=bg_window,
                            position=position_saver.position)

    def trigger_ready_flash():
        """Start the outer READY flash + 30ms animation loop."""
        if not cfg.get("ready_flash_enabled", True):
            return False
        root._ready_flash_started = time.monotonic()
        if not state.get("window_shown"):
            show_overlay()
        apply_style()
        # Paint the first flash frame NOW (1.1.16): without this
        # the frame sat unpainted until the capture tick returned
        # and the event loop idled - in game that read as READY
        # arriving seconds late with no flash.
        root.update_idletasks()
        root.lift()
        _after = getattr(root, "_ready_flash_after", None)
        if _after is not None:
            try:
                root.after_cancel(_after)
            except Exception:
                pass

        def _animate():
            root._ready_flash_after = None
            apply_style()
            if ready_flash_intensity(
                    time.monotonic() - root._ready_flash_started,
                    ready_flash_seconds(cfg)) > 0:
                root._ready_flash_after = root.after(16, _animate)
            else:
                root._ready_flash_started = None
                apply_style()

        root._ready_flash_after = root.after(16, _animate)
        print("[info] READY flash: outer border flash started")
        return True

    root._trigger_ready_flash = trigger_ready_flash

    def hide_overlay():
        state["window_shown"] = False
        state["hidden_poe_only"] = True
        root.withdraw()
        bg_window.withdraw()
        bg_window._sync_state = "hidden"

    def show_overlay():
        state["window_shown"] = True
        state["hidden_poe_only"] = False
        root.deiconify()
        # Force the next apply_style to re-sync/show the panel
        # window underneath (it stays hidden at bg opacity 0).
        bg_window._sync_state = None
        apply_style()

    # First style pass, then ALWAYS show at startup (1.1.3: F10
    # state never persists; PoE-only/UI auto-hide resume once
    # PoE 2 is first focused).
    apply_style()
    root.update_idletasks()
    print(f"[info] restored overlay position "
          f"{restored_position[0]},{restored_position[1]}")
    print(f"[info] startup config: icon_region="
          f"{cfg.get('eclipse_icon_region')} alpha="
          f"{cfg.get('overlay_alpha')} bg_opacity="
          f"{cfg.get('overlay_bg_opacity')} buff_region="
          f"{cfg.get('buff_region')}")
    show_overlay()
    prewarm_ready_sound(cfg)
    prewarm_eclipse_end_sound(cfg)
    print("[info] overlay starts VISIBLE (F10 reset; PoE-only/UI "
          "auto-hide resume after PoE 2 is first focused)")
    state["position_tracking_ready"] = True

    # Drag to move (disabled while click-through is on, by definition).
    drag: dict = {}

    def on_press(event):
        # Screen coords: press may land on the text window (on a
        # glyph) or the background window (panel area, through the
        # keyed text window) - offsets must work for both. Anchor to
        # the tracked position, not winfo_x()/winfo_y() (they lag).
        # 1.1.10: clicking takes foreground focus from PoE 2, so
        # mark dragging BEFORE the next tick can hide the overlay
        # for "poe-not-focused" mid-drag.
        drag["dx"] = event.x_root - position_saver.position[0]
        drag["dy"] = event.y_root - position_saver.position[1]
        state["dragging"] = True
        state["drag_until"] = time.monotonic() + 2.0
        if not state.get("window_shown"):
            show_overlay()
        apply_style()
        root.lift(); bg_window.lift(); root.lift()

    def on_drag(event):
        if "dx" not in drag:
            on_press(event)
        state["dragging"] = True
        state["drag_until"] = time.monotonic() + 2.0
        x = event.x_root - drag["dx"]
        y = event.y_root - drag["dy"]
        # Track + debounce-save the live position, so quitting (or
        # crashing) mid/just-after a drag still keeps the new spot.
        position_saver.note(x, y)
        if not state.get("window_shown"):
            show_overlay()
        root.geometry(format_overlay_geometry(x, y))
        _layout = getattr(root, "_overlay_layout", None) or {}
        bg_window.geometry(format_overlay_geometry(
            x + int(_layout.get("panel_x0", 0)),
            y + int(_layout.get("panel_y0", 0)),
            max(1, int(_layout.get("panel_x1", bg_window.winfo_width()))
                - int(_layout.get("panel_x0", 0))),
            max(1, int(_layout.get("panel_y1", bg_window.winfo_height()))
                - int(_layout.get("panel_y0", 0)))))
        bg_window._sync_state = None  # re-sync z-order on release
        root.lift()

    def on_release(_event):
        state["dragging"] = False
        # Grace window: stay visible while focus returns to PoE 2.
        state["drag_until"] = time.monotonic() + 2.0
        drag.clear()
        if not state.get("window_shown"):
            show_overlay()
        apply_style()  # panel window back under text, exact size
        root.update_idletasks()
        root.lift(); bg_window.lift(); root.lift()
        # Redraw again shortly after release (focus/z-order settle).
        root.after(50, lambda: (show_overlay()
                                if not state.get("window_shown")
                                else apply_style()))
        # Save the tracked drag target immediately - NOT winfo_x/y,
        # which can still report the pre-drag spot at release time.
        position_saver.flush("drag release")

    def on_configure(event):
        # Any other move (window-manager snap, resize in Settings)
        # also updates the tracked position, debounced to disk.
        # Resize-only configures report the same x/y and are ignored.
        if event.widget is not root:
            return
        if not state.get("position_tracking_ready"):
            return
        try:
            if not root.winfo_viewable():
                return
        except Exception:
            return
        position_saver.note(event.x, event.y)

    def launch_calibration(target, digit=None):
        """Hide overlay+Settings, run drag-box calibration in a
        subprocess (same exe/source), then reload config/templates
        and RESTORE Settings.

        1.1.1 fixes: (a) wait 400ms after withdraw/hide before the
        subprocess screenshots, so Settings/overlay are not in the
        frozen screenshot covering the game UI being calibrated;
        (b) tick() is paused while calibrating so it cannot
        re-show the overlay over the calibration screen;
        (c) Settings is deiconified on finish AND cancel/failure
        (previously left withdrawn = unreachable until relaunch).
        """
        import subprocess
        win = getattr(root, "_settings_win", None)
        settings_was_open = False
        if win is not None:
            try:
                settings_was_open = bool(win.winfo_exists())
            except Exception:
                settings_was_open = False
        if not state["calibration"].start(target, settings_was_open):
            print("[warn] calibration already running; ignoring click")
            return
        print(f"[info] calibration start: target={target} "
              f"digit={digit} settings_was_open={settings_was_open}")
        position_saver.sync_to_config()
        preserved_position = position_saver.position
        try:
            save_config(cfg)
        except Exception as exc:
            print(f"[warn] calibration: pre-save failed: {exc}")
        if win is not None and settings_was_open:
            try:
                win.withdraw()
            except Exception:
                pass
        hide_overlay()
        root.update_idletasks()
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--calibrate", target]
        else:
            cmd = [sys.executable, str(BASE_DIR / "overlay.py"),
                   "--calibrate", target]
        if digit is not None:
            cmd.append(str(digit))

        def _spawn():
            print(f"[info] calibration subprocess: {' '.join(cmd)}")

            def _wait():
                rc = None
                try:
                    rc = subprocess.run(cmd, cwd=str(BASE_DIR)).returncode
                except Exception as exc:
                    print(f"[warn] calibration launch failed: {exc}")

                def _restore():
                    outcome = state["calibration"].finish()
                    debug = cfg.get("debug")
                    cfg.update(load_config())
                    if debug:
                        cfg["debug"] = True
                    position_saver.position = preserved_position
                    position_saver.sync_to_config()
                    reload_templates()
                    state["manual_visibility"] = None
                    state["ui_hidden"] = state["ui_tracker"].update(None)
                    state["eclipse_display"] = None
                    state["prev_eclipse_display"] = None
                    show_overlay()
                    if outcome["restore_settings"]:
                        # ALWAYS bring Settings back, saved or
                        # cancelled - this was the stuck-Settings bug.
                        open_settings_window(
                            root, cfg, apply_style, launch_calibration,
                            before_save=position_saver.sync_to_config,
                            get_ui_status=ui_status_text,
                            on_restore_defaults=restore_defaults)
                    print(f"[info] calibration finish: target={target} "
                          f"exit={rc} settings_restored="
                          f"{outcome['restore_settings']}, "
                          "config/templates reloaded")
                root.after(0, _restore)

            threading.Thread(target=_wait, daemon=True).start()

        # Let withdraw/hide actually leave the screen first.
        root.after(400, _spawn)

    def ui_status_text() -> str:
        scores = state.get("ui_template_scores") or {}
        fmt = lambda v: "None" if v is None else f"{v:.3f}"
        return ("UI auto-hide: templates=" + ", ".join(
                    f"{n}:{fmt(scores.get(n))}"
                    for n in UI_TEMPLATE_NAMES)
                + f" (threshold "
                  f"{safe_float(cfg.get('ui_template_threshold', 0.85), 0.85):.2f}) "
                  f"hidden={state.get('ui_hidden')} "
                  f"visible={state.get('overlay_visible')} "
                  f"reason={state.get('visibility_reason')}")

    def restore_defaults():
        debug = cfg.get("debug")
        new_cfg = restore_default_settings()
        cfg.clear(); cfg.update(new_cfg)
        if debug:
            cfg["debug"] = True
        position_saver.position = overlay_position_from_config(cfg)
        position_saver.sync_to_config()
        reload_templates()
        state.update(initial_visibility_state(cfg))
        state["ui_hidden"] = state["ui_tracker"].update(None)
        show_overlay()
        apply_style()
        print("[info] restore defaults applied: icon_region="
              f"{cfg.get('eclipse_icon_region')} alpha="
              f"{cfg.get('overlay_alpha')} bg_opacity="
              f"{cfg.get('overlay_bg_opacity')}")

    def show_settings():
        # Tray/hotkey thread -> hop onto the Tk thread. Even when
        # PoE-only visibility (or tray Hide) has the overlay hidden,
        # Settings must still come up.
        def _open():
            if not state.get("window_shown"):
                show_overlay()
            open_settings_window(
                root, cfg, apply_style, launch_calibration,
                before_save=position_saver.sync_to_config,
                get_ui_status=ui_status_text,
                on_restore_defaults=restore_defaults)
        root.after(0, _open)

    def quit_app():
        # Tray Quit / Esc / window close all land here: persist the
        # final position before anything is torn down (previously
        # quit saved nothing, so a move whose drag-release save was
        # stale/lost reverted on next launch).
        if state.get("quitting"):
            return
        state["quitting"] = True
        position_saver.flush("quit", force=True)
        stop_tray_icon(state.get("tray_icon"))
        listener = state.get("hotkey_listener")
        if listener is not None:
            listener.stop()
        if state.get("keyboard_handles"):
            try:
                import keyboard

                for handle in state["keyboard_handles"]:
                    keyboard.remove_hotkey(handle)
            except Exception:
                pass
        root.destroy()

    def _toggle_clickthrough():
        # Tk-thread only; tray/hotkey callers go through the
        # request wrapper / action queue below.
        state["click_through"] = not state["click_through"]
        set_click_through(root, state["click_through"])
        set_click_through(bg_window, state["click_through"])
        print(f"Click-through: {state['click_through']}")

    def request_toggle_clickthrough():
        root.after(0, _toggle_clickthrough)

    def toggle_visibility():
        # F10/tray state machine (next_manual_visibility).
        # 1.1.4: manual state persists until F10 again; PoE
        # focus changes must never clear force-show.
        state["startup_visible"] = False
        state["manual_visibility"] = next_manual_visibility(
            state.get("manual_visibility"),
            state.get("overlay_visible", True))
        print(f"[info] Show/Hide (F10/tray): manual_visibility="
              f"{state['manual_visibility']} "
              f"(None=auto PoE-only/UI, True=force show, "
              f"False=force hide)")

    def request_toggle_visibility():
        root.after(0, toggle_visibility)

    # Tray menu clicks land here via a queue polled on the Tk loop.
    tray_actions = queue.Queue()
    tray_handlers = {"settings": show_settings,
                     "toggle_visibility": toggle_visibility,
                     "toggle_clickthrough": _toggle_clickthrough,
                     "quit": quit_app}

    def poll_tray_actions():
        try:
            while True:
                dispatch_tray_action(tray_actions.get_nowait(),
                                     tray_handlers)
        except queue.Empty:
            pass
        root.after(100, poll_tray_actions)

    menu = tk.Menu(root, tearoff=0)
    menu.add_command(label="Settings...", command=show_settings)
    menu.add_command(label="Show/Hide overlay (F10)",
                     command=toggle_visibility)
    menu.add_command(label="Toggle click-through",
                     command=_toggle_clickthrough)
    menu.add_separator()
    menu.add_command(label="Quit", command=quit_app)

    def on_right_click(event):
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # Drag/right-click on BOTH windows: panel-area clicks fall
    # through the keyed text window onto the background window,
    # glyph clicks land on the text window.
    for widget in (root, canvas, bg_window):
        widget.bind("<ButtonPress-1>", on_press)
        widget.bind("<B1-Motion>", on_drag)
        widget.bind("<ButtonRelease-1>", on_release)
        widget.bind("<Button-3>", on_right_click)
    root.bind("<Configure>", on_configure)
    for widget in (root, bg_window):
        widget.bind("<Escape>", lambda _e: quit_app())
        widget.bind(f"<{str(cfg.get('settings_hotkey', 'f9')).upper()}>",
                    lambda _e: show_settings())
        widget.protocol("WM_DELETE_WINDOW", quit_app)

    # Global hotkeys: Win32 RegisterHotKey first (the keyboard
    # package hook silently fails without Administrator - that is
    # why F9 did nothing), keyboard package as fallback, tray icon
    # as the always-available route. Registration is logged.
    listener, kb_handles, _hotkey_results = register_global_hotkeys([
        (cfg["cooldown_hotkey"], timer.start, "legacy timer"),
        (cfg["clickthrough_hotkey"], request_toggle_clickthrough,
         "toggle click-through"),
        (cfg.get("settings_hotkey", "f9"), show_settings, "Settings"),
        (cfg.get("visibility_hotkey", "f10"),
         request_toggle_visibility, "show/hide overlay"),
    ])
    state["hotkey_listener"] = listener
    state["keyboard_handles"] = kb_handles

    # System tray icon (pystray thread -> action queue -> Tk loop).
    state["tray_icon"] = start_tray_icon(tray_actions, cfg)
    root.after(100, poll_tray_actions)

    if state["click_through"]:
        root.after(200, lambda: (set_click_through(root, True),
                                 set_click_through(bg_window, True)))

    sct = mss.mss()

    def schedule_next(tick_started):
        # Deadline scheduling (1.1.5): sleep only the remainder of
        # the frame budget, so effective fps matches capture_fps
        # instead of work-time + interval. Reads cfg live so the
        # Settings FPS slider applies without restart.
        elapsed_ms = (time.monotonic() - tick_started) * 1000.0
        state["last_tick_ms"] = elapsed_ms
        root.after(max(1, int(round(
            tick_interval_ms(cfg) - elapsed_ms))), tick)

    def tick():
        _tick_started = time.monotonic()
        try:
            if state["calibration"].active:
                # Frozen calibration screenshot is up: do not capture,
                # do not re-show overlay over it, do not fire cues.
                schedule_next(_tick_started)
                return
            # Visibility (single source: visibility_decision).
            settings_win = getattr(root, "_settings_win", None)
            settings_open = False
            if settings_win is not None:
                try:
                    settings_open = bool(settings_win.winfo_viewable())
                except Exception:
                    settings_open = False
            _fg_title = get_foreground_window_title()
            _poe_title = foreground_title_is_poe(_fg_title)
            _poe_fg = overlay_should_show(cfg, _fg_title)
            if _poe_title and state.get("startup_visible"):
                state["startup_visible"] = False
                print("[info] PoE 2 focused - startup-visible ended, "
                      "PoE-only/UI auto-hide now active")
            # 1.1.4: manual F10 state is NEVER cleared by focus
            # changes. In game PoE is always foreground, so the
            # old focus-clear instantly undid every F10 show.
            # UI-window auto-hide scoring (throttled). Scores are
            # computed whenever PoE 2 is foreground (even manual/
            # Settings, for the Settings readout + debug log), but
            # ui_hidden is only APPLIED in auto mode. Off-game
            # scores are meaningless (PowerShell scored 0.884) and
            # are never evaluated: tracker resets instead of
            # leaving stale ui_hidden=True.
            _now_ui = time.monotonic()
            _flash_active = (
                getattr(root, "_ready_flash_started", None) is not None)
            if (cfg.get("hide_when_ui_open", True) and _poe_title
                    and not _flash_active
                    and _now_ui - state.get("last_ui_check", 0.0)
                    >= ui_check_interval(cfg)):
                state["last_ui_check"] = _now_ui
                _ui_started = time.monotonic()
                try:
                    reload_ui_templates_if_changed()
                    if ui_needs_full_frame(cfg, templates):
                        _mon = sct.monitors[1]
                        _frame = grab_region(sct, {
                            "x": _mon["left"], "y": _mon["top"],
                            "w": _mon["width"], "h": _mon["height"]})
                        # Panel score only when heuristic can use it.
                        _score = (ui_panel_score(_frame[::4, ::4])
                                  if ui_heuristic_enabled(cfg)
                                  else None)
                        _scores = ui_template_scores(
                            _frame, templates, cfg,
                            origin=(_mon["left"], _mon["top"]),
                            early_exit=True)
                    else:
                        # Fast path (1.1.5): grab only each
                        # template's small search ROI.
                        _score = None
                        _scores = ui_template_scores_roi(
                            lambda r: grab_region(sct, r),
                            templates, cfg)
                    state["ui_score"] = _score
                    state["ui_check_ms"] = (
                        time.monotonic() - _ui_started) * 1000.0
                    state["ui_template_scores"] = _scores
                    _present = [v for v in _scores.values()
                                if v is not None]
                    _tmpl_best = max(_present) if _present else None
                    state["ui_template_score"] = _tmpl_best
                    _ui_open, _ui_trigger = ui_window_open(
                        cfg, _score, _scores)
                    if (state.get("manual_visibility") is None
                            and not settings_open):
                        state["ui_hidden"] = state["ui_tracker"].update(
                            _ui_open, ui_confirm_reads(cfg),
                            score=_score,
                            hide_confirm_reads=ui_hide_confirm_reads(cfg))
                    else:
                        state["ui_hidden"] = \
                            state["ui_tracker"].update(None)
                    if cfg.get("debug") and _now_ui - state.get(
                            "last_ui_log", 0.0) >= 2:
                        state["last_ui_log"] = _now_ui
                        print(f"[debug] ui check: ui_score={_score} "
                              f"ui_check_ms={state.get('ui_check_ms', 0):.1f} "
                              f"interval={ui_check_interval(cfg):.2f}s "
                              f"heuristic_enabled="
                              f"{ui_heuristic_enabled(cfg)} "
                              f"threshold={ui_panel_threshold(cfg):.2f} "
                              f"template_scores={_scores} "
                              f"template_threshold="
                              f"{ui_template_threshold(cfg):.2f} "
                              f"ui_open={_ui_open} "
                              f"trigger={_ui_trigger} "
                              f"ui_hidden={state['ui_hidden']} "
                              f"manual={state.get('manual_visibility')} "
                              f"settings_open={settings_open} "
                              f"fg_title={_fg_title!r}")
                except Exception as _exc:
                    print(f"[warn] UI-window check failed: {_exc}")
            elif not cfg.get("hide_when_ui_open", True) or not _poe_title:
                state["ui_hidden"] = state["ui_tracker"].update(None)
            _overlay_focused = False
            try:
                _focused = root.focus_get()
                _overlay_focused = _focused is not None and (
                    _focused in (root, canvas, bg_window)
                    or str(_focused).startswith(
                        (str(root), str(bg_window))))
            except Exception:
                _overlay_focused = False
            _drag_active = drag_visibility_active(
                state.get("dragging"), state.get("drag_until"),
                time.monotonic(), overlay_focused=_overlay_focused)
            should_show, _reason = visibility_decision(
                _poe_fg, state.get("manual_visibility"),
                settings_open=settings_open,
                ui_hidden=bool(state.get("ui_hidden")),
                startup_visible=bool(state.get("startup_visible")),
                dragging=_drag_active)
            if (should_show != state.get("overlay_visible")
                    or _reason != state.get("visibility_reason")):
                print(f"[info] visibility: "
                      f"{'shown' if should_show else 'hidden'} "
                      f"reason={_reason} ui_score={state.get('ui_score')} "
                      f"ui_hidden={state.get('ui_hidden')} "
                      f"manual={state.get('manual_visibility')} "
                      f"fg_title={_fg_title!r}")
            state["overlay_visible"] = should_show
            state["visibility_reason"] = _reason
            if not should_show:
                if state.get("window_shown"):
                    hide_overlay()
                schedule_next(_tick_started)
                return
            if not state.get("window_shown"):
                show_overlay()
                if state["click_through"]:
                    root.after(50, lambda: (
                        set_click_through(root, True),
                        set_click_through(bg_window, True)))
            # Capture extra rows below buff_region for the number strip
            # (digit sits under the icons; a tight buff-region box would
            # clip it). Icon search still sees the original region rows
            # first; Eclipse ACTIVE uses the un-extended frame below.
            _br = dict(cfg["buff_region"])
            _extra = int(cfg.get("buff_capture_extra_below_px", 48))
            buff_frame_ext = grab_region(
                sct, dict(_br, h=int(_br["h"]) + max(0, _extra)))
            buff_frame = buff_frame_ext[:int(_br["h"])]
            if templates["shade"] is None:
                state["eclipse_display"] = None
                set_text("shade", "SHADES: calibrate (right-click)",
                         shade_colour_for_count(cfg, None))
                apply_style()
                schedule_next(_tick_started)
                return
            smoother.enabled = bool(cfg.get("shade_smoothing", True))
            try:
                smoother.confirm = max(
                    1, int(cfg.get("shade_confirm_reads", 2)))
            except (TypeError, ValueError):
                smoother.confirm = 2
            _shade_started = time.monotonic()
            reading = read_shade_detailed(
                buff_frame_ext, templates["shade"], cfg)
            state["shade_ms"] = (time.monotonic()
                                 - _shade_started) * 1000.0
            if reading.truncated and time.monotonic() - state.get(
                    "last_trunc_warn", 0) >= 10:
                state["last_trunc_warn"] = time.monotonic()
                print("[warn] Shade number crop truncated - digit touches "
                      "crop bottom. Recalibrate buff-region taller: box "
                      "must extend ~30px BELOW the buff icons to include "
                      "the full number strip.")
            raw_count = reading.count
            count = smoother.update(raw_count)
            root._shade_count = count
            set_text("shade",
                     f"SHADES: {'?' if count is None else count}",
                     shade_colour_for_count(cfg, count))

            # ACTIVE: solely the Eclipse buff icon anywhere in buff bar.
            is_active = eclipse_is_active(
                buff_frame, templates["active"],
                float(cfg["eclipse_active_match_threshold"]))
            # READY vs charging: Glory-bar colour analysis of skill icon.
            colour = None
            icon_region = cfg.get("eclipse_icon_region") or {}
            colour_enabled = (int(icon_region.get("w", 0)) > 0
                              and int(icon_region.get("h", 0)) > 0)
            if colour_enabled:
                colour = classify_eclipse_icon(
                    grab_region(sct, icon_region), cfg)
            if colour is not None:
                detected = colour.state
            else:  # fallback: legacy template matching
                skill_frame = grab_region(sct, cfg["skill_region"])
                detected = eclipse_state(
                    skill_frame, templates["ready"], templates["cooldown"],
                    float(cfg["eclipse_match_threshold"]))
            remaining = timer.remaining()
            # Priority: ACTIVE > READY > charging.
            display = resolve_eclipse_display(is_active, detected, remaining)
            state["eclipse_display"] = display
            name = cfg["skill_name"].upper()
            if display == "active":
                ready_now = False
                set_text("skill", f"{name} ACTIVE", cfg["eclipse_active_colour"] if is_hex_colour(cfg.get("eclipse_active_colour")) else "#D580FF")
            elif display == "ready":
                ready_now = True
                set_text("skill", f"{name} READY", cfg["eclipse_ready_colour"] if is_hex_colour(cfg.get("eclipse_ready_colour")) else "#FFD75E")
            elif display == "charging":
                ready_now = False
                if colour is not None:
                    text = f"{name} {colour.glory_pct:.0f}%"
                elif detected == "unknown" and remaining:
                    text = f"{name}: {remaining:.1f}s"  # legacy timer
                else:
                    text = f"{name}: charging"
                set_text("skill", text, cfg["eclipse_charging_colour"]
                    if is_hex_colour(cfg.get("eclipse_charging_colour"))
                    else "#9a9ab0")
            else:  # unknown: not calibrated, timer never started
                ready_now = False
                set_text("skill", f"{name}: calibrate eclipse-icon", cfg["eclipse_charging_colour"]
                    if is_hex_colour(cfg.get("eclipse_charging_colour"))
                    else "#9a9ab0")

            # READY cue ordering (1.1.16): display text is already
            # set above; paint READY + start/paint flash FIRST,
            # sound last (async, pre-synthesized). Debug PNG writes
            # below must never sit between detection and paint.
            now = time.monotonic()
            if display != state.get("prev_eclipse_display"):
                print(f"[debug] eclipse transition: "
                      f"{state.get('prev_eclipse_display')} -> {display} "
                      f"(sound_enabled={cfg.get('ready_sound_enabled')})")
                state["prev_eclipse_display"] = display
            state["was_ready"] = ready_now
            _fired = state["ready_tracker"].update(display, now, cfg)
            if _fired["sound"] or _fired.get("flash"):
                print(f"[info] Eclipse READY cue fired: "
                      f"sound={_fired['sound']} flash={_fired.get('flash')}")
                apply_style()
                if _fired.get("flash"):
                    trigger_ready_flash()
                root.update_idletasks()
                if _fired["sound"]:
                    play_ready_sound(cfg)
            # Eclipse END cue: ACTIVE -> charging/ready, once,
            # cooldown in tracker; async pre-synthesized sound.
            if state["eclipse_end_tracker"].update(display, now, cfg):
                print("[info] Eclipse END cue fired: sound=True")
                root.update_idletasks()
                play_eclipse_end_sound(cfg)

            # Debug: every ~2s save the number crop + print exact values
            # Stephane can paste back (OCR raw, Eclipse yellow/glory).
            now_dbg = time.monotonic()
            if (cfg.get("debug")
                    and getattr(root, "_ready_flash_started", None) is None
                    and now_dbg - state.get("last_debug", 0) >= 2):
                state["last_debug"] = now_dbg
                try:
                    import cv2 as _cv2
                    dbg_dir = BASE_DIR / "debug"
                    dbg_dir.mkdir(exist_ok=True)
                    if reading.number_crop is not None:
                        _cv2.imwrite(str(dbg_dir / "shade_number_crop.png"),
                                     reading.number_crop)
                        prep = preprocess_for_ocr(reading.number_crop)
                        if prep is not None:
                            _cv2.imwrite(str(dbg_dir / "shade_number_ocr.png"),
                                         prep)
                    if colour_enabled:
                        _cv2.imwrite(str(dbg_dir / "eclipse_icon.png"),
                                     grab_region(sct, icon_region))
                    _cv2.imwrite(str(dbg_dir / "buff_region.png"), buff_frame)
                    m = reading.match
                    print(f"[debug] shades={count} raw_shades={raw_count} source={reading.source} "
                          f"match={None if m is None else (m.x, m.y, m.w, m.h, round(m.score, 3))} "
                          f"crop={None if reading.number_crop is None else reading.number_crop.shape} "
                          f"truncated={reading.truncated} "
                          f"ocr_raw={reading.ocr_raw} "
                          f"tesseract={find_tesseract(cfg.get('tesseract_cmd', '')) or 'NOT FOUND'} "
                          f"eclipse_active={is_active} "
                          f"arc_fraction={None if colour is None else round(colour.arc_fraction, 4)} "
                          f"arc_inset={None if colour is None else colour.arc_inset} "
                          f"contiguous_arc={None if colour is None else round(colour.contiguous_arc_fraction, 4)} "
                          f"yellow_fraction={None if colour is None else round(colour.yellow_fraction, 4)} "
                          f"glory_pct={None if colour is None else round(colour.glory_pct, 1)} "
                          f"eclipse_state={detected} display={display} "
                          f"icon_region={icon_region} "
                          f"ready_threshold_pct={min(float(cfg.get('eclipse_ready_glory_pct', 100.0)), 99.5)} "
                          f"full_arc={cfg.get('eclipse_full_arc_fraction')} "
                          f"hsv_low={cfg.get('eclipse_yellow_hsv_low')} "
                          f"alpha={cfg.get('overlay_alpha')} "
                          f"bg_opacity={cfg.get('overlay_bg_opacity')} "
                          f"ui_score={state.get('ui_score')} "
                          f"ui_template_score={state.get('ui_template_score')} "
                          f"ui_hidden={state.get('ui_hidden')} "
                          f"ui_template_scores={state.get('ui_template_scores')} "
                          f"capture_fps={capture_fps(cfg):.0f} "
                          f"tick_ms={state.get('last_tick_ms', 0):.1f} "
                          f"shade_ms={state.get('shade_ms', 0):.1f} "
                          f"ui_check_ms={state.get('ui_check_ms', 0):.1f} "
                          f"visible={state.get('overlay_visible')} "
                          f"reason={state.get('visibility_reason')} "
                          f"manual={state.get('manual_visibility')} "
                          f"startup_visible={state.get('startup_visible')} "
                          f"fg_title={get_foreground_window_title()!r}")
                except Exception as exc:
                    print(f"[debug] failed: {exc}")

            apply_style()
        except Exception as exc:
            print(f"[warn] capture tick failed: {exc}")
        schedule_next(_tick_started)

    print("Overlay running. Drag to move, tray icon (bottom-right) "
          "or right-click or "
          f"{str(cfg.get('settings_hotkey', 'f9')).upper()} = Settings, "
          "Esc (when focused) / tray Quit to quit, "
          f"{cfg['cooldown_hotkey'].upper()} = legacy timer, "
          f"{cfg['clickthrough_hotkey'].upper()} = toggle click-through.")
    print(f"[info] Hotkeys: {str(cfg.get('visibility_hotkey','f10')).upper()}"
          " show/hide, F8 click-through, F9 Settings.")
    print(f"[info] v1.1 settings: ready_sound="
          f"{cfg.get('ready_sound_enabled')} "
          f"({ready_sound_name(cfg)}, vol="
          f"{cfg.get('ready_sound_volume')}) eclipse_end_sound="
          f"{cfg.get('eclipse_end_sound_enabled')} "
          f"({eclipse_end_sound_name(cfg)}, vol="
          f"{cfg.get('eclipse_end_sound_volume')}) hide_when_ui_open="
          f"{cfg.get('hide_when_ui_open')} "
          f"ui_heuristic_enabled={ui_heuristic_enabled(cfg)} "
          f"ui_panel_threshold="
          f"{cfg.get('ui_panel_threshold')} ui_template_threshold="
          f"{cfg.get('ui_template_threshold')}")
    print(f"[info] speed: capture_fps={capture_fps(cfg):.0f} "
          f"tick={tick_interval_ms(cfg)}ms "
          f"ui_check_interval={ui_check_interval(cfg):.2f}s "
          f"ui_hide_confirm={ui_hide_confirm_reads(cfg)} "
          f"ui_show_confirm={ui_confirm_reads(cfg)} "
          f"shade_confirm={cfg.get('shade_confirm_reads')}")
    if cfg.get("check_updates_on_startup", False):
        def _startup_update():
            result = check_for_update()
            print(f"[info] {result['message']} {result['url']}")
            if result["status"] == "update":
                def _notify():
                    try:
                        prompt_and_maybe_update(
                            result,
                            quit_fn=lambda: root.after(0, root.destroy))
                    except Exception:
                        pass
                root.after(0, _notify)
        threading.Thread(target=_startup_update, daemon=True).start()
    if open_settings_on_start:
        root.after(300, show_settings)
    root.after(100, tick)
    root.mainloop()


# --------------------------------------------------------------------------
# Self-test (synthetic fixture, headless - no game, no display needed)
# --------------------------------------------------------------------------

def _synthetic_icon(seed_colour, size=40):
    """A distinctive fake buff icon (so template matching has texture)."""
    import cv2
    import numpy as np

    rng = np.random.default_rng(seed_colour)
    icon = np.zeros((size, size, 3), dtype=np.uint8)
    icon[:] = seed_colour
    for _ in range(14):
        cv2.circle(icon, (int(rng.integers(4, size - 4)),
                          int(rng.integers(4, size - 4))),
                   int(rng.integers(2, 6)),
                   tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
    cv2.rectangle(icon, (0, 0), (size - 1, size - 1), (255, 255, 255), 1)
    return icon


def _draw_digit(canvas, digit: str, x: int, y: int, scale: float = 0.7):
    import cv2

    cv2.putText(canvas, digit, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale,
                (255, 255, 255), 2, cv2.LINE_AA)


def run_self_test() -> int:
    import cv2
    import numpy as np

    failures = []

    def check(name, condition):
        print(f"  {'PASS' if condition else 'FAIL'}  {name}")
        if not condition:
            failures.append(name)

    print("Self-test: synthetic buff bar / skill bar (no game involved)")
    cfg = load_config(Path("/nonexistent-config.json"))  # defaults
    # Config compatibility: an older config.json (regions/templates set,
    # newer keys absent) must keep its values, defaults fill the gaps.
    import tempfile as _tf
    with _tf.TemporaryDirectory() as _tmp:
        _old = Path(_tmp) / "config.json"
        _old.write_text(json.dumps({
            "buff_region": {"x": 11, "y": 22, "w": 777, "h": 66},
            "shade_template": "template.png",
            "eclipse_gray_saturation_threshold": 45.0,
        }), encoding="utf-8")
        _merged = load_config(_old)
        check("old config.json preserved + defaults merged",
              _merged["buff_region"] == {"x": 11, "y": 22, "w": 777, "h": 66}
              and _merged["eclipse_active_template"] == "eclipse_active.png"
              and "eclipse_icon_region" in _merged)
    cfg["number_offset"] = {"x": 20, "y": 42, "w": 38, "h": 24}
    cfg["assume_one_if_no_number"] = False

    shade_icon = _synthetic_icon(90)
    other_icon = _synthetic_icon(30)

    # Fake buff bar: other buffs first, Shade icon NOT in a fixed slot,
    # stack number "12" at its bottom-right.
    bar = np.full((90, 900, 3), 25, dtype=np.uint8)
    bar[10:50, 10:50] = other_icon
    bar[10:50, 60:100] = _synthetic_icon(55)
    shade_x, shade_y = 210, 10                      # moved along the bar
    bar[shade_y:shade_y + 40, shade_x:shade_x + 40] = shade_icon
    _draw_digit(bar, "1", shade_x + 22, shade_y + 62)
    _draw_digit(bar, "2", shade_x + 40, shade_y + 62)

    match = find_template(bar, shade_icon, cfg["match_threshold"])
    check("Shade icon found away from slot 1 (moving buff)",
          match is not None and abs(match.x - shade_x) <= 1
          and abs(match.y - shade_y) <= 1)

    # Digit-template fallback: build templates from the same rendering.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        digits_dir = Path(tmp)
        for d in "12":
            tile = np.full((24, 16, 3), 25, dtype=np.uint8)
            _draw_digit(tile, d, 2, 20)
            cv2.imwrite(str(digits_dir / f"{d}.png"), tile)
        crop = crop_relative(bar, match, cfg["number_offset"])
        number = digit_template_digits(crop, digits_dir, threshold=0.6, max_shades=99)
        _n2, _dbg = digit_template_digits_debug(crop, digits_dir, 0.6, max_shades=99)
        check(f"digit-template debug scores reported ({_dbg})",
              _n2 == 12 and "1:" in _dbg and "2:" in _dbg)
        check(f"stack number read via digit templates (got {number}, want 12)",
              number == 12)

    # Icon absent -> 0 Shades.
    empty_bar = np.full((90, 900, 3), 25, dtype=np.uint8)
    empty_bar[10:50, 10:50] = other_icon
    check("no Shade icon -> 0 Shades",
          read_shade_count(empty_bar, shade_icon, cfg) == 0)

    # Icon present, number unreadable, assume-one on -> 1.
    cfg_one = dict(cfg, assume_one_if_no_number=True)
    check("icon present, no number, assume-one -> 1",
          read_shade_count(bar, shade_icon, cfg_one,
                           ocr_fn=lambda _c: None) == 1)

    # Real-crop fixture (Stephane 2026-12-23): 85px icon, white "2"
    # (8x12 bitmap below, extracted from his crop) centred in black strip
    # UNDER icon at x37-44, y84-95 relative to icon top-left.
    digit2 = [".#####..", "#######.", "##..###.", ".....##.", ".....##.",
              "....###.", "....##..", "...###..", "..###...", ".###....",
              "########", "########"]
    real_icon = _synthetic_icon(77, size=85)
    real_bar = np.zeros((150, 500, 3), dtype=np.uint8)
    real_bar[10:95, 200:285] = real_icon
    for dy, row in enumerate(digit2):
        for dx, ch in enumerate(row):
            if ch == "#":
                real_bar[10 + 84 + dy, 200 + 37 + dx] = (255, 255, 255)
    cfg_real = load_config(Path("/nonexistent-config.json"))
    cfg_real["assume_one_if_no_number"] = False
    # His existing config still carries the OLD pixel offset: must be ignored.
    assert cfg_real["number_offset"] == OLD_NUMBER_OFFSET
    with tempfile.TemporaryDirectory() as tmp:
        tile = np.zeros((12, 8, 3), dtype=np.uint8)
        for dy, row in enumerate(digit2):
            for dx, ch in enumerate(row):
                if ch == "#":
                    tile[dy, dx] = (255, 255, 255)
        cv2.imwrite(str(Path(tmp) / "2.png"), tile)
        cfg_real["digits_dir"] = tmp
        reading = read_shade_detailed(real_bar, real_icon, cfg_real)
        check(f"real crop layout: SHADES reads 2 (got {reading.count}, "
              f"source={reading.source}, ocr={reading.ocr_raw})",
              reading.count == 2)
        prep = preprocess_for_ocr(reading.number_crop)
        check("real digit OCR preprocessing: binary, digit is minority",
              prep is not None and set(np.unique(prep)) <= {0, 255}
              and (prep == 0).mean() < 0.5)

    # Truncated number crop fix (Stephane 2026-12-23): his debug crop
    # was 38x22, digit "5" starting at row 12, bottom half cut off.
    # His digit templates: 2.png 10x14, 3.png 10x16 (fixtures/).
    _trunc = cv2.imread(str(fixture_path("shade_number_crop_truncated.png")))
    check("his truncated crop flagged (digit touches bottom)",
          _trunc is not None and number_crop_truncated(_trunc))
    _full = np.zeros((40, 38, 3), dtype=np.uint8)
    _full[12:26, 14:22] = 255
    check("full digit with padding below not flagged truncated",
          not number_crop_truncated(_full))
    # Simulated bar at his scale: 68x66 template, digit top 12px into
    # the number crop (icon-relative y=74), templates 2/3 from fixtures.
    _icon68 = _synthetic_icon(91, size=66)
    _icon68 = cv2.resize(_icon68, (68, 66))
    with tempfile.TemporaryDirectory() as _td:
        for _d in "23":
            _t = cv2.imread(str(fixture_path(f"shade_digit_{_d}.png")))
            cv2.imwrite(str(Path(_td) / f"{_d}.png"), _t)
        for _want in (2, 3):
            _bar = np.zeros((140, 500, 3), dtype=np.uint8)
            _bar[8:74, 490 - 300:490 - 300 + 68] = _icon68
            _tmpl = cv2.imread(str(fixture_path(f"shade_digit_{_want}.png")))
            _th, _tw = _tmpl.shape[:2]
            _dx = 190 + 34 - _tw // 2
            _bar[8 + 74:8 + 74 + _th, _dx:_dx + _tw] = _tmpl
            _cfg = load_config(Path("/nonexistent-config.json"))
            _cfg["assume_one_if_no_number"] = False
            _cfg["digits_dir"] = _td
            _r = read_shade_detailed(_bar, _icon68, _cfg)
            check(f"his digit templates: full {_want} reads {_want} "
                  f"(got {_r.count}, crop="
                  f"{None if _r.number_crop is None else _r.number_crop.shape}, "
                  f"truncated={_r.truncated}, {_r.ocr_raw})",
                  _r.count == _want and not _r.truncated
                  and _r.number_crop is not None
                  and _r.number_crop.shape[0] >= 36)
            # Same bar clipped at old crop bottom -> truncation flagged.
            _clip = _bar[:8 + 62 + 22].copy()
            _rc = read_shade_detailed(_clip, _icon68, _cfg)
            check(f"clipped bar ({_want}) flagged truncated",
                  _rc.truncated)

    # Real buff bar (Stephane 2026-12-23, fixtures/buff_region_real.png
    # 1017x116): icons y8-76, digits y85-98; Shade icon x392-460 with
    # "3" under it, next icon x488-556 with "4". Even with a STALE
    # config (old frac y=0.94/h=0.34 + legacy {w:38,h:22} offset, the
    # geometry that produced his 38x22 half-digit crop), the enforced
    # crop must contain the FULL digit, truncated=False, and read 3
    # with his digit templates. No recalibration needed.
    _real_bar = cv2.imread(str(fixture_path("buff_region_real.png")))
    _trunc4 = cv2.imread(str(fixture_path("shade_number_crop_truncated_4.png")))
    check("his truncated 4 crop (38x22) flagged truncated",
          _trunc4 is not None and _trunc4.shape[:2] == (22, 38)
          and number_crop_truncated(_trunc4))
    with tempfile.TemporaryDirectory() as _td2:
        for _d in "23":
            _t = cv2.imread(str(fixture_path(f"shade_digit_{_d}.png")))
            cv2.imwrite(str(Path(_td2) / f"{_d}.png"), _t)
        for _label, _mx, _want in (("shade-3", 392, 3),
                                   ("next-4", 488, None)):
            _stale = load_config(Path("/nonexistent-config.json"))
            _stale["number_offset_frac"] = {"x": 0.22, "y": 0.94,
                                            "w": 0.56, "h": 0.34}
            _stale["number_offset"] = {"x": 15, "y": 62, "w": 38, "h": 22}
            _stale["digits_dir"] = _td2
            _stale["assume_one_if_no_number"] = False
            _crop = number_crop(_real_bar, Match(1.0, _mx, 8, 68, 66),
                                _stale)
            _gray = cv2.cvtColor(_crop, cv2.COLOR_BGR2GRAY)
            _ys, _xs = np.where(_gray > 150)
            check(f"real bar {_label}: stale config still full-digit crop "
                  f"(crop={_crop.shape}, digit rows "
                  f"{int(_ys.min())}..{int(_ys.max())}, "
                  f"truncated={number_crop_truncated(_crop)})",
                  _crop.shape[0] >= 36
                  and not number_crop_truncated(_crop)
                  and int(_ys.max()) < _crop.shape[0] - 4)
            if _want is not None:
                _val, _dbg = digit_template_digits_debug(
                    _crop, Path(_td2), 0.35, max_shades=7)
                check(f"real bar {_label}: reads {_want} with his "
                      f"templates (got {_val}, {_dbg})",
                      _val == _want)

    # OCR ensemble vote + isolation (digit misread fix 2026-12-23).
    winner, weights = _vote_ocr_results(
        [("a", 7, 40), ("b", 1, 90), ("c", 1, 80), ("d", 7, 30),
         ("e", None, -1), ("f", 1, 60)])
    check(f"OCR majority vote beats misreads (got {winner}, {weights})",
          winner == 1)
    # Neighbouring bright bars at crop edges must be isolated away.
    noisy = np.zeros((22, 54, 3), dtype=np.uint8)
    noisy[:, 0:3] = 255; noisy[:, -3:] = 255     # neighbour buff edges
    for dy, row in enumerate(digit2):
        for dx, ch in enumerate(row):
            if ch == "#":
                noisy[4 + dy, 23 + dx] = (255, 255, 255)
    isolated = isolate_number_crop(noisy)
    check(f"isolate_number_crop trims neighbours (w={isolated.shape[1]})",
          isolated.shape[1] < 30)
    variants = ocr_variants(isolated)
    check(f"OCR ensemble variants built ({len(variants)})",
          len(variants) >= 10
          and all(v[1].size > 0 for v in variants))
    # Smoothing: single flicker ignored, confirmed change shows, 0 resets.
    sm = ShadeSmoother(True, 2)
    seq = [sm.update(v) for v in (7, 7, 3, 7, 3, 3, 0, 5)]
    check(f"Shade smoothing sequence (got {seq})",
          seq == [7, 7, 7, 7, 7, 3, 0, 5])
    check("Shade smoothing disabled passes through",
          ShadeSmoother(False, 2).update(4) == 4)
    # --- Max-Shades cap + template acceptance (Stephane 2026-12-23) ---
    # Real debug at 1 Shade: templates[1:0.46 4:0.44 ...] rejected by
    # old 0.80 floor; OCR vote[1:7.6,4:2.9,41:8.4] -> displayed 41.
    # Max Shades is 7, so 41 must be discarded and 1 must win.
    check("default max_shades is 7", cfg["max_shades"] == 7)
    check("default digit_template_threshold is 0.35",
          cfg["digit_template_threshold"] == 0.35)
    his_results = [("thr70x4", 1, 30), ("thr70x8", 41, 65),
                   ("thr110x4", 1, 44), ("thr110x8", 41, 73),
                   ("thr160x4", 1, 44), ("thr160x8", 41, 73),
                   ("thr110x6psm10", 1, 69), ("thr110x6psm13", 41, 76),
                   ("thr110x6psm7", 1, 69), ("grayx6psm8", 4, 0),
                   ("thr110x6close", 4, 89), ("thr90x6wob", 41, 55)]
    his_winner, his_weights = _vote_ocr_results(his_results, max_shades=7)
    check(f"his debug vote filtered >7 -> 1 (got {his_winner}, {his_weights})",
          his_winner == 1 and 41 not in his_weights)
    check("vote all implausible -> None",
          _vote_ocr_results([("a", 41, 99), ("b", 12, 99)], 7)[0] is None)
    check(">7 rejected, 7 accepted (plausibility)",
          not _plausible_shades(41, 7) and not _plausible_shades(8, 7)
          and _plausible_shades(7, 7) and _plausible_shades(0, 7))
    acc, best_d, best_s, margin, reason = _accept_template_scores(
        {"1": 0.46, "2": 0.29, "3": 0.30, "4": 0.44, "5": 0.30,
         "6": 0.19}, threshold=0.35, max_shades=7)
    check(f"his template scores -> accept 1 (best={best_d} {best_s} "
          f"margin={margin:.2f} {reason})",
          acc == "1" and reason == "accepted")
    check("template tie rejected",
          _accept_template_scores({"1": 0.5, "4": 0.5}, 0.35, 7)[0] is None)
    check("template below floor rejected, best kept",
          _accept_template_scores({"1": 0.30, "4": 0.20}, 0.35, 7)[:2]
          == (None, "1"))
    check("template digit >max excluded (8 with max 7)",
          _accept_template_scores({"8": 0.99, "1": 0.46}, 0.35, 7)[0] == "1")
    # Degraded synthetic digits: templates at one scale, candidates
    # scaled/shifted/blurred - shape matching must still classify 1-6.
    with tempfile.TemporaryDirectory() as tmp:
        ddir = Path(tmp)
        for d in "123456":
            tile = np.zeros((28, 20, 3), dtype=np.uint8)
            _draw_digit(tile, d, 3, 24, scale=0.9)
            cv2.imwrite(str(ddir / f"{d}.png"), tile)
        degraded_ok = True
        for d in "123456":
            cand = np.zeros((22, 54, 3), dtype=np.uint8)
            _draw_digit(cand, d, 22, 19, scale=0.62)   # smaller + offset
            cand = cv2.GaussianBlur(cand, (3, 3), 0)
            got, dbg = digit_template_digits_debug(cand, ddir, 0.35, 7)
            if got != int(d):
                degraded_ok = False
                print(f"    degraded {d} -> {got} ({dbg})")
        check("degraded/scaled synthetic digits 1-6 classify correctly",
              degraded_ok)
    # 2<->3 confusion (Stephane 2026-12-23): real 2 scored
    # 2:0.77 3:0.79, real 3 scored 2:0.79 3:0.75 under stretched-
    # canvas Dice. Aspect-preserved strict scoring must separate
    # small/degraded 2 and 3 with a clear margin, both directions.
    with tempfile.TemporaryDirectory() as tmp:
        ddir = Path(tmp)
        for d in "1234567":
            tile = np.zeros((20, 16, 3), dtype=np.uint8)
            _draw_digit(tile, d, 3, 16, scale=0.5)
            cv2.imwrite(str(ddir / f"{d}.png"), tile)
        templates23 = {d: cv2.imread(str(ddir / f"{d}.png"))
                       for d in "23"}
        ok23, margins23 = True, []
        for want in "23":
            for scale in (0.35, 0.42, 0.5, 0.62):
                for blur in (False, True):
                    cand = np.zeros((22, 54, 3), dtype=np.uint8)
                    _draw_digit(cand, want, 22, 19, scale=scale)
                    if blur:
                        cand = cv2.GaussianBlur(cand, (3, 3), 0)
                    got, dbg = digit_template_digits_debug(
                        cand, ddir, 0.35, 7)
                    strict = _strict_digit_scores(
                        _candidate_digit_crops(cand)[0][1], templates23)
                    margins23.append(abs(strict["2"] - strict["3"]))
                    if got != int(want):
                        ok23 = False
                        print(f"    2/3 want {want} scale {scale} "
                              f"blur {blur} -> {got} ({dbg})")
        check(f"small/degraded 2 vs 3 classify correctly, strict "
              f"margin>0.03 (min {min(margins23):.3f})",
              ok23 and min(margins23) > 0.03)
        # Real extracted "2" bitmap must beat a synthetic "3" template
        # in the strict pairwise discriminator.
        real2 = np.zeros((12, 8, 3), dtype=np.uint8)
        for dy, row in enumerate(digit2):
            for dx, ch in enumerate(row):
                if ch == "#":
                    real2[dy, dx] = (255, 255, 255)
        strict_real = _strict_digit_scores(real2, templates23)
        check(f"real '2' bitmap strict-beats synthetic '3' "
              f"({strict_real})",
              strict_real["2"] > strict_real["3"] + 0.03)
        # His swapped score patterns are close calls (margin<0.05),
        # which is exactly when the strict stage must engage.
        for scores in ({"1": 0.74, "2": 0.77, "3": 0.79, "4": 0.57,
                        "5": 0.72, "6": 0.64},
                       {"1": 0.78, "2": 0.79, "3": 0.75, "4": 0.67,
                        "5": 0.67, "6": 0.59}):
            _a, _b, _s, _m, _r = _accept_template_scores(
                scores, 0.35, 7)
            assert _m < 0.05, (_m, scores)
        check("his 2/3 score patterns trigger strict stage "
              "(margin<0.05)", True)
        # Aspect preservation: narrow 1 must not stretch into 7/3.
        cand1 = np.zeros((22, 54, 3), dtype=np.uint8)
        _draw_digit(cand1, "1", 24, 19, scale=0.5)
        got1, dbg1 = digit_template_digits_debug(cand1, ddir, 0.35, 7)
        check(f"aspect-preserved '1' reads 1 ({dbg1})", got1 == 1)
    # Neighbouring numbered buffs + moving Shade slot: number crop is
    # anchored to the matched Shade icon and narrow/centred, so
    # neighbours' numbers must not leak in, at any slot.
    with tempfile.TemporaryDirectory() as tmp:
        ddir = Path(tmp)
        for d in "123456":
            tile = np.zeros((20, 16, 3), dtype=np.uint8)
            _draw_digit(tile, d, 3, 16, scale=0.5)
            cv2.imwrite(str(ddir / f"{d}.png"), tile)
        cfg_nb = load_config(Path("/nonexistent-config.json"))
        cfg_nb["digits_dir"] = tmp
        cfg_nb["assume_one_if_no_number"] = False
        neighbour_ok = True
        for slot in (0, 2, 4):
            nbar = np.zeros((90, 600, 3), dtype=np.uint8)
            for i in range(5):
                ix, iy = 20 + i * 70, 8
                icon = shade_icon if i == slot else _synthetic_icon(30 + i * 17)
                nbar[iy:iy + 40, ix:ix + 40] = icon
                num = "3" if i == slot else ("5" if i % 2 else "6")
                _draw_digit(nbar, num, ix + 15, iy + 52, scale=0.5)
            reading = read_shade_detailed(nbar, shade_icon, cfg_nb)
            if reading.count != 3:
                neighbour_ok = False
                print(f"    slot {slot}: got {reading.count} "
                      f"source={reading.source} raw={reading.ocr_raw}")
        check("neighbouring numbered buffs, Shade at slots 0/2/4 -> 3",
              neighbour_ok)
        # Partially obscured/animated icon (match ~0.94 seen in-game):
        # darkened + noisy Shade icon must still match and read count.
        nbar = np.zeros((90, 600, 3), dtype=np.uint8)
        degraded_icon = (shade_icon.astype(np.float32) * 0.82).astype(np.uint8)
        rng = np.random.default_rng(7)
        noise = rng.integers(-18, 19, degraded_icon.shape)
        degraded_icon = np.clip(degraded_icon.astype(int) + noise,
                                0, 255).astype(np.uint8)
        nbar[8:48, 160:200] = degraded_icon
        _draw_digit(nbar, "3", 175, 60, scale=0.5)
        _draw_digit(nbar, "6", 105, 60, scale=0.5)
        _draw_digit(nbar, "5", 245, 60, scale=0.5)
        m_deg = find_template(nbar, shade_icon, cfg_nb["match_threshold"])
        reading = read_shade_detailed(nbar, shade_icon, cfg_nb)
        check(f"degraded Shade icon still matched/read "
              f"(score={m_deg.score if m_deg else 0:.3f}, "
              f"count={reading.count})",
              m_deg is not None and reading.count == 3)
    # Old digit threshold in config auto-ignored, calibration kept.
    with tempfile.TemporaryDirectory() as tmp:
        old = Path(tmp) / "config.json"
        old.write_text(json.dumps({
            "digit_template_threshold": 0.8,
            "buff_region": {"x": 1, "y": 2, "w": 3, "h": 4},
        }), encoding="utf-8")
        merged = load_config(old)
        check("old digit_template_threshold 0.80 auto-ignored -> 0.35, "
              "max_shades default 7, calibration kept",
              merged["digit_template_threshold"] == 0.35
              and merged["max_shades"] == 7
              and merged["buff_region"]["w"] == 3)
    # Digit calibration argument parsing.
    check("parse --calibrate digit 7",
          parse_calibrate_args(["digit", "7"]) == ("digit", "7"))
    check("parse --calibrate buff-region",
          parse_calibrate_args(["buff-region"]) == ("buff-region", None))
    try:
        parse_calibrate_args(["digit", "x"]); _bad = False
    except ValueError:
        _bad = True
    check("parse --calibrate digit x rejected", _bad)

    # Eclipse: ACTIVE solely from buff icon; READY/charging from Glory bar.
    # Skill icon is grey both while active and while charging.
    def eclipse_icon(colour_interior, glory_frac, size=63):
        """Synthetic Eclipse icon mimicking the real one: dark margin,
        thin bright-yellow frame inset ~4px, arc filled clockwise from
        TOP-CENTRE for `glory_frac` of the perimeter."""
        icon = np.full((size + 3, size, 3), 29, dtype=np.uint8)
        icon[6:-6, 6:-6] = colour_interior
        d = 4
        pts = _perimeter_points(size, size + 3, d)
        for x, y in pts:                    # unfilled Glory track
            icon[max(0, y - 1):y + 2, max(0, x - 1):x + 2] = (35, 35, 35)
        for x, y in pts[:int(len(pts) * glory_frac)]:
            icon[max(0, y - 1):y + 2, max(0, x - 1):x + 2] = (0, 215, 255)
        return icon

    purple = (180, 40, 160)                 # saturated colour interior
    grey = (110, 110, 110)                  # desaturated (active OR charging)

    # Eclipse buff icon displaced along buff bar (moves like Shade buff).
    active_buff_icon = _synthetic_icon(140)
    active_bar = np.full((90, 900, 3), 25, dtype=np.uint8)
    active_bar[10:50, 10:50] = other_icon
    active_bar[10:50, 320:360] = active_buff_icon   # not a fixed slot
    buff_present = eclipse_is_active(active_bar, active_buff_icon, 0.8)
    buff_absent = eclipse_is_active(empty_bar, active_buff_icon, 0.8)
    check("Eclipse buff icon found in buff bar -> active candidate",
          buff_present)
    check("no Eclipse buff icon -> not active", not buff_absent)
    check("no active template calibrated -> never active (graceful)",
          not eclipse_is_active(active_bar, None, 0.8))

    # 1) Buff present + grey skill icon, half yellow -> ACTIVE.
    half = classify_eclipse_icon(eclipse_icon(grey, 0.50), cfg)
    check(f"buff present + grey skill half yellow -> ACTIVE "
          f"(glory {half.glory_pct:.0f}%, grey={half.is_gray})",
          resolve_eclipse_display(buff_present, half.state, None) == "active"
          and half.state != "active")
    # 2) No buff + full yellow -> READY (even if interior were grey).
    full = classify_eclipse_icon(eclipse_icon(purple, 1.0), cfg)
    check(f"no buff + full yellow -> READY (glory {full.glory_pct:.0f}%)",
          resolve_eclipse_display(buff_absent, full.state, None) == "ready"
          and full.glory_pct >= 99.5)
    almost = classify_eclipse_icon(eclipse_icon(purple, 0.92), cfg)
    check(f"92% Glory -> charging, NOT ready (got {almost.glory_pct:.0f}%)",
          almost.state == "charging"
          and resolve_eclipse_display(buff_absent, almost.state, None)
          == "charging")
    # 3) No buff + grey partial yellow -> charging % (NOT active).
    charging = classify_eclipse_icon(eclipse_icon(grey, 0.40), cfg)
    check(f"no buff + grey partial yellow -> charging ~40%, not active "
          f"(got {charging.glory_pct:.0f}%, grey={charging.is_gray})",
          resolve_eclipse_display(buff_absent, charging.state, None)
          == "charging" and 30 <= charging.glory_pct <= 50
          and charging.is_gray)
    # 4) No buff + grey, no yellow -> charging 0% (NOT active).
    empty = classify_eclipse_icon(eclipse_icon(grey, 0.0), cfg)
    check("no buff + grey no yellow -> charging 0%, not active",
          resolve_eclipse_display(buff_absent, empty.state, None)
          == "charging" and empty.glory_pct < 5 and empty.is_gray)

    # Real full-Glory crop (Stephane 2026-12-23, fixtures/): 63x66,
    # thin yellow frame inset 2-6px. Old border-band math read ~28%
    # (yellow_fraction ~0.18); arc math must read ~100% / READY.
    fixture = fixture_path("eclipse_full_glory.png")
    if fixture.exists():
        real = cv2.imread(str(fixture))
        rc = classify_eclipse_icon(real, cfg)
        check(f"real full-Glory crop -> READY ~100% (glory "
              f"{rc.glory_pct:.0f}%, arc {rc.arc_fraction:.3f} inset "
              f"{rc.arc_inset}, band {rc.yellow_fraction:.3f})",
              rc.state == "ready" and rc.glory_pct >= 99.5)
        # Real ~50% Glory crop (Stephane 2026-12-23): bar covers top
        # (from top-centre) + right + part of bottom. Overlay previously
        # said 30%; anchored reading must be ~50% charging, NOT ready.
        half_fixture = fixture_path("eclipse_half_glory.png")
        if half_fixture.exists():
            hc = classify_eclipse_icon(cv2.imread(str(half_fixture)), cfg)
            check(f"real ~50% Glory crop -> charging ~50% (got "
                  f"{hc.glory_pct:.0f}%, contiguous "
                  f"{hc.contiguous_arc_fraction:.3f})",
                  hc.state == "charging" and 42 <= hc.glory_pct <= 58)
        # Erase the bar beyond a clockwise-from-top-centre fraction:
        # 75/50/25/0% must read back approx that, frame-only (0) near 0
        # (bronze frame must not count as Glory).
        def erased(keep_frac):
            img = real.copy()
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
            yel = cv2.inRange(hsv, np.array([15, 50, 50]),
                              np.array([40, 255, 255])) > 0
            hh, ww = yel.shape
            yy, xx = np.mgrid[0:hh, 0:ww]
            dx = (xx - (ww - 1) / 2.0) / (ww / 2.0)
            dy = (yy - (hh - 1) / 2.0) / (hh / 2.0)
            cheb = np.maximum(np.abs(dx), np.abs(dy))
            ang = (np.degrees(np.arctan2(dy, dx)) + 90.0) % 360.0
            kill = yel & (cheb >= 0.65) & (ang > keep_frac * 360.0)
            img[kill] = (40, 40, 40)
            return img

        for keep, want in [(0.75, 75), (0.50, 50), (0.25, 25), (0.0, 0)]:
            ec = classify_eclipse_icon(erased(keep), cfg)
            check(f"real crop arc erased to ~{want}% -> charging "
                  f"(got {ec.glory_pct:.0f}%)",
                  ec.state == "charging"
                  and abs(ec.glory_pct - want) <= 8)
        # Buff present overrides even a full-Glory READY icon.
        check("real crop + buff present -> ACTIVE overrides READY",
              resolve_eclipse_display(buff_present, rc.state, None)
              == "active")
    else:
        print("  SKIP  real Eclipse fixture missing")

    # Old config values auto-ignored (Glory-arc fix upgrade path).
    with tempfile.TemporaryDirectory() as tmp:
        old = Path(tmp) / "config.json"
        old.write_text(json.dumps({
            "eclipse_yellow_hsv_low": [15, 60, 60],
            "eclipse_yellow_hsv_high": [40, 255, 255],
            "eclipse_full_yellow_fraction": 0.65,
            "eclipse_full_arc_fraction": 0.98,
            "eclipse_ready_glory_pct": 95.0,
            "eclipse_icon_region": {"x": 5, "y": 6, "w": 63, "h": 66},
        }), encoding="utf-8")
        merged = load_config(old)
        check("old Eclipse defaults auto-ignored, calibration kept",
              merged["eclipse_yellow_hsv_low"] == [15, 60, 120]
              and merged["eclipse_yellow_hsv_high"] == [35, 255, 255]
              and merged["eclipse_full_arc_fraction"] == 0.99
              and merged["eclipse_ready_glory_pct"] == 100.0
              and merged["eclipse_icon_region"]["w"] == 63)
        # Tesseract auto-detect: explicit existing path wins; missing
        # explicit path falls through to PATH/standard locations.
        check("find_tesseract: explicit existing path honoured",
              find_tesseract(str(old)) == str(old))
        check("find_tesseract: bogus path does not crash, returns str",
              isinstance(find_tesseract(r"C:\nope\tesseract.exe"), str))

    # Legacy template fallback still works (READY/charging only).
    ready_icon = _synthetic_icon(180)
    grey_icon = (ready_icon * 0.35).astype(np.uint8)
    skill_bar = np.full((120, 900, 3), 20, dtype=np.uint8)
    skill_bar[20:60, 300:340] = ready_icon
    check("template fallback: ready icon -> 'ready'",
          eclipse_state(skill_bar, ready_icon, grey_icon, 0.8) == "ready")
    skill_bar[20:60, 300:340] = grey_icon
    check("template fallback: greyed icon -> 'cooldown' (=charging)",
          eclipse_state(skill_bar, ready_icon, grey_icon, 0.8) == "cooldown")
    check("no Eclipse templates -> 'unknown'",
          eclipse_state(skill_bar, None, None, 0.8) == "unknown")

    # State priority: ACTIVE > READY > charging.
    check("priority: buff-active beats ready",
          resolve_eclipse_display(True, "ready", None) == "active")
    check("priority: detected 'active' alone does not make ACTIVE",
          resolve_eclipse_display(False, "active", None) == "unknown")
    check("priority: buff-active beats charging + timer",
          resolve_eclipse_display(True, "charging", 5.0) == "active")
    check("priority: ready beats timer",
          resolve_eclipse_display(False, "ready", 5.0) == "ready")
    check("priority: charging beats elapsed timer",
          resolve_eclipse_display(False, "charging", 0.0) == "charging")
    check("priority: legacy cooldown reads as charging",
          resolve_eclipse_display(False, "cooldown", 0.0) == "charging")
    check("priority: unknown + timer running -> charging",
          resolve_eclipse_display(False, "unknown", 3.2) == "charging")
    check("priority: unknown + timer elapsed -> ready",
          resolve_eclipse_display(False, "unknown", 0.0) == "ready")
    check("priority: unknown + no timer -> unknown",
          resolve_eclipse_display(False, "unknown", None) == "unknown")

    # Legacy hotkey timer.
    timer = CooldownTimer(duration=10.0)
    check("timer idle -> not ready", not timer.is_ready(now=100.0))
    timer.start(now=100.0)
    check("timer running -> remaining ~6s",
          abs(timer.remaining(now=104.0) - 6.0) < 0.01
          and not timer.is_ready(now=104.0))
    check("timer elapsed -> ready", timer.is_ready(now=110.5))

    # OCR preprocessing shape sanity (Tesseract itself may not be installed).
    prepared = preprocess_for_ocr(crop)
    check("OCR preprocessing produces an upscaled binary image",
          prepared is not None and prepared.shape[0] > crop.shape[0])

    # --- Exe packaging + Settings (2026-12-23) ---------------------------
    # Frozen base dir = exe's folder (config/templates next to exe),
    # never PyInstaller's temp _MEIPASS; source = overlay.py's folder.
    check("frozen base dir is exe folder, not _MEIPASS",
          app_base_dir(frozen=True,
                       executable="/games/overlay/PoE2ShadeOverlay.exe")
          == Path("/games/overlay").resolve()
          and resource_dir(frozen=True, meipass="/tmp/_MEI123")
          == Path("/tmp/_MEI123"))
    check("source base dir is overlay.py folder",
          app_base_dir(frozen=False,
                       source_file="/poe2-shade-overlay/overlay.py")
          == Path("/poe2-shade-overlay").resolve())
    # Settings config round-trip: appearance + per-Shade colours survive
    # save -> load, and merge over an older config without them.
    with _tf.TemporaryDirectory() as _tmp2:
        _path = Path(_tmp2) / "config.json"
        _cfg = load_config(Path("/nonexistent-config.json"))
        _cfg["overlay_scale"] = 1.6
        _cfg["overlay_width"] = 320
        _cfg["overlay_alpha"] = 0.6
        _cfg["overlay_bg_colour"] = "#221133"
        _cfg["shade_colours"]["7"] = "#00ff00"
        _cfg["eclipse_ready_colour"] = "#ffffff"
        save_config(_cfg, _path)
        _back = load_config(_path)
        check("settings round-trip (scale/width/opacity/colours)",
              _back["overlay_scale"] == 1.6
              and _back["overlay_width"] == 320
              and _back["overlay_alpha"] == 0.6
              and _back["overlay_bg_colour"] == "#221133"
              and _back["shade_colours"]["7"] == "#00ff00"
              and _back["shade_colours"]["0"]
              == DEFAULT_CONFIG["shade_colours"]["0"]
              and _back["eclipse_ready_colour"] == "#ffffff")
    # Colour-per-Shade selection.
    _ccfg = load_config(Path("/nonexistent-config.json"))
    check("shade colour per count (0 grey, 1 red, 7 green by default)",
          shade_colour_for_count(_ccfg, 0) == "#808080"
          and shade_colour_for_count(_ccfg, 1) == "#ff4444"
          and shade_colour_for_count(_ccfg, 7) == "#00ff66")
    _ccfg["shade_colours_enabled"] = False
    check("per-count colours disabled -> Shades=0 colour fallback",
          shade_colour_for_count(_ccfg, 7)
          == _ccfg["shade_colours"]["0"])
    _ccfg["shade_colours_enabled"] = True
    _ccfg["shade_colours"]["3"] = "not-a-colour"
    check("invalid per-count colour falls back to Shades=0 colour",
          shade_colour_for_count(_ccfg, 3)
          == _ccfg["shade_colours"]["0"]
          and shade_colour_for_count(_ccfg, None)
          == _ccfg["shade_colours"]["0"])
    # 1.1.14: per-count opacity blends toward panel bg; no
    # separate default colour (Shades=0 is the fallback).
    _ocfg = load_config(Path("/nonexistent-config.json"))
    check("1.1.14 shade opacities default 1.0 for 0-7, no shade_colour",
          _ocfg["shade_opacities"] == {str(_i): 1.0 for _i in range(8)}
          and "shade_colour" not in _ocfg)
    _ocfg["overlay_bg_colour"] = "#000000"
    _ocfg["shade_colours"]["7"] = "#00ff66"
    _ocfg["shade_opacities"]["7"] = 0.5
    _ocfg["shade_opacities"]["0"] = 0.0
    check("1.1.14 opacity blends colour toward panel bg",
          shade_colour_for_count(_ocfg, 7) == "#008033"
          and shade_colour_for_count(_ocfg, 7, panel_bg="#ffffff")
          == "#80ff b2".replace(" ", "")
          and shade_colour_for_count(_ocfg, 0) == "#000000"
          and blend_colour("#ff0000", "#000000", 1.0) == "#ff0000"
          and blend_colour("#ff0000", "#000000", 0.0) == "#000000"
          and blend_colour("#f00", "#000", 0.5) == "#800000")
    _ocfg["shade_opacities"]["7"] = "junk"
    _ocfg["shade_opacities"]["6"] = 5
    check("1.1.14 opacity junk/clamp safe, fallback is Shades=0",
          shade_opacity_for_count(_ocfg, 7) == 1.0
          and shade_opacity_for_count(_ocfg, 6) == 1.0
          and shade_opacity_for_count({}, 3) == 1.0
          and shade_colour_for_count(
              dict(_ocfg, shade_colours_enabled=False), 7)
          == _ocfg["shade_colours"]["0"])
    import inspect as _insp_op
    _op_src = _insp_op.getsource(open_settings_window)
    check("1.1.14 Settings: opacity sliders, no default colour row",
          "shade_opacities" in _op_src
          and "Opacity slider beside each colour" in _op_src
          and "_shade_preview_count" in _op_src
          and "Shade text (default)" not in _op_src
          and "Shade text colour" not in _op_src)
    with _tf.TemporaryDirectory() as _tmp_op:
        _op_path = Path(_tmp_op) / "config.json"
        _op_path.write_text(json.dumps({
            "shade_colour": "#123456", "overlay_x": 321,
            "shade_colours": {"0": "#abcdef"},
            "shade_opacities": {"7": 0.25}}), encoding="utf-8")
        _op_back = load_config(_op_path)
        save_config(_op_back, _op_path)
        _op_saved = json.loads(_op_path.read_text(encoding="utf-8"))
    check("1.1.14 old config: shade_colour dropped, rest kept",
          "shade_colour" not in _op_back
          and "shade_colour" not in _op_saved
          and _op_back["overlay_x"] == 321
          and _op_back["shade_colours"]["0"] == "#abcdef"
          and _op_back["shade_opacities"]["7"] == 0.25
          and _op_back["shade_opacities"]["0"] == 1.0
          and shade_colour_for_count(
              dict(_op_back, shade_colours_enabled=False), 5)
          == "#abcdef")
    check("overlay font sizes scale + clamp",
          overlay_font_sizes({"overlay_scale": 1.0}) == (28, 18)
          and overlay_font_sizes({"overlay_scale": 2.0}) == (56, 36)
          and overlay_font_sizes({"overlay_scale": 99}) == (84, 54))

    # --- PoE-only visibility / theme / bg opacity / tray ------------
    _vcfg = load_config(Path("/nonexistent-config.json"))
    check("only_show_in_poe + tray default ON, no Darkness keys",
          _vcfg["only_show_in_poe"] is True
          and _vcfg["show_tray_icon"] is True
          and _vcfg["overlay_bg_opacity"] == 1.0
          and _vcfg["settings_theme"] == "system"
          and not any("darkness" in _k for _k in _vcfg))
    check("foreground title matching: PoE 2 recognised",
          foreground_title_is_poe("Path of Exile 2")
          and foreground_title_is_poe("  path of exile 2 - Steam ")
          and not foreground_title_is_poe("Path of Exile")
          and not foreground_title_is_poe("Discord")
          and not foreground_title_is_poe(""))
    check("PoE-only: show in PoE, hide on Discord (Windows)",
          overlay_should_show(_vcfg, "Path of Exile 2", "win32")
          and not overlay_should_show(_vcfg, "Discord", "win32")
          and not overlay_should_show(_vcfg, "", "win32"))
    check("PoE-only: own windows still show (Settings usable)",
          overlay_should_show(_vcfg, "PoE2 Overlay Settings", "win32")
          and overlay_should_show(_vcfg, "PoE2 Shade / Eclipse overlay",
                                  "win32")
          and overlay_should_show(_vcfg, "PoE2 Overlay Calibration",
                                  "win32"))
    check("PoE-only: toggle off / non-Windows always shows",
          overlay_should_show(dict(_vcfg, only_show_in_poe=False),
                              "Discord", "win32")
          and overlay_should_show(_vcfg, "Discord", "linux"))
    check("theme resolution: system follows Windows, explicit wins",
          resolve_settings_theme(_vcfg, system_light=True) == "light"
          and resolve_settings_theme(_vcfg, system_light=False) == "dark"
          and resolve_settings_theme(
              dict(_vcfg, settings_theme="dark"), True) == "dark"
          and resolve_settings_theme(
              dict(_vcfg, settings_theme="light"), False) == "light"
          and resolve_settings_theme(
              dict(_vcfg, settings_theme="bogus"), False) == "dark")
    # Smooth two-window alpha: text = overall, panel = overall *
    # background opacity; 0 = floating text.
    _a = overlay_alphas(dict(_vcfg, overlay_alpha=0.8,
                             overlay_bg_opacity=0.5))
    check("smooth alphas: text=overall, bg=overall*bg_opacity",
          _a["text_alpha"] == 0.8 and abs(_a["bg_alpha"] - 0.4) < 1e-9
          and _a["bg_opacity"] == 0.5)
    check("smooth alphas: bg 0 floating text, bg 1 = overall",
          overlay_alphas(dict(_vcfg, overlay_bg_opacity=0))["bg_alpha"] == 0
          and overlay_alphas(dict(_vcfg, overlay_alpha=0.8,
                                  overlay_bg_opacity=1))["bg_alpha"] == 0.8)
    check("smooth alphas: clamp + junk safe",
          overlay_alphas(dict(_vcfg, overlay_alpha=7,
                              overlay_bg_opacity=7))["bg_alpha"] == 1.0
          and overlay_alphas(dict(_vcfg, overlay_alpha="junk",
                                  overlay_bg_opacity="junk")
                             )["bg_alpha"] == 0.85)
    # Background-window sync with mock windows: geometry/alpha/
    # colour applied once, unchanged state is a no-op, alpha 0
    # hides, withdrawn text window keeps panel hidden.
    class _MockWin:
        def __init__(self, x=40, y=50, state="normal"):
            self._x, self._y, self._state = x, y, state
            self.calls = []
            self._sync_state = None
        def winfo_x(self):
            return self._x
        def winfo_y(self):
            return self._y
        def state(self):
            return self._state
        def configure(self, **kw):
            self.calls.append(("configure", kw))
        def attributes(self, *args):
            self.calls.append(("attributes", args))
        def geometry(self, spec):
            self.calls.append(("geometry", spec))
        def deiconify(self):
            self.calls.append(("deiconify",))
        def withdraw(self):
            self.calls.append(("withdraw",))
        def lift(self):
            self.calls.append(("lift",))
    _root_m, _bg_m = _MockWin(), _MockWin()
    _sync1 = sync_background_window(_root_m, _bg_m, 300, 80,
                                    "#101018", 0.4)
    _calls_after_first = len(_bg_m.calls)
    _sync2 = sync_background_window(_root_m, _bg_m, 300, 80,
                                    "#101018", 0.4)
    check("bg window sync: geometry/alpha/colour, then alpha-only",
          _sync1 and _sync2
          and ("geometry", "300x80+40+50") in _bg_m.calls
          and ("attributes", ("-alpha", 0.4)) in _bg_m.calls
          and ("configure", {"bg": "#101018"}) in _bg_m.calls
          and ("deiconify",) in _bg_m.calls
          and len(_bg_m.calls) == _calls_after_first + 1
          and _bg_m.calls[-1] == ("attributes", ("-alpha", 0.4)))
    check("bg window sync: READY colour + alpha change re-syncs",
          sync_background_window(_root_m, _bg_m, 300, 80,
                                 "#FFD75E", 0.85)
          and ("configure", {"bg": "#FFD75E"}) in _bg_m.calls)
    check("bg window sync: alpha 0 hides (floating text)",
          sync_background_window(_root_m, _bg_m, 300, 80,
                                 "#101018", 0.0)
          and _bg_m.calls[-1] == ("withdraw",))
    _root_hidden, _bg_m2 = _MockWin(state="withdrawn"), _MockWin()
    sync_background_window(_root_hidden, _bg_m2, 300, 80,
                           "#101018", 0.4)
    check("bg window sync: withdrawn overlay keeps panel hidden",
          ("deiconify",) not in _bg_m2.calls)
    check("bg window sync: no window = fallback signal",
          sync_background_window(_root_m, None, 300, 80,
                                 "#101018", 0.4) is False)
    _root_i, _bg_i = _MockWin(x=200, y=300), _MockWin()
    sync_background_window(_root_i, _bg_i, 190, 60, "#060606", 0.5,
                           offset_x=5, offset_y=5)
    check("1.1.10 bg window inset inside frame band",
          ("geometry", "190x60+205+305") in _bg_i.calls)
    check("no dither/stipple code remains",
          "bg_opacity_dither_level" not in globals()
          and "dither_bitmap_data" not in globals()
          and "_stipple_bitmap" not in globals())
    # Keep-READY-background toggle (default ON): panel stays in the
    # READY colour while READY, at the background opacity;
    # OFF = normal background; ACTIVE/charging unchanged.
    check("keep_ready_bg_colour defaults ON",
          _vcfg["keep_ready_bg_colour"] is True)
    check("ACTIVE bg defaults: deep purple, keep ON",
          _vcfg["eclipse_active_bg_colour"] == "#5B2A86"
          and _vcfg["keep_active_bg_colour"] is True)
    _active_panel = overlay_panel_style(_vcfg, "active")
    check("ACTIVE + keep on -> ACTIVE bg panel solid",
          _active_panel["bg"] == "#5B2A86"
          and _active_panel["bg_opacity"] == 1.0
          and _active_panel["active_panel"] is True
          and _active_panel["coloured_panel"] is True)
    check("ACTIVE bg respects background opacity + custom colour",
          overlay_panel_style(dict(_vcfg, overlay_bg_opacity=0.5),
                              "active")["bg_opacity"] == 0.5
          and overlay_panel_style(
              dict(_vcfg, eclipse_active_bg_colour="#123456"),
              "active")["bg"] == "#123456"
          and overlay_panel_style(
              dict(_vcfg, eclipse_active_bg_colour="junk"),
              "active")["bg"] == "#5B2A86")
    check("ACTIVE + keep off -> normal background",
          overlay_panel_style(dict(_vcfg, keep_active_bg_colour=False),
                              "active")["bg"]
          == _vcfg["overlay_bg_colour"])
    check("ACTIVE panel text: dark purple keeps chosen colours, "
          "light custom bg flips black, mid flips white",
          panel_text_colour(_vcfg, "active") is None
          and panel_text_colour(
              dict(_vcfg, eclipse_active_bg_colour="#eeeeee"),
              "active") == "#000000"
          and panel_text_colour(
              dict(_vcfg, eclipse_active_bg_colour="#7a5aa0"),
              "active") == "#ffffff"
          and panel_text_colour(
              dict(_vcfg, overlay_bg_opacity=0.25),
              "active") is None)
    _ready_panel = overlay_panel_style(_vcfg, "ready")
    check("READY + keep on -> READY colour panel, solid at bg opacity 1",
          _ready_panel == {"bg": "#FFD75E", "bg_opacity": 1.0,
                           "ready_panel": True, "active_panel": False,
                           "coloured_panel": True,
                           "frame_visible": False,
                           "frame_colour": "#FFD75E",
                           "frame_thickness": 0,
                           "frame_reserved_thickness": 0})
    check("READY + keep on respects background opacity",
          overlay_panel_style(dict(_vcfg, overlay_bg_opacity=0.5),
                              "ready")["bg_opacity"] == 0.5
          and overlay_panel_style(dict(_vcfg, overlay_bg_opacity=0),
                                  "ready")["bg_opacity"] == 0)
    _keep_off = dict(_vcfg, keep_ready_bg_colour=False)
    check("READY + keep off -> normal background (no flash)",
          overlay_panel_style(_keep_off, "ready")
          == {"bg": _vcfg["overlay_bg_colour"], "bg_opacity": 1.0,
              "ready_panel": False, "active_panel": False,
              "coloured_panel": False, "frame_visible": False,
              "frame_colour": "#FFD75E", "frame_thickness": 0,
              "frame_reserved_thickness": 0})
    check("charging/unknown backgrounds unchanged by toggles",
          all(overlay_panel_style(_vcfg, _state)["bg"]
              == _vcfg["overlay_bg_colour"]
              and not overlay_panel_style(_vcfg, _state)["coloured_panel"]
              for _state in ("charging", "unknown", None)))
    check("READY panel invalid colours fall back safely",
          overlay_panel_style(
              dict(_vcfg, eclipse_ready_colour="junk"), "ready")["bg"]
          == "#FFD75E"
          and overlay_panel_style(
              dict(_vcfg, overlay_bg_colour="junk"), "charging")["bg"]
          == "#101018")
    check("contrast text: black on gold, white on dark, #rgb works",
          contrast_text_colour("#FFD75E") == "#000000"
          and contrast_text_colour("#101018") == "#ffffff"
          and contrast_text_colour("#fff") == "#000000"
          and contrast_text_colour("junk") == "#ffffff")
    check("READY panel text flips only when panel at least half-opaque",
          ready_panel_text_colour(_vcfg, "ready") == "#000000"
          and ready_panel_text_colour(
              dict(_vcfg, overlay_bg_opacity=0.5), "ready") == "#000000"
          and ready_panel_text_colour(
              dict(_vcfg, overlay_bg_opacity=0.25), "ready") is None
          and ready_panel_text_colour(
              dict(_vcfg, overlay_bg_opacity=0), "ready") is None
          and ready_panel_text_colour(_keep_off, "ready") is None)
    _layout = compute_overlay_layout(120, 34, 100, 22, _vcfg)
    check("layout: two rows, Eclipse under Shades",
          _layout["skill_y"] > _layout["shade_y"]
          and _layout["height"] == 8 + 6 + 34 + 22 + 6 + 8
          and _layout["flash_thickness"] == 8
          and _layout["pad_x"] == 18 and _layout["pad_y"] == 6)
    check("layout: configured width = panel width, frame added outside",
          compute_overlay_layout(120, 34, 100, 22,
                                 dict(_vcfg, overlay_width=400)
                                 )["width"] == 416
          and compute_overlay_layout(
              120, 34, 100, 22,
              dict(_vcfg, overlay_width=400,
                   eclipse_ready_style="frame",
                   ready_frame_thickness=5))["width"] == 426)
    # Centred text: both lines at panel centre, auto + configured
    # width + scaled, regardless of differing line widths.
    check("layout: SHADES + Eclipse centred in panel",
          _layout["shade_x"] == _layout["skill_x"]
          == _layout["centre_x"] == _layout["width"] / 2
          and compute_overlay_layout(
              200, 34, 80, 22, dict(_vcfg, overlay_width=400)
              )["shade_x"] == 208
          and compute_overlay_layout(
              200, 34, 80, 22, dict(_vcfg, overlay_width=400)
              )["skill_x"] == 208
          and compute_overlay_layout(
              240, 68, 160, 44, dict(_vcfg, overlay_scale=2.0)
              )["shade_x"] == compute_overlay_layout(
                  240, 68, 160, 44, dict(_vcfg, overlay_scale=2.0)
                  )["width"] / 2)
    # READY frame style: normal panel + solid frame while READY,
    # no frame otherwise, ACTIVE bg unchanged, thickness scales.
    _frame_cfg = dict(_vcfg, eclipse_ready_style="frame",
                      ready_frame_colour="#00ccff",
                      ready_frame_thickness=5)
    _frame_panel = overlay_panel_style(_frame_cfg, "ready")
    check("READY frame style: normal bg, frame visible",
          _frame_panel["bg"] == _vcfg["overlay_bg_colour"]
          and _frame_panel["frame_visible"] is True
          and _frame_panel["frame_colour"] == "#00ccff"
          and _frame_panel["frame_thickness"] == 5
          and _frame_panel["ready_panel"] is False
          and _frame_panel["coloured_panel"] is False
          and panel_text_colour(_frame_cfg, "ready") is None)
    check("READY frame: hidden when not READY, ACTIVE bg unchanged",
          all(overlay_panel_style(_frame_cfg, _st)["frame_visible"]
              is False
              for _st in ("charging", "unknown", None))
          and overlay_panel_style(_frame_cfg, "active")["bg"]
          == "#5B2A86"
          and overlay_panel_style(_frame_cfg, "active")
          ["frame_visible"] is False)
    check("READY frame: defaults, junk style/colour/thickness safe",
          _vcfg["eclipse_ready_style"] == "bg"
          and _vcfg["ready_frame_colour"] == "#FFD75E"
          and eclipse_ready_style(
              dict(_vcfg, eclipse_ready_style="FRAME")) == "frame"
          and eclipse_ready_style(
              dict(_vcfg, eclipse_ready_style="junk")) == "bg"
          and overlay_panel_style(
              dict(_frame_cfg, ready_frame_colour="junk"),
              "ready")["frame_colour"] == "#FFD75E"
          and ready_frame_thickness_px(
              dict(_frame_cfg, ready_frame_thickness="junk")) == 4
          and ready_frame_thickness_px(_vcfg) == 0)
    check("READY frame thickness scale-aware + clamped",
          ready_frame_thickness_px(
              dict(_frame_cfg, overlay_scale=2.0)) == 10
          and ready_frame_thickness_px(
              dict(_frame_cfg, overlay_scale=0.5)) == 2
          and ready_frame_thickness_px(
              dict(_frame_cfg, ready_frame_thickness=999)) == 36
          and ready_frame_thickness_px(
              dict(_frame_cfg, ready_frame_thickness=0)) == 1)
    _frame_layout = compute_overlay_layout(120, 34, 100, 22, _frame_cfg)
    check("layout frame style: thickness reserved, panel inset, centred",
          _frame_layout["frame_thickness"] == 5
          and _frame_layout["width"] == _layout["width"] + 10
          and _frame_layout["height"] == _layout["height"] + 10
          and (_frame_layout["panel_x0"], _frame_layout["panel_y0"],
               _frame_layout["panel_x1"], _frame_layout["panel_y1"])
          == (13, 13, _frame_layout["width"] - 13,
              _frame_layout["height"] - 13)
          and _frame_layout["shade_x"] == _frame_layout["skill_x"]
          == _frame_layout["width"] / 2
          and _layout["frame_thickness"] == 0)
    # ACTIVE frame style (mirrors READY): normal panel + solid
    # purple frame while ACTIVE, hidden otherwise, no text flip,
    # READY behaviour unchanged, junk safe, thickness scales.
    _aframe_cfg = dict(_vcfg, eclipse_active_style="frame",
                       active_frame_colour="#aa00ff",
                       active_frame_thickness=6)
    _aframe_panel = overlay_panel_style(_aframe_cfg, "active")
    check("ACTIVE frame style: normal bg, frame visible, no text flip",
          _aframe_panel["bg"] == _vcfg["overlay_bg_colour"]
          and _aframe_panel["frame_visible"] is True
          and _aframe_panel["frame_colour"] == "#aa00ff"
          and _aframe_panel["frame_thickness"] == 6
          and _aframe_panel["frame_reserved_thickness"] == 6
          and _aframe_panel["active_panel"] is False
          and _aframe_panel["coloured_panel"] is False
          and panel_text_colour(_aframe_cfg, "active") is None
          and overlay_panel_style(
              dict(_aframe_cfg, keep_active_bg_colour=False),
              "active")["frame_visible"] is True)
    check("ACTIVE frame: hidden when not ACTIVE, READY bg unchanged",
          all(overlay_panel_style(_aframe_cfg, _st)["frame_visible"]
              is False
              for _st in ("charging", "unknown", None))
          and overlay_panel_style(_aframe_cfg, "ready")["bg"]
          == "#FFD75E"
          and overlay_panel_style(_aframe_cfg, "ready")
          ["frame_visible"] is False)
    check("ACTIVE frame: defaults, junk style/colour/thickness safe",
          _vcfg["eclipse_active_style"] == "bg"
          and _vcfg["active_frame_colour"] == "#D580FF"
          and eclipse_active_style(
              dict(_vcfg, eclipse_active_style="FRAME")) == "frame"
          and eclipse_active_style(
              dict(_vcfg, eclipse_active_style="junk")) == "bg"
          and overlay_panel_style(
              dict(_aframe_cfg, active_frame_colour="junk"),
              "active")["frame_colour"] == "#D580FF"
          and active_frame_thickness_px(
              dict(_aframe_cfg, active_frame_thickness="junk")) == 4
          and active_frame_thickness_px(_vcfg) == 0)
    check("ACTIVE frame thickness scale-aware + clamped",
          active_frame_thickness_px(
              dict(_aframe_cfg, overlay_scale=2.0)) == 12
          and active_frame_thickness_px(
              dict(_aframe_cfg, overlay_scale=0.5)) == 3
          and active_frame_thickness_px(
              dict(_aframe_cfg, active_frame_thickness=999)) == 36
          and active_frame_thickness_px(
              dict(_aframe_cfg, active_frame_thickness=0)) == 1)
    # Both frame styles: layout reserves the MAX thickness so the
    # panel never jumps between ACTIVE and READY; each frame
    # keeps its own colour/thickness; states never compete.
    _both_frame_cfg = dict(_frame_cfg, eclipse_active_style="frame",
                           active_frame_colour="#aa00ff",
                           active_frame_thickness=9)
    _both_layout = compute_overlay_layout(120, 34, 100, 22,
                                          _both_frame_cfg)
    check("both frames: layout reserves max thickness, no size jump",
          reserved_frame_thickness_px(_both_frame_cfg) == 9
          and _both_layout["frame_thickness"] == 9
          and _both_layout["width"] == _layout["width"] + 18
          and _both_layout["height"] == _layout["height"] + 18
          and (_both_layout["panel_x0"], _both_layout["panel_y0"])
          == (17, 17)
          and _both_layout["shade_x"] == _both_layout["width"] / 2
          and compute_overlay_layout(
              120, 34, 100, 22,
              dict(_both_frame_cfg, active_frame_thickness=2)
              )["frame_thickness"] == 5)
    check("both frames: ACTIVE purple frame vs READY frame, exclusive",
          overlay_panel_style(_both_frame_cfg, "active")
          ["frame_colour"] == "#aa00ff"
          and overlay_panel_style(_both_frame_cfg, "active")
          ["frame_thickness"] == 9
          and overlay_panel_style(_both_frame_cfg, "ready")
          ["frame_colour"] == "#00ccff"
          and overlay_panel_style(_both_frame_cfg, "ready")
          ["frame_thickness"] == 5
          and overlay_panel_style(_both_frame_cfg, "ready")
          ["frame_reserved_thickness"] == 9
          and overlay_panel_style(_both_frame_cfg, "charging")
          ["frame_visible"] is False)
    # Tray menu spec + action dispatch (mock handlers, no pystray).
    _spec = tray_menu_spec()
    check("tray menu: Settings(default)/Show-Hide/click-through/Quit",
          [a for _l, a, _d in _spec if a] == [
              "settings", "toggle_visibility",
              "toggle_clickthrough", "quit"]
          and [a for _l, a, d in _spec if d] == ["settings"]
          and any(_l is None for _l, _a, _d in _spec))
    _fired = []
    _handlers = {a: (lambda a=a: _fired.append(a))
                 for _l, a, _d in _spec if a}
    check("tray dispatch fires handlers, unknown action ignored",
          dispatch_tray_action("settings", _handlers)
          and dispatch_tray_action("quit", _handlers)
          and not dispatch_tray_action("bogus", _handlers)
          and _fired == ["settings", "quit"])
    _icon_img = make_tray_icon_image(64)
    check("tray icon image generated (64x64 RGBA, purple+gold)",
          _icon_img.size == (64, 64) and _icon_img.mode == "RGBA"
          and _icon_img.getpixel((32, 32))[3] == 255)
    # Tray startup: mock pystray - setup callback must set
    # visible=True (the 2026-12-23 "nothing appears" bug was
    # run_detached with no setup, so visible never flipped).
    import queue as _tq
    class _FakeMenuItem:
        # Replicates pystray MenuItem._assert_action: only
        # callables with exactly 0 or 2 parameters are accepted;
        # a 3-parameter lambda (default-arg capture) raises
        # ValueError - the exact Stephane 2026-12-23 traceback.
        def __init__(self, label, action, default=False):
            import inspect as _inspect
            if not callable(action) or len(
                    _inspect.signature(action).parameters) not in (0, 2):
                raise ValueError(action)
            self.label, self.action, self.default = label, action, default
    class _FakeMenu:
        SEPARATOR = object()
        def __init__(self, *items):
            self.items = items
    class _FakeIcon:
        def __init__(self, name, image, title, menu):
            self.name, self.visible = name, False
            self.menu, self.stopped = menu, False
        def run(self, setup=None):
            if setup is not None:
                setup(self)
        def stop(self):
            self.stopped = True
    class _FakePystray:
        Menu = _FakeMenu
        MenuItem = _FakeMenuItem
        Icon = _FakeIcon
    _tray_q = _tq.Queue()
    _fake_icon = start_tray_icon(_tray_q, {"show_tray_icon": True},
                                 pystray_module=_FakePystray,
                                 wait_seconds=2.0)
    check("tray start: setup fires, icon.visible=True, ref kept alive",
          _fake_icon is not None and _fake_icon.visible is True
          and _TRAY_ICON_REF is _fake_icon
          and _TRAY_THREAD_REF is not None)
    # Menu click wiring through the fake menu items.
    _settings_item = [i for i in _fake_icon.menu.items
                      if getattr(i, "label", None) == "Settings..."][0]
    _settings_item.action(_fake_icon, _settings_item)
    check("tray menu click queues action for Tk loop",
          _tray_q.get_nowait() == "settings")
    # Regression: every handler is a named 2-arg function passing
    # pystray's signature check, and each queues its own action.
    import inspect as _insp
    _hq = _tq.Queue()
    _th = make_tray_handlers(_hq)
    for _act in ("settings", "toggle_visibility",
                 "toggle_clickthrough", "quit"):
        _th[_act](None, None)
    check("tray handlers: named 2-arg fns, each queues its action",
          all(len(_insp.signature(_h).parameters) == 2
              and _h.__name__.startswith("_tray_")
              for _h in _th.values())
          and [_hq.get_nowait() for _ in range(4)] == [
              "settings", "toggle_visibility",
              "toggle_clickthrough", "quit"])
    try:
        _FakeMenuItem("Bad", lambda _i, _it, a="x": None)
        _bad_rejected = False
    except ValueError:
        _bad_rejected = True
    check("mock pystray rejects 3-arg lambda like real pystray",
          _bad_rejected)
    stop_tray_icon(_fake_icon)
    check("tray stop: icon stopped, module ref cleared",
          _fake_icon.stopped and _TRAY_ICON_REF is None)
    check("tray disabled in config returns None",
          start_tray_icon(_tq.Queue(), {"show_tray_icon": False},
                          pystray_module=_FakePystray) is None)
    def _boom_import():
        raise ModuleNotFoundError("No module named 'pystray'")
    check("tray import failure: loud diagnostics, returns None",
          _load_pystray(importer=_boom_import) is None)
    class _DyingIcon(_FakeIcon):
        def run(self, setup=None):
            raise RuntimeError("backend exploded")
    class _DyingPystray(_FakePystray):
        Icon = _DyingIcon
    _dying = start_tray_icon(_tq.Queue(), {"show_tray_icon": True},
                             pystray_module=_DyingPystray,
                             wait_seconds=2.0)
    check("tray thread death logged, overlay not crashed",
          _dying is not None and _dying.visible is False)
    stop_tray_icon(_dying)
    check("manual visibility override beats PoE-only auto",
          resolve_overlay_visibility(False, True) is True
          and resolve_overlay_visibility(True, False) is False
          and resolve_overlay_visibility(False, None) is False
          and resolve_overlay_visibility(True, None) is True
          and resolve_overlay_visibility(False, False,
                                         settings_open=True) is True)
    check("hotkey VK parsing: F7/F8/F9, letters, invalid",
          parse_hotkey_vk("f7") == 0x76
          and parse_hotkey_vk("F8") == 0x77
          and parse_hotkey_vk("f9") == 0x78
          and parse_hotkey_vk("a") == ord("A")
          and parse_hotkey_vk("1") == ord("1")
          and parse_hotkey_vk("f25") is None
          and parse_hotkey_vk("bogus") is None
          and parse_hotkey_vk(None) is None)
    # Darkness scrapped: calibration target gone, old config keys
    # ignored (dropped on load, never written back).
    try:
        parse_calibrate_args(["darkness-region"])
        _dark_target_gone = False
    except ValueError:
        _dark_target_gone = True
    check("darkness-region calibration target removed",
          _dark_target_gone)
    with _tf.TemporaryDirectory() as _tmp_dark:
        _path = Path(_tmp_dark) / "config.json"
        _path.write_text(json.dumps({
            "buff_region": {"x": 5, "y": 6, "w": 700, "h": 80},
            "show_darkness_bar": True,
            "darkness_region": {"x": 1, "y": 2, "w": 80, "h": 14},
            "darkness_colour": "#ff00ff",
        }), encoding="utf-8")
        _loaded = load_config(_path)
        check("old Darkness config keys ignored, calibration kept",
              not any("darkness" in _k for _k in _loaded)
              and _loaded["buff_region"]["w"] == 700)
    # New settings survive save -> load; old config gains defaults.
    with _tf.TemporaryDirectory() as _tmp3:
        _path = Path(_tmp3) / "config.json"
        _cfg = load_config(Path("/nonexistent-config.json"))
        _cfg.update(only_show_in_poe=False, settings_theme="dark",
                    overlay_bg_opacity=0.25, show_tray_icon=False,
                    keep_ready_bg_colour=False,
                    eclipse_active_bg_colour="#402060",
                    keep_active_bg_colour=False,
                    eclipse_ready_style="frame",
                    ready_frame_colour="#00ccff",
                    ready_frame_thickness=7,
                    eclipse_active_style="frame",
                    active_frame_colour="#aa00ff",
                    active_frame_thickness=9)
        save_config(_cfg, _path)
        _back = load_config(_path)
        check("new settings round-trip (visibility/theme/bg/tray)",
              _back["only_show_in_poe"] is False
              and _back["settings_theme"] == "dark"
              and _back["overlay_bg_opacity"] == 0.25
              and _back["show_tray_icon"] is False
              and _back["keep_ready_bg_colour"] is False
              and _back["eclipse_active_bg_colour"] == "#402060"
              and _back["keep_active_bg_colour"] is False
              and _back["eclipse_ready_style"] == "frame"
              and _back["ready_frame_colour"] == "#00ccff"
              and _back["ready_frame_thickness"] == 7
              and _back["eclipse_active_style"] == "frame"
              and _back["active_frame_colour"] == "#aa00ff"
              and _back["active_frame_thickness"] == 9)

    # --- Overlay position persistence (2026-12-23) -------------------
    # Sanitise/restore: negative (multi-monitor) kept, junk -> 40,40.
    check("position from config: negative kept, junk defaults",
          overlay_position_from_config(
              {"overlay_x": -120, "overlay_y": 456}) == (-120, 456)
          and overlay_position_from_config(
              {"overlay_x": "junk", "overlay_y": None}) == (40, 40)
          and overlay_position_from_config(
              {"overlay_x": True, "overlay_y": 999999}) == (40, 40)
          and overlay_position_from_config({}) == (40, 40))
    check("geometry format/parse round-trip incl. negative coords",
          format_overlay_geometry(-120, 50) == "-120+50"
          and format_overlay_geometry(-120, 50, 300, 80)
          == "300x80-120+50"
          and format_overlay_geometry(40, 40, 300, 80) == "300x80+40+40"
          and parse_geometry_position("300x80-120+50") == (-120, 50)
          and parse_geometry_position("300x80+40+40") == (40, 40)
          and parse_geometry_position("300x80") is None
          and parse_geometry_position(None) is None)
    # Config round-trip: position survives save -> load, and a
    # Settings-style save (other keys changed) does not clobber it
    # once the live position has been synced into cfg.
    with _tf.TemporaryDirectory() as _tmp_pos:
        _path = Path(_tmp_pos) / "config.json"
        _cfg = load_config(Path("/nonexistent-config.json"))
        save_overlay_position(_cfg, -120, 456, path=_path)
        _back = load_config(_path)
        check("position round-trip save -> load",
              overlay_position_from_config(_back) == (-120, 456))
        _saver = OverlayPositionSaver(_back, (-120, 456), path=_path,
                                      logger=lambda _m: None)
        _saver.note(700, 300, schedule=False)   # user drags
        _back["overlay_scale"] = 1.4            # Settings change...
        _saver.sync_to_config()                 # ...before_save hook
        save_config(_back, _path)               # Settings persist()
        _back2 = load_config(_path)
        check("settings save does not clobber dragged position",
              overlay_position_from_config(_back2) == (700, 300)
              and _back2["overlay_scale"] == 1.4)
    # Debounced saver + quit flush, with mock scheduler/saver.
    _pos_cfg = load_config(Path("/nonexistent-config.json"))
    _scheduled, _cancelled, _saved, _logs = [], [], [], []

    def _mock_schedule(delay, fn):
        _scheduled.append((delay, fn))
        return f"after#{len(_scheduled)}"

    _ps = OverlayPositionSaver(
        _pos_cfg, (40, 40), path=Path("/mock/config.json"),
        saver=lambda c, p: _saved.append(
            (c["overlay_x"], c["overlay_y"], str(p))),
        scheduler=_mock_schedule,
        canceller=lambda i: _cancelled.append(i),
        logger=_logs.append)
    check("position saver: restored position is last_saved, no save",
          _ps.position == (40, 40) and _ps.flush("quit") is False
          and _saved == [])
    _ps.note(500, 200)          # drag motion...
    _ps.note(520, 210)          # ...more motion: debounce resets
    check("position saver: moves debounce (one pending, cfg synced)",
          len(_scheduled) == 2 and _cancelled == ["after#1"]
          and _pos_cfg["overlay_x"] == 520
          and _pos_cfg["overlay_y"] == 210 and _saved == [])
    _scheduled[-1][1]()         # debounce timer fires
    check("position saver: debounced flush saves final spot + logs",
          _saved == [(520, 210, str(Path("/mock/config.json")))]
          and _ps.last_saved == (520, 210)
          and any("saved overlay position 520,210" in m for m in _logs))
    _ps.note(900, 100, schedule=False)
    check("position saver: quit flush saves even without drag release",
          _ps.flush("quit", force=True) is True
          and _saved[-1][:2] == (900, 100)
          and any("saved overlay position 900,100 (quit)" in m
                  for m in _logs))
    check("position saver: resize-only note (same x/y) is a no-op",
          _ps.note(900, 100) is False and len(_scheduled) == 2)

    # --- Default calibration seeding (first run) ----------------------
    with _tf.TemporaryDirectory() as _tmp3:
        _base = Path(_tmp3) / "app"
        _defs = Path(_tmp3) / "bundled" / "defaults"
        (_defs / "digits").mkdir(parents=True)
        _base.mkdir(parents=True)
        (_defs / "default_config.json").write_text(
            '{"overlay_x": 1194}', encoding="utf-8")
        (_defs / "template.png").write_bytes(b"shade-template")
        (_defs / "eclipse_active.png").write_bytes(b"eclipse-template")
        (_defs / "digits" / "3.png").write_bytes(b"digit-3")
        _logs3 = []
        _seeded = seed_defaults(base_dir=_base, defaults=_defs,
                                log=_logs3.append)
        check("seeding: first run copies config/templates/digits",
              _seeded == ["config.json", "template.png",
                          "eclipse_active.png", "digits/3.png"]
              and (_base / "config.json").read_text(encoding="utf-8")
              == '{"overlay_x": 1194}'
              and (_base / "digits" / "3.png").read_bytes() == b"digit-3"
              and any("seeded config.json" in m for m in _logs3))
        # User recalibrates / changes settings: never overwritten.
        (_base / "config.json").write_text('{"overlay_x": 5}',
                                           encoding="utf-8")
        (_base / "template.png").write_bytes(b"my-own-template")
        (_base / "digits" / "3.png").write_bytes(b"my-digit")
        _seeded2 = seed_defaults(base_dir=_base, defaults=_defs,
                                 log=_logs3.append)
        check("seeding: existing user files never overwritten",
              _seeded2 == []
              and (_base / "config.json").read_text(encoding="utf-8")
              == '{"overlay_x": 5}'
              and (_base / "template.png").read_bytes()
              == b"my-own-template"
              and (_base / "digits" / "3.png").read_bytes() == b"my-digit")
        # Partial: only the missing file is seeded.
        (_base / "eclipse_active.png").unlink()
        check("seeding: only missing files seeded",
              seed_defaults(base_dir=_base, defaults=_defs,
                            log=_logs3.append) == ["eclipse_active.png"])
        check("seeding: no defaults folder is a no-op",
              seed_defaults(base_dir=_base,
                            defaults=Path(_tmp3) / "nope",
                            log=_logs3.append) == [])
        # Frozen resolution: bundled defaults under _MEIPASS, unless a
        # defaults/ next to the exe (capture-defaults.bat) wins.
        check("defaults dir: frozen resolves to _MEIPASS/defaults",
              defaults_dir(base_dir=_base, frozen=True,
                           meipass=str(Path(_tmp3) / "bundled"))
              == Path(_tmp3) / "bundled" / "defaults")
        (_base / "defaults").mkdir()
        (_base / "defaults" / "default_config.json").write_text(
            "{}", encoding="utf-8")
        check("defaults dir: local defaults/ next to exe wins",
              defaults_dir(base_dir=_base, frozen=True,
                           meipass=str(Path(_tmp3) / "bundled"))
              == _base / "defaults")

    
    # 1.2.2 frozen-install simulation: empty install dir + bundled
    # defaults in a fake _MEIPASS; seed, repair old zero-region
    # config, templates must load and regions be valid.
    import tempfile as _tf2
    with _tf2.TemporaryDirectory() as _td:
        _install = Path(_td) / "install"; _install.mkdir()
        _meipass = Path(_td) / "_MEIPASS"
        shutil.copytree(BASE_DIR / "defaults", _meipass / "defaults")
        _seeded122 = seed_defaults(base_dir=_install,
                                defaults=_meipass / "defaults",
                                log=lambda *a: None)
        _cfg = load_config(_install / "config.json")
        _tpls = load_ui_templates(_cfg, base_dir=_install,
                                  log=lambda *a: None)
        check("1.2.2 frozen seed: ui templates+regions ready",
              all(f"ui_{n}.png" in _seeded122 for n in UI_TEMPLATE_NAMES)
              and all(_tpls[f"ui_{n}"] is not None
                      and _ui_region_valid(_cfg, n, _tpls[f"ui_{n}"])
                      for n in UI_TEMPLATE_NAMES)
              and _cfg["hide_when_ui_open"] is True)
        _old = json.loads((_install / "config.json").read_text())
        for _n in UI_TEMPLATE_NAMES:
            _old[f"ui_{_n}_region"] = {"x": 0, "y": 0, "w": 0, "h": 0}
        (_install / "config.json").write_text(json.dumps(_old))
        _filled = repair_ui_calibration(
            _install / "config.json", defaults=_meipass / "defaults",
            log=lambda *a: None)
        _cfg2 = load_config(_install / "config.json")
        check("1.2.2 old config zero ui regions repaired",
              len(_filled) == 7 and all(
                  _ui_region_valid(_cfg2, n, _tpls[f"ui_{n}"])
                  for n in UI_TEMPLATE_NAMES))
        shutil.copytree(_meipass / "defaults", _install / "defaults")
        (_install / "ui_inventory.png").unlink()
        check("1.2.2 template fallback to installed defaults/",
              load_template("ui_inventory.png", _install) is not None)

    # --- 1.2.0 prompted update (Update now / Later, mocks) ---
    _rel = {"tag_name": "v9.9.9", "html_url": "https://example/r",
            "assets": [{"name": "PoE2ShadeOverlay.exe",
                        "browser_download_url": "https://example/portable"},
                       {"name": "PoE2ShadeOverlay-Setup-9.9.9.exe",
                        "browser_download_url": "https://example/setup"}]}
    _upd = check_for_update(fetcher=lambda u: _rel, current="1.2.0")
    _calls = []
    _later = perform_update(_upd, lambda r: False,
                            download_fn=lambda u: _calls.append(u))
    _inst = perform_update(
        _upd, lambda r: True,
        download_fn=lambda u: _calls.append(u) or Path("/tmp/setup.exe"),
        run_fn=lambda c: _calls.append(c),
        quit_fn=lambda: _calls.append("quit"))
    _fb = perform_update(
        _upd, lambda r: True,
        download_fn=lambda u: (_ for _ in ()).throw(OSError("net")),
        open_fn=lambda u: _calls.append(("open", u)))
    check("1.2.0 update: prompt Later=no download, Update now=install, fail=Releases",
          _upd["status"] == "update"
          and _upd["asset_url"] == "https://example/setup"
          and _later == "later" and _inst == "installing"
          and _fb == "fallback"
          and _calls[0] == "https://example/setup"
          and "/SILENT" in _calls[1] and _calls[2] == "quit"
          and _calls[3] == ("open", "https://example/r")
          and check_for_update(fetcher=lambda u: _rel,
                               current="9.9.9")["status"] == "current")

    # --- 1.2.4 update helper + icon ---
    _script = update_helper_script(r"C:\Temp\Setup.exe",
                                   r"C:\App\PoE2ShadeOverlay.exe", 4242)
    _spawned = []
    _helper = launch_update_helper(
        r"C:\Temp\Setup.exe", exe_path=r"C:\App\PoE2ShadeOverlay.exe",
        pid=4242, popen_fn=lambda c: _spawned.append(c),
        write_fn=lambda p, t: _spawned.append((str(p), t)))
    check("1.2.4 update helper waits exit, no force-close, relaunches",
          "/NOCLOSEAPPLICATIONS" in installer_command("x")
          and "/CLOSEAPPLICATIONS" not in installer_command("x")
          and 'PID eq %PID%' in _script and "4242" in _script
          and "IMAGENAME eq PoE2ShadeOverlay.exe" in _script
          and _script.index(":waitpid") < _script.index(":install")
          and '"%INSTALLER%" /SILENT' in _script
          and 'start "" "%EXE%"' in _script
          and _spawned[1][:3] == ["cmd", "/c", "start"]
          and str(_helper).endswith("poe2-overlay-update.bat"))
    check("1.2.4 icon files present (ico + png)",
          (BASE_DIR / "overlay.ico").is_file()
          and (BASE_DIR / "icon.png").is_file()
          and (BASE_DIR / "overlay.ico").stat().st_size > 1000)

    # --- v1.1.0: F10 / sound / UI-hide / updates ---
    _ncfg = load_config(Path("/nonexistent-config.json"))
    check("1.1.10 defaults: F10, sound ON, no pulse keys, UI-hide ON",
          _ncfg["visibility_hotkey"] == "f10"
          and parse_hotkey_vk("f10") == 0x79
          and _ncfg["ready_sound_enabled"] is True
          and not any(k in _ncfg for k in OBSOLETE_CONFIG_KEYS)
          and "ready_pulse_envelope" not in globals()
          and "ready_pulse_style" not in globals()
          and _ncfg["hide_when_ui_open"] is True
          and _ncfg["check_updates_on_startup"] is False
          and APP_VERSION == "1.2.4"
          and _ncfg["ui_heuristic_enabled"] is False)
    check("F10 manual override beats UI-hide, Settings beats manual",
          resolve_overlay_visibility(True, False, ui_hidden=False) is False
          and resolve_overlay_visibility(True, True, ui_hidden=True) is True
          and resolve_overlay_visibility(True, None, ui_hidden=True) is False
          and resolve_overlay_visibility(False, False,
                                         settings_open=True,
                                         ui_hidden=True) is True)
    _rt = ReadyTransitionTracker()
    check("READY sound: fire once on transition, not while ready",
          _rt.update("charging", 0.0, _ncfg) == {"sound": False, "flash": False}
          and _rt.update("ready", 1.0, _ncfg) == {"sound": True, "flash": True}
          and _rt.update("ready", 1.5, _ncfg) == {"sound": False, "flash": False}
          and _rt.update("active", 2.0, _ncfg)["sound"] is False)
    check("READY cue cooldown blocks rapid re-fire",
          _rt.update("ready", 2.5, _ncfg) == {"sound": False, "flash": False})
    _rt2 = ReadyTransitionTracker()
    check("READY cue toggles off respected (sound/flash independent)",
          _rt2.update("ready", 10.0, dict(_ncfg, ready_sound_enabled=False))
          == {"sound": False, "flash": True}
          and ReadyTransitionTracker().update(
              "ready", 10.0, dict(_ncfg, ready_sound_enabled=False,
                                  ready_flash_enabled=False))
          == {"sound": False, "flash": False})
    # 1.2.2-debug: Eclipse END sound, same choices, own settings.
    _et = EclipseEndTransitionTracker()
    _end_played = []
    _ok_end = play_eclipse_end_sound(
        dict(_ncfg, eclipse_end_sound="Deep Gong",
             eclipse_end_sound_volume=0.35),
        _player=lambda d: _end_played.append(d))
    if _eclipse_end_sound_thread is not None:
        _eclipse_end_sound_thread.join(timeout=5)
    check("1.2.3 Eclipse END: defaults ON Soul Release, async",
          _ncfg["eclipse_end_sound_enabled"] is True
          and _ncfg["eclipse_end_sound"] == "soul_release"
          and _ncfg["eclipse_end_sound_volume"] == 0.35
          and eclipse_end_sound_name({}) == "soul_release"
          and eclipse_end_sound_name(
              {"eclipse_end_sound": "junk"}) == "soul_release"
          and eclipse_end_sound_name(
              {"eclipse_end_sound": "Void Implosion"})
          == "void_implosion"
          and _ok_end is True and len(_end_played) == 1
          and _end_played[0][:4] == b"RIFF"
          and "Test end sound" in __import__("inspect").getsource(
              open_settings_window)
          and "eclipse_end_sound_enabled" in __import__(
              "inspect").getsource(open_settings_window))
    check("1.2.2-debug Eclipse END: ACTIVE->charging/ready once",
          _et.update("charging", 0.0, _ncfg) is False
          and _et.update("active", 1.0, _ncfg) is False
          and _et.update("active", 2.0, _ncfg) is False
          and _et.update("charging", 3.0, _ncfg) is True
          and _et.update("charging", 4.0, _ncfg) is False
          and _et.update("active", 4.5, _ncfg) is False
          and _et.update("ready", 5.5, _ncfg) is True
          and _et.update("ready", 6.0, _ncfg) is False)
    _et2 = EclipseEndTransitionTracker()
    check("1.2.2-debug Eclipse END: cooldown/toggle/unknown",
          _et2.update("active", 0.0, _ncfg) is False
          and _et2.update("charging", 1.0, _ncfg) is True
          and _et2.update("active", 1.5, _ncfg) is False
          and _et2.update("charging", 2.0, _ncfg) is False
          and _et2.update("active", 2.5, _ncfg) is False
          and _et2.update("unknown", 4.0, _ncfg) is False
          and _et2.update("active", 5.0, _ncfg) is False
          and _et2.update("charging", 6.0, dict(
              _ncfg, eclipse_end_sound_enabled=False)) is False)
    # End-only sounds 1-5: synth, labels, dropdown composition.
    _end_ok = True
    for _sn, _sdur in {"shadow_dissipate": 1.2,
                       "soul_release": 1.3}.items():
        _b = make_tone_wav_bytes(_sn, 0.5)
        _b0 = make_tone_wav_bytes(_sn, 0.0)
        import struct as _st_end
        _s = _st_end.unpack(f"<{(len(_b) - 44) // 2}h", _b[44:])
        _end_ok = _end_ok and (
            _b[:4] == b"RIFF"
            and abs((len(_b) - 44) / 2 / 22050 - _sdur) < 0.02
            and set(_b0[44:]) <= {0} and max(abs(v) for v in _s) > 5000
            and _b == make_tone_wav_bytes(_sn, 0.5)  # deterministic
            and eclipse_end_sound_name(
                {"eclipse_end_sound": _sn}) == _sn)
    _labels12 = ["Void Implosion", "Void Implosion (2)",
                 "Shadow Whisper", "Shadow Whisper (2)",
                 "Soul Release", "Soul Release (2)",
                 "Eclipse Shadow Surge", "Eclipse Shadow Surge (2)",
                 "Blade Unsheathe", "Blade Unsheathe (2)",
                 "Shadow Dissipate", "Shadow Dissipate (2)"]
    check("1.2.3 sounds: 6 + reversed (2), both dropdowns",
          _end_ok
          and list(READY_SOUND_LABELS.values()) == _labels12
          and list(ECLIPSE_END_SOUND_LABELS.values()) == _labels12
          and len(READY_SOUNDS) == 12
          and ready_sound_name({"ready_sound": "Void Implosion (2)"})
          == "void_implosion_2"
          and eclipse_end_sound_name(
              {"eclipse_end_sound": "Soul Release (2)"})
          == "soul_release_2"
          and ready_sound_name({"ready_sound": "chime"})
          == "shadow_whisper"
          and eclipse_end_sound_name(
              {"eclipse_end_sound": "eclipse_fade"}) == "soul_release")
    _wav = make_tone_wav_bytes("shadow_whisper", 0.5)
    _wav_quiet = make_tone_wav_bytes("blade_unsheathe", 0.0)
    check("generated WAV tones: header, volume scales samples",
          _wav[:4] == b"RIFF" and len(_wav) > 5000
          and set(_wav_quiet[44:]) <= {0}
          and ready_sound_name({"ready_sound": "junk"}) == "shadow_whisper"
          and play_ready_sound(_ncfg) is (sys.platform == "win32"))
    _rev = make_tone_wav_bytes("void_implosion_2", 0.5)
    _fwd = make_tone_wav_bytes("void_implosion", 0.5)
    _rev_quiet = make_tone_wav_bytes("void_implosion_2", 0.0)
    _rev_loud = make_tone_wav_bytes("void_implosion_2", 1.0)
    import struct as _struct
    _rs = _struct.unpack(f"<{(len(_rev) - 44) // 2}h", _rev[44:])
    _fs = _struct.unpack(f"<{(len(_fwd) - 44) // 2}h", _fwd[44:])
    _rs_loud = _struct.unpack(
        f"<{(len(_rev_loud) - 44) // 2}h", _rev_loud[44:])
    check("1.2.3 reversed (2): exact reverse, volume applies",
          _rev[:4] == b"RIFF" and len(_rev) == len(_fwd)
          and _rs == tuple(reversed(_fs))
          and set(_rev_quiet[44:]) <= {0}
          and max(abs(v) for v in _rs_loud)
          > max(abs(v) for v in _rs) * 1.8
          and ready_sound_name({"ready_sound": "void_implosion_2"})
          == "void_implosion_2"
          and ready_sound_name({}) == "shadow_whisper")
    # 1.1.6: four auditioned sounds, synthesized in code.
    _new_sounds = {"shadow_whisper": 0.9, "blade_unsheathe": 0.6}
    _sounds_ok = True
    for _sn, _sdur in _new_sounds.items():
        _b = make_tone_wav_bytes(_sn, 0.5)
        _b0 = make_tone_wav_bytes(_sn, 0.0)
        _b1 = make_tone_wav_bytes(_sn, 1.0)
        _s = _struct.unpack(f"<{(len(_b) - 44) // 2}h", _b[44:])
        _s1 = _struct.unpack(f"<{(len(_b1) - 44) // 2}h", _b1[44:])
        _sounds_ok = _sounds_ok and (
            _b[:4] == b"RIFF"
            and abs((len(_b) - 44) / 2 / 22050 - _sdur) < 0.02
            and set(_b0[44:]) <= {0}
            and max(abs(v) for v in _s) > 5000
            and max(abs(v) for v in _s1)
            > max(abs(v) for v in _s) * 1.8
            and _b == make_tone_wav_bytes(_sn, 0.5)  # deterministic
            and ready_sound_name({"ready_sound": _sn}) == _sn)
    check("READY sounds: whisper/blade synth",
          _sounds_ok
          and list(READY_SOUND_LABELS.values()) == _labels12
          and ready_sound_name(
              {"ready_sound": "Shadow Whisper"}) == "shadow_whisper"
          and ready_sound_name(
              {"ready_sound": "power_up"}) == "shadow_whisper")
    # 1.1.15: Void Implosion + Eclipse Shadow Surge synth, flash.
    _deep_ok = True
    for _sn, _sdur in {"void_implosion": 1.3,
                       "eclipse_shadow_surge": 1.5}.items():
        _b = make_tone_wav_bytes(_sn, 0.5)
        _b0 = make_tone_wav_bytes(_sn, 0.0)
        _s = _struct.unpack(f"<{(len(_b) - 44) // 2}h", _b[44:])
        _deep_ok = _deep_ok and (
            _b[:4] == b"RIFF"
            and abs((len(_b) - 44) / 2 / 22050 - _sdur) < 0.02
            and set(_b0[44:]) <= {0} and max(abs(v) for v in _s) > 5000
            and _b == make_tone_wav_bytes(_sn, 0.5)
            and ready_sound_name({"ready_sound": _sn}) == _sn)
    check("1.1.15 READY sounds: void implosion + shadow surge synth",
          _deep_ok
          and ready_sound_name({"ready_sound": "Void Implosion"})
          == "void_implosion"
          and ready_sound_name({"ready_sound": "Eclipse Shadow Surge"})
          == "eclipse_shadow_surge")
    check("1.1.15 READY flash: default ON, envelope 3 peaks, layout band",
          _ncfg["ready_flash_enabled"] is True
          and ready_flash_thickness_px(_ncfg) == 8
          and ready_flash_thickness_px(
              dict(_ncfg, ready_flash_enabled=False)) == 0
          and ready_flash_intensity(0, 1.2) == 1.0
          and ready_flash_intensity(0.4, 1.2) > 0.99
          and ready_flash_intensity(0.8, 1.2) > 0.99
          and ready_flash_intensity(0.35, 1.2) < 0.15
          and ready_flash_intensity(1.2, 1.2) == 0.0
          and ready_flash_intensity(-1, 1.2) == 0.0
          and blend_colour("#ffffff", "#FFF3A0", 1.0) == "#ffffff"
          and blend_colour("#ffffff", "#FFF3A0", 0.0) == "#fff3a0"
          and compute_overlay_layout(
              120, 34, 100, 22, dict(_vcfg, eclipse_ready_style="frame",
                                     ready_frame_thickness=5)
              )["panel_x0"] == 13
          and "Test flash" in __import__("inspect").getsource(
              open_settings_window)
          and "ready_flash_enabled" in __import__("inspect").getsource(
              open_settings_window))
    # 1.1.16: READY paint/flash before sound; synth cached+async.
    _run_src16 = __import__("inspect").getsource(run_overlay)
    _cue16 = _run_src16[_run_src16.index("READY cue ordering"):]
    _order16 = (_cue16.index("apply_style()")
                < _cue16.index("trigger_ready_flash()")
                < _cue16.index("root.update_idletasks()")
                < _cue16.index("play_ready_sound(cfg)"))
    _cache_a = _ready_sound_bytes("shadow_whisper", 0.2)
    _cache_b = _ready_sound_bytes("shadow_whisper", 0.2)
    _played16 = []
    _t16 = time.perf_counter()
    _ok16 = play_ready_sound(
        dict(_ncfg, ready_sound="eclipse_shadow_surge",
             ready_sound_volume=0.33),
        _player=lambda d: _played16.append(d))
    _elapsed16 = time.perf_counter() - _t16
    if _ready_sound_thread is not None:
        _ready_sound_thread.join(timeout=5)
    check("1.1.16 READY ordering: paint+flash before async sound",
          _order16 and _cache_a is _cache_b
          and _ok16 is True and _elapsed16 < 0.02
          and len(_played16) == 1 and _played16[0][:4] == b"RIFF"
          and "prewarm_ready_sound(cfg)" in _run_src16
          and "_flash_active" in _run_src16)
    # 1.1.10: pulse/flash removed entirely; old keys migrated out,
    # Settings has no pulse UI, READY colour/frame stay static.
    import inspect as _insp_pulse
    _settings_src = _insp_pulse.getsource(open_settings_window)
    _run_src = _insp_pulse.getsource(run_overlay)
    with tempfile.TemporaryDirectory() as _tmp_pulse:
        _pp = Path(_tmp_pulse) / "config.json"
        _pp.write_text(json.dumps({
            "ready_pulse_enabled": True, "ready_pulse_seconds": 0.9,
            "ready_pulse_style": "flash", "overlay_x": 123}),
            encoding="utf-8")
        _pcfg = load_config(_pp)
        save_config(dict(_pcfg, ready_pulse_style="pulse"), _pp)
        _saved = json.loads(_pp.read_text(encoding="utf-8"))
    check("1.1.10 pulse/flash removed: keys dropped, no Settings UI",
          not any(k in _pcfg for k in OBSOLETE_CONFIG_KEYS)
          and _pcfg["overlay_x"] == 123
          and not any(k in _saved for k in OBSOLETE_CONFIG_KEYS)
          and "Test pulse" not in _settings_src
          and "Pulse style" not in _settings_src
          and "ready_pulse" not in _settings_src
          and "start_pulse" not in _run_src
          and overlay_panel_style(_ncfg, "ready")["bg"] == "#FFD75E")
    check("1.1.10 drag visibility: drag/grace/focus force visible",
          visibility_decision(False, None, ui_hidden=True,
                              dragging=True) == (True, "dragging")
          and visibility_decision(False, False, dragging=True)
          == (True, "dragging")
          and drag_visibility_active(True, 0, 100)
          and drag_visibility_active(False, 102, 100)
          and not drag_visibility_active(False, 99, 100)
          and drag_visibility_active(False, 0, 100,
                                     overlay_focused=True)
          and "drag_until" in _run_src
          and "update_idletasks" in _run_src)
    # 1.1.11: missing digit 7 (defaults ship 1-6) force-matched 7->2.
    with tempfile.TemporaryDirectory() as _tmp_dig:
        _dd = Path(_tmp_dig)
        for _d in "123456":
            (_dd / f"{_d}.png").write_bytes(b"x")
        _st = digit_template_status(_dd, 7)
        (_dd / "0.png").write_bytes(b"x")  # stray 0 must be ignored
        check("1.1.13 digit status: 1-7 only, no digit 0, 7 missing",
              expected_digit_templates(7) == list("1234567")
              and _st["present"] == list("123456")
              and _st["missing"] == ["7"]
              and _st["missing_needed"] == ["7"]
              and "Missing: 7" in _st["label"]
              and "0" not in _st["label"]
              and missing_digit_templates(_dd, 7) == ["7"]
              and digit_template_status(_dd, 7)["present"]
              == list("123456"))
        (_dd / "7.png").write_bytes(b"x")
        check("1.1.11 digit status: 7 calibrated clears warning",
              digit_template_status(_dd, 7)["missing_needed"] == [])
    _set_src = _insp_pulse.getsource(open_settings_window)
    check("1.1.13 Settings: per-digit 1-7 buttons, no digit 0",
          "Shade digit templates (1-7)" in _set_src
          and "Shade digit templates (0-7)" not in _set_src
          and "Calibrate digit 0" not in _set_src
          and "Calibrate digit {_d}" in _set_src
          and "7 missing: 7 Shades may show as 2" in _set_src
          and "digit_template_status" in _set_src)
    _read_src = _insp_pulse.getsource(read_shade_detailed)
    check("1.1.11 OCR sanity: incomplete templates held for OCR",
          "held pending OCR" in _read_src
          and "OCR overrode template" in _read_src
          and "WARNING missing digit templates" in _read_src)
    # 1.1.12: auto-learn digit 7 (Stephane cannot pause at 7).
    def _synth_seven(dx=0):
        _img = np.zeros((22, 30, 3), dtype=np.uint8)
        _img[4:6, 10 + dx:20 + dx] = 230          # top bar
        for _i in range(12):                       # diagonal
            _x = 18 + dx - _i // 2
            _img[6 + _i, _x:_x + 2] = 230
        return _img
    _seven = _synth_seven()
    _fix2 = cv2.imread(str(fixture_path("shade_digit_2.png")))
    _fix3 = cv2.imread(str(fixture_path("shade_digit_3.png")))
    check("1.1.12 shape check: synthetic 7 passes, real 2/3 fail",
          _looks_like_digit_seven(_seven)
          and not _looks_like_digit_seven(_fix2)
          and not _looks_like_digit_seven(_fix3))
    with tempfile.TemporaryDirectory() as _tmp_al:
        _ad = Path(_tmp_al)
        _learner = DigitAutoLearner()
        _r = [_learner.observe(7, _synth_seven(_dx), _ad, now=100 + _i,
                               ocr_value=7, best_template=2)
              for _i, _dx in enumerate((0, 0, 1))]
        check("1.1.12 auto-learn: 3 consistent OCR 7 reads save 7.png",
              _r[0][0] is None and "1/3" in _r[0][1]
              and _r[1][0] is None and "2/3" in _r[1][1]
              and _r[2][0] == _ad / "7.png" and (_ad / "7.png").exists()
              and "AUTO-LEARNED digit 7" in _r[2][1]
              and digit_template_status(_ad, 7)["missing_needed"]
              == list("123456"))
        _before = (_ad / "7.png").read_bytes()
        _again = _learner.observe(7, _seven, _ad, now=200, ocr_value=7)
        check("1.1.12 auto-learn: never overwrites existing 7",
              _again[0] is None and "already calibrated" in _again[1]
              and (_ad / "7.png").read_bytes() == _before)
    with tempfile.TemporaryDirectory() as _tmp_al2:
        _ad2 = Path(_tmp_al2)
        _l2 = DigitAutoLearner()
        _bad = [_l2.observe(7, _fix2, _ad2, now=_i, ocr_value=7)
                for _i in range(3)]
        _stale = DigitAutoLearner()
        _stale.observe(7, _seven, _ad2, now=0, ocr_value=7)
        _stale.observe(7, _seven, _ad2, now=1, ocr_value=7)
        _late = _stale.observe(7, _seven, _ad2, now=100, ocr_value=7)
        check("1.1.12 auto-learn guards: 2-shape + stale reads rejected",
              all(_b[0] is None for _b in _bad)
              and not (_ad2 / "7.png").exists()
              and _late[0] is None and "1/3" in _late[1])
    check("1.1.12 wired: read path + Settings mention auto-learn",
          "auto-learn" in _read_src
          and "Missing digits auto-learn" in _set_src)
    _dark_panel = np.full((720, 1280, 3), 30, dtype=np.uint8)
    _rng = np.random.default_rng(7)
    _world = _rng.integers(0, 255, (720, 1280, 3), dtype=np.uint8)
    _half = _world.copy(); _half[:, 640:] = 25
    check("UI heuristic: panel high, world low, right-panel high",
          ui_panel_score(_dark_panel) > 0.9
          and ui_panel_score(_world) < 0.2
          and ui_panel_score(_half) > 0.9
          and ui_panel_score(None) == 0.0)
    _ut = UiHideTracker()
    check("UI hide hysteresis: hide-confirm honoured, 2 closed show",
          _ut.update(True, 2, 0.8, hide_confirm_reads=2) is False
          and _ut.update(True, 2, 0.8, hide_confirm_reads=2) is True
          and _ut.update(False, 2, 0.1) is True
          and _ut.update(False, 2, 0.1) is False
          and _ut.update(True, 2) is True   # default: hide on 1st
          and _ut.update(None) is False and _ut.state == "visible")
    check("UI template readiness + expanded region clamp",
          expanded_search_region({"x": 5, "y": 5, "w": 50, "h": 20}, 24,
                                 100, 80) == {"x": 0, "y": 0, "w": 79, "h": 49}
          and ui_template_ready(
              {"ui_inventory_region": {"w": 100, "h": 50}},
              "inventory", np.zeros((20, 40, 3), dtype=np.uint8))
          and not ui_template_ready(_ncfg, "inventory", None))
    check("update version compare",
          version_is_newer("v1.2.0", "1.1.0")
          and not version_is_newer("v1.1.0", "1.1.0")
          and not version_is_newer("v1.0.9", "1.1.0")
          and parse_version("junk") == ())
    check("update check mock: update/current/error/no-release",
          check_for_update(fetcher=lambda u: {
              "tag_name": "v9.9.9", "html_url": "https://x"})["status"]
          == "update"
          and check_for_update(fetcher=lambda u: {
              "tag_name": "v1.1.0"})["status"] == "current"
          and check_for_update(fetcher=lambda u: {
              "tag_name": ""})["status"] == "error"
          and check_for_update(
              fetcher=lambda u: (_ for _ in ()).throw(OSError("down"))
              )["status"] == "error")
    check("autostart command quoting",
          autostart_command(r"C:\Games\PoE2ShadeOverlay.exe", frozen=True)
          == r'"C:\Games\PoE2ShadeOverlay.exe"'
          and "overlay.py" in autostart_command("python.exe", frozen=False))
    # --- 1.1.1 debug fixes: sound thread, Settings ---
    # READY transition fires sound exactly once (simulated tick)
    _rt3 = ReadyTransitionTracker()
    _seq = [_rt3.update(st, t, _ncfg) for st, t in
            (("charging", 0.0), ("ready", 1.0), ("ready", 1.2),
             ("active", 5.0), ("ready", 6.0))]
    check("READY transition sequence fires sound hook",
          _seq[1] == {"sound": True, "flash": True}
          and _seq[2] == {"sound": False, "flash": False}
          and _seq[4] == {"sound": True, "flash": True})
    # Sound playback keeps WAV bytes alive (sync-in-thread player)
    _played = []
    _ok = play_ready_sound(_ncfg, _player=lambda d: _played.append(d))
    if _ready_sound_thread is not None:
        _ready_sound_thread.join(timeout=5)
    check("READY sound plays full WAV via player hook",
          _ok is True and len(_played) == 1
          and _played[0][:4] == b"RIFF" and len(_played[0]) > 5000)
    # Settings reopen: withdrawn (post-calibration) must deiconify
    check("Settings reopen action: create/deiconify/lift",
          settings_reopen_action(False, False) == "create"
          and settings_reopen_action(True, False) == "deiconify"
          and settings_reopen_action(True, True) == "lift")
    # Calibration cancel AND complete both restore Settings;
    # double-start ignored; tick guard flag clears after finish.
    _cs = CalibrationSession()
    _started = _cs.start("ui-inventory", settings_was_open=True)
    _double = _cs.start("ui-stash", settings_was_open=True)
    _cancel_out = _cs.finish()          # Esc/cancel path
    _cs2 = CalibrationSession()
    _cs2.start("ui-map", settings_was_open=True)
    _done_out = _cs2.finish()           # saved path
    _cs3 = CalibrationSession()
    _cs3.start("buff-region", settings_was_open=False)
    check("calibration cancel/complete releases + restores Settings",
          _started and not _double
          and _cancel_out["restore_settings"] is True
          and _done_out["restore_settings"] is True
          and not _cs.active and not _cs2.active
          and _cs3.finish()["restore_settings"] is False)
    check("new-settings config keys present + safe_float junk-safe",
          all(k in _ncfg for k in (
              "visibility_hotkey", "ready_sound_enabled",
              "ready_sound_volume", "ready_sound",
              "hide_when_ui_open", "ui_heuristic_enabled",
              "ui_panel_threshold",
              "ui_template_threshold", "check_updates_on_startup",
              "start_with_windows"))
          and safe_float("junk", 0.25) == 0.25
          and safe_float(None, 8.0) == 8.0)
    check("UI calibrate targets parse, town target gone",
          parse_calibrate_args(["ui-inventory"]) == ("ui-inventory", None)
          and "town-template" not in CALIBRATE_TARGETS)

    # --- 1.1.2 debug fixes: winsound flag, stale config, alpha ---
    class _FakeWinsound:
        SND_MEMORY = 4
        # deliberately NO SND_SYNC (real winsound lacks it)
        def __init__(self):
            self.calls = []
        def PlaySound(self, data, flags):
            self.calls.append((data, flags))
    _fw = _FakeWinsound()
    _ok2 = play_ready_sound(_ncfg, _winsound=_fw)
    if _ready_sound_thread is not None:
        _ready_sound_thread.join(timeout=5)
    check("READY sound: SND_MEMORY only, no SND_SYNC needed",
          _ok2 is True and len(_fw.calls) == 1
          and _fw.calls[0][1] == _fw.SND_MEMORY
          and _fw.calls[0][0][:4] == b"RIFF")
    # Fixture READY/charging with Stephane's default_config values
    _dcfg_path = BASE_DIR / "defaults" / "default_config.json"
    if _dcfg_path.exists():
        _dcfg = load_config(_dcfg_path)
        _full_fx = classify_eclipse_icon(
            cv2.imread(str(fixture_path("eclipse_full_glory.png"))), _dcfg)
        _half_fx = classify_eclipse_icon(
            cv2.imread(str(fixture_path("eclipse_half_glory.png"))), _dcfg)
        check("default_config + fixtures: full=READY, half=charging ~50",
              _dcfg["eclipse_icon_region"]["w"] > 0
              and _full_fx.state == "ready" and _full_fx.glory_pct >= 99.5
              and _half_fx.state == "charging"
              and 42 <= _half_fx.glory_pct <= 58
              and resolve_eclipse_display(True, _full_fx.state, None)
              == "active")
    # Stale shipped placeholder config auto-repair
    with tempfile.TemporaryDirectory() as _tmp4:
        _base4 = Path(_tmp4); (_base4 / "defaults").mkdir()
        (_base4 / "defaults" / "default_config.json").write_text(
            json.dumps({"eclipse_icon_region":
                        {"x": 1909, "y": 1358, "w": 62, "h": 62},
                        "overlay_alpha": 0.65}), encoding="utf-8")
        _stale_path = _base4 / "config.json"
        _stale_path.write_text(json.dumps({
            "buff_region": {"x": 0, "y": 0, "w": 900, "h": 90},
            "eclipse_icon_region": {"x": 0, "y": 0, "w": 0, "h": 0},
            "overlay_x": 40, "overlay_y": 40}), encoding="utf-8")
        _repaired = repair_stale_shipped_config(_stale_path)
        _after = json.loads(_stale_path.read_text(encoding="utf-8"))
        check("stale shipped config restored from defaults + backup",
              _repaired and _after["eclipse_icon_region"]["w"] == 62
              and (_base4 / "config.pre-restore-backup.json").exists()
              and not repair_stale_shipped_config(_stale_path))
    # Alpha re-asserted every sync even when state tuple unchanged
    class _FakeWin:
        def __init__(self):
            self._sync_state = None; self.alpha_calls = []
        def configure(self, **kw): pass
        def attributes(self, name, value=None):
            if name == "-alpha":
                self.alpha_calls.append(value)
        def geometry(self, g): pass
        def deiconify(self): pass
        def lift(self): pass
        def withdraw(self): pass
        def state(self): return "normal"
    _root_f, _bg_f = _FakeWin(), _FakeWin()
    for _ in range(5):
        sync_background_window(_root_f, _bg_f, 200, 80, "#060606",
                               0.4875, position=(2001, 1150))
    check("bg alpha re-applied every tick, no drift/dimming",
          _bg_f.alpha_calls == [0.4875] * 5
          and abs(overlay_alphas({"overlay_alpha": 0.65,
                                  "overlay_bg_opacity": 0.75})["bg_alpha"]
                  - 0.4875) < 1e-9)

    # --- 1.1.3: placeholder repair, startup visible, UI chain ---
    with tempfile.TemporaryDirectory() as _tmp5:
        _base5 = Path(_tmp5); (_base5 / "defaults").mkdir()
        _defs5 = json.loads((BASE_DIR / "defaults"
                             / "default_config.json").read_text(
                                 encoding="utf-8"))
        (_base5 / "defaults" / "default_config.json").write_text(
            json.dumps(_defs5), encoding="utf-8")
        # Stephane's evidence config: placeholder-derived + loose box
        _ev_path = _base5 / "config.json"
        _ev_path.write_text(json.dumps({
            "buff_region": {"x": 0, "y": 0, "w": 900, "h": 90},
            "eclipse_icon_region": {"x": 1904, "y": 1350,
                                    "w": 72, "h": 77},
            "overlay_alpha": 0.85, "overlay_bg_opacity": 1.0,
            "overlay_scale": 1.0, "overlay_width": 0,
            "overlay_bg_colour": "#101018",
            "ui_inventory_template": "ui_inventory.png",
            "ui_inventory_region": {"x": 1800, "y": 100,
                                    "w": 300, "h": 120},
            "manual_visibility": False}), encoding="utf-8")
        _logs5 = []
        _restored = repair_placeholder_config(_ev_path, log=_logs5.append)
        _ev = json.loads(_ev_path.read_text(encoding="utf-8"))
        check("placeholder-derived config restored to calibrated defaults",
              "eclipse_icon_region" in _restored
              and _ev["eclipse_icon_region"] == {"x": 1909, "y": 1358,
                                                 "w": 62, "h": 62}
              and _ev["overlay_alpha"] == _defs5["overlay_alpha"]
              and _ev["overlay_bg_opacity"] == _defs5["overlay_bg_opacity"]
              and _ev["buff_region"] == _defs5["buff_region"]
              and _ev["ui_inventory_region"]["w"] == 300
              and (_base5 / "config.pre-restore-backup.json").exists()
              and any("restoring eclipse_icon_region" in m
                      for m in _logs5)
              and repair_placeholder_config(_ev_path) == [])
        # Legit custom config preserved (own icon/opacity/buff)
        _legit_path = _base5 / "legit.json"
        _legit = {"buff_region": {"x": 10, "y": 5, "w": 800, "h": 100},
                  "eclipse_icon_region": {"x": 100, "y": 900,
                                          "w": 64, "h": 64},
                  "overlay_alpha": 0.85, "overlay_bg_opacity": 0.5,
                  "overlay_scale": 1.2, "overlay_width": 260,
                  "overlay_bg_colour": "#222233"}
        _legit_path.write_text(json.dumps(_legit), encoding="utf-8")
        _legit_restored = repair_placeholder_config(
            _legit_path, defaults=_base5 / "defaults")
        _legit_after = json.loads(_legit_path.read_text(encoding="utf-8"))
        check("legit custom config preserved by repair",
              _legit_restored == []
              and all(_legit_after[k] == v for k, v in _legit.items()))
        # Fresh seed = default_config exactly (icon/alpha/bg)
        _fresh = Path(_tmp5) / "fresh"; _fresh.mkdir()
        seed_defaults(base_dir=_fresh, defaults=_base5 / "defaults",
                      log=lambda m: None)
        _fresh_cfg = load_config(_fresh / "config.json")
        check("fresh seed uses default_config exactly",
              _fresh_cfg["eclipse_icon_region"] == {"x": 1909,
                                                    "y": 1358,
                                                    "w": 62, "h": 62}
              and _fresh_cfg["overlay_alpha"] == _defs5["overlay_alpha"]
              and _fresh_cfg["overlay_bg_opacity"] == _defs5["overlay_bg_opacity"]
              and json.loads((_fresh / "config.json").read_text(
                  encoding="utf-8")) == _defs5)
        # Restore-defaults preserves UI calibration
        _restored_cfg = restore_default_settings(
            _ev_path, defaults=_base5 / "defaults",
            log=lambda m: None)
        check("restore defaults preserves UI calibration keys",
              _restored_cfg["eclipse_icon_region"]["w"] == 62
              and _restored_cfg["ui_inventory_region"]["w"] == 300)
    # Startup always visible regardless of saved visibility keys
    with tempfile.TemporaryDirectory() as _tmp6:
        _vp = Path(_tmp6) / "config.json"
        _vp.write_text(json.dumps({"manual_visibility": False,
                                   "overlay_visible": False,
                                   "f10_hidden": True}),
                       encoding="utf-8")
        _vcfg2 = load_config(_vp)
        _init = initial_visibility_state(_vcfg2)
        check("startup visible regardless of config; F10 session-only",
              "manual_visibility" not in _vcfg2
              and _init["manual_visibility"] is None
              and _init["startup_visible"] is True
              and visibility_decision(False, None, ui_hidden=True,
                                      startup_visible=True)
              == (True, "startup-visible")
              and visibility_decision(False, False,
                                      startup_visible=True)
              == (False, "manual-hide"))
    # Visibility matrix
    check("visibility matrix: inventory/gameplay/manual/settings",
          visibility_decision(True, None, ui_hidden=True)
          == (False, "ui-window-open")
          and visibility_decision(True, None, ui_hidden=False)
          == (True, "auto-visible")
          and visibility_decision(True, True, ui_hidden=True)
          == (True, "manual-show")
          and visibility_decision(True, False, settings_open=True,
                                  ui_hidden=True)
          == (True, "settings-open")
          and visibility_decision(False, None)
          == (False, "poe-not-focused")
          and next_manual_visibility(None, True) is False
          and next_manual_visibility(False, False) is None
          and next_manual_visibility(None, False) is True
          and next_manual_visibility(True, True) is False)
    # --- 1.1.4: heuristic opt-in, F10 persistence, matrix ---
    # Stephane's log: gameplay ui_score 0.946-0.991, inventory
    # template 0.05-0.12 closed -> must stay VISIBLE by default.
    check("1.1.4 gameplay ui_score .98 + template .1 = visible",
          ui_window_open(_ncfg, 0.98, {"inventory": 0.10})
          == (False, "none")
          and ui_window_open(_ncfg, 0.991, {"inventory": None,
                                            "stash": None})
          == (False, "none")
          and visibility_decision(True, None, ui_hidden=False)
          == (True, "auto-visible"))
    check("1.1.4 inventory template .9 = hidden",
          ui_window_open(_ncfg, 0.10, {"inventory": 0.90})
          == (True, "template:inventory")
          and ui_window_open(_ncfg, 0.98, {"inventory": 0.85})[0])
    _hcfg = dict(_ncfg, ui_heuristic_enabled=True)
    check("1.1.4 heuristic enabled + high score = hidden",
          ui_window_open(_hcfg, 0.98, {"inventory": 0.10})
          == (True, "heuristic")
          and ui_window_open(_hcfg, 0.50, {"inventory": 0.10})
          == (False, "none")
          and ui_heuristic_enabled({}) is False
          and ui_heuristic_enabled(
              {"ui_heuristic_enabled": "yes"}) is False)
    # Migration: old config hide_when_ui_open=true, no heuristic
    # key -> auto-hide stays, heuristic OFF; explicit True kept.
    with tempfile.TemporaryDirectory() as _tmp8:
        _mp = Path(_tmp8) / "config.json"
        _mp.write_text(json.dumps({"hide_when_ui_open": True}),
                       encoding="utf-8")
        _mcfg = load_config(_mp)
        _mp.write_text(json.dumps(
            {"hide_when_ui_open": True,
             "ui_heuristic_enabled": True}), encoding="utf-8")
        _mcfg2 = load_config(_mp)
        check("1.1.4 migration: old config heuristic off, opt-in kept",
              _mcfg["hide_when_ui_open"] is True
              and _mcfg["ui_heuristic_enabled"] is False
              and _mcfg2["ui_heuristic_enabled"] is True)
    # F10 force-show persists across focus changes: tick source
    # must not clear manual on PoE focus; cycle reaches auto.
    import inspect as _insp2
    _tick_src = _insp2.getsource(run_overlay)
    _cycle = [None]
    _vis = False  # auto-hidden (UI open)
    for _ in range(3):
        _cycle.append(next_manual_visibility(_cycle[-1], _vis))
        _vis = visibility_decision(True, _cycle[-1],
                                   ui_hidden=True)[0]
    check("1.1.4 F10 force-show persists, cycle auto/show/hide/auto",
          "manual force-show cleared" not in _tick_src
          and _cycle == [None, True, False, None]
          and visibility_decision(True, True, ui_hidden=True)
          == (True, "manual-show")
          and next_manual_visibility(None, True) is False)
    # UI template chain: save -> reload -> match -> hidden, all 7
    with tempfile.TemporaryDirectory() as _tmp7:
        _base7 = Path(_tmp7)
        _rng7 = np.random.default_rng(11)
        _frame7 = _rng7.integers(0, 255, (720, 1280, 3),
                                 dtype=np.uint8)
        _cfg7 = load_config(Path("/nonexistent-config.json"))
        _headers = {}
        for _i, _name in enumerate(UI_TEMPLATE_NAMES):
            _hdr = _rng7.integers(0, 255, (36, 180, 3),
                                  dtype=np.uint8)
            _headers[_name] = _hdr
            _x, _y = 900, 30 + _i * 90
            _frame7[_y:_y + 36, _x:_x + 180] = _hdr
            # Simulate calibration save: template file + region key
            cv2.imwrite(str(_base7 / f"ui_{_name}.png"), _hdr)
            _cfg7[f"ui_{_name}_region"] = expanded_search_region(
                {"x": _x, "y": _y, "w": 180, "h": 36}, 24,
                screen_w=1280, screen_h=720)
        _cfg7_path = _base7 / "config.json"
        save_config(_cfg7, _cfg7_path)
        _cfg7r = load_config(_cfg7_path)
        _tpls7 = load_ui_templates(_cfg7r, base_dir=_base7,
                                   log=lambda m: None)
        _scores7 = ui_template_scores(_frame7, _tpls7, _cfg7r)
        _tracker7 = UiHideTracker()
        _tracker7.update(max(_scores7.values()) >= 0.85, 2)
        _hidden7 = _tracker7.update(max(_scores7.values()) >= 0.85, 2)
        _status7 = ui_template_status(_cfg7r, _base7)
        check("UI templates save->reload->match->hidden (all 7)",
              all(v is not None and v >= 0.85
                  for v in _scores7.values())
              and _hidden7 is True
              and all(_status7[n]["calibrated"]
                      for n in UI_TEMPLATE_NAMES)
              and visibility_decision(True, None, ui_hidden=_hidden7)
              == (False, "ui-window-open"))
        check("1.1.8 settings font scaling clamps",
              settings_font_sizes(840, 880)["base"] == 12
              and settings_font_sizes(1680, 1760)["base"] == 20
              and settings_font_sizes(1680, 1760)["heading"] == 24
              and settings_font_sizes(300, 300)["base"] == 10
              and settings_font_scale(840, 1760) == 1.0
              and settings_font_scale("x", None) == 1.0)
        check("1.1.8 settings tabs order",
              SETTINGS_SECTIONS == ("Display", "Eclipse", "Shades",
                                    "Auto-hide", "Calibration",
                                    "General")
              and len(UI_TEMPLATE_NAMES) == 7)
        check("1.1.7 character/last_bastion/hire_units targets+defaults",
              UI_TEMPLATE_NAMES[-3:] == ("character", "last_bastion",
                                         "hire_units")
              and CALIBRATE_TARGETS["ui-character"]
              == ("ui_character_region", "ui_character_template")
              and CALIBRATE_TARGETS["ui-last-bastion"]
              == ("ui_last_bastion_region", "ui_last_bastion_template")
              and CALIBRATE_TARGETS["ui-hire-units"]
              == ("ui_hire_units_region", "ui_hire_units_template")
              and all(_cfg7r[f"ui_{n}_template"] == f"ui_{n}.png"
                      and _status7[n]["calibrated"]
                      for n in UI_TEMPLATE_NAMES[-3:]))
        # Region lost: full-frame fallback still matches
        _cfg7r["ui_inventory_region"] = {"x": 0, "y": 0, "w": 0, "h": 0}
        check("UI template region lost -> full-frame fallback match",
              ui_template_scores(_frame7, _tpls7, _cfg7r)
              ["inventory"] >= 0.85)
    # Wrong-size Eclipse crop: full rescued, half not inflated
    _full_img = cv2.imread(str(fixture_path("eclipse_full_glory.png")))
    _half_img = cv2.imread(str(fixture_path("eclipse_half_glory.png")))
    def _wrong_crop(_img):
        _icon = cv2.resize(_img, (62, 62))
        _canvas = np.full((77, 72, 3), 20, dtype=np.uint8)
        _canvas[8:70, 5:67] = _icon
        return _canvas
    check("Eclipse wrong 72x77 crop: full READY, half charging",
          classify_eclipse_icon(_wrong_crop(_full_img), _dcfg).state
          == "ready"
          and classify_eclipse_icon(_wrong_crop(_half_img), _dcfg).state
          == "charging"
          and classify_eclipse_icon(_half_img, _dcfg).glory_pct < 60)

    # --- 1.1.5: speed (auto-hide latency + Shade fps) ---
    _scfg = load_config(Path("/nonexistent-config.json"))
    check("1.1.5 speed defaults: 20fps, ui check 0.06s, hide-on-1st",
          capture_fps(_scfg) == 20 and tick_interval_ms(_scfg) == 50
          and ui_check_interval(_scfg) == 0.06
          and ui_hide_confirm_reads(_scfg) == 1
          and ui_confirm_reads(_scfg) == 2
          and capture_fps({"capture_fps": 99}) == 30
          and capture_fps({"capture_fps": 1}) == 5
          and ui_check_interval({"ui_check_interval_seconds": 0})
          == 0.03)
    # Latency budget: worst hide = one ui interval + one tick;
    # Shade change = confirm reads at capture fps. Was ~750ms+.
    check("1.1.5 latency budget: hide <=110ms, shade <=100ms",
          ui_check_interval(_scfg) * 1000 + tick_interval_ms(_scfg)
          <= 110
          and _scfg["shade_confirm_reads"] / capture_fps(_scfg)
          <= 0.10)
    _trk = UiHideTracker()
    _h1 = _trk.update(True, 2, hide_confirm_reads=1)
    _s1 = _trk.update(False, 2, hide_confirm_reads=1)
    _s2 = _trk.update(False, 2, hide_confirm_reads=1)
    check("1.1.5 tracker: hide first read, show after 2 closed",
          _h1 is True and _s1 is True and _s2 is False)
    with tempfile.TemporaryDirectory() as _tmp9:
        _sp = Path(_tmp9) / "config.json"
        _sp.write_text(json.dumps(
            {"capture_fps": 8, "ui_check_interval_seconds": 0.25}),
            encoding="utf-8")
        _mig = load_config(_sp)
        _sp.write_text(json.dumps(
            {"capture_fps": 12, "ui_check_interval_seconds": 0.10}),
            encoding="utf-8")
        _keep = load_config(_sp)
        check("1.1.5 migration: old speed defaults upgraded, tuned kept",
              _mig["capture_fps"] == 20
              and _mig["ui_check_interval_seconds"] == 0.06
              and _keep["capture_fps"] == 12
              and _keep["ui_check_interval_seconds"] == 0.10)
        # ROI-only UI scoring: fake grabber must see only the
        # small search regions, never a full frame; early exit.
        _rng9 = np.random.default_rng(5)
        _hdr9 = _rng9.integers(0, 255, (36, 180, 3), dtype=np.uint8)
        _roi_frame = _rng9.integers(0, 255, (84, 228, 3),
                                    dtype=np.uint8)
        _roi_frame[24:60, 24:204] = _hdr9
        _cfg9 = dict(_scfg)
        _cfg9["ui_inventory_region"] = {"x": 876, "y": 36,
                                        "w": 228, "h": 84}
        _tpls9 = {"ui_inventory": _hdr9, "ui_stash": _hdr9,
                  "ui_tree": None, "ui_map": None}
        _cfg9["ui_stash_region"] = {"x": 0, "y": 0, "w": 228,
                                    "h": 84}
        _grabs = []
        def _fake_grab(region):
            _grabs.append(dict(region))
            return _roi_frame
        _roi_scores = ui_template_scores_roi(_fake_grab, _tpls9,
                                             _cfg9)
        check("1.1.5 UI ROI grab: small regions only, early exit",
              _roi_scores["inventory"] >= 0.85
              and _roi_scores["stash"] is None
              and len(_grabs) == 1
              and _grabs[0]["w"] == 228
              and ui_needs_full_frame(_cfg9, _tpls9) is False
              and ui_needs_full_frame(
                  dict(_cfg9, ui_heuristic_enabled=True),
                  _tpls9) is True
              and ui_needs_full_frame(
                  dict(_cfg9, ui_inventory_region={
                      "x": 0, "y": 0, "w": 0, "h": 0}),
                  _tpls9) is True)
        # Digit templates cached (same objects, no disk re-read).
        _ddir = Path(_tmp9) / "digits"; _ddir.mkdir()
        cv2.imwrite(str(_ddir / "3.png"),
                    _rng9.integers(0, 255, (14, 8, 3),
                                   dtype=np.uint8))
        _d1 = load_digit_templates(_ddir)
        _d2 = load_digit_templates(_ddir)
        check("1.1.5 digit templates cached by mtime",
              _d1 is _d2 and "3" in _d1)
    # Grayscale buff match still finds icon / rejects absent.
    _rng10 = np.random.default_rng(9)
    _buff10 = _rng10.integers(0, 255, (164, 1017, 3), dtype=np.uint8)
    _icon10 = _rng10.integers(0, 255, (66, 68, 3), dtype=np.uint8)
    _buff10[8:74, 392:460] = _icon10
    _m10 = find_template(_buff10, _icon10, 0.80)
    check("1.1.5 grayscale find_template finds/rejects correctly",
          _m10 is not None and (_m10.x, _m10.y) == (392, 8)
          and _gray_template(_icon10) is _gray_template(_icon10))

    if failures:
        print(f"Self-test FAILED: {failures}")
        return 1
    print("Self-test PASSED (all checks). Note: this validates the matching "
          "logic on synthetic images only - not in-game.")
    return 0


# --------------------------------------------------------------------------

def parse_calibrate_args(parts):
    """['buff-region'] -> (target, None); ['digit','7'] -> ('digit','7')."""
    if not parts:
        raise ValueError("--calibrate needs a target")
    if parts[0] == "digit":
        if len(parts) != 2 or parts[1] not in list("1234567"):
            raise ValueError("digit calibration: --calibrate digit <1-7> "
                             "(e.g. --calibrate digit 7 with 7 Shades up)")
        return "digit", parts[1]
    if len(parts) != 1 or parts[0] not in CALIBRATE_TARGETS:
        raise ValueError("--calibrate target must be one of: "
                         + ", ".join(sorted(CALIBRATE_TARGETS))
                         + ", or 'digit <1-7>'")
    return parts[0], None


def setup_frozen_logging(want_console: bool = False) -> None:
    """Windowed .exe has no console: log to overlay.log next to the exe.

    With --debug/--self-test/--calibrate, first try to allocate a real
    Windows console so prints are visible live; fall back to the log
    file. No-op when running from source (normal console already there).
    """
    if not getattr(sys, "frozen", False):
        return
    if want_console and sys.platform == "win32":
        try:
            import ctypes
            if ctypes.windll.kernel32.AllocConsole():
                sys.stdout = open("CONOUT$", "w", buffering=1)
                sys.stderr = open("CONOUT$", "w", buffering=1)
                return
        except Exception:
            pass
    try:
        log = open(BASE_DIR / "overlay.log", "a", buffering=1,
                   encoding="utf-8", errors="replace")
        sys.stdout = log
        sys.stderr = log
    except Exception:
        pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--self-test", action="store_true",
                        help="run the synthetic headless test and exit")
    parser.add_argument("--screenshot", action="store_true",
                        help="save screenshot.png of the primary monitor")
    parser.add_argument("--calibrate", nargs="+", metavar="TARGET",
                        help="drag a box on a frozen screenshot to calibrate; "
                             "digit calibration: --calibrate digit <1-7>")
    parser.add_argument("--debug", action="store_true",
                        help="save crops to debug/ and print OCR/Eclipse values")
    parser.add_argument("--tray-test", action="store_true",
                        help="run ONLY the system tray icon for 30s "
                             "with [tray] diagnostics (no overlay)")
    parser.add_argument("--settings", action="store_true",
                        help="open the Settings window on startup "
                             "(also: tray icon / right-click / F9)")
    args = parser.parse_args(argv)
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    setup_frozen_logging(want_console=bool(
        args.debug or args.self_test or args.calibrate
        or args.tray_test))

    if args.tray_test:
        return run_tray_test()
    if args.self_test:
        return run_self_test()
    # First run: seed config/templates/digits from bundled defaults/
    # (author's calibration). Never overwrites existing user files.
    seed_defaults()
    repair_placeholder_config()
    repair_ui_calibration()
    if args.screenshot:
        take_screenshot()
        return 0
    if args.calibrate:
        try:
            target, digit = parse_calibrate_args(args.calibrate)
        except ValueError as exc:
            parser.error(str(exc))
        calibrate(target, digit)
        return 0
    cfg = load_config()
    if args.debug:
        cfg["debug"] = True
        print("[debug] on - crops in debug/, values printed every ~2s")
    run_overlay(cfg, open_settings_on_start=args.settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
