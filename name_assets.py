#!/usr/bin/env python3
"""
Asset curation utility.

Walks any directory of game assets one file at a time, displaying images
(feh / sxiv / xdg-open) or playing audio (mpv / ffplay / mpg123 / paplay),
and lets you: rename in place, move to a target dir under assets/, send to
trash, or skip. Writes a changelog at the end so downstream tooling
(data/items.json, engine/audio.py) can pick up the renames.

Usage:
  python3 name_assets.py [SOURCE_DIR] [--placement] [--unnamed-only]

Examples:
  python3 name_assets.py Assets-Unique                    # name + place 170 unnamed
  python3 name_assets.py --placement Assets-Named         # place 41 already-named guns
  python3 name_assets.py --placement assets/newicons      # promote to assets/items/

Per-file prompt (default mode):
  <name>            rename, keep current dir            (e.g. weapon_blaster)
  <cat>/<name>      move to assets/<cat>/<name>.<ext>   (e.g. items/weapon_blaster)
  <cat>/            move to assets/<cat>/, keep name    (e.g. portraits/)
  delete            send to ./asset_trash/ (recoverable until you rm it)
  replay            display / play this file again
  back              undo the previous action and re-prompt it
  (empty Enter)     skip — leave file in place
  quit              exit and write changelog

Placement mode (--placement):
  File already has a sensible name. Just decide *where* it lives.
  Single-letter quick keys for the common categories:
    i → assets/items/      p → assets/portraits/    s → assets/ships/
    v → assets/vfx/        t → assets/tiles/        u → assets/ui/
    a → assets/aoe/        n → assets/sfx/          m → assets/music/
  Or use the standard `<cat>/` form for less common ones.
  Renaming is suppressed; bare names that look like a category shortcut still work.

Unnamed-only mode (--unnamed-only):
  Skip files whose name doesn't look auto-generated (sprite_NNNN, IMG_NNNN, etc.).
  Useful for re-running over a partially-named pool.

All actions are recorded in asset_changelogs/asset_changes_<TS>.{md,json}
so a follow-up pass can wire renames into items.json / audio.py / etc.
"""

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
ASSETS_ROOT = REPO_ROOT / "assets"
CHANGELOG_DIR = REPO_ROOT / "asset_changelogs"
TRASH_DIR = REPO_ROOT / "asset_trash"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
AUDIO_EXTS = {".mp3", ".ogg", ".wav", ".x-wav", ".flac", ".m4a", ".opus", ".aiff"}
FONT_EXTS = {".ttf", ".otf"}

# Filenames that look auto-generated and clearly need a human-given name.
UNNAMED_PATTERN = re.compile(
    r"^(sprite_\d+|IMG_\d+|DSC\d+|untitled\d*|image\d+|asset_\d+)$",
    re.IGNORECASE,
)

# Single-letter shortcuts → category, used in --placement mode.
PLACEMENT_SHORTCUTS = {
    "i": "items",
    "p": "portraits",
    "s": "ships",
    "v": "vfx",
    "t": "tiles",
    "u": "ui",
    "a": "aoe",
    "n": "sfx",
    "m": "music",
    "f": "fonts",
}


def detect_image_viewer():
    for tool in ("feh", "sxiv", "nsxiv", "eog", "gpicview", "xdg-open"):
        if shutil.which(tool):
            return tool
    return None


def detect_audio_player():
    for tool in ("mpv", "ffplay", "mpg123", "play", "paplay", "mplayer", "aplay"):
        if shutil.which(tool):
            return tool
    return None


def open_image(path, viewer):
    if not viewer:
        return None
    args = {
        "feh": ["feh", "--auto-zoom", "--geometry", "800x800", str(path)],
        "sxiv": ["sxiv", str(path)],
        "nsxiv": ["nsxiv", str(path)],
        "eog": ["eog", str(path)],
        "gpicview": ["gpicview", str(path)],
        "xdg-open": ["xdg-open", str(path)],
    }[viewer]
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def play_audio(path, player):
    if not player:
        return None
    args = {
        "mpv": ["mpv", "--no-video", "--really-quiet", "--loop=no", str(path)],
        "ffplay": ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)],
        "mpg123": ["mpg123", "-q", str(path)],
        "play": ["play", "-q", str(path)],
        "paplay": ["paplay", str(path)],
        "mplayer": ["mplayer", "-really-quiet", str(path)],
        "aplay": ["aplay", "-q", str(path)],
    }[player]
    return subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def close_proc(proc):
    if not proc:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
    except Exception:
        pass


def list_categories():
    if not ASSETS_ROOT.exists():
        return []
    return sorted(p.name for p in ASSETS_ROOT.iterdir() if p.is_dir())


def kind_of(path):
    ext = path.suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in FONT_EXTS:
        return "font"
    return "other"


def collect_files(source_dir):
    if not source_dir.exists():
        return []
    return sorted(p for p in source_dir.iterdir() if p.is_file() and not p.name.startswith("."))


def sizeof(path):
    n = path.stat().st_size
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return "{:.1f}{}".format(n, unit)
        n /= 1024
    return "{:.1f}GB".format(n)


def rel(p):
    pp = Path(p)
    try:
        return str(pp.relative_to(REPO_ROOT))
    except ValueError:
        return str(pp)


def unique_path(target):
    if not target.exists():
        return target
    base, suf = target.stem, target.suffix
    i = 1
    while True:
        candidate = target.with_name("{}_{}{}".format(base, i, suf))
        if not candidate.exists():
            return candidate
        i += 1


def parse_command(cmd, current_dir, ext, categories, placement_mode=False):
    """Return (action, payload). payload is a Path or an error string."""
    if cmd == "":
        return ("skip", None)
    low = cmd.lower()
    if low == "quit":
        return ("quit", None)
    if low == "delete":
        return ("delete", None)
    if low == "replay":
        return ("replay", None)
    if low == "back":
        return ("back", None)

    # Single-letter shortcut → move to assets/<cat>/, keep filename.
    if placement_mode and len(low) == 1 and low in PLACEMENT_SHORTCUTS:
        cat = PLACEMENT_SHORTCUTS[low]
        if cat not in categories:
            return ("error", "shortcut '{}' → '{}' but that dir doesn't exist".format(low, cat))
        return ("move", ASSETS_ROOT / cat)

    if "/" in cmd:
        cat, _, name = cmd.partition("/")
        cat, name = cat.strip(), name.strip()
        if cat not in categories:
            return ("error", "unknown category '{}'. Known: {}".format(cat, ", ".join(categories)))
        dest_dir = ASSETS_ROOT / cat
        if name == "":
            return ("move", dest_dir)
        new_name = name if "." in name else "{}{}".format(name, ext)
        return ("rename_move", dest_dir / new_name)

    if placement_mode:
        return ("error", "placement mode: type a category shortcut ({}) or <cat>/ — no rename".format(
            ", ".join(sorted(PLACEMENT_SHORTCUTS))))

    new_name = cmd if "." in cmd else "{}{}".format(cmd, ext)
    return ("rename_in_place", current_dir / new_name)


def prompt(idx, total, path, kind, default_hint, categories, placement_mode=False):
    print("\n" + "=" * 72)
    mode_tag = "  [PLACEMENT MODE]" if placement_mode else ""
    print("[{}/{}] {}  ({}, {}){}".format(idx, total, rel(path), kind, sizeof(path), mode_tag))
    print("=" * 72)
    if placement_mode:
        print("  shortcuts: i=items p=portraits s=ships v=vfx t=tiles u=ui a=aoe n=sfx m=music f=fonts")
        print("  <cat>/          move to assets/<cat>/, keep filename")
        print("  delete | replay | back | quit | (Enter to skip — leave in place)")
    else:
        print("  <name>          rename, keep current dir")
        print("  <cat>/<name>    move to assets/<cat>/<name>.{}".format(path.suffix.lstrip(".")))
        print("  <cat>/          move to assets/<cat>/, keep filename")
        print("  delete | replay | back | quit | (Enter to skip)")
        if default_hint:
            print("  default <cat> for bare-name = current dir ({})".format(default_hint))
    print("  available cats: {}".format(", ".join(categories) or "(none)"))
    try:
        return input("> ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return "quit"


def display(path, kind, viewer, player):
    if kind == "image":
        return open_image(path, viewer)
    if kind == "audio":
        return play_audio(path, player)
    return None


def main():
    args = [a for a in sys.argv[1:]]
    placement_mode = False
    unnamed_only = False
    positional = []
    for a in args:
        if a == "--placement":
            placement_mode = True
        elif a == "--unnamed-only":
            unnamed_only = True
        elif a in ("-h", "--help"):
            print(__doc__)
            return
        else:
            positional.append(a)

    source = Path(positional[0]).resolve() if positional else (REPO_ROOT / "Assets-Unique")

    categories = list_categories()
    image_viewer = detect_image_viewer()
    audio_player = detect_audio_player()

    print("Source        : {}".format(rel(source)))
    print("Image viewer  : {}".format(image_viewer or "(none — images won't display)"))
    print("Audio player  : {}".format(audio_player or "(none — audio won't play)"))
    print("Categories    : {}".format(", ".join(categories) or "(no assets/ subdirs)"))
    print("Trash         : {}".format(rel(TRASH_DIR)))
    if placement_mode:
        print("Mode          : placement-only (no rename, just move/skip/delete)")
    if unnamed_only:
        print("Filter        : --unnamed-only (skipping files with sensible names)")

    files = collect_files(source)
    if unnamed_only:
        before = len(files)
        files = [f for f in files if UNNAMED_PATTERN.match(f.stem)]
        print("Filter        : {} → {} files match unnamed pattern".format(before, len(files)))
    if not files:
        print("\nNo files in {}".format(source))
        return

    try:
        rel_to_assets = source.relative_to(ASSETS_ROOT)
        default_hint = str(rel_to_assets) if str(rel_to_assets) != "." else None
    except ValueError:
        default_hint = None

    changes = []
    idx = 0
    while idx < len(files):
        path = files[idx]
        if not path.exists():
            idx += 1
            continue
        kind = kind_of(path)
        proc = display(path, kind, image_viewer, audio_player)

        action = None
        target = None
        while True:
            cmd = prompt(idx + 1, len(files), path, kind, default_hint, categories, placement_mode)
            action, target = parse_command(cmd, path.parent, path.suffix, categories, placement_mode)
            if action == "replay":
                close_proc(proc)
                proc = display(path, kind, image_viewer, audio_player)
                continue
            if action == "error":
                print("  ! {}".format(target))
                continue
            break

        close_proc(proc)
        ts = datetime.now().isoformat(timespec="seconds")

        if action == "quit":
            print("\nExiting...")
            break

        if action == "back":
            if idx == 0:
                print("  ! already at first file")
                continue
            # Drop the most recent change for the previous file (best effort —
            # we don't auto-undo a delete or move; user re-prompts and decides).
            for j in range(len(changes) - 1, -1, -1):
                if changes[j].get("from", "").endswith(files[idx - 1].name):
                    del changes[j]
                    break
            idx -= 1
            continue

        if action == "skip":
            changes.append({"ts": ts, "action": "skip", "from": str(path)})
            print("  · skip")
            idx += 1
            continue

        if action == "delete":
            TRASH_DIR.mkdir(exist_ok=True)
            tgt = unique_path(TRASH_DIR / path.name)
            try:
                shutil.move(str(path), str(tgt))
                changes.append({"ts": ts, "action": "delete", "from": str(path), "to": str(tgt)})
                print("  ✗ trash → {}".format(rel(tgt)))
            except OSError as e:
                print("  ! delete failed: {}".format(e))
            idx += 1
            continue

        if action in ("rename_in_place", "rename_move", "move"):
            if action == "move":
                target = target / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            final_target = unique_path(target)
            try:
                shutil.move(str(path), str(final_target))
                changes.append({
                    "ts": ts, "action": action,
                    "from": str(path), "to": str(final_target),
                })
                print("  → {}".format(rel(final_target)))
            except OSError as e:
                print("  ! move failed: {}".format(e))
            idx += 1
            continue

    write_changelog(source, changes)


def write_changelog(source, changes):
    if not changes:
        print("\nNo changes — no changelog written.")
        return
    CHANGELOG_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = CHANGELOG_DIR / "asset_changes_{}".format(stamp)

    moved = [c for c in changes if c["action"] in ("rename_in_place", "rename_move", "move")]
    deleted = [c for c in changes if c["action"] == "delete"]
    skipped = [c for c in changes if c["action"] == "skip"]

    md = base.with_suffix(".md")
    with md.open("w") as f:
        f.write("# Asset changes — {}\n\n".format(stamp))
        f.write("Source: `{}`\n\n".format(rel(source)))
        f.write("## Renames / moves ({})\n\n".format(len(moved)))
        for c in moved:
            f.write("- `{}` → `{}`\n".format(rel(c["from"]), rel(c["to"])))
        f.write("\n## Deleted (trashed) ({})\n\n".format(len(deleted)))
        for c in deleted:
            f.write("- `{}` → `{}`\n".format(rel(c["from"]), rel(c["to"])))
        f.write("\n## Skipped ({})\n\n".format(len(skipped)))
        for c in skipped:
            f.write("- `{}`\n".format(rel(c["from"])))

    js = base.with_suffix(".json")
    js.write_text(json.dumps(changes, indent=2))

    print("\nChangelog written:")
    print("  {}".format(rel(md)))
    print("  {}".format(rel(js)))
    print("\nSummary: {} moved/renamed, {} trashed, {} skipped".format(
        len(moved), len(deleted), len(skipped)))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("Error: {}".format(e), file=sys.stderr)
        sys.exit(1)
