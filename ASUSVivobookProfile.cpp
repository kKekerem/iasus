#include <IOKit/IORegistryEntry.h>
#include <IOKit/IOService.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/acpi/IOACPIPlatformDevice.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/libkern.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>

#include "ASUSPackagePower.hpp"

class ASUSVivobookProfile : public IOService {
    OSDeclareDefaultStructors(ASUSVivobookProfile)
public:
    IOService *probe(IOService *provider, SInt32 *score) override;
    bool start(IOService *provider) override;
    void stop(IOService *provider) override;

private:
    static void pollSensors(OSObject *owner, IOTimerEventSource *sender);
    void readSensors(IOACPIPlatformDevice *device);
    void requestProfile(IOACPIPlatformDevice *device, UInt32 mode);

    IOWorkLoop *sensorLoop {};
    IOTimerEventSource *sensorTimer {};
    IOACPIPlatformDevice *adapter {};
    unsigned arity {};
    unsigned sensorSamples {};
    int requested {-1};
    bool supported {};
    bool acPower {};
    ASUSPackagePower::Control packagePower;
};

OSDefineMetaClassAndStructors(ASUSVivobookProfile, IOService)

namespace {
constexpr UInt32 Query = 0x53545344; // DSTS
constexpr UInt32 Set = 0x53564544;   // DEVS
constexpr UInt32 Profile = 0x00110019;
constexpr UInt32 CPUFan = 0x00110013;
constexpr UInt32 Present = 0x00010000;
constexpr UInt32 SensorIntervalMS = 2000;

unsigned wmiArity(const OSData *table) {
    if (!table || table->getLength() < 36) return 0;
    const auto *bytes = static_cast<const UInt8 *>(table->getBytesNoCopy());
    const size_t length = table->getLength();
    if (memcmp(bytes, "DSDT", 4) || memcmp(bytes + 16, "Notebook", 8)) return 0;

    unsigned found = 0;
    for (size_t i = 36; i + 7 < length; ++i) {
        if (bytes[i] != 0x14) continue; // MethodOp
        const unsigned follow = bytes[i + 1] >> 6;
        const size_t name = i + 2 + follow;
        if (name + 5 > length || memcmp(bytes + name, "WMNB", 4)) continue;

        UInt32 span = bytes[i + 1] & (follow ? 0x0f : 0x3f);
        for (unsigned j = 0; j < follow; ++j)
            span |= static_cast<UInt32>(bytes[i + 2 + j]) << (4 + 8 * j);
        if (span < follow + 6 || span > length - i - 1 || found) return 0;
        found = bytes[name + 4] & 7;
    }
    return found == 2 || found == 3 ? found : 0;
}

bool callWMI(IOACPIPlatformDevice *device, unsigned arity, UInt32 method, UInt32 id,
             UInt32 value, UInt32 &result) {
    UInt32 buffer[6] {};
    if (arity == 2) {
        buffer[0] = method;
        buffer[1] = id;
        buffer[2] = value;
    } else {
        buffer[0] = id;
        buffer[1] = value;
    }
    OSObject *args[3] {OSNumber::withNumber(static_cast<UInt64>(0), 32), nullptr, nullptr};
    auto *data = OSData::withBytes(buffer, sizeof(buffer));
    if (arity == 3) {
        args[1] = OSNumber::withNumber(method, 32);
        args[2] = data;
    } else {
        args[1] = data;
    }
    const bool ready = args[0] && args[1] && data;
    const auto status = ready ? device->evaluateInteger("WMNB", &result, args, arity) :
                                kIOReturnNoMemory;
    for (auto *arg : args) if (arg) arg->release();
    return status == kIOReturnSuccess && result != 0xFFFFFFFE && result != 0xFFFFFFFF;
}

IOACPIPlatformDevice *findAdapter() {
    const auto *plane = IORegistryEntry::getPlane("IOACPIPlane");
    if (!plane) return nullptr;
    auto *entries = IORegistryIterator::iterateOver(plane, kIORegistryIterateRecursively);
    if (!entries) return nullptr;
    IOACPIPlatformDevice *adapter = nullptr;
    while (auto *entry = entries->getNextObject()) {
        if (strcmp(entry->getName(plane), "AC0")) continue;
        auto *device = OSDynamicCast(IOACPIPlatformDevice, entry);
        auto *hid = OSDynamicCast(OSData, entry->getProperty("name"));
        if (!device || !hid || hid->getLength() < 8 ||
            memcmp(hid->getBytesNoCopy(), "ACPI0003", 8)) continue;
        adapter = device;
        adapter->retain();
        break;
    }
    entries->release();
    return adapter;
}
}

namespace ASUSPackagePower {
namespace {
constexpr UInt16 AlderLakeThermalDevice = 0x461D;
constexpr UInt32 PowerInfoOffset = 0x5930;
constexpr UInt32 PowerUnitOffset = 0x5938;
constexpr UInt32 PowerLimitOffset = 0x59A0;
constexpr UInt32 HostPageOffset = 0x5000;
constexpr UInt32 PackagePowerLimitMsr = 0x610;
constexpr UInt32 PowerUnitMsr = 0x606;

struct CpuId { UInt32 eax, ebx, ecx, edx; };

CpuId cpuId(UInt32 leaf) {
    CpuId info;
    asm volatile("cpuid" : "=a"(info.eax), "=b"(info.ebx), "=c"(info.ecx), "=d"(info.edx)
                 : "0"(leaf), "2"(0));
    return info;
}

UInt64 readMsr(UInt32 reg) {
    UInt32 lower, upper;
    asm volatile("rdmsr" : "=a"(lower), "=d"(upper) : "c"(reg));
    return (static_cast<UInt64>(upper) << 32) | lower;
}

bool targetCpu() {
    const auto vendor = cpuId(0);
    const auto model = cpuId(1);
    if (vendor.ebx != 0x756E6547 || vendor.edx != 0x49656E69 || vendor.ecx != 0x6C65746E ||
        (model.eax & 0x0FFF0FF0U) != 0x000906A0U || (model.ecx & (1U << 31)) ||
        !(model.edx & (1U << 5)) || !(cpuId(6).eax & (1U << 6))) return false;

    if (cpuId(0x80000000).eax < 0x80000004) return false;
    char brand[49] {};
    for (UInt32 i = 0; i < 3; ++i) {
        const auto part = cpuId(0x80000002U + i);
        memcpy(brand + i * 16, &part, 16);
    }
    constexpr char sku[] = "i5-1240P";
    for (size_t i = 0; i + sizeof(sku) <= sizeof(brand); ++i) {
        if (!memcmp(brand + i, sku, sizeof(sku) - 1)) return true;
    }
    return false;
}

IOMemoryMap *mapPage(IOPhysicalAddress64 base, bool writable) {
    auto *descriptor = IOMemoryDescriptor::withPhysicalAddress(
        base, 4096, writable ? kIODirectionInOut : kIODirectionIn);
    if (!descriptor) return nullptr;
    auto *result = descriptor->createMappingInTask(kernel_task, 0,
        kIOMapAnywhere | kIOMapInhibitCache | (writable ? 0 : kIOMapReadOnly));
    descriptor->release();
    return result;
}

IOMemoryMap *mapThermalBar() {
    auto *devices = IOService::getMatchingServices(IOService::serviceMatching("IOPCIDevice"));
    if (!devices) return nullptr;
    IOMemoryMap *result = nullptr;
    while (auto *entry = devices->getNextObject()) {
        auto *pci = OSDynamicCast(IOPCIDevice, entry);
        if (!pci || pci->getBusNumber() || pci->getDeviceNumber() != 4 || pci->getFunctionNumber() ||
            pci->configRead16(0) != 0x8086 || pci->configRead16(2) != AlderLakeThermalDevice ||
            !(pci->configRead16(4) & 2)) continue;
        result = pci->mapDeviceMemoryWithRegister(0x10, kIOMapInhibitCache);
        break;
    }
    devices->release();
    return result;
}

UInt64 pciMchbar() {
    auto *devices = IOService::getMatchingServices(IOService::serviceMatching("IOPCIDevice"));
    if (!devices) return 0;
    UInt64 result = 0;
    while (auto *entry = devices->getNextObject()) {
        auto *pci = OSDynamicCast(IOPCIDevice, entry);
        if (!pci || pci->getBusNumber() || pci->getDeviceNumber() || pci->getFunctionNumber() ||
            pci->configRead16(0) != 0x8086 || (pci->configRead32(8) >> 8) != 0x060000) continue;
        result = (static_cast<UInt64>(pci->configRead32(0x4C)) << 32) | pci->configRead32(0x48);
        break;
    }
    devices->release();
    return result;
}

UInt64 ecamMchbar(IOACPIPlatformDevice *device) {
    const auto *mcfg = device->getACPITableData("MCFG");
    if (!mcfg || mcfg->getLength() < 60 || mcfg->getLength() > 4096) return 0;
    const auto *data = static_cast<const UInt8 *>(mcfg->getBytesNoCopy());
    UInt32 length = 0;
    memcpy(&length, data + 4, sizeof(length));
    if (memcmp(data, "MCFG", 4) || length != mcfg->getLength() || (length - 44) % 16) return 0;

    UInt8 checksum = 0;
    for (UInt32 i = 0; i < length; ++i) checksum += data[i];
    if (checksum) return 0;

    for (UInt32 offset = 44; offset < length; offset += 16) {
        const auto *record = data + offset;
        if (record[8] || record[9] || record[10]) continue; // segment zero, bus zero
        UInt64 base = 0;
        memcpy(&base, record, sizeof(base));
        if (!base || (base & 0xFFFFFULL) || base >= (1ULL << 42)) continue;
        auto *page = mapPage(base, false);
        if (!page) continue;
        const auto *pci = reinterpret_cast<const volatile UInt32 *>(page->getVirtualAddress());
        UInt64 result = 0;
        if (pci && (pci[0] & 0xFFFF) == 0x8086 && (pci[2] >> 8) == 0x060000)
            result = (static_cast<UInt64>(pci[0x4C / 4]) << 32) | pci[0x48 / 4];
        page->release();
        if (result) return result;
    }
    return 0;
}
}

void Control::start(const OSData *dsdt) {
    UInt32 requestedWatts = 0;
    if (!PE_parse_boot_argn("asus-pl1", &requestedWatts, sizeof(requestedWatts)) ||
        requestedWatts < 25 || requestedWatts > MaxSustainedWatts || !targetCpu() || !dsdt ||
        dsdt->getLength() != 447839) return;
    const auto *table = static_cast<const UInt8 *>(dsdt->getBytesNoCopy());
    if (memcmp(table, "DSDT", 4) || memcmp(table + 16, "Notebook", 8)) return;
    targetWatts = requestedWatts;
}

bool Control::mapRegisters(IOACPIPlatformDevice *device) {
    if (attachMapping(mapThermalBar(), 0, "Intel processor thermal PCI BAR0")) return true;
    auto bar = pciMchbar();
    if (!bar) bar = ecamMchbar(device);
    const UInt64 base = bar & MCHBARAddress;
    if (!(bar & 1) || !base) return false;
    return attachMapping(mapPage(base + HostPageOffset, true), HostPageOffset, "Host MCHBAR");
}

bool Control::attachMapping(IOMemoryMap *candidate, UInt32 pageOffset, const char *source) {
    if (!candidate) return false;
    const auto address = candidate->getVirtualAddress();
    if (!address || (address & 7) ||
        candidate->getLength() < PowerLimitOffset - pageOffset + sizeof(UInt64)) {
        candidate->release();
        return false;
    }
    // Each MMIO interface publishes its own power unit at 0x5938.
    const UInt32 rawUnit = *reinterpret_cast<const volatile UInt32 *>(address + PowerUnitOffset - pageOffset);
    auto *limitRegister = reinterpret_cast<volatile UInt64 *>(address + PowerLimitOffset - pageOffset);
    if (!rawUnit || (rawUnit & 0xF) > 10 || *limitRegister == ~0ULL) {
        candidate->release();
        return false;
    }
    const UInt64 powerInfo = *reinterpret_cast<const volatile UInt64 *>(address + PowerInfoOffset - pageOffset);
    mapping = candidate;
    unitsPerWatt = 1U << (rawUnit & 0xF);
    maximumUnits = powerInfo == ~0ULL ? 0 : (powerInfo >> 32) & WattField;
    registers = limitRegister;
    registerSource = source;
    return true;
}

bool Control::temperature(UInt32 &celsius) {
    const UInt32 limit = (readMsr(0x1A2) >> 16) & 0xFF;
    const UInt64 thermal = readMsr(0x1B1);
    const UInt32 delta = (thermal >> 16) & 0x7F;
    if (!(thermal & (1ULL << 31)) || limit < 80 || limit > 110 || delta > limit) return false;
    celsius = limit - delta;
    return !(thermal & ((1U << 0) | (1U << 2) | (1U << 4)));
}

Limits Control::read() const {
    const UInt64 value = *registers;
    return {static_cast<UInt32>(value), static_cast<UInt32>(value >> 32)};
}

void Control::write(Limits next) {
    *registers = (static_cast<UInt64>(next.shortLimit) << 32) | next.longLimit;
}

void Control::restore() {
    if (!ownsLimits) return;
    const auto live = read();
    const auto restored = restoreOwnedLimits(live, original, applied);
    if (!sameLimits(restored, live) && sameLimits(read(), live)) write(restored);
    ownsLimits = false;
}

void Control::update(IOService *owner, IOACPIPlatformDevice *device, bool permitted) {
    if (!targetWatts) return;
    owner->setProperty("ASUSVivobookPackageTargetWatts", targetWatts, 32);
    if (!registers && !mapRegisters(device)) {
        owner->setProperty("ASUSVivobookPackageControl", "MMIO unavailable");
        return;
    }
    owner->setProperty("ASUSVivobookPackageLimitSource", registerSource);
    owner->setProperty("ASUSVivobookPackageUnitsPerWatt", unitsPerWatt, 32);
    owner->setProperty("ASUSVivobookPackageMaximumMilliwatts", maximumUnits * 1000U / unitsPerWatt, 32);
    const UInt32 msrUnits = 1U << (readMsr(PowerUnitMsr) & 0xF);
    const UInt64 msrLimits = readMsr(PackagePowerLimitMsr);
    const auto msrShort = static_cast<UInt32>(msrLimits >> 32);
    owner->setProperty("ASUSVivobookPackageMSRPL1Milliwatts", (msrLimits & WattField) * 1000U / msrUnits, 32);
    owner->setProperty("ASUSVivobookPackageMSRPL2Milliwatts", (msrShort & WattField) * 1000U / msrUnits, 32);

    auto live = read();
    if (live.longLimit == ~0U && live.shortLimit == ~0U) {
        owner->setProperty("ASUSVivobookPackageControl", "MMIO register not responding");
        return;
    }
    if (!permitted) {
        restore();
        attempted = false;
        coolingAfterLimit = false;
        turboAllowed = false;
        owner->setProperty("ASUSVivobookPackageControl", "Waiting for AC, Performance mode and fan");
    } else {
        UInt32 celsius = 0;
        const bool thermalOK = temperature(celsius) && celsius < ThermalStopC;
        owner->setProperty("ASUSVivobookPackageTemperatureC", celsius, 32);
        if (thermalOK && coolingAfterLimit && celsius <= ThermalResumeC) {
            coolingAfterLimit = false;
            if (sameLimits(live, original)) attempted = false;
            else owner->setProperty("ASUSVivobookPackageControl", "Firmware changed the limit during cooldown");
        }
        if (!thermalOK) {
            const bool restoredByPolicy = ownsLimits && sameLimits(live, applied);
            restore();
            turboAllowed = false;
            if (restoredByPolicy) coolingAfterLimit = sameLimits(read(), original);
            owner->setProperty("ASUSVivobookPackageControl", "Thermal guard");
        } else if (coolingAfterLimit) {
            owner->setProperty("ASUSVivobookPackageControl", "Waiting for cooldown");
        } else if (ownsLimits && !sameLimits(live, applied)) {
            restore();
            owner->setProperty("ASUSVivobookPackageControl", "Firmware changed the limit");
        } else if (ownsLimits || !attempted) {
            // Keep the firmware's timing and raise only the short power threshold.
            turboAllowed = turboAllowed ? celsius < TurboDisableC : celsius <= TurboEnableC;
            const UInt32 turboUnits = turboAllowed ? nativeTurboUnits(msrShort, msrUnits, unitsPerWatt) : 0;
            const auto baseline = ownsLimits ? original : live;
            const auto next = raiseLimits(baseline, unitsPerWatt, targetWatts, maximumUnits, turboUnits);
            if (!sameLimits(next, live) && sameLimits(read(), live)) {
                const bool hadOverride = ownsLimits;
                attempted = true;
                original = baseline;
                applied = next;
                ownsLimits = true;
                write(next);
                const auto actual = read();
                if (!sameLimits(actual, next)) {
                    // The device may retain one of the fields we already owned.
                    if (hadOverride && actual.longLimit == live.longLimit) applied.longLimit = live.longLimit;
                    if (hadOverride && actual.shortLimit == live.shortLimit) applied.shortLimit = live.shortLimit;
                    restore();
                    owner->setProperty("ASUSVivobookPackageControl", "Register rejected the request");
                } else {
                    owner->setProperty("ASUSVivobookPackageControl", "Target applied");
                }
            } else if (!ownsLimits) {
                owner->setProperty("ASUSVivobookPackageControl", "No adjustable lower package limit");
            }
        }
    }
    live = read();
    owner->setProperty("ASUSVivobookPackagePL1Milliwatts", (live.longLimit & WattField) * 1000U / unitsPerWatt, 32);
    owner->setProperty("ASUSVivobookPackagePL2Milliwatts", (live.shortLimit & WattField) * 1000U / unitsPerWatt, 32);
    owner->setProperty("ASUSVivobookPackagePL1Enabled", bool(live.longLimit & Enabled));
    owner->setProperty("ASUSVivobookPackagePL2Enabled", bool(live.shortLimit & Enabled));
    owner->setProperty("ASUSVivobookPackageLimitLocked", bool((live.longLimit | live.shortLimit) & Locked));
}

void Control::stop() {
    restore();
    if (mapping) mapping->release();
    mapping = nullptr;
    registers = nullptr;
}
}

IOService *ASUSVivobookProfile::probe(IOService *provider, SInt32 *score) {
    auto *device = OSDynamicCast(IOACPIPlatformDevice, provider);
    return device && !strcmp(device->getName(), "ATKD") &&
        device->validateObject("WMNB") == kIOReturnSuccess ?
        IOService::probe(provider, score) : nullptr;
}

bool ASUSVivobookProfile::start(IOService *provider) {
    if (!IOService::start(provider)) return false;
    auto *device = OSDynamicCast(IOACPIPlatformDevice, provider);
    if (!device) return false;

    const auto *dsdt = device->getACPITableData("DSDT");
    arity = wmiArity(dsdt);
    if (arity) packagePower.start(dsdt);
    setProperty("ASUSVivobookWMNBArity", arity, 32);
    UInt32 profileStatus = 0;
    supported = arity &&
        callWMI(device, arity, Query, Profile, 0, profileStatus) && (profileStatus & Present);
    setProperty("ASUSVivobookProfileSupported", supported);
    setProperty("ASUSVivobookProfileDSTS", profileStatus, 32);

    PE_parse_boot_argn("asus-aipt", &requested, sizeof(requested));
    adapter = findAdapter();
    if (supported && requested == 0) requestProfile(device, 0);
    readSensors(device);

    if (arity) {
        sensorLoop = IOWorkLoop::workLoop();
        if (sensorLoop) sensorTimer = IOTimerEventSource::timerEventSource(this, pollSensors);
        if (sensorTimer && sensorLoop->addEventSource(sensorTimer) != kIOReturnSuccess) {
            sensorTimer->release();
            sensorTimer = nullptr;
        }
        setProperty("ASUSVivobookLiveSensors", sensorTimer &&
                    sensorTimer->setTimeoutMS(SensorIntervalMS) == kIOReturnSuccess);
    }
    registerService();
    return true;
}

void ASUSVivobookProfile::stop(IOService *provider) {
    if (sensorTimer) {
        sensorTimer->disable();
        sensorTimer->cancelTimeout();
        sensorLoop->removeEventSource(sensorTimer);
        sensorTimer->release();
        sensorTimer = nullptr;
    }
    if (sensorLoop) {
        sensorLoop->release();
        sensorLoop = nullptr;
    }
    packagePower.stop();
    if (adapter) {
        adapter->release();
        adapter = nullptr;
    }
    IOService::stop(provider);
}

void ASUSVivobookProfile::requestProfile(IOACPIPlatformDevice *device, UInt32 mode) {
    UInt32 result = 0;
    const bool accepted = callWMI(device, arity, Set, Profile, mode, result) && result == 1;
    setProperty("ASUSVivobookProfileRequest", mode, 32);
    setProperty("ASUSVivobookProfileResult", result, 32);
    setProperty("ASUSVivobookProfileAccepted", accepted);
}

void ASUSVivobookProfile::readSensors(IOACPIPlatformDevice *device) {
    UInt32 state = 0;
    const bool validPower = adapter && adapter->evaluateInteger("_PSR", &state) == kIOReturnSuccess;
    setProperty("ASUSVivobookACValid", validPower);
    if (validPower) {
        const bool online = state == 1;
        if (online && !acPower && supported && requested == 2) requestProfile(device, 2);
        acPower = online;
        setProperty("ASUSVivobookAC", online);
    }

    UInt32 fan = 0;
    const bool validFan = arity && callWMI(device, arity, Query, CPUFan, 0, fan) && (fan & Present);
    if (validFan) setProperty("ASUSVivobookFanRPM", (fan & 0xFFFF) * 100U, 32);
    else removeProperty("ASUSVivobookFanRPM");
    setProperty("ASUSVivobookFanRPMValid", validFan);

    UInt32 status = 0;
    const bool validProfile = supported && callWMI(device, arity, Query, Profile, 0, status) && (status & Present);
    if (validProfile) setProperty("ASUSVivobookProfileDSTS", status, 32);
    // The host bridge may appear after the firmware service first starts.
    if (sensorSamples) packagePower.update(this, device,
        validPower && acPower && validProfile && (status & 0xFF) == 2 && validFan && (fan & 0xFFFF));
    setProperty("ASUSVivobookSensorSamples", ++sensorSamples, 32);
}

void ASUSVivobookProfile::pollSensors(OSObject *owner, IOTimerEventSource *sender) {
    auto *service = OSDynamicCast(ASUSVivobookProfile, owner);
    if (!service) return;
    auto *device = OSDynamicCast(IOACPIPlatformDevice, service->getProvider());
    if (!device) return;
    service->readSensors(device);
    if (sender->setTimeoutMS(SensorIntervalMS) != kIOReturnSuccess) {
        service->packagePower.stop();
        service->setProperty("ASUSVivobookLiveSensors", false);
    }
}

extern "C" {
extern kern_return_t _start(kmod_info_t *, void *);
extern kern_return_t _stop(kmod_info_t *, void *);
static kern_return_t profileStart(kmod_info_t *, void *) { return KERN_SUCCESS; }
static kern_return_t profileStop(kmod_info_t *, void *) { return KERN_SUCCESS; }
__attribute__((visibility("default")))
KMOD_EXPLICIT_DECL(org.local.ASUSVivobookProfile, "1.0.6", _start, _stop)
__attribute__((visibility("hidden"))) kmod_start_func_t *_realmain = profileStart;
__attribute__((visibility("hidden"))) kmod_stop_func_t *_antimain = profileStop;
__attribute__((visibility("hidden"))) int _kext_apple_cc = __APPLE_CC__;
}
