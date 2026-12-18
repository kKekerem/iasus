"""Add the X1502ZA keyboard, touchpad and battery drivers to its Tahoe EFI."""

import importlib.util
import plistlib
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path


INPUT_RELEASES = {
    "VoodooPS2Controller-2.3.7-RELEASE.zip": "https://github.com/acidanthera/VoodooPS2/releases/download/2.3.7/",
    "VoodooI2C-2.9.1-RELEASE.zip": "https://github.com/VoodooI2C/VoodooI2C/releases/download/v2.9.1/",
}
ACPI_INPUT = "VoodooI2C.kext/Contents/PlugIns/"
BOOT_GUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"


def main():
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as firmware:
        if winreg.QueryValueEx(firmware, "BaseBoardProduct")[0] != "X1502ZA":
            raise SystemExit("This configuration is for the ASUS X1502ZA motherboard.")

    root = Path("R:/")
    efi = root / "EFI" / "OC"
    cache = root / "ASUS-Tahoe-Inputs"
    config = efi / "config.plist"
    original = plistlib.loads(config.read_bytes())
    if not any(row["BundlePath"] == "WhateverXe.kext" for row in original["Kernel"]["Add"]):
        raise SystemExit("The expected ASUS Tahoe EFI is missing.")

    builder_path = Path(__file__).with_name("asus_tahoe_prepare_2026.py")
    spec = importlib.util.spec_from_file_location("asus_builder", builder_path)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)

    with tempfile.TemporaryDirectory(prefix="asus-input-", dir=root) as temp:
        stage = Path(temp)
        for filename, url in INPUT_RELEASES.items():
            print(f"Downloading {filename}", flush=True)
            with urllib.request.urlopen(url + filename, timeout=45) as source, (stage / filename).open("wb") as output:
                shutil.copyfileobj(source, output)

        bundles = {
            "SMCBatteryManager.kext": cache / "VirtualSMC-1.3.8-RELEASE.zip",
            "VoodooPS2Controller.kext": stage / "VoodooPS2Controller-2.3.7-RELEASE.zip",
            "VoodooI2C.kext": stage / "VoodooI2C-2.9.1-RELEASE.zip",
            "VoodooI2CHID.kext": stage / "VoodooI2C-2.9.1-RELEASE.zip",
        }
        for name, archive in bundles.items():
            builder.extract_kext(archive, name, stage / name)

        paths = (
            "SMCBatteryManager.kext",
            "VoodooPS2Controller.kext",
            "VoodooPS2Controller.kext/Contents/PlugIns/VoodooPS2Keyboard.kext",
            ACPI_INPUT + "VoodooGPIO.kext",
            ACPI_INPUT + "VoodooI2CServices.kext",
            ACPI_INPUT + "VoodooInput.kext",
            "VoodooI2C.kext",
            "VoodooI2CHID.kext",
        )
        entries = []
        for name in paths:
            plist_path = "Contents/Info.plist"
            info = plistlib.loads((stage / name / plist_path).read_bytes())
            executable = info.get("CFBundleExecutable")
            executable_path = f"Contents/MacOS/{executable}" if executable else ""
            if executable_path and not (stage / name / executable_path).is_file():
                raise ValueError(f"Missing executable for {name}")
            entries.append({"Arch": "x86_64", "BundlePath": name, "Comment": "ASUS Vivobook input and battery", "Enabled": True,
                            "ExecutablePath": executable_path, "PlistPath": plist_path, "MinKernel": "25.0.0", "MaxKernel": "25.99.99"})
        original["Kernel"]["Add"] = [row for row in original["Kernel"]["Add"] if row["BundlePath"] not in paths] + entries
        boot = original["NVRAM"]["Add"][BOOT_GUID]
        if "-vi2c-force-polling" not in boot["boot-args"].split():
            boot["boot-args"] += " -vi2c-force-polling"

        candidate = stage / "config.plist"
        candidate.write_bytes(plistlib.dumps(original, sort_keys=False))
        with zipfile.ZipFile(cache / "OpenCore-1.0.8-RELEASE.zip") as archive:
            validator = archive.extract("Utilities/ocvalidate/ocvalidate.exe", stage)
        subprocess.run([validator, str(candidate)], check=True)

        for name in bundles:
            destination = efi / "Kexts" / name
            if not destination.exists():
                shutil.copytree(stage / name, destination)
        fallback = efi / "config-before-input.plist"
        if not fallback.exists():
            shutil.copy2(config, fallback)
        candidate.replace(config)
    print("ASUS PS/2 keyboard, polling-mode I2C touchpad and battery entries installed.")


if __name__ == "__main__":
    main()
