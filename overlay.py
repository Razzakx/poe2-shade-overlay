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
    python overlay.py --calibrate digit 7  # tight box on digit 7 (repeat 0-9)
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
OVERLAY_VERSION = "2026-12-23 default-calibration"

DEFAULT_CONFIG = {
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
    "digits_dir": "digits",                    # optional 0.png..9.png (preferred over OCR if present)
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
    # the display changes (kills one-frame OCR flicker; at 8 fps the delay
    # is ~0.25s). 0/absent still shows immediately. Toggle off if unwanted.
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
    # for the old behaviour: a brief dark-gold flash the moment
    # Eclipse becomes ready, then back to the normal background.
    # READY only - ACTIVE/charging backgrounds are unchanged.
    "keep_ready_bg_colour": True,
    # READY indication style (Settings -> Colours): "bg" = panel
    # background changes to the READY colour (keep/flash toggle
    # above); "frame" = panel background stays normal and a solid
    # box/frame is drawn around the panel edge while READY.
    "eclipse_ready_style": "bg",
    "ready_frame_colour": "#FFD75E",      # gold
    "ready_frame_thickness": 4,           # px at scale 1.0 (slider)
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
    "capture_fps": 8,                          # 5-10 keeps CPU low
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
    # Settings window theme: "system" follows the Windows app theme
    # (AppsUseLightTheme), or force "light" / "dark".
    "settings_theme": "system",
    # System tray icon (Windows): right-click for Settings /
    # Show-Hide / click-through / Quit, double-click for Settings.
    # Works while the overlay is click-through or PoE-only hidden,
    # and when global hotkeys fail. Restart to apply a change.
    "show_tray_icon": True,

    # Shade label colour: default colour, plus optional per-count colours
    # (Settings pickers). Defaults run low=red -> high=green.
    "shade_colour": "#e8e8ff",
    "shade_colours_enabled": True,
    "shade_colours": {
        "0": "#808080", "1": "#ff4444", "2": "#ff7722", "3": "#ffaa00",
        "4": "#ffdd33", "5": "#bbdd33", "6": "#66dd44", "7": "#00ff66",
    },
}


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if path.exists():
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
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
    for _obsolete in ("show_darkness_bar", "darkness_region",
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
    return cfg


def save_config(cfg: dict, path: Path = CONFIG_PATH) -> None:
    """Write config.json atomically (temp file + replace).

    Position is saved on drag/quit, so a crash or Task-Manager kill
    mid-write must not leave a truncated config.json behind (that
    would lose calibration AND position on next launch).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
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


def shade_colour_for_count(cfg: dict, count) -> str:
    """Shade label colour for a count (per-number colours if enabled)."""
    default = cfg.get("shade_colour", "#e8e8ff")
    if not is_hex_colour(default):
        default = "#e8e8ff"
    if count is None or not cfg.get("shade_colours_enabled", True):
        return default
    per_count = cfg.get("shade_colours") or {}
    colour = per_count.get(str(count))
    return colour if is_hex_colour(colour) else default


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


def overlay_alphas(cfg: dict) -> dict:
    """Smooth window alphas for the two-window overlay (pure).

    Text window alpha = overall opacity. Background window alpha =
    overall * background opacity, so the two sliders compose the
    way the old single window behaved (overall faded everything,
    background opacity faded only the panel) - but now as real
    per-window alpha instead of a pixelated dither. (The brief
    READY flash panel overrides bg opacity to solid in
    overlay_panel_style; apply_overlay_style multiplies overall
    by the panel's bg_opacity, so keep-bg panels still respect
    the slider during the flash window.)
    """
    try:
        overall = min(1.0, max(0.2, float(cfg.get("overlay_alpha", 0.85))))
    except (TypeError, ValueError):
        overall = 0.85
    bg_opacity = clamp01(cfg.get("overlay_bg_opacity", 1.0))
    return {"overall": overall, "text_alpha": overall,
            "bg_opacity": bg_opacity,
            "bg_alpha": overall * bg_opacity}


# Brief panel colour used when Eclipse first becomes READY and the
# keep-READY-background toggle is OFF (the pre-existing flash).
READY_FLASH_BG_COLOUR = "#4a3a00"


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


def overlay_panel_style(cfg: dict, eclipse_display=None,
                        flash: bool = False) -> dict:
    """Panel background + READY/ACTIVE frame for the Eclipse state.

    Each state has an indication style (Settings -> Colours):
    "bg" (default) recolours the panel; "frame" keeps the panel
    background NORMAL (no colour change, no flash, no text flip)
    and draws a solid frame/box around the panel edge for as long
    as that state lasts (frame_visible/frame_colour/
    frame_thickness in the result), disappearing otherwise.

    READY "bg" + keep_ready_bg_colour ON: panel stays in the
    READY colour until Eclipse leaves READY, at the user's
    background opacity. READY "bg" + keep OFF: brief solid
    dark-gold flash, then normal background.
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
    if flash:
        return {"bg": READY_FLASH_BG_COLOUR, "bg_opacity": 1.0,
                "ready_panel": False, "active_panel": False,
                "coloured_panel": False, **hidden_frame}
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


def panel_text_colour(cfg: dict, eclipse_display=None,
                      flash: bool = False):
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
    panel = overlay_panel_style(cfg, eclipse_display, flash)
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
    nothing.
    """
    try:
        scale = min(3.0, max(0.4, float(cfg.get("overlay_scale", 1.0))))
    except (TypeError, ValueError):
        scale = 1.0
    pad_x = max(8, int(14 * scale))
    pad_y = max(2, int(3 * scale))
    frame_t = reserved_frame_thickness_px(cfg)
    natural_w = max(shade_w, skill_w) + 2 * pad_x + 2 * frame_t
    try:
        width = int(cfg.get("overlay_width", 0) or 0)
    except (TypeError, ValueError):
        width = 0
    width = width if width > 0 else natural_w
    # Never narrower than the frame itself plus a sliver of panel.
    width = max(width, 2 * frame_t + 8)
    height = frame_t + pad_y + shade_h + skill_h + pad_y + frame_t
    centre_x = width / 2
    return {"width": int(width), "height": int(height),
            "pad_x": pad_x, "pad_y": pad_y,
            "centre_x": centre_x,
            "shade_x": centre_x, "skill_x": centre_x,
            "frame_thickness": frame_t,
            "panel_x0": frame_t, "panel_y0": frame_t,
            "panel_x1": int(width) - frame_t,
            "panel_y1": int(height) - frame_t,
            "shade_y": frame_t + pad_y + shade_h // 2,
            "skill_y": frame_t + pad_y + shade_h + skill_h // 2}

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


def find_template(image_bgr, template_bgr, threshold: float) -> Optional[Match]:
    """Best template match in `image_bgr`, or None if below `threshold`.

    This is what makes the moving buff icon a non-issue: we search the whole
    buff-bar region every frame instead of watching one fixed spot.
    """
    import cv2

    if image_bgr is None or template_bgr is None:
        return None
    ih, iw = image_bgr.shape[:2]
    th, tw = template_bgr.shape[:2]
    if tw > iw or th > ih or tw == 0 or th == 0:
        return None
    result = cv2.matchTemplate(image_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _min, max_val, _min_loc, max_loc = cv2.minMaxLoc(result)
    if max_val < threshold:
        return None
    return Match(score=float(max_val), x=int(max_loc[0]), y=int(max_loc[1]),
                 w=int(tw), h=int(th))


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
    templates = {}
    for d in present:
        tmpl = cv2.imread(str(digits_dir / f"{d}.png"), cv2.IMREAD_COLOR)
        if tmpl is not None:
            templates[d] = tmpl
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
    """Match user-calibrated digit crops (digits/0.png ... 9.png)."""
    return digit_template_digits_debug(
        crop_bgr, digits_dir, threshold, max_shades)[0]

class ShadeSmoother:
    """Require N consecutive identical reads before changing the display.

    Kills one-frame OCR flicker (e.g. a single 7 among 1s). At 8 fps
    with N=2 a real change shows after ~0.25s. Absent (0) and the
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
        if digit_templates_present(digits_dir):
            number, raw, best_template = _digit_template_read(
                crop, digits_dir,
                float(cfg.get("digit_template_threshold", 0.35)),
                max_shades)
            if number is not None:
                source = "digit-templates"
                raw += f" accepted={number} via digit-templates"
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


def _glory_arc(yellow, cfg: dict):
    """Measure the bright-yellow Glory arc around the icon.

    The bar starts at TOP-CENTRE and fills clockwise. We bin bright
    yellow pixels in the icon's outer ring by angle (clockwise from
    top-centre, 1-degree bins) and take the CONTIGUOUS run from the
    start, tolerating gaps up to 7 degrees (corner art, keybind label,
    anti-aliasing). Contiguous-from-start is the Glory measure: stray
    yellow elsewhere (frame highlights, art) cannot inflate it, unlike
    the old total-arc fraction with 3x3 dilation, which counted the
    bronze frame and read high / triggered READY early.

    Anchors (real crops, strict bright-yellow mask): full Glory
    contiguous = 0.994, ~50% Glory = 0.522, bar erased = 0.000.
    Assumes a TIGHT eclipse-icon calibration box (icon fills the box,
    as in the fixture crops); extra margin shifts the ring/centre and
    dilutes the reading - recalibrate tight if % is way off.

    Returns (contiguous_fraction, -1, contiguous_fraction); the middle
    value was the old perimeter inset, kept for debug compatibility.
    """
    import numpy as np

    h, w = yellow.shape
    if h < 8 or w < 8 or not yellow.any():
        return 0.0, -1, 0.0
    yy, xx = np.mgrid[0:h, 0:w]
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    dx = (xx - cx) / (w / 2.0)
    dy = (yy - cy) / (h / 2.0)
    cheb = np.maximum(np.abs(dx), np.abs(dy))
    ring = yellow & (cheb >= 0.72) & (cheb <= 1.02)
    if not ring.any():
        return 0.0, -1, 0.0
    # Angle clockwise from top-centre: top = -90 deg in atan2 terms.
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
    contiguous = run / 360.0
    return float(contiguous), -1, float(contiguous)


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


def load_template(filename: str):
    import cv2

    path = BASE_DIR / filename
    if not path.exists():
        return None
    return cv2.imread(str(path), cv2.IMREAD_COLOR)


# --------------------------------------------------------------------------
# Calibration helpers
# --------------------------------------------------------------------------

CALIBRATE_TARGETS = {
    # "digit" handled specially: --calibrate digit <0-9> -> digits/<n>.png
    "buff-region": ("buff_region", None),
    "skill-region": ("skill_region", None),
    "eclipse-icon": ("eclipse_icon_region", None),
    "shade-template": (None, "shade_template"),
    "eclipse-ready": (None, "eclipse_ready_template"),
    "eclipse-cooldown": (None, "eclipse_cooldown_template"),
    "eclipse-active": (None, "eclipse_active_template"),
    "eclipse-active-skill": (None, "eclipse_active_skill_template"),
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
        x0, x1 = sorted((start["x"], event.x))
        y0, y1 = sorted((start["y"], event.y))
        selection.update(x=x0, y=y0, w=x1 - x0, h=y1 - y0)
        root.destroy()

    canvas.bind("<ButtonPress-1>", on_press)
    canvas.bind("<B1-Motion>", on_drag)
    canvas.bind("<ButtonRelease-1>", on_release)
    root.bind("<Escape>", lambda _e: root.destroy())
    root.mainloop()

    if not selection or selection["w"] < 4 or selection["h"] < 4:
        print("Calibration cancelled (no box dragged).")
        return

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
        print(f"Saved digit template {out} ({crop.shape[1]}x{crop.shape[0]} "
              f"px). Digit templates are preferred over OCR. Calibrate "
              "each digit you actually see (1-9, and 0 if counts hit 10+).")
        return
    region_key, template_key = CALIBRATE_TARGETS[target]
    if region_key:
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
    ("Show/Hide overlay", "toggle_visibility", False),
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


def resolve_overlay_visibility(auto_show, manual_visibility,
                               settings_open: bool = False) -> bool:
    """Final show/hide: Settings open always shows; a tray
    Show/Hide choice (manual True/False) overrides PoE-only
    auto visibility; otherwise the auto decision stands."""
    if settings_open:
        return True
    if manual_visibility is not None:
        return bool(manual_visibility)
    return bool(auto_show)


def make_tray_icon_image(size: int = 64):
    """Programmatic tray icon: purple orb, gold ring + diamond.

    Generated with Pillow at runtime - no .ico file to ship/lose.
    """
    from PIL import Image, ImageDraw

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
                           panel_bg, bg_alpha, position=None) -> bool:
    """Sync the smooth-alpha background window under the text window.

    Same position/size as the text window, panel colour, window
    alpha = overall * background opacity (real per-window alpha,
    no dither). Hidden entirely at alpha 0 (floating text), and
    never shown while the text window is withdrawn (PoE-only /
    calibration hide both). Only touches Tk when something
    actually changed, so the 8fps tick does not churn geometry or
    z-order. Returns True if the background window is in use.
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
        state = (int(width), int(height), int(x), int(y),
                 panel_bg, round(float(bg_alpha), 4))
        if getattr(bg_window, "_sync_state", None) == state:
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
                        flash: bool = False,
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
    off = brief solid flash. READY/ACTIVE style "frame" instead
    keeps the normal panel (no text flip) and draws a solid frame
    rectangle around the panel edge on the TEXT canvas (alpha =
    overall opacity, so the frame stays full-strength even at
    low/zero background opacity; layout reserves the max frame
    thickness so nothing jumps, and a thinner frame is centred
    in that reserved band).
    Both text lines are centred horizontally in the panel.
    """
    import tkinter.font as tkfont

    panel = overlay_panel_style(cfg, eclipse_display, flash)
    bg = panel["bg"]
    alphas = overlay_alphas(cfg)
    # Panel alpha from the PANEL's opacity (flash panel = solid,
    # keep-bg READY/ACTIVE panels respect the slider).
    bg_alpha = alphas["overall"] * panel["bg_opacity"]
    ready_text = panel_text_colour(cfg, eclipse_display, flash)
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
            inset = max(0, reserved - t) / 2 + t / 2
            canvas.itemconfig(frame_item, state="normal", fill="",
                              outline=panel["frame_colour"], width=t)
            canvas.coords(frame_item, inset, inset,
                          width - inset, height - inset)
            canvas.tag_raise(frame_item)
        else:
            canvas.itemconfig(frame_item, state="hidden")
    # Both lines centred horizontally in the panel.
    for _name in ("shade", "skill"):
        canvas.itemconfig(items[_name], anchor="center")
    canvas.coords(items["shade"], layout["shade_x"], layout["shade_y"])
    canvas.coords(items["skill"], layout["skill_x"], layout["skill_y"])
    # Coloured READY/ACTIVE panel: contrasting text when needed
    # (gold-on-gold is unreadable). Otherwise restore the colours
    # set_text last chose, so toggling a keep-bg option off in
    # Settings recolours immediately, not next capture tick.
    preferred = getattr(root, "_preferred_text_colours", {})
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
        sync_background_window(root, bg_window, width, height,
                               bg, bg_alpha, position=(pos_x, pos_y))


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
            elif cls == "Scrollbar":
                widget.configure(bg=palette["button_bg"],
                                 troughcolor=palette["trough"],
                                 activebackground=palette["active_bg"])
        except Exception:
            pass
        for child in widget.winfo_children():
            walk(child)

    walk(win)

def open_settings_window(root, cfg: dict, apply_style, launch_calibration,
                         before_save=None):
    """Settings UI: size/opacity, colours, per-Shade colours, calibration.

    Every change applies live and saves to config.json next to the
    exe/source. Opened via tray icon, right-click menu, F9, or --settings.
    """
    import tkinter as tk
    from tkinter import colorchooser

    existing = getattr(root, "_settings_win", None)
    if existing is not None:
        try:
            existing.lift()
            existing.focus_force()
            return existing
        except Exception:
            pass

    win = tk.Toplevel(root)
    root._settings_win = win
    win.title("PoE2 Overlay Settings")
    win.attributes("-topmost", True)
    win.resizable(False, True)
    # Scrollable body: colour rows for 0-7 Shades make this tall.
    canvas = tk.Canvas(win, width=610, height=680, highlightthickness=0)
    scrollbar = tk.Scrollbar(win, orient="vertical",
                             command=canvas.yview)
    canvas.configure(yscrollcommand=scrollbar.set)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    inner = tk.Frame(canvas)
    canvas.create_window((0, 0), window=inner, anchor="nw")
    inner.bind("<Configure>", lambda _e: canvas.configure(
        scrollregion=canvas.bbox("all")))
    win.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(
        -1 if e.delta > 0 else 1, "units"))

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
        tk.Label(inner, text=text, font=("Segoe UI", 11, "bold")).grid(
            row=row, column=0, columnspan=3, sticky="w", padx=10, pady=(10, 2))
        row += 1

    def slider(label, key, lo, hi, resolution, fmt="{:.2f}"):
        nonlocal row
        tk.Label(inner, text=label).grid(row=row, column=0, sticky="w",
                                       padx=10)
        var = tk.DoubleVar(value=float(cfg.get(key, lo)))
        value_label = tk.Label(inner, text=fmt.format(var.get()), width=6)
        value_label.grid(row=row, column=2, padx=(0, 10))

        def on_slide(_value):
            cfg[key] = round(float(var.get()), 3)
            value_label.config(text=fmt.format(var.get()))
            changed(save=False)          # live preview, save on release

        scale = tk.Scale(inner, from_=lo, to=hi, resolution=resolution,
                         orient="horizontal", length=220, variable=var,
                         showvalue=False, command=on_slide)
        scale.grid(row=row, column=1, sticky="ew", pady=2)
        scale.bind("<ButtonRelease-1>", lambda _e: persist())
        row += 1
        return var

    def colour_row(label, get, set_):
        nonlocal row
        tk.Label(inner, text=label).grid(row=row, column=0, sticky="w",
                                       padx=10)
        button = tk.Button(inner, text=get(), bg=get(), width=14,
                           relief="groove")
        button._keep_bg = True   # theme must not repaint the swatch
        button.grid(row=row, column=1, sticky="w", pady=2)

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

    heading("Visibility & Settings theme")
    poe_only = tk.BooleanVar(value=bool(cfg.get("only_show_in_poe", True)))

    def toggle_poe_only():
        cfg["only_show_in_poe"] = bool(poe_only.get())
        changed()

    tk.Checkbutton(
        inner, text="Only show overlay while Path of Exile 2 is focused",
        variable=poe_only, command=toggle_poe_only).grid(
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
    colour_row("Shade text (default)",
               lambda: cfg.get("shade_colour", "#e8e8ff"),
               lambda c: cfg.__setitem__("shade_colour", c))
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
             "(off = brief flash only)",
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
    for count in range(0, int(cfg.get("max_shades", 7)) + 1):
        colour_row(
            f"Shades = {count}",
            lambda n=count: shade_colour_for_count(
                dict(cfg, shade_colours_enabled=True), n),
            lambda c, n=count: cfg["shade_colours"].__setitem__(str(n), c))

    heading("Calibration (drag a box on a frozen screenshot)")
    tk.Label(inner, text="Get PoE 2 into the right state first, then click. "
                       "The overlay hides while you drag.",
             wraplength=470, justify="left").grid(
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
    tk.Label(inner, text="Digit template for Shade count:").grid(
        row=row, column=0, sticky="w", padx=10)
    digit_var = tk.StringVar(value="7")
    tk.Spinbox(inner, from_=0, to=9, width=4, textvariable=digit_var).grid(
        row=row, column=1, sticky="w")
    tk.Button(inner, text="Calibrate digit",
              command=lambda: launch_calibration("digit", digit_var.get())
              ).grid(row=row, column=2, sticky="w", padx=(0, 10))
    row += 1

    tk.Button(inner, text="Close", command=win.destroy).grid(
        row=row, column=0, columnspan=3, pady=12)

    def on_close():
        root._settings_win = None
        win.destroy()

    win.protocol("WM_DELETE_WINDOW", on_close)
    # Apply System/Light/Dark to every widget just built (live-switch
    # via the theme radios above re-runs this).
    apply_settings_theme(win, resolve_settings_theme(cfg))
    return win


def run_overlay(cfg: dict, open_settings_on_start: bool = False) -> None:
    import mss
    import tkinter as tk

    print(f"[info] PoE2 overlay version: {OVERLAY_VERSION}")

    templates = {}

    def reload_templates():
        templates["shade"] = load_template(cfg["shade_template"])
        templates["ready"] = load_template(cfg["eclipse_ready_template"])
        templates["cooldown"] = load_template(
            cfg["eclipse_cooldown_template"])
        templates["active"] = load_template(cfg["eclipse_active_template"])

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
              "bar around skill icon).")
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
    present_digits = digit_templates_present(BASE_DIR / cfg["digits_dir"])
    if present_digits:
        print(f"[info] Digit templates calibrated for: "
              f"{''.join(present_digits)} (preferred over OCR)")
    timer = CooldownTimer(duration=float(cfg["cooldown_seconds"]))
    # Restore the last position BEFORE the window is ever shown, and
    # track it explicitly from here on (see OverlayPositionSaver).
    restored_position = overlay_position_from_config(cfg)
    record_overlay_position(cfg, *restored_position)
    state = {"click_through": bool(cfg.get("click_through", False)),
             "flash_until": 0.0, "was_ready": False,
             "eclipse_display": None,
             "hidden_poe_only": False,
             # Tray Show/Hide override: None = PoE-only auto,
             # True = force show, False = force hide.
             "manual_visibility": None, "overlay_visible": True,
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
                            flash=time.monotonic() < state.get(
                                "flash_until", 0.0),
                            eclipse_display=state.get("eclipse_display"),
                            bg_window=bg_window,
                            position=position_saver.position)

    def hide_overlay():
        root.withdraw()
        bg_window.withdraw()
        bg_window._sync_state = "hidden"

    def show_overlay():
        root.deiconify()
        # Force the next apply_style to re-sync/show the panel
        # window underneath (it stays hidden at bg opacity 0).
        bg_window._sync_state = None
        apply_style()

    # First style pass at the restored position, then show (unless
    # PoE-only visibility says stay hidden until the game is focused).
    apply_style()
    root.update_idletasks()
    print(f"[info] restored overlay position "
          f"{restored_position[0]},{restored_position[1]}")
    if overlay_should_show(cfg, get_foreground_window_title()):
        show_overlay()
    else:
        state["hidden_poe_only"] = True
        state["overlay_visible"] = False
        hide_overlay()
    state["position_tracking_ready"] = True

    # Drag to move (disabled while click-through is on, by definition).
    drag: dict = {}

    def on_press(event):
        # Screen coords: press may land on the text window (on a
        # glyph) or the background window (panel area, through the
        # keyed text window) - offsets must work for both. Anchor to
        # the tracked position, not winfo_x()/winfo_y() (they lag).
        drag["dx"] = event.x_root - position_saver.position[0]
        drag["dy"] = event.y_root - position_saver.position[1]

    def on_drag(event):
        x = event.x_root - drag["dx"]
        y = event.y_root - drag["dy"]
        # Track + debounce-save the live position, so quitting (or
        # crashing) mid/just-after a drag still keeps the new spot.
        position_saver.note(x, y)
        root.geometry(format_overlay_geometry(x, y))
        bg_window.geometry(format_overlay_geometry(
            x, y, bg_window.winfo_width(), bg_window.winfo_height()))
        bg_window._sync_state = None  # re-sync z-order on release

    def on_release(_event):
        apply_style()  # panel window back under text, exact size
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
        """Hide overlay, run drag-box calibration in a subprocess (same
        exe/source), then reload config + templates live."""
        import subprocess
        import threading
        # Live position into cfg + disk first: the calibration
        # subprocess loads/saves config.json, and the reload below
        # must not revert a just-dragged position.
        position_saver.sync_to_config()
        preserved_position = position_saver.position
        try:
            save_config(cfg)
        except Exception:
            pass
        win = getattr(root, "_settings_win", None)
        if win is not None:
            win.withdraw()
        hide_overlay()
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--calibrate", target]
        else:
            cmd = [sys.executable, str(BASE_DIR / "overlay.py"),
                   "--calibrate", target]
        if digit is not None:
            cmd.append(str(digit))
        print(f"[info] calibration: {' '.join(cmd)}")

        def _wait():
            try:
                subprocess.run(cmd, cwd=str(BASE_DIR))
            except Exception as exc:
                print(f"[warn] calibration launch failed: {exc}")

            def _restore():
                debug = cfg.get("debug")
                cfg.update(load_config())
                if debug:
                    cfg["debug"] = True
                # Position is ours, not the subprocess's: keep the
                # spot the overlay was in when calibration started.
                position_saver.position = preserved_position
                position_saver.sync_to_config()
                reload_templates()
                state["hidden_poe_only"] = False
                state["eclipse_display"] = None  # next tick re-detects
                show_overlay()
                print("[info] calibration done, config/templates reloaded")
            root.after(0, _restore)

        threading.Thread(target=_wait, daemon=True).start()

    def show_settings():
        # Tray/hotkey thread -> hop onto the Tk thread. Even when
        # PoE-only visibility (or tray Hide) has the overlay hidden,
        # Settings must still come up.
        def _open():
            if state.get("hidden_poe_only"):
                state["hidden_poe_only"] = False
                show_overlay()
            open_settings_window(
                root, cfg, apply_style, launch_calibration,
                before_save=position_saver.sync_to_config)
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
        # Tray Show/Hide: force the opposite of what is on screen
        # now, overriding PoE-only auto visibility until toggled
        # back. Works while click-through / alt-tabbed.
        state["manual_visibility"] = not state.get(
            "overlay_visible", True)
        print(f"[info] Tray Show/Hide: overlay "
              f"{'shown' if state['manual_visibility'] else 'hidden'} "
              "(manual override; toggle again to reverse).")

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
    ])
    state["hotkey_listener"] = listener
    state["keyboard_handles"] = kb_handles

    # System tray icon (pystray thread -> action queue -> Tk loop).
    state["tray_icon"] = start_tray_icon(tray_actions, cfg)
    root.after(100, poll_tray_actions)

    if state["click_through"]:
        root.after(200, lambda: (set_click_through(root, True),
                                 set_click_through(bg_window, True)))

    interval_ms = max(50, int(1000 / float(cfg["capture_fps"])))
    sct = mss.mss()

    def tick():
        try:
            # PoE-only visibility: hide while another window is in
            # front (alt-tab), re-show on return. Settings/calibration
            # count as "show" so F9/right-click stay usable; while
            # hidden we skip capture entirely and just keep polling.
            settings_win = getattr(root, "_settings_win", None)
            settings_open = False
            if settings_win is not None:
                try:
                    settings_open = bool(settings_win.winfo_viewable())
                except Exception:
                    settings_open = False
            should_show = resolve_overlay_visibility(
                overlay_should_show(cfg, get_foreground_window_title()),
                state.get("manual_visibility"),
                settings_open=settings_open)
            state["overlay_visible"] = should_show
            if not should_show:
                if not state.get("hidden_poe_only"):
                    state["hidden_poe_only"] = True
                    hide_overlay()
                root.after(interval_ms, tick)
                return
            if state.get("hidden_poe_only"):
                state["hidden_poe_only"] = False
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
                root.after(interval_ms, tick)
                return
            reading = read_shade_detailed(
                buff_frame_ext, templates["shade"], cfg)
            if reading.truncated and time.monotonic() - state.get(
                    "last_trunc_warn", 0) >= 10:
                state["last_trunc_warn"] = time.monotonic()
                print("[warn] Shade number crop truncated - digit touches "
                      "crop bottom. Recalibrate buff-region taller: box "
                      "must extend ~30px BELOW the buff icons to include "
                      "the full number strip.")
            raw_count = reading.count
            count = smoother.update(raw_count)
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

            # Debug: every ~2s save the number crop + print exact values
            # Stephane can paste back (OCR raw, Eclipse yellow/glory).
            now_dbg = time.monotonic()
            if cfg.get("debug") and now_dbg - state.get("last_debug", 0) >= 2:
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
                          f"fg_title={get_foreground_window_title()!r}")
                except Exception as exc:
                    print(f"[debug] failed: {exc}")

            # Flash the background briefly the moment Eclipse becomes
            # ready (only visible in READY style "bg" with
            # keep-READY-bg OFF; keep ON = panel stays READY colour,
            # style "frame" = solid frame while READY, normal panel).
            now = time.monotonic()
            if ready_now and not state["was_ready"]:
                state["flash_until"] = now + 0.8
            state["was_ready"] = ready_now
            apply_style()
        except Exception as exc:
            print(f"[warn] capture tick failed: {exc}")
        root.after(interval_ms, tick)

    print("Overlay running. Drag to move, tray icon (bottom-right) "
          "or right-click or "
          f"{str(cfg.get('settings_hotkey', 'f9')).upper()} = Settings, "
          "Esc (when focused) / tray Quit to quit, "
          f"{cfg['cooldown_hotkey'].upper()} = legacy timer, "
          f"{cfg['clickthrough_hotkey'].upper()} = toggle click-through.")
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
          == Path("/games/overlay")
          and resource_dir(frozen=True, meipass="/tmp/_MEI123")
          == Path("/tmp/_MEI123"))
    check("source base dir is overlay.py folder",
          app_base_dir(frozen=False,
                       source_file="/poe2-shade-overlay/overlay.py")
          == Path("/poe2-shade-overlay"))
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
    check("per-count colours disabled -> default shade colour",
          shade_colour_for_count(_ccfg, 7) == _ccfg["shade_colour"])
    _ccfg["shade_colours_enabled"] = True
    _ccfg["shade_colours"]["3"] = "not-a-colour"
    check("invalid per-count colour falls back to default",
          shade_colour_for_count(_ccfg, 3) == _ccfg["shade_colour"]
          and shade_colour_for_count(_ccfg, None) == _ccfg["shade_colour"])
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
    # background opacity; 0 = floating text, flash = solid panel.
    _a = overlay_alphas(dict(_vcfg, overlay_alpha=0.8,
                             overlay_bg_opacity=0.5))
    check("smooth alphas: text=overall, bg=overall*bg_opacity",
          _a["text_alpha"] == 0.8 and abs(_a["bg_alpha"] - 0.4) < 1e-9
          and _a["bg_opacity"] == 0.5)
    check("smooth alphas: bg 0 floating text, bg 1 = overall",
          overlay_alphas(dict(_vcfg, overlay_bg_opacity=0))["bg_alpha"] == 0
          and overlay_alphas(dict(_vcfg, overlay_alpha=0.8,
                                  overlay_bg_opacity=1))["bg_alpha"] == 0.8)
    check("smooth alphas: clamp + junk + flash solid",
          overlay_alphas(dict(_vcfg, overlay_alpha=7,
                              overlay_bg_opacity=7))["bg_alpha"] == 1.0
          and overlay_alphas(dict(_vcfg, overlay_alpha="junk",
                                  overlay_bg_opacity="junk")
                             )["bg_alpha"] == 0.85
          and overlay_panel_style(
              dict(_vcfg, keep_ready_bg_colour=False,
                   overlay_bg_opacity=0.1),
              "ready", flash=True)["bg_opacity"] == 1.0
          and overlay_panel_style(
              dict(_vcfg, overlay_bg_opacity=0.1),
              "ready", flash=True)["bg_opacity"] == 0.1)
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
    check("bg window sync: geometry/alpha/colour, then no-op",
          _sync1 and _sync2
          and ("geometry", "300x80+40+50") in _bg_m.calls
          and ("attributes", ("-alpha", 0.4)) in _bg_m.calls
          and ("configure", {"bg": "#101018"}) in _bg_m.calls
          and ("deiconify",) in _bg_m.calls
          and len(_bg_m.calls) == _calls_after_first)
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
    check("no dither/stipple code remains",
          "bg_opacity_dither_level" not in globals()
          and "dither_bitmap_data" not in globals()
          and "_stipple_bitmap" not in globals())
    # Keep-READY-background toggle (default ON): panel stays in the
    # READY colour while READY, at the background opacity;
    # OFF = old brief flash; ACTIVE/charging unchanged either way.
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
    check("READY + keep on + flash window -> still READY colour",
          overlay_panel_style(_vcfg, "ready", flash=True)["bg"]
          == "#FFD75E")
    check("READY + keep on respects background opacity",
          overlay_panel_style(dict(_vcfg, overlay_bg_opacity=0.5),
                              "ready")["bg_opacity"] == 0.5
          and overlay_panel_style(dict(_vcfg, overlay_bg_opacity=0),
                                  "ready")["bg_opacity"] == 0)
    _keep_off = dict(_vcfg, keep_ready_bg_colour=False)
    check("READY + keep off -> brief flash, then normal background",
          overlay_panel_style(_keep_off, "ready", flash=True)
          == {"bg": READY_FLASH_BG_COLOUR, "bg_opacity": 1.0,
              "ready_panel": False, "active_panel": False,
              "coloured_panel": False, "frame_visible": False,
              "frame_colour": "#FFD75E", "frame_thickness": 0,
              "frame_reserved_thickness": 0}
          and overlay_panel_style(_keep_off, "ready")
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
          and ready_panel_text_colour(_keep_off, "ready",
                                      flash=True) is None)
    _layout = compute_overlay_layout(120, 34, 100, 22, _vcfg)
    check("layout: two rows, Eclipse under Shades",
          _layout["skill_y"] > _layout["shade_y"]
          and _layout["height"] == _vcfg.get("overlay_scale", 1) * 0
          + 3 + 34 + 22 + 3)
    check("layout: configured width wins over auto",
          compute_overlay_layout(120, 34, 100, 22,
                                 dict(_vcfg, overlay_width=400)
                                 )["width"] == 400)
    # Centred text: both lines at panel centre, auto + configured
    # width + scaled, regardless of differing line widths.
    check("layout: SHADES + Eclipse centred in panel",
          _layout["shade_x"] == _layout["skill_x"]
          == _layout["centre_x"] == _layout["width"] / 2
          and compute_overlay_layout(
              200, 34, 80, 22, dict(_vcfg, overlay_width=400)
              )["shade_x"] == 200
          and compute_overlay_layout(
              200, 34, 80, 22, dict(_vcfg, overlay_width=400)
              )["skill_x"] == 200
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
    check("READY frame style: normal bg, frame visible, no flash",
          _frame_panel["bg"] == _vcfg["overlay_bg_colour"]
          and _frame_panel["frame_visible"] is True
          and _frame_panel["frame_colour"] == "#00ccff"
          and _frame_panel["frame_thickness"] == 5
          and _frame_panel["ready_panel"] is False
          and _frame_panel["coloured_panel"] is False
          and overlay_panel_style(_frame_cfg, "ready",
                                  flash=True)["bg"]
          == _vcfg["overlay_bg_colour"]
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
          == (5, 5, _frame_layout["width"] - 5,
              _frame_layout["height"] - 5)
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
          == (9, 9)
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
          _saved == [(520, 210, "/mock/config.json")]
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
        if len(parts) != 2 or parts[1] not in list("0123456789"):
            raise ValueError("digit calibration: --calibrate digit <0-9> "
                             "(e.g. --calibrate digit 7 with 7 Shades up)")
        return "digit", parts[1]
    if len(parts) != 1 or parts[0] not in CALIBRATE_TARGETS:
        raise ValueError("--calibrate target must be one of: "
                         + ", ".join(sorted(CALIBRATE_TARGETS))
                         + ", or 'digit <0-9>'")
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
                             "digit calibration: --calibrate digit <0-9>")
    parser.add_argument("--debug", action="store_true",
                        help="save crops to debug/ and print OCR/Eclipse values")
    parser.add_argument("--tray-test", action="store_true",
                        help="run ONLY the system tray icon for 30s "
                             "with [tray] diagnostics (no overlay)")
    parser.add_argument("--settings", action="store_true",
                        help="open the Settings window on startup "
                             "(also: tray icon / right-click / F9)")
    args = parser.parse_args(argv)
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
