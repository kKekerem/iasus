#!/bin/bash
set -u
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
export LC_ALL=C
umask 077

if [[ "$(uname -s)" != Darwin ]]; then
    printf 'Run this on the Tahoe desktop.\n' >&2
    exit 1
fi

launch_app() {
    /usr/bin/osascript -l JavaScript - "$1" <<'JXA'
ObjC.import('AppKit');
ObjC.import('Foundation');

function run(args) {
    const bundle = args[0];
    const app = Application.currentApplication();
    app.includeStandardAdditions = true;
    const running = () => $.NSRunningApplication.runningApplicationsWithBundleIdentifier(bundle);
    if (Number(running().count) > 0) {
        return bundle + ' was already running. No launch was measured.';
    }
    const uptime = () => Number($.NSProcessInfo.processInfo.systemUptime);
    const start = uptime();
    app.doShellScript('/usr/bin/open -g -j -b ' + bundle);
    while (uptime() - start < 20) {
        const processes = running();
        if (Number(processes.count) > 0 && processes.firstObject.isFinishedLaunching) {
            return bundle + ': ' + Math.round((uptime() - start) * 1000) + ' ms to finishedLaunching';
        }
        $.NSRunLoop.currentRunLoop.runUntilDate($.NSDate.dateWithTimeIntervalSinceNow(0.025));
    }
    throw new Error(bundle + ' did not finish launching within 20 seconds.');
}
JXA
}

case "${1:-}" in
    ''|--graphics|--thermal)
        [[ $# -le 1 ]] || { printf 'Usage: %s [--graphics | --thermal | --launch BUNDLE_ID]\n' "$0" >&2; exit 1; } ;;
    --launch)
        [[ $# -eq 2 && "${2:-}" =~ ^[A-Za-z0-9]+(\.[A-Za-z0-9_-]+)+$ ]] ||
            { printf 'Usage: %s --launch BUNDLE_ID\n' "$0" >&2; exit 1; }
        launch_app "$2"
        exit $? ;;
    *) printf 'Usage: %s [--graphics | --thermal | --launch BUNDLE_ID]\n' "$0" >&2; exit 1 ;;
esac
graphics_only=false
[[ "${1:-}" != --graphics ]] || graphics_only=true

report_dir="$(cd -- "$(dirname -- "$0")" && pwd -P)" || exit 1
report_name="ASUS-Tahoe-$(date +%Y%m%d-%H%M%S).txt"
report="$report_dir/$report_name"
if ! (set -o noclobber; : > "$report") 2>/dev/null; then
    report="$HOME/Desktop/$report_name"
    (set -o noclobber; : > "$report") || exit 1
fi

if [[ "${1:-}" == --thermal ]]; then
    printf 'Simülatör ve sıcaklık ölçümü başlıyor. Rapor %s\n' "$report"
    {
        printf '=== Simulator load and thermal limits ===\n'
        date
        sw_vers
        pmset -g batt
        pmset -g therm
        sysctl hw.activecpu vm.swapusage
        top -l 6 -s 1 -o cpu -n 12 -stats pid,command,cpu,mem
        date
        pmset -g therm

        printf '\n=== Sensor drivers and firmware devices ===\n'
        kmutil showloaded 2>/dev/null | grep -Ei 'VirtualSMC|SMCProcessor|SMCSuperIO|AsusSMC|AsusFanControl'
        ioreg -p IOACPIPlane -w0 | grep -Ei 'ATKD|PNP0C14|ATK0100|ASUSWMI|EmbeddedControl|FAN[0-9A-Z]*[@ <]'

        printf '\n=== Temperature and fan RPM if exposed by SMC ===\n'
        if ! sudo -n powermetrics --samplers smc -i 1000 -n 3; then
            printf 'SMC measurements unavailable without a supported sampler and administrator access. Missing RPM data does not indicate zero RPM.\n'
        fi
    } >> "$report" 2>&1
    printf 'Rapor tamamlandı. %s\n' "$report"
    [[ ! -t 0 ]] || open -R "$report"
    exit 0
fi

scratch="$(mktemp -d "${TMPDIR:-/tmp}/asus-tahoe-trace.XXXXXXXX")" || exit 1
trap 'rm -rf -- "$scratch"' EXIT

driver_counters() {
    date '+%H:%M:%S'
    ioreg -r -c IOAccelerator -d 1 -l -w0 |
        perl -ne 'while (/"([^"]*(?:Utilization|[Bb]ufferFlipCount|[Bb]ufferSwapCount|[Vv][Bb]lank|[Ff]ence|inUseVidMemoryBytes|Core Clock|GPU Frequency)[^"]*)"\s*=\s*([0-9]+)/g) { print "$1=$2\n" }'
    ioreg -lw0 | grep -E '"(N97FBIRQ|WEXDisplay13Flip|WEXDisplay13VBL|WEXDisplay13Scanout|N97GTReadout)[^"]*"'
}

sample_desktop() {
    local ws_pid sampler=''
    local symbols='renderPass|MTLDriver|dladdr|findClosestSymbol|IOSurface|IOAccelerator|IOFramebuffer|PresentDrawable|WaitForStamp|VBlank'
    printf '\n=== %s ===\n' "$1"
    driver_counters
    ws_pid="$(pgrep -x WindowServer | head -n 1)"
    if [[ "$2" == drag && -n "$ws_pid" ]]; then
        sample "$ws_pid" 5 10 -file "$scratch/WindowServer.txt" > "$scratch/sample.log" 2>&1 &
        sampler=$!
    fi
    top -l 6 -s 1 -stats pid,command,cpu,mem,state |
        awk '/^Processes:/ { interval++ }
             interval > 1 && /^CPU usage:|^Disks:|^PhysMem:|WindowServer|kernel_task|mds|mdworker|softwareupdated|photoanalysisd/'
    driver_counters
    if [[ -n "$sampler" ]]; then
        printf '\n=== WindowServer rendering stacks ===\n'
        if wait "$sampler"; then
            grep -Ei "$symbols" "$scratch/WindowServer.txt" | head -n 60
        else
            cat "$scratch/sample.log"
        fi
    fi
}

printf 'ASUS Tahoe tanisi hazirlaniyor. Rapor %s\n' "$report"
{
    printf '=== System and power ===\n'
    date
    sw_vers
    sysctl kern.boottime hw.memsize hw.physicalcpu hw.logicalcpu machdep.xcpm.mode
    pmset -g
    pmset -g therm
    mdutil -s /

    printf '\n=== Primary storage ===\n'
    diskutil info /System/Volumes/Data |
        grep -Ei 'Device (Identifier|Location)|Protocol|Solid State|Volume Free Space|Container Free Space|File System'
    system_profiler SPNVMeDataType |
        grep -viE 'serial[[:space:]]*number|uuid'
    df -Pk /System/Volumes/Data /private/var/tmp
    ioreg -r -c IONVMeController -d 1 -l -w0 |
        grep -Ei 'class IONVMeController|"apst"|"IOPowerManagement"|PCI.*Link|NVMePMProxy'
    iostat -d -w 1 -c 3

    printf '\n=== Displays and drivers ===\n'
    system_profiler SPDisplaysDataType | grep -viE 'serial[[:space:]]*number|uuid'
    printf 'Tinted Liquid Glass: %s\n' "$(defaults read NSGlobalDomain NSGlassDiffusionSetting 2>/dev/null || printf 'default')"
    for setting in reduceMotion reduceTransparency; do
        printf '%s: %s\n' "$setting" "$(defaults read com.apple.universalaccess "$setting" 2>/dev/null || printf 'default')"
    done
    kmutil showloaded 2>&1 |
        grep -Ei 'WhateverXe|AppleIntelTGL|NVMeFix|AppleALC|SimpleHDA|X86PlatformPlugin|CpuTopologyRebuild|VoodooI2C|VoodooGPIO|VoodooInput'
    for receipt in org.b00t0x.WhateverXe.Common org.b00t0x.WhateverXe.Tahoe; do
        pkgutil --pkg-info "$receipt" 2>/dev/null
    done
    ioreg -lw0 | awk '
        /"IOFBCurrentPixelCount" = / { total = $NF; print }
        /"IOFBCurrentPixelClock" = / {
            print
            if (total > 0) printf "Panel timing: %.3f Hz\n", $NF / total
        }
        /"(WhateverXeFirmwarePanel|N97NativeBootSource|WEXDisplay13BootReady|N97NativeStartAllowed)"/ { print }
    '

    printf '\n=== Touchpad attachment ===\n'
    ioreg -p IOService -w0 |
        grep -E 'I2C1@15,1|ETPD@|VoodooI2C.*(Controller|Nub|HID)|VoodooInput|Multitouch'

    printf '\n=== Audio ===\n'
    system_profiler SPAudioDataType | grep -viE 'serial[[:space:]]*number|uuid'
    for controller in HDEF HDAS; do
        ioreg -r -n "$controller" -d 1 -l -w0 |
            grep -Ei 'HDEF@|HDAS@|"vendor-id"|"device-id"|"subsystem-id"|"layout-id"'
    done
    ioreg -r -c IOHDACodecDevice -d 1 -l -w0 |
        grep -Ei 'CodecVendorID|CodecRevisionID|CodecAddress|CodecFunctionGroup'
} >> "$report" 2>&1

printf 'Bos masaustu olculuyor. Bir kac saniye bekle.\n'
sample_desktop "Desktop at rest" idle >> "$report" 2>&1

if [[ -t 0 ]]; then
    printf 'Hazir olunca Enter tusuna bas ve bir pencereyi 6 saniye saga sola surukle.\n'
    if IFS= read -r; then
        sample_desktop "Window dragging" drag >> "$report" 2>&1
    fi
fi

benchmark_disk() {
    local data_dev temp_dev free_kib status
    printf '\n=== Sequential storage benchmark ===\n'
    data_dev="$(stat -f '%d' /System/Volumes/Data 2>/dev/null)"
    temp_dev="$(stat -f '%d' /private/var/tmp 2>/dev/null)"
    free_kib="$(df -Pk /private/var/tmp | awk 'NR == 2 { print $4 }')"
    if [[ -z "$data_dev" || "$data_dev" != "$temp_dev" ]]; then
        printf 'Skipped: temporary directory is on a different filesystem.\n'
    elif [[ ! "$free_kib" =~ ^[0-9]+$ ]] || (( free_kib < 1048576 )); then
        printf 'Skipped: less than 1 GiB free, or free space is unknown.\n'
    else
        /usr/bin/perl <<'PERL'
use strict;
use warnings;
use File::Temp qw(tempfile);
use IO::Handle;
use Time::HiRes qw(clock_gettime CLOCK_MONOTONIC);

use constant F_NOCACHE_DARWIN => 48;
use constant MIB => 1024 * 1024;
use constant TEST_MIB => 128;

local $SIG{INT} = local $SIG{TERM} = sub { die "Benchmark interrupted\n" };
my ($file, $path) = tempfile('asus-disk-test-XXXXXXXX', DIR => '/private/var/tmp', UNLINK => 1);
fcntl($file, F_NOCACHE_DARWIN, 1) or die "Uncached I/O unavailable: $!\n";
open my $random, '<:raw', '/dev/urandom' or die "Cannot open random source: $!\n";
my $data = '';
while (length($data) < MIB) {
    my $got = sysread($random, $data, MIB - length($data), length($data));
    defined $got && $got > 0 or die "Cannot generate test data: $!\n";
}
close $random;

print "Target: macOS Data volume; test size: ", TEST_MIB, " MiB; F_NOCACHE active\n";
my $start = clock_gettime(CLOCK_MONOTONIC);
for (1 .. TEST_MIB) {
    my $offset = 0;
    while ($offset < MIB) {
        my $written = syswrite($file, $data, MIB - $offset, $offset);
        defined $written && $written > 0 or die "Test write failed: $!\n";
        $offset += $written;
    }
}
$file->sync() or die "Filesystem sync failed: $!\n";
my $seconds = clock_gettime(CLOCK_MONOTONIC) - $start;
printf "Write including fsync: %.1f MiB/s (%.2f s)\n", TEST_MIB / $seconds, $seconds;

defined sysseek($file, 0, 0) or die "Cannot rewind test file: $!\n";
my $read = 0;
$start = clock_gettime(CLOCK_MONOTONIC);
while ($read < TEST_MIB * MIB) {
    my $got = sysread($file, my $buffer, MIB);
    defined $got && $got > 0 or die "Test read was incomplete: $!\n";
    $read += $got;
}
$seconds = clock_gettime(CLOCK_MONOTONIC) - $start;
printf "Read: %.1f MiB/s (%.2f s)\n", TEST_MIB / $seconds, $seconds;
close $file or die "Cannot close test file: $!\n";
unlink $path or die "Cannot clean up test file: $!\n";
PERL
        status=$?
        if (( status != 0 )); then
            printf 'Benchmark incomplete (exit %s).\n' "$status"
        fi
    fi
}

if [[ "$graphics_only" == false ]]; then
    printf 'Dahili macOS biriminde 128 MiB yazma ve okuma testi basliyor.\n'
    benchmark_disk >> "$report" 2>&1
fi

{
    printf '\n=== Recent storage and GPU events ===\n'
    log show --last 15m --style compact --predicate '
        (process == "kernel" AND (eventMessage CONTAINS[c] "IONVMe" OR
        eventMessage CONTAINS[c] "IGFB" OR eventMessage CONTAINS[c] "GPURestart" OR
        eventMessage CONTAINS[c] "waitForStamp" OR
        eventMessage CONTAINS[c] "VoodooI2C")) OR
        (process == "WindowServer" AND (eventMessage CONTAINS[c] "watchdog" OR
        eventMessage CONTAINS[c] "stuck"))' | tail -n 80
    printf '\n=== COMPLETE ===\n'
} >> "$report" 2>&1

printf 'Rapor tamamlandi. %s\n' "$report"
open -R "$report"
