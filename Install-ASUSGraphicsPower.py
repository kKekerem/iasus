"""Stage or measure the Iris Xe boost policy for the ASUS X1502ZA Tahoe EFI."""

import argparse
from datetime import datetime
import hashlib
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parent
GUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"
IDENTIFIER = "org.b00t0x.WhateverXe"
COMMENT = "ASUS X1502ZA: Iris Xe host RPS boost"
EXECUTABLE = "Contents/MacOS/WhateverXe"
INFO = "Contents/Info.plist"
BUILDS = {
    "WhateverXe.kext": "81a1c610a7d2a43af4f4970d20152b606081b217cb6f8efa36139ff0fb6b4c3f",
    "WhateverXe-ASUS-Queue.kext": "ff47ede6e90af0df453459c6c52117323f1bc895a3417912255d2914dd622c28",
    "WhateverXe-ASUS-Scheduler.kext": "98ea32bad7d28bd6dc7beed619f41cf211608bca3d542fc4c221fc05a40da0a0",
}
CAP_READ = bytes.fromhex("8b8098591400")
LOAD_REQUESTS = bytes.fromhex("8b8fc80e0000 8b97cc0e0000 39d1 0f47d1")
ENCODE_RESULT = bytes.fromhex("c1e217 8d0c52 418908")
# Leave both inputs, range guards, and the native writer in place. Change the
# two clamps to a choice between RPn and RP0. Clang swaps their registers at -Os.
CLAMPS = (
    ("4439ca 410f46d1 4439d2 410f43d2", "4439ca 410f47d2 410f46d1 0f1f00"),
    ("4439d2 410f46d2 4439ca 410f43d1", "4439d2 410f47d1 410f46d2 0f1f00"),
)


def text_section(binary):
    magic, cpu, _, filetype, commands, size, _, _ = struct.unpack_from("<8I", binary)
    if (magic, cpu, filetype) != (0xFEEDFACF, 0x01000007, 11) or 32 + size > len(binary):
        raise ValueError("Expected an x86_64 WhateverXe kernel extension")
    cursor = 32
    for _ in range(commands):
        command, length = struct.unpack_from("<2I", binary, cursor)
        if length < 8 or cursor + length > 32 + size:
            raise ValueError("Invalid Mach-O load command")
        if command == 0x19 and binary[cursor + 8:cursor + 24].rstrip(b"\0") == b"__TEXT":
            section_count, = struct.unpack_from("<I", binary, cursor + 64)
            if length < 72 + section_count * 80:
                raise ValueError("Truncated Mach-O section table")
            for section in range(cursor + 72, cursor + length, 80):
                if binary[section:section + 16].rstrip(b"\0") == b"__text":
                    count, start = struct.unpack_from("<QI", binary, section + 40)
                    if start < 32 + size or start + count > len(binary):
                        raise ValueError("Invalid Mach-O text section")
                    return binary[start:start + count]
        cursor += length
    raise ValueError("WhateverXe text section is missing")


def find_replacement(binary):
    text = text_section(binary)
    candidates = []
    for original, replacement in CLAMPS:
        find = LOAD_REQUESTS + bytes.fromhex(original) + ENCODE_RESULT
        position = text.find(find)
        if position >= 0 and binary.count(find) == 1 and CAP_READ in text[max(0, position - 100):position]:
            candidates.append((find, LOAD_REQUESTS + bytes.fromhex(replacement) + ENCODE_RESULT))
    if len(candidates) != 1:
        raise ValueError("The host RPS policy signature is absent or ambiguous. EFI was left intact.")
    return candidates[0]


def build_patch(config, kexts):
    require = {"-allow3d", "-disablegfxfirmware"}
    arguments = set(config["NVRAM"]["Add"][GUID]["boot-args"].split())
    if not require.issubset(arguments) or "-wex-no-host-rps" in arguments:
        raise ValueError("Expected the existing WhateverXe host RPS boot configuration")

    entries = [entry for entry in config["Kernel"]["Add"]
               if entry["Enabled"] and entry["ExecutablePath"] == EXECUTABLE]
    if len(entries) != 1 or entries[0]["PlistPath"] != INFO or entries[0]["BundlePath"] not in BUILDS:
        raise ValueError("Expected one recognized enabled WhateverXe bundle")
    name = entries[0]["BundlePath"]
    bundle = kexts / name
    info = plistlib.loads((bundle / INFO).read_bytes())
    if info.get("CFBundleIdentifier") != IDENTIFIER or info.get("CFBundleVersion") != "0.8.7":
        raise ValueError("Expected WhateverXe 0.8.7 metadata")
    binary = (bundle / EXECUTABLE).read_bytes()
    if hashlib.sha256(binary).hexdigest() != BUILDS[name]:
        raise ValueError(f"Unrecognized WhateverXe 0.8.7 binary in {name}")
    # X1502ZA's preserved panel compatibility patch also identifies the target EFI.
    panel = [patch for patch in config["Kernel"]["Patch"] if patch["Enabled"] and
             patch["Identifier"] == IDENTIFIER and "BOE0903" in patch["Comment"]]
    if len(panel) != 1 or not panel[0]["Find"] or binary.count(panel[0]["Find"]) != 1:
        raise ValueError("The ASUS BOE0903 panel patch does not match the selected EFI")

    find, replace = find_replacement(binary)
    return dict(Arch="x86_64", Base="", Comment=COMMENT, Count=1, Enabled=True, Find=find,
                Identifier=IDENTIFIER, Limit=0, Mask=b"", MaxKernel="25.6.0", MinKernel="25.6.0",
                Replace=replace, ReplaceMask=b"", Skip=0)


def stage(efi, apply, remove):
    if sys.platform not in ("darwin", "win32"):
        raise ValueError("Stage the GPU policy from Windows or macOS")
    oc = efi.resolve(strict=True) / "OC"
    if not (oc / "OpenCore.efi").is_file():
        raise ValueError("Select the EFI directory containing OpenCore's OC directory")
    active = oc / "config.plist"
    original = active.read_bytes()
    config = plistlib.loads(original)
    patches = config["Kernel"]["Patch"]
    selected = [patch for patch in patches if patch["Comment"] == COMMENT]
    if len(selected) > 1 or any(patch["Identifier"] != IDENTIFIER for patch in selected):
        raise ValueError("The EFI has conflicting Iris Xe boost entries")
    if remove:
        if not selected:
            print("Iris Xe boost is already absent from the selected EFI.")
            return
        patches.remove(selected[0])
    else:
        candidate = build_patch(config, oc / "Kexts")
        if selected and selected[0] != candidate:
            raise ValueError("The EFI contains a different Iris Xe boost entry. Remove it first.")
        if not selected:
            patches.append(candidate)

    name = "ocvalidate.exe" if sys.platform == "win32" else "ocvalidate"
    validator = ROOT / name
    checksums = dict(line.split(maxsplit=1)[::-1] for line in (ROOT / "SHA256SUMS").read_text().splitlines())
    if hashlib.sha256(validator.read_bytes()).hexdigest() != checksums.get(name):
        raise ValueError("OpenCore validator checksum differs from the packaged copy")
    payload = plistlib.dumps(config, sort_keys=False)
    with tempfile.TemporaryDirectory(prefix="asus-iris-xe-") as tmp:
        work = Path(tmp)
        validate = Path(shutil.copy2(validator, work / name))
        validate.chmod(0o755)
        preview = work / "config.plist"
        preview.write_bytes(payload)
        subprocess.run([str(validate), str(preview)], check=True)
        if not apply and not remove:
            print("Validated the Iris Xe boost configuration. Add --apply to stage it.")
            return
        if selected and not remove:
            print("Iris Xe boost is already staged.")
            return

        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = oc / f"config.pre-ASUS-Iris-Xe-{stamp}.plist"
        with tempfile.TemporaryDirectory(prefix=".asus-iris-xe-", dir=oc) as staging:
            pending = Path(staging) / "config.plist"
            for path, content in ((backup, original), (pending, payload)):
                with path.open("xb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                if path.read_bytes() != content:
                    raise ValueError(f"EFI readback differs for {path.name}")
            if active.read_bytes() != original:
                raise ValueError("The active EFI changed while staging Iris Xe boost")
            os.replace(pending, active)
        if active.read_bytes() != payload:
            raise ValueError(f"EFI readback differs from the validated configuration. Backup: {backup}")
        subprocess.run([str(validate), str(active)], check=True)
        print(f"Iris Xe boost {'removed' if remove else 'staged'}. Backup: {backup}")


def parse_sample(report, property_name="TGLPowerSample"):
    blobs = set(re.findall(rf'"{re.escape(property_name)}"\s*=\s*<([\da-fA-F]+)>', report))
    if len(blobs) != 1:
        raise ValueError(f"Expected one {property_name} from the running AppleIntelFramebufferController")
    raw = bytes.fromhex(blobs.pop())
    if len(raw) != 128:
        raise ValueError("Unexpected WhateverXe power sample size")
    sample = struct.unpack("<16Q", raw)
    schema = 1285 if property_name == "N97GTPowerSample" else 285
    if sample[0] != schema:
        raise ValueError(f"Unsupported WhateverXe telemetry schema {sample[0]}")
    if not sample[1] or sample[3] == 0xFFFFFFFF or sample[4] == 0xFFFFFFFF:
        raise ValueError("GT power telemetry is unavailable, asleep, or exhausted for this boot")
    return sample


def read_gpu_samples(samples):
    if sys.platform != "darwin":
        raise ValueError("Read GPU telemetry from the running Tahoe installation")
    root = subprocess.check_output(["ioreg", "-r", "-n", "Root", "-d", "1", "-l", "-w0"], text=True)
    if '"N97HostRPSReady" = Yes' in root:
        property_name = "N97GTPowerSample"
    elif '"TGLHostRPSReady" = Yes' in root:
        property_name = "TGLPowerSample"
    else:
        raise ValueError("WhateverXe did not report an active host RPS callback")
    print("GT actual, Apple request, Apple boost, callback answer, hardware range, callbacks answered, RC6 idle")
    previous = None
    for index in range(samples):
        report = subprocess.check_output([
            "ioreg", "-r", "-c", "AppleIntelFramebufferController", "-d", "1", "-l", "-w0",
        ], text=True)
        sample = parse_sample(report, property_name)
        actual = (sample[3] >> 11 & 0x1FF) * 50 / 3
        answer = (sample[14] >> 23 & 0x1FF) * 50 / 3
        low, high = (sample[15] >> 16 & 0xFF) * 50, (sample[15] & 0xFF) * 50
        idle = "n/a"
        if previous and sample[2] > previous[2]:
            delta = (sample[4] - previous[4]) & 0xFFFFFFFF
            fraction = delta * 1280 / (sample[2] - previous[2])
            if 0 <= fraction <= 1.02:
                idle = f"{min(fraction, 1):.1%}"
        print(f"{actual:.0f} MHz, {sample[7] * 50} MHz, {sample[8] * 50} MHz, {answer:.0f} MHz, "
              f"{low}-{high} MHz, {sample[13]}/{sample[12]}, {idle}", flush=True)
        previous = sample
        if index + 1 < samples:
            time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default = "R:/EFI" if sys.platform == "win32" else "/Volumes/TAHOE-REC/EFI"
    parser.add_argument("--efi", type=Path, default=Path(default))
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--apply", action="store_true", help="Stage the GPU boost patch on the selected EFI")
    options.add_argument("--remove", action="store_true", help="Remove the GPU boost patch from the selected EFI")
    options.add_argument("--verify", action="store_true", help="Sample the running GPU's frequency and idle residency")
    parser.add_argument("--samples", type=int, choices=range(1, 61), default=12, metavar="1-60")
    args = parser.parse_args()
    try:
        if args.verify:
            read_gpu_samples(args.samples)
        else:
            stage(args.efi, args.apply, args.remove)
    except (OSError, ValueError, KeyError, struct.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
