#!/bin/bash
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

set -eu
cache="$HOME/.asus-tahoe-update"
build="$cache/hybrid-performance.abiuLAHk/product"
if [[ "${1:-}" == --verify && $# == 1 ]]; then
    sysctl debug.hybridpm.route debug.hybridpm.enabled debug.hybridpm.why hw.activecpu
    exec "$build/hpmstat" 1000 3
fi
if (( $# != 0 )); then
    printf 'Usage: %s [--verify]\n' "$0" >&2
    exit 1
fi
oc=/Volumes/TAHOE-REC/EFI/OC
if [[ "$(uname -s)" != Darwin || "$(sw_vers -buildVersion)" != 25G342 || ! -w "$oc/config.plist" ]]; then
    printf 'Yazılabilir TAHOE-REC ve Tahoe 26.7.3 (25G342) gerekli.\n' >&2
    exit 1
fi
binary="$build/HybridPM.kext/Contents/MacOS/HybridPM"
if [[ ! -f "$binary" ]]; then
    printf 'Bu ASUS için derlenen HybridPM dosyası bulunamadı.\n' >&2
    exit 1
fi
printf '3e96c88862932cf9c71c8e0c53fc3281f9a4321c48ee777e3679932d09371ab0  %s\n' "$binary" | shasum -a 256 -c -
mkdir "$cache/hybrid-performance.install-lock"
trap 'rmdir "$cache/hybrid-performance.install-lock"' EXIT
python3 - "$oc" "$build" "$cache/ocvalidate" <<'PY'
import datetime, os, plistlib, subprocess, sys, tempfile
from pathlib import Path

oc, build, validator = map(Path, sys.argv[1:])
active = oc / 'config.plist'
original = active.read_bytes()
candidate = plistlib.loads(original)
entries = candidate['Kernel']['Add']
source = build / 'HybridPM.kext'
name = 'HybridPM-ASUS.kext'
dest = oc / 'Kexts' / name
if not any(e['BundlePath'] == 'Lilu.kext' and e['Enabled'] for e in entries):
    raise SystemExit('Missing active Lilu')
lilu = plistlib.loads((oc / 'Kexts/Lilu.kext/Contents/Info.plist').read_bytes())
if lilu['CFBundleVersion'] != '1.7.2':
    raise SystemExit('Current Lilu differs from the build headers')
identity = plistlib.loads((source / 'Contents/Info.plist').read_bytes())
if identity['CFBundleIdentifier'] != 'io.github.yusufklncc.HybridPM' or identity['CFBundleExecutable'] != 'HybridPM':
    raise SystemExit('Unexpected HybridPM package')
if any(e['BundlePath'] == name and e['Enabled'] for e in entries):
    subprocess.run(['/usr/bin/diff', '-qr', str(source), str(dest)], check=True)
    subprocess.run([str(validator), str(active)], check=True)
    print('Already staged with the matching binary.')
    raise SystemExit(0)
if any('HybridPM' in e['BundlePath'] for e in entries):
    raise SystemExit('A different HybridPM entry exists')
lilu_index = next(i for i, e in enumerate(entries) if e['BundlePath'] == 'Lilu.kext' and e['Enabled'])
entry = dict(Arch='x86_64', BundlePath=name, Comment='ASUS Alder Lake-P: translate XCPM ratios to P-core HWP units',
             Enabled=True, ExecutablePath='Contents/MacOS/HybridPM', PlistPath='Contents/Info.plist',
             MinKernel='25.6.0', MaxKernel='25.6.0')
entries.insert(lilu_index + 1, entry)
payload = plistlib.dumps(candidate, sort_keys=False)
entries.pop(lilu_index + 1)
if candidate != plistlib.loads(original):
    raise SystemExit('Unrelated EFI settings differ')
with tempfile.TemporaryDirectory(prefix='asus-hwp-') as temp:
    pending_local = Path(temp) / 'config.plist'
    pending_local.write_bytes(payload)
    subprocess.run([str(validator), str(pending_local)], check=True)
    if not dest.exists():
        staging = Path(tempfile.mkdtemp(prefix='.hybrid-asus-', dir=dest.parent))
        copied = staging / name
        subprocess.run(['/usr/bin/ditto', '--norsrc', '--noextattr', str(source), str(copied)], check=True)
        subprocess.run(['/usr/bin/diff', '-qr', str(source), str(copied)], check=True)
        copied.rename(dest)
        staging.rmdir()
    subprocess.run(['/usr/bin/diff', '-qr', str(source), str(dest)], check=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup = oc / f'config.pre-HybridPM-{stamp}.plist'
    pending = oc / f'config.HybridPM-{stamp}.pending'
    for target, content in ((backup, original), (pending, payload)):
        with target.open('xb') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if target.read_bytes() != content:
            raise SystemExit(f'EFI write verification failed: {target.name}')
    if active.read_bytes() != original:
        raise SystemExit('EFI changed during preparation')
    os.replace(pending, active)
    if active.read_bytes() != payload:
        raise SystemExit(f'EFI readback differs. Backup: {backup}')
    subprocess.run([str(validator), str(active)], check=True)
    print(f'Backup: {backup}')
PY
sync
