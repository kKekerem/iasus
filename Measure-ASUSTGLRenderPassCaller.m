// xcrun clang -O2 -fobjc-arc -framework Foundation -framework Metal \
//     Measure-ASUSTGLRenderPassCaller.m -o measure-tgl-caller
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <mach-o/dyld.h>
#include <mach-o/getsect.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

#include "ASUSTGLRenderPassCaller.h"

static __attribute__((noinline)) bool symbolLookup(const void *address) {
    Dl_info image;
    return dladdr(address, &image) != 0 && TGLRenderPassIsDriverPath(image.dli_fname);
}

static __attribute__((noinline)) bool imageLookup(const void *address) {
    return TGLRenderPassIsDriverCaller(address);
}

static int (*candidatePathLookup)(const void *, Dl_info *);

static bool bindCandidate(const char *path) {
    void *library = dlopen(path, RTLD_NOW | RTLD_LOCAL | RTLD_FIRST);
    if (library == NULL) {
        fprintf(stderr, "Could not load test candidate: %s\n", dlerror());
        return false;
    }
    void *installer = dlsym(library, "xe_install_descriptor_placement");
    Dl_info image;
    if (installer == NULL || !dladdr(installer, &image) || image.dli_fbase == NULL) {
        fputs("Could not locate candidate companion image\n", stderr);
        return false;
    }

    // The candidate builder pins the file hash and changes this one call.
    const uint8_t *base = image.dli_fbase;
    const uint8_t *call = base + 0x1697;
    int32_t relativeOffset;
    memcpy(&relativeOffset, call + 1, sizeof(relativeOffset));
    if (*call != 0xe8 || relativeOffset != 0x9e8 - 0x1697 - 5) {
        fputs("The candidate renderPass call does not target the new lookup\n", stderr);
        return false;
    }
    candidatePathLookup = (void *)(call + 5 + relativeOffset);
    return true;
}

static __attribute__((noinline)) bool candidateLookup(const void *address) {
    Dl_info result = {0};
    return candidatePathLookup(address, &result) != 0 && TGLRenderPassIsDriverPath(result.dli_fname);
}

static id<MTLDevice> runMetalPass(void) {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue = [device newCommandQueue];
    MTLTextureDescriptor *textureDesc = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                    width:64 height:64 mipmapped:NO];
    textureDesc.storageMode = MTLStorageModeShared;
    textureDesc.usage = MTLTextureUsageRenderTarget;
    id<MTLTexture> texture = [device newTextureWithDescriptor:textureDesc];
    if (texture == nil) {
        return nil;
    }

    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    MTLRenderPassColorAttachmentDescriptor *color = pass.colorAttachments[0];
    color.texture = texture;
    color.loadAction = MTLLoadActionClear;
    color.storeAction = MTLStoreActionStore;
    color.clearColor = MTLClearColorMake(0.25, 0.5, 0.75, 1.0);
    id<MTLCommandBuffer> command = [queue commandBuffer];
    id<MTLRenderCommandEncoder> encoder = [command renderCommandEncoderWithDescriptor:pass];
    if (encoder == nil) {
        return nil;
    }
    [encoder endEncoding];
    [command commit];
    [command waitUntilCompleted];
    if (command.status != MTLCommandBufferStatusCompleted) {
        return nil;
    }

    uint8_t pixel[4];
    [texture getBytes:pixel bytesPerRow:sizeof(pixel) fromRegion:MTLRegionMake2D(0, 0, 1, 1)
           mipmapLevel:0];
    const int expected[] = {191, 128, 64, 255};
    for (size_t index = 0; index < sizeof(pixel); ++index) {
        if (abs((int)pixel[index] - expected[index]) > 1) {
            return nil;
        }
    }
    return device;
}

static const uint8_t *driverText(unsigned long *size) {
    const uint32_t images = _dyld_image_count();
    for (uint32_t index = 0; index < images; ++index) {
        if (TGLRenderPassIsDriverPath(_dyld_get_image_name(index))) {
            const struct mach_header *header = _dyld_get_image_header(index);
            if (header != NULL && header->magic == MH_MAGIC_64) {
                return getsectiondata((const struct mach_header_64 *)header, "__TEXT", "__text", size);
            }
        }
    }
    return NULL;
}

typedef bool (*Lookup)(const void *);

static __attribute__((noinline)) double timeLookups(Lookup lookup, const void *const *addresses,
                                                     size_t count, size_t passes) {
    size_t matches = 0;
    const uint64_t start = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    for (size_t pass = 0; pass < passes; ++pass) {
        for (size_t index = 0; index < count; ++index) {
            matches += lookup(addresses[index]);
        }
    }
    const uint64_t elapsed = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - start;
    if (matches != count * passes) {
        fputs("Unexpected driver caller result during timing\n", stderr);
        exit(1);
    }
    return (double)elapsed / (count * passes);
}

static int compareDouble(const void *left, const void *right) {
    const double first = *(const double *)left;
    const double second = *(const double *)right;
    return (first > second) - (first < second);
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc > 2) {
            fprintf(stderr, "Usage: %s [isolated test companion]\n", argv[0]);
            return 1;
        }
        id<MTLDevice> device = runMetalPass();
        if (device == nil) {
            fputs("Metal render/readback failed\n", stderr);
            return 1;
        }

        unsigned long textSize = 0;
        const uint8_t *text = driverText(&textSize);
        enum { AddressCount = 256, Runs = 7, Passes = 128 };
        if (text == NULL || textSize < AddressCount) {
            fputs("Intel Metal driver code was not loaded\n", stderr);
            return 1;
        }
        if (argc == 2 && !bindCandidate(argv[1])) {
            return 1;
        }

        const void *addresses[AddressCount];
        for (size_t index = 0; index < AddressCount; ++index) {
            const void *address = text + index * (textSize / AddressCount);
            if (!symbolLookup(address) || !imageLookup(address) ||
                (candidatePathLookup != NULL && !candidateLookup(address))) {
                fprintf(stderr, "Driver caller mismatch at code address %p\n", address);
                return 1;
            }
            addresses[index] = address;
        }

        const void *otherAddresses[] = {
            NULL, (const void *)(uintptr_t)1, (const void *)main, (const void *)malloc,
            (const void *)MTLCreateSystemDefaultDevice, (const void *)&otherAddresses,
        };
        for (size_t index = 0; index < sizeof(otherAddresses) / sizeof(*otherAddresses); ++index) {
            if (symbolLookup(otherAddresses[index]) || imageLookup(otherAddresses[index]) ||
                (candidatePathLookup != NULL && candidateLookup(otherAddresses[index]))) {
                fprintf(stderr, "Non-driver caller incorrectly matched at %p\n", otherAddresses[index]);
                return 1;
            }
        }
        if (dyld_image_path_containing_address == NULL ||
            dyld_image_path_containing_address(addresses[0]) == NULL) {
            fputs("Image path fast lookup is unavailable\n", stderr);
            return 1;
        }

        Lookup fastLookup = candidatePathLookup != NULL ? candidateLookup : imageLookup;
        timeLookups(symbolLookup, addresses, AddressCount, Passes);
        timeLookups(fastLookup, addresses, AddressCount, Passes);
        double symbolTimes[Runs], imageTimes[Runs];
        for (size_t index = 0; index < Runs; ++index) {
            if (index % 2 == 0) {
                symbolTimes[index] = timeLookups(symbolLookup, addresses, AddressCount, Passes);
                imageTimes[index] = timeLookups(fastLookup, addresses, AddressCount, Passes);
            } else {
                imageTimes[index] = timeLookups(fastLookup, addresses, AddressCount, Passes);
                symbolTimes[index] = timeLookups(symbolLookup, addresses, AddressCount, Passes);
            }
        }
        qsort(symbolTimes, Runs, sizeof(*symbolTimes), compareDouble);
        qsort(imageTimes, Runs, sizeof(*imageTimes), compareDouble);
        printf("%s, Metal render/readback verified\n", device.name.UTF8String);
        printf("Caller match parity: %d Intel driver addresses + %zu other addresses\n",
               AddressCount, sizeof(otherAddresses) / sizeof(*otherAddresses));
        printf("dladdr: %.1f ns/call, %s: %.1f ns/call, %.1fx speedup\n",
               symbolTimes[Runs / 2], candidatePathLookup != NULL ? "candidate" : "image path",
               imageTimes[Runs / 2], symbolTimes[Runs / 2] / imageTimes[Runs / 2]);
    }
    return 0;
}
