"""Verify the download and extract the installer application for Recovery."""

import gzip
import hashlib
import io
import lzma
from pathlib import Path
import shutil
import struct
import xml.etree.ElementTree as ElementTree
import zlib

from stage_asus_tahoe_offline import DIRECTORY, PACKAGE_SIZE, PART_SIZE


def extract_installer_application(first_part):
    with first_part.open("rb") as package:
        magic, header_size, version, toc_size, expanded_size, _ = struct.unpack(">4sHHQQI", package.read(28))
        if magic != b"xar!" or version != 1 or not 28 <= header_size <= 4096 or not 0 < toc_size <= 1024**2:
            raise ValueError("Unexpected Apple installer package header")
        package.seek(header_size)
        toc = zlib.decompress(package.read(toc_size))
        if len(toc) != expanded_size:
            raise ValueError("Invalid package table of contents")
        payloads = [
            entry.find("data") for entry in ElementTree.fromstring(toc).iter("file")
            if entry.findtext("name") == "Payload" and entry.find("data") is not None
        ]
        if len(payloads) != 1:
            raise ValueError("The Apple package does not contain one installer application payload")
        metadata = payloads[0]
        offset = header_size + toc_size + int(metadata.findtext("offset"))
        length = int(metadata.findtext("length"))
        if not 0 < length <= 128 * 1024**2 or offset + length > first_part.stat().st_size:
            raise ValueError("The installer application payload is outside the first part")
        package.seek(offset)
        payload = package.read(length)
    checksum = metadata.find("archived-checksum")
    if checksum is not None and hashlib.new(checksum.attrib["style"], payload).hexdigest() != checksum.text:
        raise ValueError("The archived installer application checksum does not match")
    if payload.startswith(b"pbzx"):
        stream = io.BytesIO(payload)
        stream.seek(4)
        block_size, = struct.unpack(">Q", stream.read(8))
        output = io.BytesIO()
        while stream.tell() < length:
            expanded, stored = struct.unpack(">QQ", stream.read(16))
            if not 0 < stored <= expanded <= block_size or expanded > 64 * 1024**2:
                raise ValueError("Invalid PBZX block length")
            frame = stream.read(stored)
            data = frame if stored == expanded else lzma.decompress(frame)
            if len(data) != expanded:
                raise ValueError("Truncated PBZX payload")
            output.write(data)
        payload = output.getvalue()
    elif payload.startswith(b"\x1f\x8b"):
        payload = gzip.decompress(payload)
    if not payload.startswith((b"070707", b"070701", b"070702")):
        raise ValueError("The extracted installer application is not a cpio archive")
    if b"Install macOS Tahoe.app/Contents/MacOS/InstallAssistant" not in payload:
        raise ValueError("The payload does not contain the Tahoe installer executable")
    (DIRECTORY / "InstallerApp.cpio").write_bytes(payload)
    print(f"Extracted the Tahoe installer application ({len(payload)} bytes)")


def check_apple_integrity(parts):
    manifest = (DIRECTORY / "InstallAssistant.pkg.integrityDataV1").read_bytes()
    magic, header_size, version, method, signature, count, first_chunk, signature_offset = struct.unpack_from(
        "<4sIBBBxQQQ", manifest
    )
    if (magic, header_size, version, method, first_chunk) != (b"CNKL", 36, 1, 1, 36):
        raise ValueError("Unexpected Apple installer integrity manifest")
    if signature not in (1, 2) or signature_offset != first_chunk + 36 * count or signature_offset >= len(manifest):
        raise ValueError("Invalid Apple integrity manifest length")
    if signature == 2 and hashlib.sha256(manifest[:signature_offset]).digest() != manifest[signature_offset:]:
        raise ValueError("The Apple integrity manifest checksum is invalid")

    remaining_parts = iter(parts)
    stream = next(remaining_parts).open("rb")
    verified = 0
    combined = hashlib.sha256()
    try:
        for index in range(count):
            length, expected = struct.unpack_from("<I32s", manifest, first_chunk + 36 * index)
            if not 0 < length <= 64 * 1024**2 or verified + length > PACKAGE_SIZE:
                raise ValueError("Invalid Apple chunk length")
            digest = hashlib.sha256()
            remaining = length
            while remaining:
                block = stream.read(min(remaining, 2 * 1024**2))
                if not block:
                    stream.close()
                    stream = next(remaining_parts).open("rb")
                    continue
                digest.update(block)
                combined.update(block)
                remaining -= len(block)
            if digest.digest() != expected:
                raise ValueError(f"Apple checksum mismatch in installer chunk {index + 1} at byte {verified}")
            verified += length
    finally:
        stream.close()
    if verified != PACKAGE_SIZE or any(remaining_parts):
        raise ValueError("The Apple integrity manifest did not cover the whole package")
    (DIRECTORY / "InstallAssistant.sha256").write_text(combined.hexdigest() + "\n", encoding="ascii")
    print(f"Verified {count} chunks ({verified} bytes) against the Apple catalog")


def main():
    count = (PACKAGE_SIZE + PART_SIZE - 1) // PART_SIZE
    parts = [DIRECTORY / f"InstallAssistant.part-{number:02d}" for number in range(count)]
    for number, part in enumerate(parts):
        expected = min(PART_SIZE, PACKAGE_SIZE - number * PART_SIZE)
        if part.stat().st_size != expected:
            raise ValueError(f"Incomplete part: {part.name}")
    with parts[-1].open("rb") as package:
        package.seek(-512, 2)
        if package.read(4) != b"koly":
            raise ValueError("The Apple package has no SharedSupport disk-image footer")
    check_apple_integrity(parts)
    extract_installer_application(parts[0])
    launcher = Path(__file__).with_name("Install-Tahoe-Offline.sh")
    destination = DIRECTORY / launcher.name
    if launcher.resolve() != destination.resolve():
        shutil.copyfile(launcher, destination)
    print(f"Offline Recovery launcher staged at {destination}")


if __name__ == "__main__":
    main()
