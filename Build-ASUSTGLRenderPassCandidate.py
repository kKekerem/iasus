#!/usr/bin/env python3
"""Build an unsigned test copy of the matching Tahoe Metal companion on macOS."""

import argparse
import hashlib
import struct
import subprocess
import tempfile
from pathlib import Path


COMPANION_HASH = "cd415a30e111d9ad48e6dd1936d848c1e809821aa3770c93ae7c759a4454567c"
CALL_SITE = 0x1697
DLADDR_STUB = 0x1867
DLSYM_STUB = 0x1879
PATH_LOOKUP_CODE = 0x9E8
PATH_LOOKUP_CACHE = 0x3268
PATH_LOOKUP_NAME = 0x1FA0
SYMBOL_NAME = b"dyld_image_path_containing_address\0"

LOOKUP_ASSEMBLY = r"""
.text
Lhelper:
    pushq %rbp
    movq %rsp, %rbp
    pushq %rdi
    pushq %rsi
    // The aligned cache holds the permanent API pointer or 1 if unavailable.
    // Concurrent cold lookups can store the same result independently.
    .byte 0x48, 0x8b, 0x05                 // mov cache(%rip), %rax
    .long CACHE - HELPER - (. - Lhelper) - 4
    testq %rax, %rax
    jnz Lcheck_lookup
    movq $-2, %rdi                         // RTLD_DEFAULT
    .byte 0x48, 0x8d, 0x35                 // lea name(%rip), %rsi
    .long SYMBOL - HELPER - (. - Lhelper) - 4
    .byte 0xe8                            // call the existing dlsym stub
    .long DLSYM - HELPER - (. - Lhelper) - 4
    testq %rax, %rax
    jnz Lsave_lookup
    movl $1, %eax
Lsave_lookup:
    .byte 0x48, 0x89, 0x05                 // mov %rax, cache(%rip)
    .long CACHE - HELPER - (. - Lhelper) - 4
Lcheck_lookup:
    cmpq $1, %rax
    je Luse_dladdr
    movq -8(%rbp), %rdi
    callq *%rax
    testq %rax, %rax
    jz Luse_dladdr
    movq -16(%rbp), %rsi
    movq %rax, (%rsi)                      // only dli_fname is used here
    movl $1, %eax
    leaveq
    retq
Luse_dladdr:
    movq -8(%rbp), %rdi
    movq -16(%rbp), %rsi
    leaveq
    .byte 0xe9                            // tail call the existing dladdr stub
    .long DLADDR - HELPER - (. - Lhelper) - 4
"""


def macho_sections(image):
    if struct.unpack_from("<II", image) != (0xFEEDFACF, 0x01000007):
        raise ValueError("Expected an x86_64 Mach-O image")
    commands, size = struct.unpack_from("<II", image, 16)
    start = 32
    for _ in range(commands):
        command, length = struct.unpack_from("<II", image, start)
        if length < 8 or start + length > 32 + size:
            raise ValueError("Invalid Mach-O load command")
        if command == 0x19:
            count = struct.unpack_from("<I", image, start + 64)[0]
            for index in range(count):
                offset = start + 72 + index * 80
                name, segment, address, length_bytes, location = struct.unpack_from("<16s16sQQI", image, offset)
                yield (segment.rstrip(b"\0"), name.rstrip(b"\0")), (offset, address, length_bytes, location)
        start += length


def compile_lookup(directory):
    assembly = directory / "caller-lookup.S"
    helper = directory / "caller-lookup.o"
    constants = {"HELPER": PATH_LOOKUP_CODE, "CACHE": PATH_LOOKUP_CACHE, "SYMBOL": PATH_LOOKUP_NAME,
                 "DLSYM": DLSYM_STUB, "DLADDR": DLADDR_STUB}
    assembly.write_text("\n".join(f"#define {key} {value}" for key, value in constants.items()) + LOOKUP_ASSEMBLY)
    subprocess.run(["xcrun", "clang", "-arch", "x86_64", "-c", assembly, "-o", helper], check=True)
    contents = helper.read_bytes()
    section, _, size, position = dict(macho_sections(contents))[(b"__TEXT", b"__text")]
    if struct.unpack_from("<I", contents, section + 60)[0] != 0:
        raise ValueError("Caller lookup contains unresolved relocations")
    return contents[position:position + size]


def apply_lookup(image, lookup):
    sections = dict(macho_sections(image))
    text, text_address, text_size, text_offset = sections[(b"__TEXT", b"__text")]
    bss, bss_address, bss_size, _ = sections[(b"__DATA", b"__bss")]
    command_end = 32 + struct.unpack_from("<I", image, 20)[0]
    lookup_end = PATH_LOOKUP_CODE + len(lookup)
    name_end = PATH_LOOKUP_NAME + len(SYMBOL_NAME)
    old_call = b"\xe8" + struct.pack("<i", DLADDR_STUB - CALL_SITE - 5)
    if not (command_end <= PATH_LOOKUP_CODE < lookup_end <= text_offset == text_address
            and image[PATH_LOOKUP_CODE:text_offset] == bytes(text_offset - PATH_LOOKUP_CODE)
            and image[PATH_LOOKUP_NAME:name_end] == bytes(len(SYMBOL_NAME))
            and image[CALL_SITE:CALL_SITE + 5] == old_call
            and bss_address + bss_size == PATH_LOOKUP_CACHE
            and PATH_LOOKUP_CACHE % 8 == 0):
        raise ValueError("The companion does not match the expected code and data layout")

    # Keep the previous end of __text and all existing function addresses.
    struct.pack_into("<QQI", image, text + 32, PATH_LOOKUP_CODE,
                     text_address + text_size - PATH_LOOKUP_CODE, PATH_LOOKUP_CODE)
    struct.pack_into("<Q", image, bss + 40, bss_size + 8)
    image[PATH_LOOKUP_CODE:lookup_end] = lookup
    image[PATH_LOOKUP_NAME:name_end] = SYMBOL_NAME
    image[CALL_SITE:CALL_SITE + 5] = b"\xe8" + struct.pack("<i", PATH_LOOKUP_CODE - CALL_SITE - 5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Unmodified Tahoe impostor.dylib")
    parser.add_argument("output", type=Path, help="New file for the unsigned candidate")
    args = parser.parse_args()

    original = args.input.read_bytes()
    if hashlib.sha256(original).hexdigest() != COMPANION_HASH:
        parser.error("The original companion SHA-256 is not supported")
    if args.output.exists():
        parser.error("The candidate output already exists")

    with tempfile.TemporaryDirectory(prefix="asus-tgl-") as work:
        directory = Path(work)
        scratch = directory / "impostor.dylib"
        scratch.write_bytes(original)
        subprocess.run(["/usr/bin/codesign", "--remove-signature", scratch], check=True)
        image = bytearray(scratch.read_bytes())
        apply_lookup(image, compile_lookup(directory))
        with args.output.open("xb") as result:
            result.write(image)
    print(f"{hashlib.sha256(image).hexdigest()}  {args.output}")


if __name__ == "__main__":
    main()
