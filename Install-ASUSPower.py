"""Stage the ASUS X1502ZA package-power driver on an existing OpenCore EFI."""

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


GUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"
ROOT = Path(__file__).resolve().parent
IDENTIFIER = "org.local.ASUSVivobookProfile"
EXECUTABLE = "Contents/MacOS/ASUSVivobookProfile"
VERSION = "1.0.6"
BUNDLE_NAME = f"ASUSVivobookProfile-Power-{VERSION}.kext"


def checked_asset(name):
    hashes = dict(line.split(maxsplit=1)[::-1] for line in (ROOT / "SHA256SUMS").read_text().splitlines())
    asset = ROOT / name
    if hashlib.sha256(asset.read_bytes()).hexdigest() != hashes.get(name):
        raise ValueError(f"Package checksum mismatch for {name}")
    return asset


def build_bundle(work, metadata):
    bundle = work / BUNDLE_NAME
    binary = bundle / EXECUTABLE
    binary.parent.mkdir(parents=True)
    if (ROOT / "ASUSVivobookProfile.kextbin").is_file():
        shutil.copyfile(checked_asset("ASUSVivobookProfile.kextbin"), binary)
    elif sys.platform == "darwin":
        source = checked_asset("ASUSVivobookProfile.o")
        kernel = checked_asset("libkmod.a")
        subprocess.run([
            "xcrun", "ld", "-arch", "x86_64", "-kext", "-undefined", "dynamic_lookup",
            "-no_fixup_chains", "-macos_version_min", "10.6", "-o", str(binary), str(source), str(kernel),
        ], check=True)
        subprocess.run(["xcrun", "strip", "-S", str(binary)], check=True)
    else:
        raise ValueError("Finalize the included kernel object on macOS with Xcode's linker.")

    content = binary.read_bytes()
    if len(content) < 32:
        raise ValueError("Truncated driver")
    magic, cpu, _, filetype = struct.unpack_from("<4I", content)
    if (magic, cpu, filetype) != (0xFEEDFACF, 0x01000007, 11):
        raise ValueError("The driver is not an x86_64 Mach-O kernel extension")
    libraries = metadata.setdefault("OSBundleLibraries", {})
    libraries["com.apple.iokit.IOPCIFamily"] = "1.1"
    metadata.update(CFBundleVersion=VERSION, CFBundleShortVersionString=VERSION)
    (bundle / "Contents/Info.plist").write_bytes(plistlib.dumps(metadata))
    return bundle


def matching_driver(config, oc):
    matches = []
    for entry in config["Kernel"]["Add"]:
        name = entry["BundlePath"]
        if not entry["Enabled"] or not re.fullmatch(r"ASUSVivobookProfile(?:-[A-Za-z0-9.]+)*\.kext", name):
            continue
        if (entry["ExecutablePath"], entry["PlistPath"]) != (EXECUTABLE, "Contents/Info.plist"):
            continue
        metadata = plistlib.loads((oc / "Kexts" / name / entry["PlistPath"]).read_bytes())
        if metadata.get("CFBundleIdentifier") == IDENTIFIER:
            matches.append((entry, metadata))
    if len(matches) != 1:
        raise ValueError("Expected a single enabled ASUS Vivobook profile driver on the selected EFI")
    return matches[0]


def install(efi, apply):
    if sys.platform not in ("darwin", "win32"):
        raise ValueError("Stage the driver from macOS or Windows.")
    oc = efi.resolve(strict=True) / "OC"
    if not (oc / "OpenCore.efi").is_file() or not (oc / "Kexts").is_dir():
        raise ValueError("Select the EFI directory containing the active OpenCore OC directory")
    active = oc / "config.plist"
    original = active.read_bytes()
    config = plistlib.loads(original)
    entry, metadata = matching_driver(config, oc)
    entry["BundlePath"] = BUNDLE_NAME
    add = config["NVRAM"]["Add"][GUID]
    args = re.sub(r"(?<!\S)asus-(?:aipt|pl1)=[^\s]+", "", add.get("boot-args", "")).strip()
    add["boot-args"] = f"{args} asus-aipt=2 asus-pl1=28".strip()
    delete = config["NVRAM"]["Delete"].setdefault(GUID, [])
    if "boot-args" not in delete:
        delete.append("boot-args")
    payload = plistlib.dumps(config, sort_keys=False)
    asset_name = "ocvalidate.exe" if sys.platform == "win32" else "ocvalidate"

    with tempfile.TemporaryDirectory(prefix="asus-power-") as temp:
        work = Path(temp)
        validator = Path(shutil.copy2(checked_asset(asset_name), work / asset_name))
        validator.chmod(0o755)
        draft = work / "config.plist"
        draft.write_bytes(payload)
        bundle = build_bundle(work, metadata)
        subprocess.run([str(validator), str(draft)], check=True)
        if not apply:
            print("Validated the CPU power profile. Add --apply to stage it on the selected EFI.")
            return

        kexts = oc / "Kexts"
        target = kexts / BUNDLE_NAME
        with tempfile.TemporaryDirectory(prefix=".asus-power-", dir=oc) as stage_dir:
            stage = Path(stage_dir)
            if not target.exists():
                staged_bundle = stage / BUNDLE_NAME
                shutil.copytree(bundle, staged_bundle)
                staged_bundle.rename(target)
            for relative in (EXECUTABLE, "Contents/Info.plist"):
                if (target / relative).read_bytes() != (bundle / relative).read_bytes():
                    raise ValueError(f"The staged driver differs at {relative}")
            if payload == original:
                print("The matching driver is already staged.")
                return
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            backup = oc / f"config.pre-ASUS-power-{VERSION.replace('.', '')}-{stamp}.plist"
            pending = stage / "config.plist"
            for path, content in ((backup, original), (pending, payload)):
                with path.open("xb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                if path.read_bytes() != content:
                    raise ValueError(f"EFI readback differs for {path.name}")
            if active.read_bytes() != original:
                raise ValueError("The active EFI changed while staging the driver")
            os.replace(pending, active)
            if active.read_bytes() != payload:
                raise ValueError(f"The active EFI differs from the validated configuration. Backup: {backup}")
            subprocess.run([str(validator), str(active)], check=True)
            print(f"CPU power profile staged for the next Tahoe boot. Backup: {backup}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--efi", type=Path, default=Path("R:/EFI" if sys.platform == "win32" else "/Volumes/TAHOE-REC/EFI"))
    parser.add_argument("--apply", action="store_true", help="Write the new configuration to the selected EFI")
    parser.add_argument("--verify", action="store_true", help="Read the active power driver telemetry after a Tahoe boot")
    args = parser.parse_args()
    try:
        if args.verify:
            if sys.platform != "darwin":
                raise ValueError("Read telemetry from the running Tahoe installation.")
            report = subprocess.check_output(
                ["ioreg", "-r", "-n", "ASUSVivobookProfile", "-d", "1", "-l", "-w0"], text=True)
            lines = [line.strip() for line in report.splitlines() if '"ASUSVivobookPackage' in line]
            if not lines:
                raise ValueError("The running driver did not publish package telemetry")
            print("\n".join(lines))
        else:
            install(args.efi, args.apply)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
