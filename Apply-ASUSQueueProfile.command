#!/bin/bash
export PATH=/usr/bin:/bin:/usr/sbin:/sbin

set -eu
if [[ "${1:-}" == --verify && $# == 1 ]]; then
    kmutil showloaded 2>/dev/null | grep -E 'ASUSVivobookProfile|WhateverXe'
    ioreg -r -n ASUSVivobookProfile -d 1 -l -w0 | grep '"ASUSVivobook'
    ioreg -r -n Root -d 1 -l -w0 | grep -E '"(TGLAutoSourceCopy3DReady|TGLSchedulerPushWaitReady)"'
    exit 0
fi
if (( $# != 0 )); then
    printf 'Usage: %s [--verify]\n' "$0" >&2
    exit 1
fi
cache="$HOME/.asus-tahoe-update"
oc=/Volumes/TAHOE-REC/EFI/OC
test "$(sw_vers -buildVersion)" = 25G342
test -w "$oc/config.plist"
ioreg -r -n IGPU -d 1 -l -w0 | grep -q '"device-id" = <26460000>'
ioreg -r -n ATKD -d 1 -l -w0 | grep -q '"_UID" = "ATK"'
mkdir "$cache/queue-and-profile.install-lock"
trap 'rmdir "$cache/queue-and-profile.install-lock"' EXIT
python3 - "$oc" "$cache" <<'PY'
import datetime, hashlib, os, plistlib, subprocess, sys, tempfile
from pathlib import Path

oc, cache = map(Path, sys.argv[1:])
config = oc / 'config.plist'
original = config.read_bytes()
candidate = plistlib.loads(original)
root = oc / 'Kexts'
validator = cache / 'ocvalidate'
package = {
    'WhateverXe-ASUS-Queue.kext': (cache/'whateverxe-queue.5URuwu49/product/WhateverXe.kext', 'WhateverXe',
        'org.b00t0x.WhateverXe', 'ff47ede6e90af0df453459c6c52117323f1bc895a3417912255d2914dd622c28'),
    'ASUSVivobookProfile.kext': (cache/'asus-firmware-profile.gziHKbEb/product/ASUSVivobookProfile.kext', 'ASUSVivobookProfile',
        'org.local.ASUSVivobookProfile','054de2e11622f2754151ef26ff570bce9883a252520bf6efbde7bccf0f92f495'),
}
for path, executable, identifier, checksum in package.values():
    info = plistlib.loads((path / 'Contents/Info.plist').read_bytes())
    if info.get('CFBundleIdentifier') != identifier or info.get('CFBundleExecutable') != executable:
        raise SystemExit(f'Unexpected kext metadata in {path.name}')
    if hashlib.sha256((path / 'Contents/MacOS' / executable).read_bytes()).hexdigest() != checksum:
        raise SystemExit(f'Unexpected kext SHA256 in {path.name}')

items = candidate['Kernel']['Add']
gpu = [i for i in items if i['Enabled'] and i['BundlePath'] == 'WhateverXe.kext']
if len(gpu) != 1 or any(i['BundlePath'] in package for i in items):
    raise SystemExit('Unexpected existing graphics or firmware entry')
gpu[0]['BundlePath'] = 'WhateverXe-ASUS-Queue.kext'

panel = [item for item in candidate['Kernel']['Patch'] if item['Enabled'] and item['Identifier'] == 'org.b00t0x.WhateverXe']
if len(panel) != 1 or 'BOE0903' not in panel[0]['Comment']:
    raise SystemExit('Expected one active BOE0903 panel patch')
panel = panel[0]
if panel['Find'] != bytes.fromhex('488b75986685c0750466b8ffff0fb7c08945888b4604894590'):
    raise SystemExit('Existing panel signature differs')
signature = bytes.fromhex('488b75984c8b65d06685c0750466b8ffff48817da0810000000f93c10fb7c0')
gpu_bin = (package['WhateverXe-ASUS-Queue.kext'][0] / 'Contents/MacOS/WhateverXe').read_bytes()
if gpu_bin.count(signature) != 1:
    raise SystemExit('Recompiled panel fallback is not unique')
panel['Find'] = signature
panel['Replace'] = signature.replace(bytes.fromhex('66b8ffff'), bytes.fromhex('66b80040'))

entry = dict(Arch='x86_64', BundlePath='ASUSVivobookProfile.kext', Comment='ASUS Vivobook firmware profile and fan telemetry',
             Enabled=True, ExecutablePath='Contents/MacOS/ASUSVivobookProfile',
             PlistPath='Contents/Info.plist', MinKernel='25.6.0', MaxKernel='25.6.0')
items.append(entry)
guid = '7C436110-AB2A-4BBB-A880-FE41995C9F82'
boot = candidate['NVRAM']['Add'][guid]
args = boot['boot-args'].split()
if any(a == '-wex-asus-3d-copy' or a.startswith('asus-aipt=') for a in args):
    raise SystemExit('Graphics or firmware argument already exists')
boot['boot-args'] = ' '.join([*args, '-wex-asus-3d-copy', 'asus-aipt=2'])
payload = plistlib.dumps(candidate, sort_keys=False)
with tempfile.TemporaryDirectory(prefix='asus-queue-profile-') as work:
    draft = Path(work) / 'config.plist'
    draft.write_bytes(payload)
    subprocess.run([str(validator), str(draft)], check=True)
    for name, (source, *_) in package.items():
        target = root / name
        if not target.exists():
            holder = Path(tempfile.mkdtemp(prefix='.asus-candidate-', dir=root))
            pending_bundle = holder / name
            subprocess.run(['/usr/bin/ditto','--norsrc','--noextattr',str(source),str(pending_bundle)],check=True)
            subprocess.run(['/usr/bin/diff','-qr',str(source),str(pending_bundle)],check=True)
            pending_bundle.rename(target)
            holder.rmdir()
        subprocess.run(['/usr/bin/diff','-qr',str(source),str(target)],check=True)
    stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup=oc / f'config.pre-ASUS-queue-profile-{stamp}.plist'
    pending=oc / f'config.ASUS-queue-profile-{stamp}.pending'
    for path, content in ((backup,original),(pending,payload)):
        with path.open('xb') as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        if path.read_bytes()!=content:
            raise SystemExit(f'EFI copy differs: {path.name}')
    if config.read_bytes()!=original:
        raise SystemExit('EFI changed during preparation')
    os.replace(pending,config)
    if config.read_bytes()!=payload:
        raise SystemExit(f'EFI readback differs. Backup: {backup}')
    subprocess.run([str(validator),str(config)],check=True)
    print('EFI backup:',backup)
    print('Queue mitigation and AC-gated ASUS OEM Performance mode staged.')
PY
sync
