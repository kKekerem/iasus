#pragma once

#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOService.h>
#include <IOKit/acpi/IOACPIPlatformDevice.h>
#include <IOKit/pci/IOPCIDevice.h>
#include <libkern/c++/OSData.h>
#include <libkern/libkern.h>
#include <pexpert/pexpert.h>

namespace ASUSPackagePower {
constexpr UInt32 WattField = 0x7FFF;
constexpr UInt32 Enabled = 1U << 15;
constexpr UInt32 Locked = 1U << 31;
constexpr UInt32 MaxSustainedWatts = 28;
constexpr UInt32 MaxTurboWatts = 64;
constexpr UInt64 MCHBARAddress = 0x3FFFFFE0000ULL;
constexpr UInt32 ThermalStopC = 85;
constexpr UInt32 ThermalResumeC = 75;
constexpr UInt32 TurboEnableC = 70;
constexpr UInt32 TurboDisableC = 78;

struct Limits {
    UInt32 longLimit;
    UInt32 shortLimit;
};

inline bool sameLimits(Limits a, Limits b) {
    return a.longLimit == b.longLimit && a.shortLimit == b.shortLimit;
}

inline UInt32 nativeTurboUnits(UInt32 msrShort, UInt32 msrUnitsPerWatt, UInt32 mmioUnitsPerWatt) {
    if (!(msrShort & Enabled) || !msrUnitsPerWatt || msrUnitsPerWatt > 1024 ||
        !mmioUnitsPerWatt || mmioUnitsPerWatt > 1024) return 0;
    const UInt32 nativeUnits = (msrShort & WattField) * mmioUnitsPerWatt / msrUnitsPerWatt;
    const UInt32 ceiling = MaxTurboWatts * mmioUnitsPerWatt;
    return nativeUnits < ceiling ? nativeUnits : ceiling;
}

inline Limits raiseLimits(Limits old, UInt32 unitsPerWatt, UInt32 watts,
                          UInt32 maximumUnits = 0, UInt32 turboUnits = 0) {
    if (!unitsPerWatt || unitsPerWatt > 1024 || !watts || watts > MaxSustainedWatts ||
        (old.shortLimit & Locked)) return old;

    const UInt32 longUnits = old.longLimit & WattField;
    const UInt32 shortUnits = old.shortLimit & WattField;
    UInt32 target = watts * unitsPerWatt;
    if (maximumUnits && maximumUnits < target) target = maximumUnits;
    UInt32 turboCeiling = MaxTurboWatts * unitsPerWatt;
    if (turboCeiling > WattField) turboCeiling = WattField;
    if (maximumUnits && maximumUnits < turboCeiling) turboCeiling = maximumUnits;
    if (turboUnits > turboCeiling) turboUnits = turboCeiling;
    const UInt32 shortTarget = turboUnits > target ? turboUnits : target;
    if (((old.longLimit & Enabled) && !longUnits) || ((old.shortLimit & Enabled) && !shortUnits)) return old;

    Limits next = old;
    if ((old.longLimit & Enabled) && !(old.longLimit & Locked) && longUnits < target)
        next.longLimit = (old.longLimit & ~WattField) | target;
    if ((old.shortLimit & Enabled) && shortUnits < shortTarget)
        next.shortLimit = (old.shortLimit & ~WattField) | shortTarget;
    return next;
}

inline Limits restoreOwnedLimits(Limits live, Limits original, Limits applied) {
    if (live.shortLimit & Locked) return live;
    Limits restored = live;
    if (!(live.longLimit & Locked) && live.longLimit == applied.longLimit)
        restored.longLimit = original.longLimit;
    if (live.shortLimit == applied.shortLimit &&
        (restored.longLimit == original.longLimit ||
         (restored.longLimit & WattField) <= (original.shortLimit & WattField)))
        restored.shortLimit = original.shortLimit;
    return restored;
}

class Control {
public:
    void start(const OSData *dsdt);
    void update(IOService *owner, IOACPIPlatformDevice *device, bool permitted);
    void stop();

private:
    bool mapRegisters(IOACPIPlatformDevice *device);
    bool attachMapping(IOMemoryMap *candidate, UInt32 pageOffset, const char *source);
    bool temperature(UInt32 &celsius);
    Limits read() const;
    void write(Limits next);
    void restore();

    UInt32 targetWatts {};
    UInt32 unitsPerWatt {};
    UInt32 maximumUnits {};
    IOMemoryMap *mapping {};
    volatile UInt64 *registers {};
    const char *registerSource {};
    Limits original {}, applied {};
    bool ownsLimits {};
    bool attempted {};
    bool coolingAfterLimit {};
    bool turboAllowed {};
};
}
