# AMD ROCm / HIP Port & Ringo v4 (`7.4.0-ringo4`) Verification

This document details the port of [`gpucc`](https://github.com/kklemon/gpucc) to **AMD ROCm / HIP** (targeting RDNA3 Wave32 GPUs) and the end-to-end compilation and QEMU/KVM runtime verification of the **Linux 7.4.0 Ringo v4 (`7.4.0-ringo4`)** kernel against the running CPU-compiled system kernel.

---

## Hardware & Toolchain Environment

| Component | Version / Specification |
|---|---|
| **GPU** | AMD Radeon RX 7800 XT (`gfx1101`, RDNA3, Wavefront Size 32) |
| **Host CPU** | AMD Ryzen 7 5700X3D 8-Core Processor |
| **ROCm / HIP** | HIP `7.2.53211-9999`, AMD Clang `22.0.0` (`rocm-7.2.4`) |
| **HIP Libraries** | `hipCUB` + `rocPRIM` (provided via [`flake.nix`](../flake.nix)) |
| **Host Linker / Utils** | `GNU ld (GNU Binutils) 2.46.1`, `GCC` / `as`, `qemu-system-x86_64` |

---

## ROCm / HIP Port Architecture

### 1. Build System & Nix Reproducible Environment
- [`flake.nix`](../flake.nix) defines the complete `devShell` with `rocmPackages.clr`, `rocmPackages.hipcub`, `rocmPackages.rocprim`, `rocmPackages.rocminfo`, `rocm-device-libs`, `binutils`, `python3`, `qemu`, `lz4`, `cpio`, `gzip`, and `zstd`.
- [`Makefile`](../Makefile) defaults to `BACKEND ?= hip`, auto-detects the GPU target via `rocminfo` (falling back to `gfx1101`), and compiles with `-x hip --offload-arch=$(GPU_ARCH) -mno-wavefrontsize64`.
- **`frontend.o` `-O1` Workaround**: `src/frontend.cu` is compiled at `-O1` under `hipcc` to avoid an AMD Clang optimizer miscompilation in the preprocessor/lexer frontend (`arch_abc.o` uses `-O2`; `arch_d.o` and `main.o` use `-O3 -mavx2`).
- **Assembler Discovery (`src/host_asm_emit.hpp`)**: Uses `posix_spawnp` with `GPUCC_AS` (or `PATH` lookup for `as`) instead of hardcoding `/usr/bin/as`, enabling execution inside NixOS / non-FHS environments.

### 2. Wave32 Compatibility Layer (`src/gpu_compat.cuh`)
- **Typed C++ Runtime Aliases**: Maps `cudaError_t`, `cudaEvent_t`, `cudaStream_t`, `cudaDeviceProp`, allocation/copy/event/stream APIs to HIP equivalents without C preprocessor macros so `hipCUB` / `rocPRIM` headers remain unpolluted.
- **Wave32 32-bit Warp Primitives**: Provides Wave32 overloads for `__ballot_sync`, `__any_sync`, `__all_sync`, `__match_any_sync`, `__syncwarp`, and `__shfl*_sync` (including sub-32-bit register widening).
- **WGP/SM Identification & Synchronization**:
  - `gpu_get_smid()` handles `__AMDGCN_CUMODE__` right-shifting so each WGP maps uniquely into `[0..127]`.
  - `gpu_load_relaxed_agent()` / `gpu_load_acquire_agent()` and `ld_acquire_u32()` / `st_release_u32()` map CUDA agent-scope fences to `__hip_atomic_load` / `__hip_atomic_store(..., __HIP_MEMORY_SCOPE_AGENT)`.
  - `__nanosleep()` lowers backoff waits to `__builtin_amdgcn_s_sleep(15)`.
  - **`gpu_warp_loop_barrier()`**: Inserts `__builtin_amdgcn_wave_barrier()` at the top of work-stealing loops across the compiler to prevent LLVM 22 AMDGPU `SimplifyCFGPass` from folding warp-divergent `if (lane == 0)` latches across `while (true)` headers into irreducible deadlock loops.

---

## Linux 7.4 (`7.4.0-ringo4`) Compiler Fixes

Bringing up all 2,562 C translation units of Linux 7.4.0 (`7.4.0-ringo4`) to bit-identical QEMU/KVM runtime parity uncovered and resolved several language, preprocessor, and codegen gaps in `src/`:

### Preprocessor & VFS
- **Per-TU Atomic `__COUNTER__` & Header-Cache Exclusion (`src/gpu_preprocess.cuh`)**: Added `PpTuState::counter` (initialized at `tmpl_cnt + 100000u` for PCH-backed TUs so TU counters never collide with template/PCH counters) and `PpExpCtx::used_noncacheable_builtin`. Expansion of `__COUNTER__`, `__GPUCC_STEM__`, or `__GPUCC_IDENT__` marks the expansion uncacheable in the GPU header cache (`claim_fill`), preventing duplicate `__UNIQUE_ID` collisions (e.g., Linux 7.4 `FD_PREPARE` / `FD_ADD` in `fs/open.c`).
- **Full-Arity Macro Argument Memoization (`src/gpu_preprocess.cuh`)**: Added `PpArgMemo` scratch spill (`extra_memo`) across all 5 macro substitution / iterative expansion paths up to `PP_MAX_PARAMS`, ensuring parameters at index ≥ 4 (such as Linux 7.4's 7-parameter `clamp()` / `__clamp_once(..., uhi)` in `lib/vsprintf.c`) memoize instead of re-expanding `__UNIQUE_ID` macros.
- **`__has_include` / `__has_include_next`, `#ifdef` Continuation & Computed Includes (`src/gpu_preprocess.cuh`, `src/host_vfs.hpp`)**: Added `__has_include` / `__has_include_next` support, `__GPUCC_IDENT__`, deeper iterative macro expansion (`PP_ITER_MAX_STK`), large-gap `#ifdef` handling inside macro continuations, and non-recursive sibling header preloading (`scan_dir_siblings_posix` / `has_computed_inc`) for computed `#include MACRO`.

### Lexer, Declarations & Constant Evaluation
- **C11 & Builtin Coverage (`src/common.cuh`, `src/gpu_lexer.cuh`, `src/gpu_decl_pass.cuh`)**: Added `TK_GENERIC` (`_Generic`), `TK_BUILTIN_CHOOSE_EXPR` (`__builtin_choose_expr`), `TK_BUILTIN_STRCMP` (`__builtin_strcmp`), and typed overflow builtins (`__builtin_{s,u}add{,l,ll}_overflow`, `__builtin_{s,u}sub{,l,ll}_overflow`).
- **Constant Expressions & Initializers (`src/gpu_decl_pass.cuh`, `src/gpu_ir.cuh`, `src/gpu_x86_enc.cuh`)**: Added `ConstEval::strict_ice`, constant ternary & compound-literal array decay, brace-enclosed string literals in global initializers, `ERR_PTR` / constant pointer arithmetic, `try_get_inlined_imm`, and large-struct initialization unwrapping (`can_warp_unwrap_struct_init` with `DeclScratch::field_sp`).

### Codegen, Inline ASM, ICF & ELF Emission
- **`__auto_type` Qualifiers/Attributes & `goto` `__cleanup__` Destructors (`src/gpu_func_codegen.cuh`)**:
  - Updated the `TK_AUTO_TYPE` local declaration handler to parse arbitrary leading/trailing type qualifiers and `__attribute__((__cleanup__(fn)))` (required by Linux 7.4 `scoped_user_*_access` in `kernel/rseq.c`, etc.).
  - Added scope-exit cleanup tracking (`LabelRec::live_local_base`, `GotoCleanupItem`, `GotoCleanupRec`) so both backward and forward `TK_GOTO` jumps exiting `guard()` / `scoped_guard()` blocks emit deferred cleanup trampolines (fixing SMP lock/preempt-count corruption in `kernel/sched/fair.c` and user-access exit paths).
- **Kernel Inline ASM, ICF & ELF/Objtool Compliance (`src/gpu_func_codegen.cuh`, `src/gpu_elf.cuh`, `src/gpu_types.cuh`, `src/arch_d.cu`, `src/host_elf_merge.hpp`)**:
  - Added `__jump_table` array-subscript unwrapping, `SF_EXTERN` block-local handling, and `AsmOp::imm_mask` constraint checking (`i`/`e`/`Z`/`I`–`O`/`g`).
  - Populated `SymRec::sym_size` (`st_size` on defined functions) and padded executable ELF sections with `0x90` NOPs for `objtool` compatibility.
  - Added `k_classify_inline4` wrapper promotion, `k_icf_resolve_dups` verification, and raised kernel code model per-TU buffers (`MAX_DATA_TU = 4 MiB`, `MAX_ASM_TXT_TU = 1536 KiB`).

---

## Verification Results

### 1. Compiler Torture & Feature Suites (`make test`)
All built-in suites compile and execute cleanly on `gfx1101`:
- `tests/c99_torture.c` — **PASS**
- `tests/kernel_features_test.c` — **PASS**
- `tests/asm_torture.c` — **PASS**

### 2. Ringo v4 (`7.4.0-ringo4`) Kernel Build & Link
Executed via [`scripts/test_ringo_v4.py`](../scripts/test_ringo_v4.py) (`--phase compile` and `--phase link`):

| Stage | Verified Result |
|---|---|
| **Built-in C TUs compiled on GPU** | **2,562 / 2,562 OK** (`0` failed) across `137` flag groups |
| **Warm Daemon Total Wall Time** | **29.172 s** (sum of per-group `GPU_Total`: `26,834.62 ms`) |
| **Compiled Scale (Warm Pass)** | `197,615` functions, `404,577,203` tokens (`1,836.62 MB` PP), `34,529.1 KB` x86-64 code |
| **Largest Flag Group (Group 0: 1,631 TUs)** | Cold: `5.176 s` (`GPU=4,694.4 ms`, `Wall=5,057.6 ms`) · Warm: `5.247 s` (`GPU=4,741.8 ms`, `Wall=5,182.8 ms`) |
| **`objtool` Validation (`--hacks=jump_label --hacks=noinstr --static-call --uaccess`)** | `fail = 0` across all `2,562` GPU `.o` files (`warn_files = 1,528 / 2,562`) |
| **Non-C Archive Members (`vmlinux.a`)** | `84` (`.rs` Rust / `.S` asm / special Kbuild objects; `2,646` total members) |
| **Kernel Link (`LD=ld.bfd`, `bzImage`)** | `22.706 s` wall time · **`2,562 / 2,562` GPU `.o` SHA256s verified untouched** (`0` overwritten) |
| **Output Artifacts** | `vmlinux`: `104,382,152 B` · `bzImage`: `19,727,360 B` (`7.4.0-ringo4 #15`) |

### 3. QEMU/KVM Runtime Comparison vs. Running CPU Kernel
Compared directly against the host's active CPU-built Ringo v4 kernel (`/run/booted-system/kernel` → `/nix/store/y8qz1nf578qz15kb0qiji53dsclgd71c-linux-ringo-7.4.0/bzImage`) under identical `-enable-kvm -cpu host -smp 2 -m 1024M` NVMe/ext4 BusyBox+glibc initramfs tests via `scripts/test_ringo_v4.py --phase qemu`:

| Metric / Check | Running CPU Kernel | GPU-Compiled Kernel | Parity |
|---|---:|---:|:---:|
| **`bzImage` Size** | `18,981,888 B` | `19,727,360 B` | `-O0`/`-O1` vs Clang ThinLTO |
| **QEMU Boot + Test Wall Time** | `3.140 s` | `3.650 s` | `rc = 0` |
| **`UNAME_R`** | `7.4.0-ringo4` | `7.4.0-ringo4` | Exact match |
| **`NPROC`** | `2` | `2` | Exact match |
| **`NTSYNC`** | `yes` | `yes` | Exact match |
| **`SCHED_BORE`** | `1` | `1` | Exact match |
| **`RINGO_SYSCTLS`** | `22` | `22` | Exact match |
| **`CRYPTO_ALGOS`** | `36` | `36` | Exact match |
| **`LOOPBACK` (`ping 127.0.0.1`)** | `PASS` | `PASS` | Exact match |
| **`TMPFS` (1 MiB write)** | `PASS` | `PASS` | Exact match |
| **`TMPFS_SHA`** | `107b265e8f4929e55502f5983fa1aeecf470db365011336380497fbf43603339` | `107b265e8f4929e55502f5983fa1aeecf470db365011336380497fbf43603339` | Bit-identical |
| **`EXT4` (NVMe `/dev/nvme0n1` + cache drop)** | `PASS` | `PASS` | Exact match |
| **`EXT4_SHA`** | `8324759da6ce1f202adf14d4f31db7f0f897172178d20e302e0d04ff29e481d8` | `8324759da6ce1f202adf14d4f31db7f0f897172178d20e302e0d04ff29e481d8` | Bit-identical |
| **`CGROUP2`** | `PASS` | `PASS` | Exact match |
| **`WORKLOAD_HASH`** | `926201c2c739aec0ecdbc7b54104f0bd0e5dadc87f0d9062381a298771fb67da` | `926201c2c739aec0ecdbc7b54104f0bd0e5dadc87f0d9062381a298771fb67da` | Bit-identical |
| **`DMESG_ERRORS` / `CONSOLE_FATALS`** | `0` / `0` | `0` / `0` | Zero faults |

> [!NOTE]
> **Intentional Kconfig Delta vs. CPU Kernel (`/proc/config.gz`)**:
> Because `gpucc` does not currently emit compiler-inserted Retpoline/call-thunk padding, kernel IBT `ENDBR` instrumentation, Clang ThinLTO bitcode, stack-protector canaries, randomized kernel stack offsets, or compiler-driven ftrace instrumentation, the GPU build disables `CONFIG_MITIGATION_RETPOLINE` (and dependent `MITIGATION_SRSO`, `MITIGATION_RETHUNK`, `MITIGATION_CALL_DEPTH_TRACKING`, `MITIGATION_SLS`, `MITIGATION_ITS`), `CONFIG_X86_KERNEL_IBT`, `CONFIG_STACKPROTECTOR`, `CONFIG_LTO_CLANG_THIN`, `CONFIG_RANDOMIZE_KSTACK_OFFSET`, `CONFIG_FTRACE` / `CONFIG_TRACEPOINTS` / `CONFIG_BPF_LSM` / `CONFIG_RUST_INLINE_HELPERS`, enables `CONFIG_UNWINDER_FRAME_POINTER`, and links with `LD=ld.bfd` instead of `lld`.
>
> At boot, `x86/cpu/bugs` logs `Speculative Return Stack Overflow: WARNING: kernel not compiled with MITIGATION_SRSO.` because `CONFIG_MITIGATION_SRSO` is disabled. `scripts/test_ringo_v4.py` excludes only that specific informational Kconfig string when scanning logs, while still flagging any real `Kernel panic`, `Oops:`, `BUG:`, `WARNING:`, `Call Trace:`, `UBSAN:`, `KASAN:`, or `segfault`.

---

## Reproducing the Build & Verification

```bash
# 1. Enter the ROCm/HIP environment, build gpucc, and run the compiler test suites
nix develop
make -j$(nproc)
make test

# 2. Prepare, compile (all 2,562 C TUs on GPU), link, and verify Ringo v4 in QEMU/KVM
python3 scripts/test_ringo_v4.py --phase all
```

---

## Official Vanilla Linux 7.4 (`7.4.0`) Full Feature & Hash Parity

Beyond Ringo v4, `gpucc` has been verified against **official upstream Linux 7.4 (`7.4.0`)** built side-by-side with **`gcc (GCC) 16.2.0 -j16`** under a **100% identical `.config`** (SHA-256 `a8d0b4ee5b14da5ea5a02b693ce6a0f6fede3b96d8ad02feecb92542fca16a6a`) using [`scripts/test_linux_7_4.py`](../scripts/test_linux_7_4.py):

- **GPU Compile & Link**: **2,947 / 2,947** built-in C TUs OK (`0` failures) in **`40.991 s`** warm daemon (**4.37×** faster than `gcc 16.2.0 -j16` at `179.237 s`), `objtool` `fail = 0`, `LD=ld.bfd` link in `24.093 s`, **2,947 / 2,947** GPU `.o` SHA-256s untouched, `true_symless = 0`, `bzImage` = `20,051,456 B`.
- **QEMU/KVM Parity (`all_passed: true`)**: All **44 / 44** subsystem and hash checks match **100% bit-identically** across the CPU build and **3 consecutive GPU boots** with `DMESG_ERRORS = 0` and `CONSOLE_FATALS = 0` — covering `CGROUP2`, `LOOPBACK_V4`, `DUMMY_NET`, `TMPFS`, `OVERLAYFS`, `LOOP_EXT2`, `EXT4_NVME`, `EXT4_VIRTIO`, `VIRTIO_RNG`, `NTSYNC`, `TCP_V4`/`V6`, `UDP_V4`, `AF_ALG` (`sha256`/`cbc(aes)`), `IO_URING`, `IPC_EVENT`, `FUTEX_SMP`, `NAMESPACES`, `SECCOMP`, `MMAP_COW`, `PCI_HASH`, `PROC_FS_HASH`, `CRYPTO_LIST_HASH`, and `WORKLOAD_HASH`.

See [docs/linux-7.4.md](linux-7.4.md) for the full compiler fix summary (computed `goto *`, `_Generic` `typeof()` postfix consumption, GPU IR arena compaction, C99 brace-elision, dynamic `offsetof()` checks), benchmark tables, and complete SHA-256 digests.

---

## Full Built-in + Loadable Kernel Modules Verification (`7.4.0-ringo4-gpucc`)

Beyond built-in `vmlinux`, `gpucc` has been scaled and verified on a full pure-C **`7.4.0-ringo4-gpucc`** kernel + module build (including `4,464` in-tree `.ko` modules and out-of-tree `v4l2loopback.ko`) plus live `modprobe` in QEMU/KVM:

### Key Compiler & HIP Scaling Updates
- **Preprocessor (`src/gpu_preprocess.cuh`, `src/host_vfs.hpp`)**: Implemented C23 `__VA_OPT__` (`pp_substitute_and_expand` + `pp_expand_iter` / `POP_SUBST_VAOPT`) while guarding incompatible fast-path flags (`VMD_FUNC_NO_RESCAN`, `VMD_CALL_WRAPPER`); widened macro hash chains from 16-bit to 24-bit (`PP_MAX_MACROS_HARD = 0xFFFFFE`) with dynamic scaling up to `589,824` macros/TU (`393,216` PCH) via `pp_choose_max_macros_per_tu()`; added `huge_mode` deferred giant-chunk retry (`GIANT_MAX_STK = 128`, `48 MiB` scratch, `16 MiB` worker output) with `PpSpanSkip` compaction; and restricted Multi-PCH candidates to `include/` when forced `-include` headers are present.
- **Codegen, ConstEval & Inline ASM (`src/gpu_func_codegen.cuh`, `src/gpu_decl_pass.cuh`, `src/arch_d.cu`)**: Added `is_token_lval_mut()` for parenthesized loop lvalues (`(type)++`, `++(v)`, `&(v)`, `(v) = ...`) and GNU asm output/inout constraints (`"=..."(v)` / `"+..."(v)`) alongside `last_inval_ts` tracking and `16384`-token invalidation scans; added `CF_KERNEL_MODEL` (`-fno-PIE`) `if`-merge preserving untouched constant locals across forward `goto` branches; replaced fixed `4 KB` / `8 KB` asm template buffers with streaming `AsmStrCursor`; added `"..."[idx]` (`CF_UNSIGNED_CHAR`) and `sizeof(struct { _Static_assert(...); })` const-eval; propagated `__used__` / `__section__` / alignment attributes on block-scope `static` pointer declarators; hardened `k_par_plan_splits` / `&&label` validation; and pruned unreferenced `static` data relocations in `k_post_ir_finalize`.
- **ELF `.symtab` Pruning (`src/gpu_elf.cuh`, `src/arch_abc.cu`, `src/arch_d.cu`)**: Passed `d_reloc_arena` into `k_elf_layout_tus` to mark only relocation-referenced external symbols (`is_referenced |= 32u`) and resolved chained aliases prior to symbol counting.
- **AMDGPU HIP Hardening (`src/main.cu`, `src/gpu_compat.cuh`, `src/arch_d.cu`)**: Raised default HIP `cudaLimitStackSize` from `49,152` to `131,072` bytes (tunable via `GPUCC_STACK_SIZE` in `16384..196608`) and added `gpu_atomic_or_release_agent()` + `gpu_inv_scalar_cache()` (`__builtin_amdgcn_s_dcache_inv()`) to `k_arch_d_parse_to_ir`.
- **Regression Coverage (`tests/kernel_features_test.c`, `Makefile`)**: Added parenthesized loop, inline-asm output, `__ADDRESSABLE` block-static attribute, and `-fno-PIE` (`CF_KERNEL_MODEL`) `if`-merge tests run by `make test`.

### Measured Full-Module Build & QEMU Results (`7.4.0-ringo4-gpucc`)

| Stage | Result |
|---|---|
| **Built-in C TUs (`142` groups)** | `2,567 / 2,567` OK (`0` fail, `34.999 s` GPU compile, `27.552 s` link, `true_symless = 0`, `vmlinux = 105,487,000 B`, `bzImage = 19,436,544 B`) |
| **In-Tree Module Leaf C TUs (`1,543` groups)** | `10,852 / 10,852` OK (`0` fail, `421.123 s`) |
| **`modpost` + `.mod.c` / `.ko` Link** | `4,465 / 4,465` `.mod.c`/`module-common.c` GPU `.o` OK (`0` overwritten), `modpost` `6.873 s` (`0` unresolved), `4,464 / 4,464` `.ko` linked (`12.670 s`) |
| **Out-of-Tree `v4l2loopback`** | `3` GPU `.o` TUs → `v4l2loopback.ko` (`138,480 B`, `vermagic_ok = true`) |
| **Total GPU Compilation Scale** | **`17,887` C TUs / `4,465` staged `.ko` modules (`0` failures)** |
| **QEMU/KVM Live Boot & `modprobe`** | `3.509 s` (`rc = 0`, `DMESG_ERRORS = 0`, `fatal_lines = 0`), live `zram` / `v4l2loopback` / `sch_cake` `modprobe` PASS, `NTSYNC`, `BORE_IO`, `RINGO_TEO`, `CGROUP2`, `LOOPBACK`, `TMPFS`, `EXT4`, `WORKLOAD_HASH = 926201c2...71fb67da` |
