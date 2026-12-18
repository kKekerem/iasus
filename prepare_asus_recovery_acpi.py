"""Build and verify the Recovery ACPI tables for the ASUS X1502ZA.301."""

import argparse
from datetime import datetime
from pathlib import Path
import plistlib
import re
import struct
import subprocess
import tempfile


CPU_TABLE = "SSDT-X1502ZA-CPU.aml"
RTC_TABLE = "SSDT-X1502ZA-RTC.aml"
EC_TABLE = "SSDT-EC-USBX-LAPTOP.aml"
RTC_DEVICES = (
    (r"\_SB.AWAC", "00", "Zero", 0),
    (r"\_SB.PC00.LPCB.RTC", "01", "0x0F", 15),
)


def read_table(path, signature):
    raw = path.read_bytes()
    if raw[:4] != signature or len(raw) < 36 or len(raw) != int.from_bytes(raw[4:8], "little") or sum(raw) % 256:
        raise ValueError(f"Invalid {signature.decode()} table in {path}")
    return raw


def active_processor_uids(madt):
    processor_entries = {}
    offset = 44
    while offset < len(madt):
        kind, length = madt[offset:offset + 2]
        if length < 2 or offset + length > len(madt):
            raise ValueError("Invalid MADT entry length")
        if kind == 0:
            uid, apic_id, flags = struct.unpack_from("<BBI", madt, offset + 2)
            if flags & 1:
                if uid in processor_entries:
                    raise ValueError(f"Duplicate APIC processor UID {uid}")
                processor_entries[uid] = apic_id
        offset += length
    if sorted(processor_entries) != list(range(16)) or len(set(processor_entries.values())) != 16:
        raise ValueError(f"Unexpected X1502ZA APIC processor map: {processor_entries}")
    return sorted(processor_entries)


def cpu_source(uids, native_names):
    lines = ['DefinitionBlock ("", "SSDT", 2, "ASUS  ", "X15CPUS", 1)', "{", r"    External (\_SB, DeviceObj)"]
    for name in native_names:
        lines.append(rf"    External (\_SB.{name}, DeviceObj)")
    for name in native_names:
        lines.extend([
            rf"    Scope (\_SB.{name})",
            "    {",
            "        Method (_STA, 0, NotSerialized)",
            "        {",
            '            If (_OSI ("Darwin")) { Return (Zero) }',
            "            Return (0x0F)",
            "        }",
            "    }",
        ])
    lines.extend([r"    Scope (\_SB)", "    {"])
    for uid in uids:
        lines.extend([
            f"        Processor (CP{uid:02X}, 0x{uid:02X}, 0x00000510, 0x06)",
            "        {",
            '            Name (_HID, "ACPI0007")',
            f"            Name (_UID, 0x{uid:02X})",
            "            Method (_STA, 0, NotSerialized)",
            "            {",
            '                If (_OSI ("Darwin")) { Return (0x0F) }',
            "                Return (Zero)",
            "            }",
        ])
        if not uid:
            lines.extend([
                "            Method (_DSM, 4, NotSerialized)",
                "            {",
                "                If (LEqual (Arg2, Zero)) { Return (Buffer (One) { 0x03 }) }",
                '                Return (Package (0x02) { "plugin-type", One })',
                "            }",
            ])
        lines.append("        }")
    return "\n".join([*lines, "    }", "}", ""])


def rtc_source():
    lines = ['DefinitionBlock ("", "SSDT", 2, "ASUS  ", "X15RTC", 1)', "{"]
    for path, _, result, _ in RTC_DEVICES:
        lines.extend([
            f"    External ({path}, DeviceObj)",
            f"    External ({path}.XSTA, MethodObj)",
            f"    Scope ({path})",
            "    {",
            "        Method (_STA, 0, NotSerialized)",
            "        {",
            f'            If (_OSI ("Darwin")) {{ Return ({result}) }}',
            "            Return (XSTA ())",
            "        }",
            "    }",
        ])
    return "\n".join([*lines, "}", ""])


def rtc_renames(dsdt):
    patches = []
    for device, selector, _, _ in RTC_DEVICES:
        find = bytes.fromhex(f"14 15 5f 53 54 41 00 a0 0a 93 53 54 41 53 {selector} a4 0a 0f a1 03 a4 00")
        if dsdt.count(find) != 1:
            raise ValueError(f"Unexpected firmware match count for {device}._STA")
        patches.append({
            "Base": "", "BaseSkip": 0, "Comment": f"X1502ZA.301 {device} _STA to XSTA",
            "Count": 1, "Enabled": True, "Find": find, "Limit": 0, "Mask": b"",
            "OemTableId": b"Notebook", "Replace": find[:2] + b"XSTA" + find[6:],
            "ReplaceMask": b"", "Skip": 0, "TableLength": len(dsdt), "TableSignature": b"DSDT",
        })
    return patches


def check_namespace(executor, tables, commands, expected):
    result = subprocess.run(
        [str(executor), "-di", "-b", "; ".join(commands), *map(str, tables)],
        capture_output=True, text=True, timeout=60, check=True,
    )
    output = result.stdout + result.stderr
    if "AE_ALREADY_EXISTS" in output or "Could not load table" in output:
        raise ValueError(output)
    for name, value in expected.items():
        section = output.split(f"Evaluating {name}", 1)
        block = section[-1].split("\nEvaluating ", 1)[0] if len(section) == 2 else ""
        found = re.search(r"\[Integer\]\s*=\s*([0-9A-Fa-f]+)", block)
        if found is None or int(found[1], 16) != value:
            raise ValueError(f"Expected {name} = {value:#x}: {block[-300:]}")
    print(f"Legacy ACPICA validated {len(expected)} status and identity values")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("firmware", "apic", "iasl", "acpiexec", "ocvalidate", "oc"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dsdt = read_table(args.firmware / "dsdt0.dat", b"DSDT")
    if len(dsdt) != 447839 or dsdt[16:24] != b"Notebook":
        raise ValueError("Expected the X1502ZA.301 Notebook DSDT")
    uids = active_processor_uids(read_table(args.apic, b"APIC"))
    native_names = [f"PR{uid:02d}" for uid in range(64)]
    for uid, name in enumerate(native_names):
        aml_integer = bytes([uid]) if uid < 2 else bytes([0x0A, uid])
        signature = name.encode() + b"\x08_HID\x0dACPI0007\0\x08_UID" + aml_integer
        if dsdt.count(signature) != 1:
            raise ValueError(f"Unexpected firmware ACPI0007 identity for {name}")

    config = args.oc / "config.plist"
    original = config.read_bytes()
    profile = plistlib.loads(original)
    source_tables = {CPU_TABLE: cpu_source(uids, native_names), RTC_TABLE: rtc_source()}
    adds = profile["ACPI"]["Add"]
    for entry in adds:
        if entry["Path"] == "SSDT-PLUG-ALT.aml":
            entry["Enabled"] = False
    adds[:] = [entry for entry in adds if entry["Path"] not in source_tables]
    adds.extend({"Path": name, "Enabled": True, "Comment": "ASUS X1502ZA.301 Recovery"} for name in source_tables)
    patches = profile["ACPI"]["Patch"]
    patches[:] = [entry for entry in patches if not entry["Comment"].startswith("X1502ZA.301 ") or not entry["Comment"].endswith("_STA to XSTA")]
    patches.extend(rtc_renames(dsdt))
    for entry in patches:
        if not entry["Enabled"]:
            continue
        if entry["TableSignature"] != b"DSDT" or entry["TableLength"] != len(dsdt) or entry["OemTableId"] != b"Notebook" or entry["Count"] != 1 or entry["Limit"] or entry["Skip"] or entry["Base"] or entry["Mask"] or entry["ReplaceMask"]:
            raise ValueError(f"Unexpected active ACPI patch {entry['Comment']}")
        find, replacement = entry["Find"], entry["Replace"]
        if len(find) != len(replacement) or dsdt.count(find) != 1:
            raise ValueError(f"Non-unique or invalid ACPI patch {entry['Comment']}")
        dsdt = dsdt.replace(find, replacement, 1)
    dsdt = dsdt[:9] + b"\0" + dsdt[10:]
    dsdt = dsdt[:9] + bytes([-sum(dsdt) % 256]) + dsdt[10:]

    scratch = Path(tempfile.mkdtemp(prefix="X1502ZA-recovery-acpi-"))
    staged_dsdt = scratch / "dsdt.aml"
    staged_dsdt.write_bytes(dsdt)
    for name, source in source_tables.items():
        asl = (scratch / name).with_suffix(".dsl")
        asl.write_text(source, encoding="ascii")
        subprocess.run([str(args.iasl), str(asl)], cwd=scratch, check=True, capture_output=True, text=True)
        read_table(scratch / name, b"SSDT")
    tables = [
        staged_dsdt, *sorted(args.firmware.glob("ssdt*.dat")),
        args.oc / "ACPI" / EC_TABLE, *(scratch / name for name in source_tables),
    ]
    expected = {
        **{rf"\_SB.{name}._STA": 0 for name in native_names},
        **{rf"\_SB.CP{uid:02X}._STA": 15 for uid in uids},
        **{rf"\_SB.CP{uid:02X}._UID": uid for uid in uids},
        **{f"{path}._STA": value for path, _, _, value in RTC_DEVICES},
        r"\_SB.EC._STA": 15,
    }
    checks = list(expected.items())
    for offset in range(0, len(checks), 20):
        batch = dict(checks[offset:offset + 20])
        check_namespace(args.acpiexec, tables, ["osi install Darwin", *(f"evaluate {name}" for name in batch)], batch)
    other_os = {
        r"\_SB.PR00._STA": 15, r"\_SB.CP00._STA": 0, r"\_SB.EC._STA": 0,
        r"\_SB.AWAC._STA": 15, r"\_SB.PC00.LPCB.RTC._STA": 0,
    }
    check_namespace(args.acpiexec, tables, [f"evaluate {name}" for name in other_os], other_os)
    staged = scratch / "config.plist"
    staged.write_bytes(plistlib.dumps(profile, sort_keys=False))
    subprocess.run([str(args.ocvalidate), str(staged)], check=True)
    print(f"Validated {len(uids)} APIC-backed legacy processor objects and the RTC switch in {scratch}")
    if args.apply:
        backup = config.with_name(f"config-before-x1502za-acpi-{datetime.now():%Y%m%d-%H%M%S}.plist")
        with backup.open("xb") as stream:
            stream.write(original)
        for name in source_tables:
            payload = (scratch / name).read_bytes()
            path = args.oc / "ACPI" / name
            if not path.exists():
                with path.open("xb") as stream:
                    stream.write(payload)
            elif path.read_bytes() != payload:
                raise ValueError(f"Unexpected existing table {path}")
        pending = config.with_suffix(".x1502za-staged")
        with pending.open("xb") as stream:
            stream.write(staged.read_bytes())
        pending.replace(config)
        if config.read_bytes() != staged.read_bytes():
            raise OSError(f"Could not verify {config}")
        print(f"Applied Recovery profile. Previous profile: {backup}")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit("\n".join(log for log in (error.stdout, error.stderr) if log) or str(error)) from error
