#pragma once

#if defined(__HIP_PLATFORM_AMD__) || defined(__HIPCC__)
#include <hip/hip_runtime.h>
#include <stdint.h>
#include <stddef.h>

#if defined(__HIP_DEVICE_COMPILE__)
#if defined(__AMDGCN_WAVEFRONT_SIZE) && (__AMDGCN_WAVEFRONT_SIZE != 32)
#error "gpucc-ROCm-HIP currently requires a Wave32 GPU (RDNA: gfx10xx/gfx11xx/gfx12xx)."
#endif
#endif

#define GPUCC_LAUNCH_BOUNDS(thr, min_blks) __launch_bounds__(thr)

// ============================================================
// CUDA Runtime API C++ Aliases (no macros, safe for hipCUB/rocPRIM)
// ============================================================
using cudaError_t    = hipError_t;
using cudaEvent_t    = hipEvent_t;
using cudaStream_t   = hipStream_t;
using cudaDeviceProp = hipDeviceProp_t;

constexpr hipError_t    cudaSuccess              = hipSuccess;
constexpr hipMemcpyKind cudaMemcpyHostToDevice   = hipMemcpyHostToDevice;
constexpr hipMemcpyKind cudaMemcpyDeviceToHost   = hipMemcpyDeviceToHost;
constexpr hipMemcpyKind cudaMemcpyDeviceToDevice = hipMemcpyDeviceToDevice;
constexpr hipLimit_t    cudaLimitStackSize       = hipLimitStackSize;
constexpr unsigned int  cudaHostRegisterDefault  = hipHostRegisterDefault;
constexpr unsigned int  cudaStreamNonBlocking    = hipStreamNonBlocking;
constexpr unsigned int  cudaEventDisableTiming   = hipEventDisableTiming;

enum cudaFuncAttributeCompat {
    cudaFuncAttributePreferredSharedMemoryCarveout = 0
};
constexpr int cudaSharedmemCarveoutMaxL1 = 0;

template <typename KernelT>
inline hipError_t cudaFuncSetAttribute(KernelT, int, int) {
    return hipSuccess;
}

template <typename T>
inline hipError_t cudaMalloc(T** ptr, size_t size) {
    return hipMalloc((void**)ptr, size);
}
inline hipError_t cudaMalloc(void** ptr, size_t size) {
    return hipMalloc(ptr, size);
}

template <typename T>
inline hipError_t cudaMallocHost(T** ptr, size_t size) {
    return hipHostMalloc((void**)ptr, size, 0);
}
inline hipError_t cudaMallocHost(void** ptr, size_t size) {
    return hipHostMalloc(ptr, size, 0);
}

inline hipError_t cudaFree(void* ptr) { return hipFree(ptr); }
inline hipError_t cudaFreeHost(void* ptr) { return hipHostFree(ptr); }

inline hipError_t cudaMemcpy(void* dst, const void* src, size_t count, hipMemcpyKind kind) {
    return hipMemcpy(dst, src, count, kind);
}
inline hipError_t cudaMemcpyAsync(void* dst, const void* src, size_t count, hipMemcpyKind kind, hipStream_t stream = 0) {
    return hipMemcpyAsync(dst, src, count, kind, stream);
}
inline hipError_t cudaMemset(void* devPtr, int value, size_t count) {
    return hipMemset(devPtr, value, count);
}
inline hipError_t cudaMemsetAsync(void* devPtr, int value, size_t count, hipStream_t stream = 0) {
    return hipMemsetAsync(devPtr, value, count, stream);
}

inline hipError_t cudaHostRegister(void* ptr, size_t size, unsigned int flags) {
    return hipHostRegister(ptr, size, flags);
}
inline hipError_t cudaHostUnregister(void* ptr) {
    return hipHostUnregister(ptr);
}
inline hipError_t cudaMemGetInfo(size_t* free_bytes, size_t* total_bytes) {
    return hipMemGetInfo(free_bytes, total_bytes);
}
inline hipError_t cudaDeviceSynchronize() { return hipDeviceSynchronize(); }
inline hipError_t cudaDeviceSetLimit(hipLimit_t limit, size_t value) {
    return hipDeviceSetLimit(limit, value);
}
inline hipError_t cudaGetDevice(int* device) { return hipGetDevice(device); }
inline hipError_t cudaGetDeviceProperties(hipDeviceProp_t* prop, int device) {
    return hipGetDeviceProperties(prop, device);
}
inline const char* cudaGetErrorString(hipError_t err) { return hipGetErrorString(err); }

inline hipError_t cudaEventCreate(hipEvent_t* event) { return hipEventCreate(event); }
inline hipError_t cudaEventCreateWithFlags(hipEvent_t* event, unsigned int flags) {
    return hipEventCreateWithFlags(event, flags);
}
inline hipError_t cudaEventDestroy(hipEvent_t event) { return hipEventDestroy(event); }
inline hipError_t cudaEventRecord(hipEvent_t event, hipStream_t stream = 0) {
    return hipEventRecord(event, stream);
}
inline hipError_t cudaEventSynchronize(hipEvent_t event) { return hipEventSynchronize(event); }
inline hipError_t cudaEventElapsedTime(float* ms, hipEvent_t start, hipEvent_t stop) {
    return hipEventElapsedTime(ms, start, stop);
}

inline hipError_t cudaStreamCreateWithFlags(hipStream_t* pStream, unsigned int flags) {
    return hipStreamCreateWithFlags(pStream, flags);
}
inline hipError_t cudaStreamSynchronize(hipStream_t stream) { return hipStreamSynchronize(stream); }
inline hipError_t cudaStreamWaitEvent(hipStream_t stream, hipEvent_t event, unsigned int flags) {
    return hipStreamWaitEvent(stream, event, flags);
}

template <typename KernelT>
inline hipError_t cudaOccupancyMaxActiveBlocksPerMultiprocessor(
    int* numBlocks, KernelT func, int blockSize, size_t dynamicSMemSize) {
    return hipOccupancyMaxActiveBlocksPerMultiprocessor(numBlocks, func, blockSize, dynamicSMemSize);
}

// ============================================================
// Wave32 32-bit Mask Warp-Sync Overloads & Missing Intrinsics
// ============================================================
__device__ __forceinline__ uint32_t __ballot_sync(uint32_t mask, int predicate) {
    return (uint32_t)(__ballot(predicate) & (unsigned long long)mask);
}

__device__ __forceinline__ int __any_sync(uint32_t mask, int predicate) {
    return ((__ballot(predicate) & (unsigned long long)mask) != 0ULL) ? 1 : 0;
}

__device__ __forceinline__ int __all_sync(uint32_t mask, int predicate) {
    unsigned long long active = __activemask() & (unsigned long long)mask;
    return ((__ballot(predicate) & (unsigned long long)mask) == active) ? 1 : 0;
}

template <typename T>
__device__ __forceinline__ uint32_t __match_any_sync(uint32_t mask, T value) {
    return (uint32_t)(__match_any(value) & (unsigned long long)mask);
}

__device__ __forceinline__ void __syncwarp(uint32_t) {
    __syncwarp();
}

template <typename T>
__device__ __forceinline__ T __shfl_sync(uint32_t, T var, int srcLane, int width = 32) {
    if constexpr (sizeof(T) < 4) {
        return static_cast<T>(__shfl(static_cast<unsigned int>(var), srcLane, width));
    } else {
        return __shfl(var, srcLane, width);
    }
}

template <typename T>
__device__ __forceinline__ T __shfl_up_sync(uint32_t, T var, unsigned int delta, int width = 32) {
    if constexpr (sizeof(T) < 4) {
        return static_cast<T>(__shfl_up(static_cast<unsigned int>(var), delta, width));
    } else {
        return __shfl_up(var, delta, width);
    }
}

template <typename T>
__device__ __forceinline__ T __shfl_down_sync(uint32_t, T var, unsigned int delta, int width = 32) {
    if constexpr (sizeof(T) < 4) {
        return static_cast<T>(__shfl_down(static_cast<unsigned int>(var), delta, width));
    } else {
        return __shfl_down(var, delta, width);
    }
}

template <typename T>
__device__ __forceinline__ T __shfl_xor_sync(uint32_t, T var, int laneMask, int width = 32) {
    if constexpr (sizeof(T) < 4) {
        return static_cast<T>(__shfl_xor(static_cast<unsigned int>(var), laneMask, width));
    } else {
        return __shfl_xor(var, laneMask, width);
    }
}

__device__ __forceinline__ void __nanosleep(unsigned int ns) {
    // RDNA3 ISA Sec. 5.1 Table 13 & Sec. 16.5: S_SLEEP takes a 7-bit SIMM16 (0..127),
    // sleeping ~64*SIMM16 clocks per instruction (~8128 clocks max for SIMM16=127).
    if (ns <= 1024u) {
        __builtin_amdgcn_s_sleep(16);
    } else if (ns <= 4096u) {
        __builtin_amdgcn_s_sleep(64);
    } else {
        uint32_t iters = (ns >> 13) + 1u;
        if (iters > 4u) iters = 4u;
        for (uint32_t i = 0u; i < iters; i++) {
            __builtin_amdgcn_s_sleep(127);
        }
    }
}

__device__ __forceinline__ uint64_t gpu_wall_clock64() {
    // RDNA3 ISA Sec. 3.4.10: S_SENDMSG_RTN_B64 ..., REALTIME + S_WAITCNT lgkmcnt(0)
    // provides a 64-bit monotonic cross-SIMD 100 MHz clock without 20-bit wraparound.
    return (uint64_t)wall_clock64();
}

__device__ __forceinline__ uint64_t gpu_cycle_delta(uint64_t now, uint64_t start) {
    // RDNA3 ISA Sec. 3.4.10: SHADER_CYCLES (`clock64()`) is a 20-bit counter [0..0xFFFFF].
    return (now - start) & 0xFFFFFULL;
}

template <typename T>
__device__ __forceinline__ T gpu_load_relaxed_agent(const T* p) {
    return __hip_atomic_load(const_cast<T*>(p), __ATOMIC_RELAXED, __HIP_MEMORY_SCOPE_AGENT);
}

template <typename T>
__device__ __forceinline__ T gpu_load_acquire_agent(const T* p) {
    return __hip_atomic_load(const_cast<T*>(p), __ATOMIC_ACQUIRE, __HIP_MEMORY_SCOPE_AGENT);
}

__device__ __forceinline__ void gpu_inv_scalar_cache() {
    // RDNA3 ISA Sec. 8.3 & Sec. 16.5: S_DCACHE_INV increments LGKMcnt;
    // completion requires waiting for LGKMcnt == 0 before subsequent SMEM reads.
    asm volatile("s_dcache_inv\n\ts_waitcnt lgkmcnt(0)" ::: "memory");
}

__device__ __forceinline__ uint32_t gpu_atomic_or_release_agent(uint32_t* p, uint32_t v) {
    return __hip_atomic_fetch_or(p, v, __ATOMIC_RELEASE, __HIP_MEMORY_SCOPE_AGENT);
}

__device__ __forceinline__ uint32_t gpu_get_smid() {
#if defined(__gfx1100__) || defined(__gfx1101__) || defined(__gfx1102__) || \
    defined(__gfx1103__) || defined(__gfx1150__) || defined(__gfx1151__) || \
    defined(__gfx1152__) || defined(__gfx1153__)
    // RDNA3 ISA Sec. 3.4.8 Table 10 (HW_ID1=23): WGP_ID[13:10], SA_ID[16], SE_ID[20:18].
    // Extract bits [20:10] (11 bits) in one S_GETREG_B32 and pack SE(3b)|SA(1b)|WGP(3b) into [0..127].
    uint32_t bits = __builtin_amdgcn_s_getreg(23u | (10u << 6) | ((11u - 1u) << 11));
    uint32_t wgp = bits & 7u;
    uint32_t sa  = (bits >> 6) & 1u;
    uint32_t se  = (bits >> 8) & 7u;
    return (se << 4) | (sa << 3) | wgp;
#elif defined(__AMDGCN_CUMODE__)
    // In CU mode on GFX11, bit 0 is cu_id; shifting right by 1 maps each WGP uniquely into [0..127].
    return (__smid() >> 1) & 127u;
#else
    return __smid() & 127u;
#endif
}

// Prevents LLVM 22 AMDGPU SimplifyCFGPass from folding a warp-divergent latch
// (`if (lane == 0u)`) across a `while (true)` header into an irreducible deadlock loop.
__device__ __forceinline__ void gpu_warp_loop_barrier() {
    __builtin_amdgcn_wave_barrier();
}

#else // CUDA path

#include <cuda_runtime.h>
#include <stdint.h>

#define GPUCC_LAUNCH_BOUNDS(thr, min_blks) __launch_bounds__(thr, min_blks)

__device__ __forceinline__ void gpu_warp_loop_barrier() {}

__device__ __forceinline__ uint64_t gpu_wall_clock64() {
    return clock64();
}

__device__ __forceinline__ uint64_t gpu_cycle_delta(uint64_t now, uint64_t start) {
    return now - start;
}

template <typename T>
__device__ __forceinline__ T gpu_load_relaxed_agent(const T* p) {
    return *((const volatile T*)p);
}

template <typename T>
__device__ __forceinline__ T gpu_load_acquire_agent(const T* p) {
    return *((const volatile T*)p);
}

__device__ __forceinline__ void gpu_inv_scalar_cache() {}

__device__ __forceinline__ uint32_t gpu_atomic_or_release_agent(uint32_t* p, uint32_t v) {
    return atomicOr(p, v);
}

__device__ __forceinline__ uint32_t gpu_get_smid() {
    uint32_t smid = 0u;
    asm("mov.u32 %0, %%smid;" : "=r"(smid));
    return smid & 127u;
}

#endif
