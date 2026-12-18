"""Download Apple's Tahoe 26.7.3 installer in parts that fit on TAHOE-REC."""

import hashlib
from pathlib import Path
import time
import urllib.request


PACKAGE_URL = (
    "https://swcdn.apple.com/content/downloads/02/21/142-54128-A_OWMUBNYT6S/"
    "xlorkwl2msc8dgn34ayr8dk2jm8xka68z3/InstallAssistant.pkg"
)
PACKAGE_SIZE = 18_388_869_343
ETAG = '"5E4C4696F0FC21AD7785A29A5F61442A-275"'
PART_SIZE = 1024**3
TRANSFER_RATE = 5 * 1024**2
DIRECTORY = Path("R:/Tahoe-26.7.3-Offline")


def download_part(index):
    start = index * PART_SIZE
    end = min(start + PART_SIZE, PACKAGE_SIZE) - 1
    size = end - start + 1
    completed = DIRECTORY / f"InstallAssistant.part-{index:02d}"
    pending = completed.with_suffix(completed.suffix + ".partial")
    if completed.exists():
        if completed.stat().st_size != size:
            raise ValueError(f"Unexpected length of {completed.name}")
        return completed
    for attempt in range(20):
        try:
            copied = pending.stat().st_size if pending.exists() else 0
            if copied > size:
                raise ValueError(f"Unexpected length of {pending.name}")
            if copied < size:
                request = urllib.request.Request(PACKAGE_URL, headers={
                    "Range": f"bytes={start + copied}-{end}",
                    "If-Match": ETAG,
                    "Accept-Encoding": "identity",
                })
                with urllib.request.urlopen(request, timeout=45) as response, pending.open("ab") as output:
                    expected = f"bytes {start + copied}-{end}/{PACKAGE_SIZE}"
                    if response.status != 206 or response.headers.get("Content-Range") != expected or response.headers.get("ETag") != ETAG:
                        raise OSError(f"Invalid range response for {completed.name}")
                    transfer_start = time.monotonic()
                    initial_bytes = copied
                    next_report = copied + 64 * 1024**2
                    while data := response.read(1024**2):
                        copied += len(data)
                        if copied > size:
                            raise OSError(f"Unexpected extra bytes in {completed.name}")
                        output.write(data)
                        ahead = (copied - initial_bytes) / TRANSFER_RATE - (time.monotonic() - transfer_start)
                        if ahead > 0:
                            time.sleep(ahead)
                        if copied >= next_report:
                            percent = (start + copied) * 100 / PACKAGE_SIZE
                            print(f"{completed.name}: {copied / 1024**2:.0f} MiB ({percent:.1f}% sequential progress)", flush=True)
                            next_report += 64 * 1024**2
            if copied != size:
                raise OSError(f"Download ended early for {completed.name}")
            pending.replace(completed)
            print(f"Downloaded {completed.name}", flush=True)
            return completed
        except (OSError, ValueError) as error:
            if attempt == 19:
                raise
            print(f"Retrying {completed.name}: {error}", flush=True)
            time.sleep(min(2**attempt, 30))


def main():
    DIRECTORY.mkdir(exist_ok=True)
    count = (PACKAGE_SIZE + PART_SIZE - 1) // PART_SIZE
    parts = [download_part(number) for number in range(count)]
    digest = hashlib.sha256()
    for number, part in enumerate(parts):
        with part.open("rb") as stream:
            if number == 0 and stream.read(4) != b"xar!":
                raise ValueError("The downloaded package has no XAR header")
            stream.seek(0)
            while data := stream.read(8 * 1024**2):
                digest.update(data)
    if sum(part.stat().st_size for part in parts) != PACKAGE_SIZE:
        raise ValueError("The combined package length differs from Apple's package")
    checksum = digest.hexdigest()
    (DIRECTORY / "InstallAssistant.sha256").write_text(f"{checksum}\n", encoding="ascii")
    print(f"Complete: {PACKAGE_SIZE} bytes, SHA-256 {checksum}", flush=True)


if __name__ == "__main__":
    main()
