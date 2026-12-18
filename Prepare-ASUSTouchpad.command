#!/bin/bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export LC_ALL=C
umask 077

oc=/Volumes/TAHOE-REC/EFI/OC
config="$oc/config.plist"
cache="$HOME/.asus-tahoe-update"
artifact=VoodooI2C-1b660b65.zip
opencore=OpenCore-1.0.8-RELEASE.zip

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

[[ "$(uname -s)" == Darwin && "$(sw_vers -buildVersion)" == 25G342 && -w "$config" ]] ||
    fail 'Bu betik Tahoe 26.7.3 ve yazilabilir TAHOE-REC EFI bolumunu gerektirir.'
i2c="$(ioreg -r -n I2C1 -d 1 -l -w0)"
touchpad="$(ioreg -r -n ETPD -d 1 -l -w0)"
[[ "$i2c" == *'"device-id" = <e9510000>'* &&
   "$touchpad" == *'"ASUE1200"'* && "$touchpad" == *'I2C1@150001/ETPD'* ]] ||
    fail 'Beklenen Intel 51E9 ve ASUE1200 touchpad eslesmesi bulunamadi.'

mkdir -p "$cache"
lock="$cache/touchpad-install.lock"
mkdir "$lock" 2>/dev/null || fail 'Baska bir touchpad kurulumu calisiyor.'
work="$(mktemp -d "$cache/touchpad.XXXXXXXX")" || { rmdir "$lock"; exit 1; }
trap 'rm -rf -- "$work"; rmdir -- "$lock"' EXIT

if [[ ! -s "$cache/$artifact" ]]; then
    curl -fsSL --limit-rate 300k --max-time 45 \
        'https://nightly.link/VoodooI2C/VoodooI2C/actions/artifacts/15900740054.zip' -o "$work/$artifact"
    mv "$work/$artifact" "$cache/$artifact"
fi
if [[ ! -s "$cache/$opencore" ]]; then
    curl -fsSL --limit-rate 350k --max-time 90 \
        "https://github.com/acidanthera/OpenCorePkg/releases/download/1.0.8/$opencore" -o "$work/$opencore"
    mv "$work/$opencore" "$cache/$opencore"
fi
(
    cd "$cache"
    printf '%s  %s\n' '0ac0eef452b815c650ec364d331d04d5f33d686330b506f6afea886a8b38dfaa' "$artifact" \
        '2011e8b7216ecb2645d97ea710df965947edd406846e92050b9bc4190be6d27b' "$opencore" |
        shasum -a 256 -c -
)
unzip -p "$cache/$artifact" Release/VoodooI2C-2.9.1-RELEASE.zip > "$work/release.zip"
ditto -x -k "$work/release.zip" "$work/release"
unzip -jq "$cache/$opencore" Utilities/ocvalidate/ocvalidate -d "$work"
chmod u+x "$work/ocvalidate"

core="$work/release/VoodooI2C.kext"
payload="$core/Contents/Info.plist"
matches="$(plutil -extract IOKitPersonalities.VoodooI2CPCIAlderLakeController.IOPCIMatch raw -o - "$payload")"
[[ "$matches" == *'0x51e88086&0xFFFCFFFF'* ]] ||
    fail 'VoodooI2C PCI tablosu Intel 51E9 denetleyicisini eslestirmiyor.'

initial_hash="$(shasum -a 256 "$config" | awk '{print $1}')"
candidate="$work/config.plist"
cp -p "$config" "$candidate"
count="$(plutil -extract Kernel.Add raw -o - "$candidate")"
updated=0
for ((index=0; index<count; index++)); do
    node="Kernel.Add.$index"
    bundle="$(plutil -extract "$node.BundlePath" raw -o - "$candidate")"
    case "$bundle" in
        VoodooI2C.kext|VoodooI2C.kext/Contents/PlugIns/VoodooGPIO.kext|VoodooI2C.kext/Contents/PlugIns/VoodooI2CServices.kext|VoodooI2C.kext/Contents/PlugIns/VoodooInput.kext)
            replacement="VoodooI2C-ASUS.kext${bundle#VoodooI2C.kext}" ;;
        VoodooI2CHID.kext) replacement=VoodooI2CHID-ASUS.kext ;;
        *VoodooInput.kext)
            [[ "$(plutil -extract "$node.Enabled" raw -o - "$candidate")" == false ]] ||
                fail 'Baska bir VoodooInput kopyasi etkin.'
            continue ;;
        *) continue ;;
    esac
    plutil -replace "$node.BundlePath" -string "$replacement" "$candidate"
    plutil -replace "$node.Enabled" -bool true "$candidate"
    updated=$((updated+1))
done
(( updated == 5 )) || fail 'Beklenen bes VoodooI2C surucu kaydi bulunamadi.'
"$work/ocvalidate" "$candidate"

for bundle in VoodooI2C VoodooI2CHID; do
    source="$work/release/$bundle.kext"
    target="$oc/Kexts/$bundle-ASUS.kext"
    if [[ ! -e "$target" ]]; then
        ditto --norsrc --noextattr "$source" "$target"
    fi
    diff -qr "$source" "$target" || fail "Kopyalanan $bundle paketi eslesmiyor."
done

stamp="$(date +%Y%m%d-%H%M%S)"
backup="$oc/config.pre-ASUE1200-$stamp.plist"
pending="$oc/config.ASUE1200-$stamp.pending"
[[ "$(shasum -a 256 "$config" | awk '{print $1}')" == "$initial_hash" ]] ||
    fail 'Kaynak EFI kurulum sirasinda degisti.'
cp -p "$config" "$backup"
cp -p "$candidate" "$pending"
cmp -s "$candidate" "$pending" || fail 'Aday EFI kopyasi dogrulanamadi.'
[[ "$(shasum -a 256 "$config" | awk '{print $1}')" == "$initial_hash" ]] ||
    fail 'Kaynak EFI kurulum sirasinda degisti.'
mv -f "$pending" "$config"
printf 'Touchpad suruculeri bir sonraki Tahoe acilisina hazir. Yedek: %s\n' "$backup"
