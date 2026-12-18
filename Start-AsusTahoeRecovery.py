"""Request a single OpenCore Recovery boot from an elevated Windows shell."""

import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path
import re
import subprocess


FIRMWARE_MANAGER = "{fwbootmgr}"
TAHOE_ENTRY = "{4849e3ee-9c24-11f0-bf89-de94ec11ab62}"
APPLE_BOOT_GUID = "{7C436110-AB2A-4BBB-A880-FE41995C9F82}"
RECOVERY_MODE = "recovery-boot-mode"
RECOVERY_REQUEST = b"unused\0"
PERSISTENT_RUNTIME_ATTRIBUTES = 7
ERROR_ENVVAR_NOT_FOUND = 203


class TokenPrivilege(ctypes.Structure):
    _fields_ = [
        ("Count", wintypes.DWORD),
        ("LuidLow", wintypes.DWORD),
        ("LuidHigh", wintypes.LONG),
        ("Attributes", wintypes.DWORD),
    ]


def windows_function(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


def enable_firmware_privilege(kernel):
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    current_process = windows_function(kernel, "GetCurrentProcess", wintypes.HANDLE)
    close_handle = windows_function(kernel, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    open_token = windows_function(
        advapi, "OpenProcessToken", wintypes.BOOL,
        wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
    )
    lookup = windows_function(
        advapi, "LookupPrivilegeValueW", wintypes.BOOL,
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
    )
    adjust = windows_function(
        advapi, "AdjustTokenPrivileges", wintypes.BOOL,
        wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(TokenPrivilege),
        wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
    )
    token = wintypes.HANDLE()
    if not open_token(current_process(), 0x28, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        privilege = TokenPrivilege(1, 0, 0, 2)
        if not lookup(None, "SeSystemEnvironmentPrivilege", ctypes.byref(privilege, 4)):
            raise ctypes.WinError(ctypes.get_last_error())
        ctypes.set_last_error(0)
        if not adjust(token, False, ctypes.byref(privilege), 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
        if error := ctypes.get_last_error():
            raise ctypes.WinError(error)
    finally:
        close_handle(token)


def bcdedit(*arguments):
    return subprocess.check_output(["bcdedit.exe", *arguments], text=True, errors="replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--restart", action="store_true", help="Restart after setting the one-shot entries")
    args = parser.parse_args()
    recovery = Path("R:/com.apple.recovery.boot")
    if not all(path.is_file() for path in (
        recovery / "BaseSystem.dmg",
        recovery / "BaseSystem.chunklist",
        Path("R:/EFI/BOOT/BOOTx64.efi"),
    )):
        raise SystemExit("Tahoe Recovery files are missing on R:.")

    firmware = bcdedit("/enum", FIRMWARE_MANAGER)
    if not re.search(r"(?im)^displayorder\s+\{bootmgr\}", firmware):
        raise SystemExit("Windows must be the normal first boot entry.")
    if TAHOE_ENTRY not in firmware.lower() or re.search(r"(?im)^bootsequence\s", firmware):
        raise SystemExit("The Tahoe firmware entry is missing or a one-shot boot is already pending.")
    entry = bcdedit("/enum", TAHOE_ENTRY).lower()
    if "partition=r:" not in entry or r"\efi\boot\bootx64.efi" not in entry:
        raise SystemExit("The firmware entry points outside the expected Tahoe path.")

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    enable_firmware_privilege(kernel)
    get_mode = windows_function(
        kernel, "GetFirmwareEnvironmentVariableW", wintypes.DWORD,
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
    )
    set_mode = windows_function(
        kernel, "SetFirmwareEnvironmentVariableExW", wintypes.BOOL,
        wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
    )
    buffer = ctypes.create_string_buffer(1024)
    count = get_mode(RECOVERY_MODE, APPLE_BOOT_GUID, buffer, len(buffer))
    if count:
        raise SystemExit("An OpenCore recovery request is already pending.")
    if ctypes.get_last_error() != ERROR_ENVVAR_NOT_FOUND:
        raise ctypes.WinError(ctypes.get_last_error())

    if not set_mode(
        RECOVERY_MODE, APPLE_BOOT_GUID, RECOVERY_REQUEST,
        len(RECOVERY_REQUEST), PERSISTENT_RUNTIME_ATTRIBUTES,
    ):
        raise ctypes.WinError(ctypes.get_last_error())

    boot_sequence_set = False
    try:
        count = get_mode(RECOVERY_MODE, APPLE_BOOT_GUID, buffer, len(buffer))
        if buffer.raw[:count] != RECOVERY_REQUEST:
            raise RuntimeError("OpenCore recovery request did not verify.")
        bcdedit("/set", FIRMWARE_MANAGER, "bootsequence", TAHOE_ENTRY)
        boot_sequence_set = True
        firmware = bcdedit("/enum", FIRMWARE_MANAGER)
        if not re.search(rf"(?im)^bootsequence\s+{re.escape(TAHOE_ENTRY)}\s*$", firmware):
            raise RuntimeError("One-shot firmware boot did not verify.")
        print("One-shot OpenCore Recovery requested. Windows remains first in normal boot order.", flush=True)
        if args.restart:
            subprocess.run(["shutdown.exe", "/r", "/t", "0"], check=True)
    except Exception:
        try:
            if boot_sequence_set:
                bcdedit("/deletevalue", FIRMWARE_MANAGER, "bootsequence")
        finally:
            if not set_mode(RECOVERY_MODE, APPLE_BOOT_GUID, None, 0, 0):
                raise ctypes.WinError(ctypes.get_last_error())
        raise


if __name__ == "__main__":
    main()
