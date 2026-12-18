#!/bin/bash
# Run from the ASUS's macOS Recovery Terminal.
set -euo pipefail

source_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
target=/Volumes/TAHOE
package_size=18388869343
part_size=1073741824
work="$target/.Tahoe-26.7.3-Offline"
app="$work/Applications/Install macOS Tahoe.app"
support="$app/Contents/SharedSupport"
image="$support/SharedSupport.dmg"

if [ ! -d "$target" ] || ! diskutil info "$target" | grep -E 'File System Personality:[[:space:]]+APFS' >/dev/null; then
    echo 'Mount the APFS volume named TAHOE first.' >&2
    exit 1
fi
if [ ! -s "$source_dir/InstallAssistant.sha256" ] || [ ! -s "$source_dir/InstallerApp.cpio" ]; then
    echo 'The offline files on TAHOE-REC are incomplete.' >&2
    exit 1
fi
for ((index=0; index<18; index++)); do
    printf -v filename 'InstallAssistant.part-%02d' "$index"
    part="$source_dir/$filename"
    size="$part_size"
    if [ "$index" -eq 17 ]; then
        size=$((package_size - 17 * part_size))
    fi
    if [ ! -f "$part" ] || [ "$(stat -f '%z' "$part")" -ne "$size" ]; then
        echo "Missing or incomplete installer part: $filename" >&2
        exit 1
    fi
done

mkdir -p "$work"
if [ ! -x "$app/Contents/MacOS/InstallAssistant" ] && [ ! -x "$work/Install macOS Tahoe.app/Contents/MacOS/InstallAssistant" ]; then
    echo 'Extracting the Tahoe installer application...'
    /usr/bin/tar -xpf "$source_dir/InstallerApp.cpio" -C "$work"
fi
if [ -x "$work/Install macOS Tahoe.app/Contents/MacOS/InstallAssistant" ]; then
    app="$work/Install macOS Tahoe.app"
    support="$app/Contents/SharedSupport"
    image="$support/SharedSupport.dmg"
fi
if [ ! -x "$app/Contents/MacOS/InstallAssistant" ]; then
    echo 'The Tahoe installer application could not be extracted.' >&2
    exit 1
fi
mkdir -p "$support"
if [ ! -f "$image" ] || [ "$(stat -f '%z' "$image")" -ne "$package_size" ]; then
    echo 'Assembling the complete installer image on TAHOE...'
    cat "$source_dir"/InstallAssistant.part-[0-9][0-9] > "$image.partial"
    if [ "$(stat -f '%z' "$image.partial")" -ne "$package_size" ] || [ "$(tail -c 512 "$image.partial" | head -c 4)" != koly ]; then
        echo 'The assembled Apple image failed its container check.' >&2
        exit 1
    fi
    mv -f "$image.partial" "$image"
fi
echo 'Launching the offline Tahoe installer. Select TAHOE as the destination and leave Terminal open.'
exec "$app/Contents/MacOS/InstallAssistant"
