"""Build an offline ASUS Tahoe update from a copy of its working EFI."""

import argparse
import hashlib
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from prepare_asus_tahoe import APPLE_BOOT_GUID, extract_kext


RELEASES = {
    "CpuTopologyRebuild.kext": (
        "CpuTopologyRebuild-2.0.2-RELEASE.zip", "org.b00t0x.CpuTopologyRebuild", "2.0.2",
        "c25d07464d2c9adf120dbf13a50321ff1bdb273290a5e82235eef4740db7b911",
    ),
    "NVMeFix.kext": (
        "NVMeFix-1.1.3-RELEASE.zip", "as.vit9696.NVMeFix", "1.1.3",
        "e1d5657ab7ac31f69771708f7b80bf218ab9aa0b8e4c4fe6ff943983037e3dfb",
    ),
    "SimpleHDA.kext": (
        "SimpleHDA-Tahoe-v1.0.3-RELEASE.zip", "cn.laobamac.SimpleHDA", "1.0.3",
        "b7876d9dc18da056d9dd9467fc4a2efc6bc8b64daeccf6a023770096c0a8dc3e",
    ),
}


def stage_kext(name, archives, staged_efi):
    filename, identifier, version, expected_digest = RELEASES[name]
    archive = archives / filename
    if hashlib.sha256(archive.read_bytes()).hexdigest() != expected_digest:
        raise ValueError(f"Unexpected SHA-256 for {filename}")
    destination = staged_efi / "OC" / "Kexts" / name
    if destination.exists():
        raise ValueError(f"{name} already exists in the source EFI")
    extract_kext(archive, name, destination)
    info = plistlib.loads((destination / "Contents/Info.plist").read_bytes())
    if (info["CFBundleIdentifier"], info["CFBundleVersion"]) != (identifier, version):
        raise ValueError(f"Unexpected bundle identifier or version for {name}")
    executable = f"Contents/MacOS/{info['CFBundleExecutable']}"
    if not (destination / executable).is_file():
        raise ValueError(f"Missing executable for {name}")
    return {
        "Arch": "x86_64",
        "BundlePath": name,
        "Comment": f"ASUS Tahoe {version}",
        "Enabled": True,
        "ExecutablePath": executable,
        "MinKernel": "25.6.0",
        "MaxKernel": "25.6.99",
        "PlistPath": "Contents/Info.plist",
    }


def build_candidate(source, output, archives, validator, nvme, audio, cpu_topology=False):
    source = source.resolve(strict=True)
    output = output.resolve()
    if output.exists() or source == output or source in output.parents:
        raise ValueError("Choose a new output directory outside the source EFI")
    if not (source / "OC" / "OpenCore.efi").is_file():
        raise ValueError("The source must be the working EFI directory")
    config = plistlib.loads((source / "OC/config.plist").read_bytes())
    entries = config["Kernel"]["Add"]
    if not any(entry["BundlePath"] == "Lilu.kext" and entry["Enabled"] for entry in entries):
        raise ValueError("The source EFI must already have Lilu enabled")

    kexts = []
    if cpu_topology:
        if config["Kernel"]["Quirks"].get("ProvideCurrentCpuInfo") is not True:
            raise ValueError("The hybrid CPU candidate requires ProvideCurrentCpuInfo")
        boot_args = config["NVRAM"]["Add"][APPLE_BOOT_GUID].get("boot-args", "").split()
        if any(arg in ("-ctroff", "-ctrfixcnt", "-ctrsmt") or arg.startswith("ctrsmt=") for arg in boot_args):
            raise ValueError("Build the hybrid CPU candidate from an EFI without CTR boot arguments")
        kexts.append("CpuTopologyRebuild.kext")
    if nvme:
        kexts.append("NVMeFix.kext")
    if audio is not None:
        competing_audio = {"AppleALC.kext", "AppleALCU.kext", "VoodooHDA.kext", "AppleHDA.kext"}
        if any(entry["Enabled"] and entry["BundlePath"] in competing_audio for entry in entries):
            raise ValueError("The source EFI already has an enabled audio driver")
        kexts.append("SimpleHDA.kext")
        config["Kernel"]["Quirks"]["DisableLinkeditJettison"] = True
        nvram = config["NVRAM"]
        variables = nvram["Add"][APPLE_BOOT_GUID]
        arguments = [
            arg for arg in variables.get("boot-args", "").split()
            if not arg.startswith(("alcid=", "shdaid=")) and arg not in ("-shdavd", "-shdaoff")
        ]
        arguments.append("-shdavd" if audio == "generic" else f"shdaid={audio}")
        variables["boot-args"] = " ".join(arguments)
        delete = nvram["Delete"].setdefault(APPLE_BOOT_GUID, [])
        if "boot-args" not in delete:
            delete.append("boot-args")
    if set(kexts) & {entry["BundlePath"] for entry in entries}:
        raise ValueError("The source EFI already configures one of the requested kexts")

    with tempfile.TemporaryDirectory(prefix=".asus-update-", dir=output.parent) as scratch:
        candidate = Path(scratch) / "EFI"
        shutil.copytree(source, candidate)
        for name in kexts:
            entries.append(stage_kext(name, archives, candidate))
        new_config = candidate / "OC/config.plist"
        new_config.write_bytes(plistlib.dumps(config, sort_keys=False))
        subprocess.run([str(validator.resolve(strict=True)), str(new_config)], check=True)
        candidate.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Working EFI directory to read")
    parser.add_argument("output", type=Path, help="New directory for the updated EFI candidate")
    parser.add_argument("--archives", required=True, type=Path, help="Directory containing the pinned release ZIPs")
    parser.add_argument("--ocvalidate", required=True, type=Path, help="Validator matching the source OpenCore version")
    parser.add_argument("--nvme", action="store_true", help="Stage NVMeFix for a measured NVMe stall")
    parser.add_argument("--audio", metavar="generic|LAYOUT", help="Generic HDA or a known native layout")
    parser.add_argument("--cpu-topology", action="store_true",
                        help="Stage the default hybrid scheduler for an isolated comparison")
    args = parser.parse_args()
    if not args.nvme and args.audio is None and not args.cpu_topology:
        parser.error("Select --nvme, --audio, or --cpu-topology")
    if args.audio not in (None, "generic") and (not args.audio.isdecimal() or not 1 <= int(args.audio) <= 255):
        parser.error("Audio must be generic or a native layout between 1 and 255")
    build_candidate(args.source, args.output, args.archives, args.ocvalidate,
                    args.nvme, args.audio, args.cpu_topology)
    print(f"Validated EFI candidate at {args.output.resolve()}")


if __name__ == "__main__":
    main()
