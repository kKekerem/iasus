#pragma once

#include <dlfcn.h>
#include <stdbool.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif
extern const char *dyld_image_path_containing_address(const void *address)
    __attribute__((weak_import));
#ifdef __cplusplus
}
#endif

static inline const char *TGLRenderPassImagePath(const void *address) {
    if (dyld_image_path_containing_address != NULL) {
        const char *path = dyld_image_path_containing_address(address);
        if (path != NULL) {
            return path;
        }
    }

    Dl_info image;
    return dladdr(address, &image) != 0 ? image.dli_fname : NULL;
}

static inline bool TGLRenderPassIsDriverPath(const char *path) {
    static const char suffix[] =
        "/AppleIntelTGLGraphicsMTLDriver.bundle/Contents/MacOS/AppleIntelTGLGraphicsMTLDriver";
    if (path == NULL) {
        return false;
    }

    const size_t pathLength = strlen(path);
    const size_t suffixLength = sizeof(suffix) - 1;
    return pathLength >= suffixLength &&
           memcmp(path + pathLength - suffixLength, suffix, suffixLength) == 0;
}

// Pass the original return address used by the renderPass caller check.
static inline bool TGLRenderPassIsDriverCaller(const void *address) {
    return TGLRenderPassIsDriverPath(TGLRenderPassImagePath(address));
}
