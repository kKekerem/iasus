#!/bin/bash
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export LC_ALL=C
umask 077

oc='/Volumes/TAHOE-REC/EFI/OC'
config="$oc/config.plist"
driver='SimpleHDA-Tahoe-v1.0.3-RELEASE.zip'
opencore='OpenCore-1.0.8-RELEASE.zip'
guid='7C436110-AB2A-4BBB-A880-FE41995C9F82'
boot_key="NVRAM.Add.$guid.boot-args"

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

[[ "$(uname -s)" == Darwin && "$(uname -m)" == x86_64 ]] ||
    fail 'Bu betik ASUS Tahoe masaustunde calisir.'
[[ "$(sw_vers -buildVersion)" == 25G342 ]] ||
    fail 'Bu paket Tahoe 26.7.3 (25G342) icin hazirlandi.'
[[ -w "$config" && -d "$oc/Kexts" ]] ||
    fail 'TAHOE-REC bolumundeki EFI yazilabilir durumda olmali.'
controller="$(ioreg -r -n HDAS -d 1 -l -w0)"
grep -Fq '"device-id" = <c8510000>' <<< "$controller" &&
    grep -Fq '"subsystem-id" = <3f150000>' <<< "$controller" ||
    fail 'Beklenen ASUS ses denetleyicisi bulunamadi.'

add_entries="$(plutil -extract Kernel.Add xml1 -o - "$config")"
grep -Fq 'Lilu.kext' <<< "$add_entries" || fail 'Mevcut EFI dosyasinda Lilu bulunamadi.'
if grep -Eq '<string>(AppleHDA|AppleALC|AppleALCU|VoodooHDA|SimpleHDA)\.kext</string>' <<< "$add_entries"; then
    fail 'EFI dosyasinda mevcut bir ses surucusu var. Bu betik ilk ses kurulumu icin.'
fi
[[ "$(plutil -extract Kernel.Quirks.DisableLinkeditJettison raw -o - "$config")" == true ]] ||
    fail 'Bu EFI dosyasinda DisableLinkeditJettison etkin olmali.'
if ! plutil -extract "NVRAM.Delete.$guid" xml1 -o - "$config" | grep -Fq '<string>boot-args</string>'; then
    fail 'EFI dosyasinda boot-args degiskeninin yenilenmesi yapilandirilmamis.'
fi

stamp="$(date +%Y%m%d-%H%M%S)"
backup="$oc/config.pre-SimpleHDA-$stamp.plist"
pending="$oc/config.SimpleHDA-$stamp.pending"
destination="$oc/Kexts/SimpleHDA.kext"
[[ ! -e "$backup" && ! -e "$pending" && ! -e "$destination" ]] ||
    fail 'Bekleyen veya mevcut bir ses kurulumu var.'
initial_hash="$(shasum -a 256 "$config" | awk '{print $1}')"
work="$(mktemp -d "${TMPDIR:-/tmp}/asus-simplehda.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT

fetch_asset() {
    local filename="$1" url="$2"
    if [[ -s "$HOME/.asus-tahoe-update/$filename" ]]; then
        cp "$HOME/.asus-tahoe-update/$filename" "$work/$filename"
    else
        curl -fsSL --limit-rate 350k --retry 2 --max-time 90 "$url" -o "$work/$filename"
    fi
}

fetch_asset "$driver" "https://github.com/laobamac/SimpleHDA/releases/download/v1.0.3/$driver" &
driver_job=$!
fetch_asset "$opencore" "https://github.com/acidanthera/OpenCorePkg/releases/download/1.0.8/$opencore" &
opencore_job=$!
wait "$driver_job"
wait "$opencore_job"
(
    cd "$work"
    printf '%s  %s\n' 'b7876d9dc18da056d9dd9467fc4a2efc6bc8b64daeccf6a023770096c0a8dc3e' "$driver" \
        '2011e8b7216ecb2645d97ea710df965947edd406846e92050b9bc4190be6d27b' "$opencore" |
        shasum -a 256 -c -
)
ditto -x -k "$work/$driver" "$work/payload"
unzip -jq "$work/$opencore" 'Utilities/ocvalidate/ocvalidate' -d "$work"
chmod u+x "$work/ocvalidate"
bundle="$(find "$work/payload" -name SimpleHDA.kext -type d -print)"
info="$bundle/Contents/Info.plist"
[[ "$(plutil -extract CFBundleIdentifier raw -o - "$info")" == cn.laobamac.SimpleHDA &&
   "$(plutil -extract CFBundleVersion raw -o - "$info")" == 1.0.3 ]] ||
    fail 'Surucu kimligi veya surumu eslesmiyor.'
executable="$(plutil -extract CFBundleExecutable raw -o - "$info")"
[[ "$executable" == SimpleHDA && -s "$bundle/Contents/MacOS/$executable" ]] ||
    fail 'SimpleHDA calistirilabilir dosyasi bulunamadi.'

candidate="$work/config.plist"
cp -p "$config" "$candidate"
entry='<dict><key>Arch</key><string>x86_64</string><key>BundlePath</key><string>SimpleHDA.kext</string><key>Comment</key><string>ASUS ALC256 generic HDA</string><key>Enabled</key><true/><key>ExecutablePath</key><string>Contents/MacOS/SimpleHDA</string><key>MaxKernel</key><string>25.6.99</string><key>MinKernel</key><string>25.6.0</string><key>PlistPath</key><string>Contents/Info.plist</string></dict>'
plutil -insert Kernel.Add -xml "$entry" -append "$candidate"
args="$(plutil -extract "$boot_key" raw -o - "$candidate")"
plutil -replace "$boot_key" -string "$args -shdavd" "$candidate"
"$work/ocvalidate" "$candidate"
[[ "$(shasum -a 256 "$config" | awk '{print $1}')" == "$initial_hash" ]] ||
    fail 'EFI kurulurken kaynak dosya degisti.'
cp -p "$config" "$backup"
cmp -s "$config" "$backup" || fail 'EFI yedegi dogrulanamadi.'
ditto --norsrc --noextattr "$bundle" "$destination"
cmp -s "$bundle/Contents/MacOS/$executable" "$destination/Contents/MacOS/$executable" ||
    fail 'Kopyalanan ses surucusu dogrulanamadi.'
cp -p "$candidate" "$pending"
cmp -s "$candidate" "$pending" || fail 'Aday EFI kopyasi dogrulanamadi.'
[[ "$(shasum -a 256 "$config" | awk '{print $1}')" == "$initial_hash" ]] ||
    fail 'EFI kurulurken kaynak dosya degisti.'
mv -f "$pending" "$config"
printf 'Ses surucusu bir sonraki Tahoe acilisina hazir. Yedek: %s\n' "$backup"
