#!/usr/bin/env python3
"""
Asset naming utility - displays images one at a time and allows naming them.
Usage: python3 name_assets.py
- Type a name and press Enter to rename and move the asset
- Press Enter with no text to skip the current asset
- Type "discard" to discard the current asset (keep original name)
- Type "quit" to exit the program
"""

import os
import sys
import shutil
import subprocess
import time
from pathlib import Path
from PIL import Image

ASSETS_DIR = Path(__file__).parent / "Assets-Unique"
NAMED_DIR = ASSETS_DIR.parent / "Assets-Named"


def create_named_folder():
    """Create the Named folder if it doesn't exist."""
    NAMED_DIR.mkdir(exist_ok=True)


def get_assets():
    """Get list of asset files."""
    assets = sorted([f for f in ASSETS_DIR.glob("*") if f.is_file()])
    return assets


def display_image(image_path):
    """Display image in a window and return the process object."""
    try:
        # Open image with default viewer using subprocess
        process = subprocess.Popen(['xdg-open', str(image_path)])
        time.sleep(0.5)  # Give the viewer time to open
        return process
    except Exception as e:
        print("Error displaying image: {}".format(e))
        return None


def close_image(process):
    """Close the image viewer process."""
    if process:
        try:
            process.terminate()
            process.wait(timeout=1)
        except:
            try:
                process.kill()
            except:
                pass


def wait_for_input():
    """
    Wait for user input with support for:
    - Regular text input and Enter to confirm
    - Empty input (just Enter) to skip
    - "discard" to discard
    - "quit" to exit

    Returns: 'name' (string with name), 'skip', 'discard', or 'quit'
    """
    print("\nOptions:")
    print("  Type a name + Enter: Rename and move")
    print("  Just Enter: Skip this asset")
    print("  Type 'discard': Discard this asset")
    print("  Type 'quit': Exit the program")
    print()

    try:
        user_input = input("Enter name (or leave empty to skip): ").strip().lower()

        if user_input == "quit":
            return "quit"

        if user_input == "discard":
            return "discard"

        if not user_input:
            return "skip"

        return user_input

    except KeyboardInterrupt:
        return "quit"


def process_assets():
    """Main loop to process assets."""
    create_named_folder()
    assets = get_assets()

    if not assets:
        print("No assets found in Assets-Unique folder!")
        return

    print("Found {} assets to name\n".format(len(assets)))

    named_count = 0
    skipped_count = 0
    discarded_count = 0

    for idx, asset_path in enumerate(assets, 1):
        print("\n" + "="*60)
        print("Asset {}/{}: {}".format(idx, len(assets), asset_path.name))
        print("="*60)

        # Display the image
        image_process = display_image(asset_path)

        # Get user input
        result = wait_for_input()

        # Close the image viewer
        close_image(image_process)

        if result == "quit":
            print("\nExiting...")
            break

        elif result == "discard":
            print("Discarded {}".format(asset_path.name))
            discarded_count += 1

        elif result == "skip":
            print("Skipped {}".format(asset_path.name))
            skipped_count += 1

        else:  # It's a name
            # Create new filename with the provided name
            name = result
            new_name = "{}.{}".format(name, asset_path.suffix.lstrip("."))
            new_path = NAMED_DIR / new_name

            # Handle name conflicts
            if new_path.exists():
                counter = 1
                base_name = name
                while new_path.exists():
                    new_name = "{}_{}.{}".format(base_name, counter, asset_path.suffix.lstrip("."))
                    new_path = NAMED_DIR / new_name
                    counter += 1

            # Move file
            shutil.move(str(asset_path), str(new_path))
            print("Named and moved: {}".format(new_path.name))
            named_count += 1

    # Summary
    print("\n" + "="*60)
    print("Summary:")
    print("  Named: {}".format(named_count))
    print("  Skipped: {}".format(skipped_count))
    print("  Discarded: {}".format(discarded_count))
    print("="*60)


if __name__ == "__main__":
    try:
        process_assets()
    except Exception as e:
        print("Error: {}".format(e), file=sys.stderr)
        sys.exit(1)
