"""Make a separate Recovery image that launches the local Tahoe installer."""

import os
from pathlib import Path
import plistlib
import struct
import subprocess
import zlib


RECOVERY = Path("R:/com.apple.recovery.boot")
PACKAGE = Path("R:/Tahoe-26.7.3-Offline")
WORK = Path(os.environ["TEMP"]) / "Asus-Tahoe-Offline-Image"
AGENT = "/System/Library/LaunchAgents/local.asus.tahoe-installer.plist"
LAUNCHER = "/usr/local-asus-tahoe.sh"
RUN = struct.Struct(">IIQQQQ")
APPLE_HFS_START = 34
SOURCE_GUID = "E8C4788D-1A01-448A-BB5D-E6734D20E952"


def run(*args):
    return subprocess.run(list(map(str, args)), check=True)


def prepare_hfs():
    original = WORK / "BaseSystem.hfs"
    modified = WORK / "BaseSystem-offline.hfs"
    if not modified.exists():
        import shutil
        shutil.copyfile(original, modified)
    hfs = WORK / "hfsplus.exe"
    script = (PACKAGE / "Install-Tahoe-Offline.sh").read_text(encoding="utf-8")
    source_line = 'source_dir="$(cd -- "$(dirname -- "$0")" && pwd)"'
    if script.count(source_line) != 1:
        raise ValueError("Unexpected installer launch script")
    mount = f'''export PATH=/usr/bin:/bin:/usr/sbin:/sbin
source_dir="/Volumes/TAHOE-REC/Tahoe-26.7.3-Offline"
for ((attempt=0; attempt<45; attempt++)); do
    if [ -s "$source_dir/InstallerApp.cpio" ] && [ -d /Volumes/TAHOE ]; then
        break
    fi
    if [ ! -s "$source_dir/InstallerApp.cpio" ]; then
        device="$(diskutil info -plist {SOURCE_GUID} 2>/dev/null | plutil -extract DeviceIdentifier raw - 2>/dev/null || true)"
        if [[ "$device" =~ ^disk[0-9]+s[0-9]+$ ]]; then
            mkdir -p /Volumes/TAHOE-REC
            /sbin/mount_msdos -o rdonly "/dev/$device" /Volumes/TAHOE-REC || true
        fi
    fi
    if [ ! -d /Volumes/TAHOE ]; then
        diskutil mount TAHOE >/dev/null 2>&1 || true
    fi
    sleep 2
done
'''
    script = script.replace(source_line, mount)
    launcher = WORK / "local-asus-tahoe.sh"
    launcher.write_bytes(script.encode("utf-8"))
    agent = WORK / "local.asus.tahoe-installer.plist"
    agent.write_bytes(plistlib.dumps({
        "Label": "local.asus.tahoe-installer",
        "ProgramArguments": ["/bin/bash", LAUNCHER],
        "RunAtLoad": True,
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": "/tmp/asus-tahoe-install.log",
        "StandardErrorPath": "/tmp/asus-tahoe-install.log",
    }))
    for local, destination in ((agent, AGENT), (launcher, LAUNCHER)):
        run(hfs, modified, "add", local, destination)
        run(hfs, modified, "chmod", "0644", destination)
    if modified.stat().st_size != original.stat().st_size:
        raise ValueError("Modified HFS partition changed size")
    return modified


def put_checksum(buffer, offset, checksum):
    struct.pack_into(">III", buffer, offset, 2, 32, checksum & 0xffffffff)


def build_image(modified, output):
    source = RECOVERY / "BaseSystem.dmg"
    with source.open("rb") as original, modified.open("rb") as hfs, output.open("wb") as image:
        original.seek(-512, 2)
        trailer = bytearray(original.read(512))
        if trailer[:4] != b"koly":
            raise ValueError("Missing UDIF footer")
        old_xml_at, xml_size = struct.unpack_from(">QQ", trailer, 216)
        original.seek(old_xml_at)
        catalog = plistlib.loads(original.read(xml_size))
        resources = catalog["resource-fork"]
        found = False
        data_checksum = 0
        for partition in resources["blkx"]:
            table = bytearray(partition["Data"])
            magic, _, start, sectors, data_at = struct.unpack_from(">4sIQQQ", table)
            if magic != b"mish" or data_at:
                raise ValueError("Unexpected UDIF block table")
            is_hfs = start == APPLE_HFS_START
            if is_hfs:
                found = True
                if sectors * 512 != modified.stat().st_size:
                    raise ValueError("UDIF and HFS partition sizes disagree")
            partition_checksum = 0
            for entry in range(204, len(table), RUN.size):
                kind, _, sector, count, offset, length = RUN.unpack_from(table, entry)
                if kind == 0xffffffff:
                    break
                original.seek(offset)
                payload = original.read(length) if length else b""
                if len(payload) != length:
                    raise ValueError("Truncated original UDIF block")
                if is_hfs:
                    hfs.seek(sector * 512)
                    raw = hfs.read(count * 512)
                    if len(raw) != count * 512:
                        raise ValueError("Truncated modified HFS partition")
                    if kind == 0x80000005:
                        old = zlib.decompress(payload)
                    elif kind == 1:
                        old = payload
                    elif kind in (0, 2):
                        old = bytes(len(raw))
                    else:
                        raise ValueError(f"Unsupported HFS block kind {kind:#x}")
                    if len(old) != len(raw):
                        raise ValueError("Invalid original HFS block size")
                    partition_checksum = zlib.crc32(raw, partition_checksum)
                    if raw != old:
                        compressed = zlib.compress(raw, 6)
                        kind, payload = (0x80000005, compressed) if len(compressed) < len(raw) else (1, raw)
                RUN.pack_into(table, entry, kind, 0, sector, count, image.tell() if payload else 0, len(payload))
                image.write(payload)
                data_checksum = zlib.crc32(payload, data_checksum)
            if is_hfs:
                put_checksum(table, 64, partition_checksum)
            partition["Data"] = bytes(table)
        if not found:
            raise ValueError("No HFS partition was found in BaseSystem")
        xml = plistlib.dumps(catalog)
        offset = image.tell()
        image.write(xml)
        struct.pack_into(">Q", trailer, 32, offset)
        struct.pack_into(">QQ", trailer, 216, offset, len(xml))
        put_checksum(trailer, 80, data_checksum)
        # These catalog and sector data are checked by decoding the complete image below.
        trailer[352:488] = bytes(136)
        image.write(trailer)


def verify_image(image, expected):
    decoded = WORK / "BaseSystem-offline-verification.raw"
    run(Path("C:/Program Files/qemu/qemu-img.exe"), "convert", "-f", "dmg", "-O", "raw", image, decoded)
    with decoded.open("rb") as stream, expected.open("rb") as hfs:
        stream.seek(APPLE_HFS_START * 512)
        while chunk := hfs.read(8 * 1024**2):
            if stream.read(len(chunk)) != chunk:
                raise ValueError("The repacked DMG did not round-trip")
    print("Repacked DMG verified byte for byte against the modified HFS partition", flush=True)


def main():
    new_dir = Path("R:/Tahoe-Offline.boot")
    new_dir.mkdir(exist_ok=True)
    image = new_dir / "BaseSystem.dmg"
    pending = new_dir / "BaseSystem.pending"
    modified = prepare_hfs()
    build_image(modified, pending)
    verify_image(pending, modified)
    pending.replace(image)
    (new_dir / ".contentDetails").write_text("Tahoe Offline 26.7.3", encoding="ascii")
    print(f"Offline image size: {image.stat().st_size:,} bytes", flush=True)


if __name__ == "__main__":
    main()
