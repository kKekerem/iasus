"""Stage a fresh OpenCore/WhateverXe test USB layout for the ASUS Vivobook."""

import argparse
import hashlib
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid
import zipfile
from pathlib import Path, PurePosixPath


ASSETS = {
    "opencore": ("acidanthera/OpenCorePkg", "1.0.8", "OpenCore-1.0.8-RELEASE.zip",
                 "2011e8b7216ecb2645d97ea710df965947edd406846e92050b9bc4190be6d27b"),
    "lilu": ("acidanthera/Lilu", "1.7.2", "Lilu-1.7.2-RELEASE.zip",
             "53967d7dcfaab01023a33df2e969a89522f13d6654a6a56ac4711b62dabf3ab8"),
    "tsc": ("acidanthera/CpuTscSync", "1.1.2", "CpuTscSync-1.1.2-RELEASE.zip",
            "bc289f780c52015ae788827b3db8e6c2ab9f512992b3a157a4a5c15df1eb4ed3"),
    "smc": ("acidanthera/VirtualSMC", "1.3.8", "VirtualSMC-1.3.8-RELEASE.zip",
            "2e29a8aaf91b4eb0bcdf5913ed17e70f5cf76531122acd4132eff7813a54de8b"),
    "anchor": ("b00t0x/AMFIAnchor", "0.1.2", "AMFIAnchor-0.1.2-Release.zip",
               "7c4f416bf97e599cf9fe85347ad55a3c454e0eb9944a439a1b04ad16e8beb8bd"),
    "wex": ("b00t0x/WhateverXe", "0.8.7", "WhateverXe-0.8.7-RELEASE.zip",
            "0d4de812b16fd5cce661383a40db1c064d31fcd612858a04536bd29d9d3773b9"),
    "graphics": ("b00t0x/WhateverXe-Graphics", "v0.4.6", "WhateverXe-Graphics-0.4.6.pkg",
                 "70d5045937c3d34dabf6c5b7faf001bec904f6c64b6c1d4d0d350bea62200933"),
}

KEXTS = {
    "Lilu.kext": "lilu",
    "CpuTscSync.kext": "tsc",
    "VirtualSMC.kext": "smc",
    "AMFIAnchor.kext": "anchor",
    "AMFIAnchorInjector.kext": "anchor",
    "WhateverXe.kext": "wex",
}
APPLE_BOOT_GUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"
SMBIOS = "MacBookPro16,2"
DRIVERS = ("OpenRuntime.efi", "OpenHfsPlus.efi")
EC_TABLE = "SSDT-EC-USBX-LAPTOP.aml"
CPU_TABLE = "SSDT-PLUG-ALT.aml"
INJECTOR_REF = "a53eb2f4187ea7c83163ef68c21288d8fa1781f1"
INJECTOR_BLOB = "662080fa4ae72aba242ccf8a1309c5ceaf2af368"


def download(key, directory):
    repo, tag, filename, expected_hash = ASSETS[key]
    destination = directory / filename
    if destination.is_file():
        with destination.open("rb") as existing:
            digest = hashlib.sha256()
            for chunk in iter(lambda: existing.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() == expected_hash:
            return destination

    url = f"https://github.com/{repo}/releases/download/{tag}/{filename}"
    print(f"Downloading {filename}", flush=True)
    partial = destination.with_suffix(destination.suffix + ".part")
    with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as output:
        digest = hashlib.sha256()
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            digest.update(chunk)
            output.write(chunk)
        if digest.hexdigest() != expected_hash:
            raise ValueError(f"Unexpected SHA-256 for {filename}")
    partial.replace(destination)
    return destination


def extract_kext(archive_path, name, destination):
    with zipfile.ZipFile(archive_path) as archive:
        metadata = [
            path for path in archive.namelist()
            if path.endswith(f"{name}/Contents/Info.plist") and not path.startswith("__MACOSX/")
        ]
        if len(metadata) != 1:
            raise ValueError(f"Expected one {name} bundle in {archive_path.name}")
        prefix = metadata[0].removesuffix("Contents/Info.plist")
        for entry in archive.infolist():
            if not entry.filename.startswith(prefix) or entry.is_dir():
                continue
            relative = PurePosixPath(entry.filename[len(prefix):])
            if any(part == ".." or ":" in part or "\\" in part for part in relative.parts) or relative.is_absolute():
                raise ValueError(f"Invalid bundle path in {archive_path.name}")
            target = destination.joinpath(*relative.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("wb") as output:
                shutil.copyfileobj(source, output)


def configure(config, kext_dir, serial, mlb, rom, system_uuid):
    for section, arrays in {
        "ACPI": ("Delete", "Patch"), "Kernel": ("Block", "Force", "Patch"),
        "Misc": ("Entries", "Tools"), "UEFI": ("ReservedMemory",),
    }.items():
        for key in arrays:
            config[section][key] = []

    config["ACPI"]["Add"] = [
        {"Path": name, "Enabled": True, "Comment": "ASUS Tahoe test"}
        for name in (EC_TABLE, CPU_TABLE)
    ]
    # This firmware declares fitted HS09/HS10 inside two nested guards.
    # Legacy ACPICA needs their declarations before the later USB scopes.
    usb_scope_signatures = {
        "HS09 camera": "a01792940a09505532435b820c48533039085f4144520a09",
        "HS10 Bluetooth": "a01792940a0a505532435b820c48533130085f4144520a0a",
        "RHUB": "a045195b125055324300104b182f045f53425f504330305848434952485542",
    }
    for device, signature in usb_scope_signatures.items():
        find = bytes.fromhex(signature)
        config["ACPI"]["Patch"].append({
            "Base": "", "BaseSkip": 0, "Comment": f"ASUS X1502ZA.301: {device} ACPI scope",
            "Count": 1, "Enabled": True, "Find": find, "Limit": 0, "Mask": b"",
            "OemTableId": b"Notebook", "Replace": b"\xa3" * 10 + find[10:],
            "ReplaceMask": b"", "Skip": 0, "TableLength": 447839, "TableSignature": b"DSDT",
        })
    config["DeviceProperties"] = {"Add": {}, "Delete": {}}

    kernel = config["Kernel"]
    # Keep the Ice Lake signature. Match the logical package limit in EBX to
    # ProvideCurrentCpuInfo's 128-core package value for hybrid processors.
    kernel["Emulate"].update(Cpuid1Data=bytes.fromhex("E5060700 00008000") + bytes(8),
                             Cpuid1Mask=bytes.fromhex("FFFFFFFF 0000FF00") + bytes(8))
    kernel["Quirks"].update(AppleXcpmCfgLock=True, AppleXcpmExtraMsrs=True,
                            DisableIoMapper=True, DisableLinkeditJettison=True,
                            PanicNoKextDump=True, PowerTimeoutKernelPanic=True,
                            ProvideCurrentCpuInfo=True, XhciPortLimit=False)
    config["Booter"]["Patch"] = []
    config["Booter"]["MmioWhitelist"] = []
    config["Booter"]["Quirks"].update(AvoidRuntimeDefrag=True, DevirtualiseMmio=False,
                                       EnableWriteUnprotector=False, ForceExitBootServices=True,
                                       ProvideCustomSlide=True, RebuildAppleMemoryMap=True, SetupVirtualMap=True,
                                       SyncRuntimePermissions=True)

    kext_entries = []
    for name in KEXTS:
        plist_path = "Contents/Info.plist"
        contents = plistlib.loads((kext_dir / name / plist_path).read_bytes())
        executable = contents.get("CFBundleExecutable")
        executable_path = f"Contents/MacOS/{executable}" if executable else ""
        if executable_path and not (kext_dir / name / executable_path).is_file():
            raise ValueError(f"Missing executable for {name}")
        kext_entries.append({
            "Arch": "x86_64", "BundlePath": name, "Comment": "ASUS Tahoe",
            "Enabled": True, "ExecutablePath": executable_path, "PlistPath": plist_path,
            "MinKernel": "25.0.0", "MaxKernel": "25.99.99",
        })
    kernel["Add"] = kext_entries

    config["Misc"]["Boot"].update(HideAuxiliary=False, PickerMode="Builtin", ShowPicker=True, Timeout=8)
    config["Misc"]["Security"].update(DmgLoading="Signed", ScanPolicy=0,
                                        SecureBootModel="Disabled", Vault="Optional")
    config["Misc"]["Debug"].update(AppleDebug=True, ApplePanic=True)
    config["UEFI"]["ConnectDrivers"] = True
    config["UEFI"]["Drivers"] = [
        {"Arguments": "", "Comment": "", "Enabled": True, "HideVerbose": False,
         "LoadEarly": False, "Path": name}
        for name in DRIVERS
    ]
    config["UEFI"]["Quirks"]["ReleaseUsbOwnership"] = False
    config["PlatformInfo"].update(Automatic=True, UpdateDataHub=True, UpdateNVRAM=True,
                                  UpdateSMBIOS=True, UpdateSMBIOSMode="Create")
    config["PlatformInfo"]["Generic"].update(SystemProductName=SMBIOS,
                                            SystemSerialNumber=serial, MLB=mlb,
                                            ROM=rom, SystemUUID=system_uuid)

    nvram = config["NVRAM"]
    variables = nvram["Add"].setdefault(APPLE_BOOT_GUID, {})
    variables["boot-args"] = "-v keepsyms=1 -allow3d -disablegfxfirmware TSC_sync_margin=0"
    variables["csr-active-config"] = bytes.fromhex("03080000")
    variables["prev-lang:kbd"] = b"en-US:0"
    delete = nvram["Delete"].setdefault(APPLE_BOOT_GUID, [])
    for key in ("boot-args", "csr-active-config"):
        if key not in delete:
            delete.append(key)


def build_efi(output, releases, utilities):
    efi = output / "EFI"
    with zipfile.ZipFile(releases["opencore"]) as archive:
        config = plistlib.loads(archive.read("Docs/Sample.plist"))
        for member in ("EFI/BOOT/BOOTx64.efi", "EFI/OC/OpenCore.efi",
                       *(f"EFI/OC/Drivers/{name}" for name in DRIVERS)):
            destination = output / member
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(archive.read(f"X64/{member}"))
        acpi = efi / "OC" / "ACPI"
        acpi.mkdir()
        (acpi / CPU_TABLE).write_bytes(archive.read(f"Docs/AcpiSamples/Binaries/{CPU_TABLE}"))
        macserial = Path(archive.extract("Utilities/macserial/macserial.exe", utilities))
        validator = Path(archive.extract("Utilities/ocvalidate/ocvalidate.exe", utilities))
        recovery = Path(archive.extract("Utilities/macrecovery/macrecovery.py", utilities))

    ec_url = ("https://raw.githubusercontent.com/dortania/Getting-Started-With-ACPI/master/"
              f"extra-files/compiled/{EC_TABLE}")
    with urllib.request.urlopen(ec_url, timeout=30) as response:
        table = response.read(4096)
    if table[:4] != b"SSDT" or int.from_bytes(table[4:8], "little") != len(table) or sum(table) % 256:
        raise ValueError("The EC/USBX table has an invalid ACPI header or checksum")
    (acpi / EC_TABLE).write_bytes(table)

    kext_dir = efi / "OC" / "Kexts"
    for name, source in KEXTS.items():
        if name == "AMFIAnchorInjector.kext":
            relative = f"{name}/Contents/Info.plist"
            url = f"https://raw.githubusercontent.com/b00t0x/AMFIAnchor/{INJECTOR_REF}/Injectors/{relative}"
            with urllib.request.urlopen(url, timeout=30) as response:
                payload = response.read(8192)
            blob = hashlib.sha1(f"blob {len(payload)}\0".encode() + payload).hexdigest()
            if blob != INJECTOR_BLOB:
                raise ValueError("Unexpected AMFIAnchorInjector Git blob")
            injector = kext_dir / relative
            injector.parent.mkdir(parents=True)
            injector.write_bytes(payload)
        else:
            extract_kext(releases[source], name, kext_dir / name)

    generated = subprocess.run([str(macserial), "-m", SMBIOS, "-n", "1"],
                               check=True, capture_output=True, text=True)
    pair = re.search(r"^([A-Z0-9]{12})\s*\|\s*([A-Z0-9]{17})\s*$", generated.stdout, re.MULTILINE)
    if not pair:
        raise ValueError("macserial returned no valid SMBIOS identifiers")
    identity = uuid.uuid4()
    configure(config, kext_dir, *pair.groups(), b"\x02" + identity.bytes[:5], str(identity).upper())

    plist = efi / "OC" / "config.plist"
    plist.write_bytes(plistlib.dumps(config, sort_keys=False))
    subprocess.run([str(validator), str(plist)], check=True)
    return recovery


def main():
    desktop = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=desktop / "ASUS-Tahoe-USB")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Run on the ASUS from Windows.")
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as firmware:
        board = winreg.QueryValueEx(firmware, "BaseBoardProduct")[0]
        model = winreg.QueryValueEx(firmware, "SystemProductName")[0]
    if board.upper() != "X1502ZA" or not re.search(r"(?<![A-Z0-9])[FX]1502ZA(?![A-Z0-9])", model.upper()):
        parser.error("Download and staging are only enabled on the target ASUS Vivobook.")
    output = args.output.resolve()
    if output.exists():
        parser.error("Choose a new output directory.")

    cache = output.parent / "ASUS-Tahoe-Inputs"
    cache.mkdir(exist_ok=True)
    releases = {key: download(key, cache) for key in ASSETS}
    with tempfile.TemporaryDirectory(prefix="asus-tahoe-", dir=output.parent) as temporary:
        workspace = Path(temporary)
        staging = workspace / "usb"
        recovery = build_efi(staging, releases, workspace)
        subprocess.run([
            sys.executable, str(recovery), "-b", "Mac-CFF7D910A743CAAF", "-m", "0" * 17,
            "-os", "latest", "-n", "BaseSystem", "-o", str(staging / "com.apple.recovery.boot"), "download",
        ], check=True)
        for suffix in ("dmg", "chunklist"):
            if not (staging / "com.apple.recovery.boot" / f"BaseSystem.{suffix}").is_file():
                raise ValueError("The verified recovery files are incomplete")
        shutil.copy2(releases["graphics"], staging / releases["graphics"].name)
        staging.rename(output)
    print(f"Staged and validated: {output}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f"Preparation stopped: {error}")
