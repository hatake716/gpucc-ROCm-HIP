<p align="center">
  <img src="assets/banner.png" alt="gpucc banner" width="100%" />
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/backend-ROCm%20%2F%20HIP%20(Wave32)%20%7C%20CUDA-red.svg" alt="ROCm/HIP and CUDA" />
  <img src="https://img.shields.io/badge/target-x86__64%20ELF64-orange.svg" alt="x86_64 ELF64" />
  <img src="https://img.shields.io/badge/status-Experimental%20Dev-yellow.svg" alt="Experimental Development Version" />
  <img src="https://img.shields.io/badge/C%20standard-C99%20%2B%20GNU%20extensions-green.svg" alt="C99 + GNU extensions" />
</p>

<p align="center">
  <a href="README.md">日本語</a> | <strong>English</strong>
</p>

> [!CAUTION]
> **Experimental Development Version — Install & Use at Your Own Risk**
>
> This repository is an **active experimental development fork** porting [`kklemon/gpucc`](https://github.com/kklemon/gpucc) to **AMD ROCm / HIP** (RDNA3 Wave32) and extending C99/GNU C support for Linux kernel builds.
> - **Use at your own risk**: Installing, running, compiling kernels with, or booting binaries built by this project is strictly at your own risk.
> - **No warranty**: Provided **"AS IS"** under the [MIT License](LICENSE). Do **not** deploy on production systems or environments without verified backups (especially when replacing a host Linux kernel).
> - **Hardware / driver caveats**: GPU kernel compilation and ROCm/HIP driver stability depend heavily on your ROCm version, GPU architecture (`gfx*`), kernel `kfd` driver, and system RAM/VRAM.

# gpucc (ROCm / HIP Edition)

**A GPU-accelerated C compiler that runs the compiler pipeline — preprocessing, lexing, parsing, IR generation, optimization, register allocation, and ELF64 object emission — on the GPU and outputs standard `x86_64` ELF64 object files.**

Originally created by [`kklemon/gpucc`](https://github.com/kklemon/gpucc) for NVIDIA CUDA, this repository adds **AMD ROCm / HIP support** (tested on **Radeon RX 7800 XT / `gfx1101` Wave32** with **ROCm 7.2.4 / AMD Clang 22.0.0**) alongside GNU/Linux kernel compiler extensions so that **all 2,947 C translation units of official upstream Linux 7.4 (`7.4.0`)** compile, link with `GNU ld`, pass `objtool` with `0` failures, and achieve **100% bit-identical QEMU/KVM runtime parity** against `gcc 16.2.0`.

> [!NOTE]
> See [ROCm / HIP Port Notes](docs/rocm-hip.md) and [Official Linux 7.4 Parity Report](docs/linux-7.4.md) for detailed implementation notes and full verification artifacts.

---

## Official Linux 7.4 (`7.4.0`) CPU vs GPU Parity Highlights

Tested on **AMD Ryzen 7 5700X3D** + **AMD Radeon RX 7800 XT (`gfx1101`)**, using the official upstream tarball `linux-7.4.tar.xz` (SHA-256 `59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6`) and an **identical `.config`** (SHA-256 `a8d0b4ee5b14da5ea5a02b693ce6a0f6fede3b96d8ad02feecb92542fca16a6a`) for both compilers:

| Metric | CPU Baseline (`gcc 16.2.0`, `-j16`) | GPU Build (`gpucc`, RX 7800 XT / `gfx1101`) |
| --- | --- | --- |
| Built-in C translation units | `2,947 / 2,947` OK | **`2,947 / 2,947` OK (`0` failed)** |
| C compile time (`187` flag groups) | `179.237 s` (Kbuild wall: `204.407 s`) | **`40.991 s` warm daemon (`4.37×` faster than 16-job `gcc`)** |
| Kernel device time sum | — | `37,687.17 ms` (`224,236` funcs, `561,979,904` tokens, `2,550.79 MB` PP) |
| Group 0 (`1,369` TUs) cold / warm | — | `4.875 s` (`GPU 4,461.97 ms`) / `4.877 s` (`GPU 4,451.75 ms`) |
| `objtool` check | — | **`fail = 0`** (`29.06 s`, `warn_files = 1,814 / 2,947`) |
| `vmlinux` / `bzImage` size | `37,081,856 B` / `11,802,112 B` | `105,668,536 B` / `20,051,456 B` (`true_symless = 0`) |
| GPU `.o` preservation after link | — | **`2,947 / 2,947` SHA-256s untouched** (`link_wall = 24.093 s`) |
| QEMU/KVM runtime verification | `3.618 s` boot | **`44 / 44` checks PASS across 3 boots** (`4.637 s`, `4.563 s`, `4.599 s`) |
| `DMESG_ERRORS` / `CONSOLE_FATALS` | `0` / `0` | **`0` / `0`** across all 3 GPU boots |

All 13 kernel subsystems (`CGROUP2`, `LOOPBACK_V4`, `DUMMY_NET`, `TMPFS`, `OVERLAYFS`, `LOOP_EXT2`, `EXT4_NVME`, `EXT4_VIRTIO`, `VIRTIO_RNG`, `NTSYNC`, `IO_URING`, `NAMESPACES`, `SECCOMP`) passed and all 18 SHA-256 / algorithmic hashes (`PCI_HASH`, `PROC_FS_HASH`, `CRYPTO_ALGOS=30` / `CRYPTO_LIST_HASH`, `TMPFS_SHA`, `OVERLAYFS_SHA`, `LOOP_EXT2_SHA`, `EXT4_NVME_SHA`, `EXT4_VIRTIO_SHA`, `TCP_V4_SHA`, `TCP_V6_SHA`, `UDP_V4_SHA`, `AF_ALG_SHA256`, `AF_ALG_AES_CBC_SHA`, `IO_URING_SHA`, `IPC_EVENT_SHA`, `FUTEX_SMP_SHA`, `MMAP_COW_SHA`, `WORKLOAD_HASH`) matched bit-for-bit between CPU and all 3 GPU boots.

In addition, custom kernel **`Ringo v4` (`7.4.0-ringo4`)** achieved **`2,562 / 2,562`** C TUs in **`29.172 s`** warm daemon time (`137` groups, `objtool fail=0`, `bzImage = 19,727,360 B` vs CPU `18,981,888 B`) with bit-identical QEMU/KVM parity. See [docs/rocm-hip.md](docs/rocm-hip.md) and [docs/linux-7.4.md](docs/linux-7.4.md).

Furthermore, on the pure-C kernel configuration **`Ringo v4` (`7.4.0-ringo4-gpucc`)**, `gpucc` compiled all `2,567 / 2,567` built-in C TUs (`34.999 s`, `142` groups, `true_symless = 0`, `vmlinux = 105,487,000 B`, `bzImage = 19,436,544 B`), **`10,852 / 10,852`** in-tree loadable module leaf C TUs (`421.123 s`, `1,543` groups), **`4,465 / 4,465`** `*.mod.c` / `scripts/module-common.c` TUs (`0` GPU `.o` overwritten, `modpost` `0` unresolved symbols in `6.873 s`, `4,464 / 4,464` `.ko` link in `12.670 s`), and the out-of-tree `v4l2loopback` module (`3` GPU `.o` TUs → `138,480 B`, `vermagic` OK) — **`4,465` `.ko` modules / `17,887` total C TUs with `0` failures** — and passed QEMU/KVM live-boot verification (`3.509 s`, `DMESG_ERRORS = 0`, `fatal_lines = 0`) including live `modprobe` of GPU-compiled modules (`zram`, `v4l2loopback`, `sch_cake`), `ntsync`, `bore-io`, `ringo_teo`, `cgroup2`, `loopback`, `tmpfs`, `ext4`, and matching `WORKLOAD_HASH`.

---

## Recent Updates

- **Preprocessor Scaling & C23 `__VA_OPT__` Support (`src/gpu_preprocess.cuh`, `src/host_vfs.hpp`)**:
  - Implemented C23 `__VA_OPT__(...)` across both recursive (`pp_substitute_and_expand`) and iterative (`pp_expand_iter` / `POP_SUBST_VAOPT`) macro expanders, and automatically suppressed incompatible fast-path flags (`VMD_FUNC_NO_RESCAN`, `VMD_CALL_WRAPPER`) on macros using `__VA_OPT__`.
  - Widened macro hash-chain indices from 16-bit to 24-bit (`PP_MAX_MACROS_HARD = 0xFFFFFE`) while preserving the 16-byte `PpMacroVer` layout, and added `pp_choose_max_macros_per_tu()` to dynamically scale up to `589,824` macros/TU (`393,216` for PCH) for large driver builds.
  - Added a deferred retry pass (`huge_mode`: max stack depth `128`, `48 MiB` scratch, `16 MiB` worker output) and `PpSpanSkip` compaction for giant macro-expansion chunks.
  - Restricted Multi-PCH candidates to headers under `include/` whenever forced `-include` files are specified, preventing driver-local headers from polluting PCH caches.
- **Codegen, Constant Evaluation & Inline ASM Fixes (`src/gpu_func_codegen.cuh`, `src/gpu_decl_pass.cuh`, `src/arch_d.cu`)**:
  - Added `is_token_lval_mut()` to peel balanced parentheses around mutated lvalues (`(type)++`, `++(v)`, `&(v)`, `(v) = ...`) and detect GNU inline asm output/inout operands (`"=..."(v)` / `"+..."(v)`), fixing constant-folding miscompilations inside loops (such as Linux `for_class_mod_mem_type` / `strict_rwx.o` corrupting `MOD_DATA` page permissions; also tracks `last_inval_ts` and raises the scan cap to `16384`).
  - Added `CF_KERNEL_MODEL` (`-fno-PIE`) `if` / `else if` / `else` constant-local state merging that preserves untouched constant locals even across forward `goto` branches (`dma_direct_alloc` pattern), alongside integer width truncation and dead constant-false `for`-loop elimination.
  - Replaced the fixed `4 KB` / `8 KB` inline assembly template buffers with streaming expansion via `AsmStrCursor`, removing truncation limits.
  - Added constant evaluation for string-literal subscripting (`"..."[idx]` respecting `CF_UNSIGNED_CHAR`) and Linux 7.4 `sizeof(struct { _Static_assert(...); }) == 0`.
  - Propagated pointer declarator attributes (`__used__`, `__section__`, alignment) on block-scope `static` variables (`__ADDRESSABLE` preservation).
  - Hardened parallel function splitting (`k_par_plan_splits`) with short constant-assignment barriers, minimum split-length guards, and in-chunk `&&label` validation, and pruned unreferenced `static` data relocations in `k_post_ir_finalize`.
- **ELF Symbol Table Pruning (`src/gpu_elf.cuh`, `src/arch_abc.cu`, `src/arch_d.cu`)**:
  - Passed `d_reloc_arena` into `k_elf_layout_tus` so undefined header `extern` symbols unreferenced by live code/data relocations (`is_referenced |= 32u`) are omitted from `.symtab` / `.strtab`, and moved chained-alias resolution Pass 2 ahead of symbol counting, reducing object sizes and `modpost` / linker overhead.
- **AMDGPU (ROCm / HIP) Runtime Hardening (`src/main.cu`, `src/gpu_compat.cuh`, `src/arch_d.cu`)**:
  - Raised default HIP `cudaLimitStackSize` from `49,152` to `131,072` bytes (tunable via `GPUCC_STACK_SIZE` in `16384..196608`) to prevent dynamic-stack faults/hangs on large kernel functions.
  - Added `gpu_atomic_or_release_agent()` (agent-scope release) and `gpu_inv_scalar_cache()` (`__builtin_amdgcn_s_dcache_inv()`) to `k_arch_d_parse_to_ir` work-stealing loops for AMDGPU scalar-cache coherency.
- **Expanded Regression Suite (`tests/kernel_features_test.c`, `Makefile`)**:
  - Added regression coverage for parenthesized loop variables (`for_class_mod_mem_type`), `++(v)`, `&(v)`, `"+r"(v)`, block-scope `static` `__ADDRESSABLE` pointer attributes, and `-fno-PIE` (`CF_KERNEL_MODEL`) `if`-merge with forward `goto`, verified in both standard and `-fno-PIE` (`CF_KERNEL_MODEL`) runs during `make test`.

---

## Detailed Installation & Setup

### 1. System Requirements

- **Architecture & OS**: `x86_64` Linux
- **Host CPU**: AVX2 support (the host frontend / driver compiles `arch_d.o` and `main.o` with `-O3 -mavx2`)
- **GPU (Default `BACKEND=hip`)**:
  - AMD Radeon GPU supporting Wave32 mode (`-mno-wavefrontsize64`, tested on RDNA3 `gfx1101`)
  - ROCm / HIP toolchain (`hipcc`, `rocminfo`, `hipcub`, `rocprim`, `rocm-device-libs`)
  - Read/write permissions on `/dev/kfd` and `/dev/dri` (user in `render` / `video` groups)
- **GPU (Optional upstream backend `BACKEND=cuda`)**:
  - NVIDIA GPU (`sm_75`+ fallback) and CUDA Toolkit (`nvcc`)
- **Host Toolchain**: `gcc`, GNU `binutils` (`ld`, `as`), `make`, `python3`
- **Additional Tools for Linux 7.4 Kernel Parity Tests (`scripts/test_linux_7_4.py`)**:
  - `qemu-system-x86_64` with `/dev/kvm`, `flex`, `bison`, `bc`, `perl`, `openssl`, `elfutils` (`libelf`), `e2fsprogs` (`mkfs.ext4`), `busybox`, `curl`, `xz`, `cpio`, `gzip`, `lz4`, `zstd`

### 2. Method 1: Using Nix Flake (Recommended)

The provided [`flake.nix`](flake.nix) provisions the tested ROCm 7 / HIP toolchain (`rocmPackages.clr`, `rocmPackages.hipcub`, `rocmPackages.rocprim`, `rocmPackages.rocminfo`), GNU toolchain, QEMU, and all Linux kernel build dependencies, and exports `HIPCUB_INCLUDE`, `ROCPRIM_INCLUDE`, `ROCM_CLR_PATH`, and `ROCM_DEVICE_LIB_PATH` automatically.

```bash
git clone https://github.com/hatake716/gpucc-ROCm-HIP.git
cd gpucc-ROCm-HIP

# Enter the reproducible development shell
nix develop

# Build gpucc + gpucc-client and run compiler verification suites
make -j$(nproc)
make test
```

Or run non-interactively in one command:

```bash
nix develop . --command bash -lc 'make -j$(nproc) && make test'
```

By default, [`Makefile`](Makefile) auto-detects `GPU_ARCH` from `rocminfo` (falling back to `gfx1101`). To target a different Radeon GPU architecture explicitly:

```bash
nix develop . --command bash -lc 'make -j$(nproc) GPU_ARCH=gfx1100 && make test'
```

Expected `make test` runs (`tests/c99_torture.c`, `tests/kernel_features_test.c` in standard and `-fno-PIE CF_KERNEL_MODEL` modes, `tests/asm_torture.c`):
- `C99 TORTURE SUITE: 39 PASSED, 0 FAILED`
- `KERNEL FEATURES TEST: ALL PASSED`
- `KERNEL FEATURES TEST: ALL PASSED` (`-fno-PIE CF_KERNEL_MODEL`)
- `INLINE ASM TORTURE SUITE: ALL PASSED`

### 3. Method 2: Standard Linux (Without Nix)

On distributions without Nix (Ubuntu, Debian, Fedora, Arch Linux, etc.):

1. **Install ROCm/HIP and host build dependencies**:
   - **Host toolchain**: `gcc`, `binutils`, `make`, `python3`
   - **ROCm packages**: `hipcc`, `rocminfo`, `hipcub`, `rocprim`, and `rocm-device-libs` (containing `amdgcn/bitcode`)
   - *(Optional, for Linux 7.4 QEMU tests)*: `qemu-system-x86_64`, `flex`, `bison`, `bc`, `perl`, `openssl`, `libelf-dev` / `elfutils-libelf-devel`, `e2fsprogs`, `busybox`, `curl`, `xz-utils`, `cpio`, `gzip`, `lz4`, `zstd`

2. **Verify GPU device access**:
   ```bash
   ls -l /dev/kfd /dev/dri/render*
   rocminfo | grep -E "Name:|gfx"
   ```
   If permission is denied, add your user to the `render` and `video` groups and start a new login session:
   ```bash
   sudo usermod -aG render,video "$USER"
   ```

3. **Build and test** (override paths in [`Makefile`](Makefile) if ROCm is installed outside Nix, e.g. `/opt/rocm`):
   ```bash
   git clone https://github.com/hatake716/gpucc-ROCm-HIP.git
   cd gpucc-ROCm-HIP

   make -j$(nproc) \
     GPU_ARCH=gfx1101 \
     HIPCC=/opt/rocm/bin/hipcc \
     ROCM_DEVICE_LIB_PATH=/opt/rocm/amdgcn/bitcode \
     HIPCUB_INCLUDE=/opt/rocm/include \
     ROCPRIM_INCLUDE=/opt/rocm/include

   make test
   ```
   - `GPUCC_AS`: When compiling files containing inline assembly fallback/emission (`src/host_asm_emit.hpp`), `gpucc` locates `as` via `GPUCC_AS` first and then searches `PATH`. Set `export GPUCC_AS=/path/to/as` if your GNU assembler is in a non-standard location.

4. **Using the upstream NVIDIA CUDA backend (`BACKEND=cuda`)**:
   ```bash
   make BACKEND=cuda GPU_ARCH=sm_86 -j$(nproc)
   make test
   ```
   (`GPU_ARCH` is auto-detected from `nvidia-smi` with `sm_75` fallback when `BACKEND=cuda`.)

### 4. Basic Usage & Daemon Mode

```bash
# Compile a standalone C program on the GPU and link with gcc/ld
./build/gpucc tests/c99_torture.c -lm -o build/test_c99_torture
./build/test_c99_torture

# Compile multiple files in one batch (amortizes GPU launch overhead)
./build/gpucc -O2 -c src1.c src2.c src3.c

# Run with kernel dialect flags
./build/gpucc -D__GNUC__=13 -funsigned-char -c kernel_unit.c -o kernel_unit.o
```

For multi-step builds like Linux Kbuild, `build/gpucc --daemon` keeps the GPU context and precompiled kernel headers resident across compiler invocations, driven via `build/gpucc-client` (see [docs/daemon.md](docs/daemon.md)).

### 5. Official Linux 7.4 Kernel Parity Verification (`scripts/test_linux_7_4.py`)

[`scripts/test_linux_7_4.py`](scripts/test_linux_7_4.py) downloads official upstream `linux-7.4.tar.xz` inside `.work/linux-7.4/` (gitignored; **never touches your host `/boot` or installed OS**), builds both CPU (`gcc`) and GPU (`gpucc`) kernels from the exact same `.config`, checks `objtool` and GNU `ld` linkage, and compares runtime features + SHA-256 hashes inside QEMU/KVM:

```bash
# Full end-to-end verification (prepare -> cpu -> capture -> gpu -> link -> qemu across 3 GPU boots)
nix develop . --command bash -lc 'python3 scripts/test_linux_7_4.py --phase all --extra-gpu-boots 2'
```

Or run individual phases:

```bash
python3 scripts/test_linux_7_4.py --phase prepare   # Fetch & extract official linux-7.4.tar.xz + stage initramfs tools
python3 scripts/test_linux_7_4.py --phase cpu       # Build CPU baseline kernel with gcc
python3 scripts/test_linux_7_4.py --phase capture   # Capture compile commands database per flag group
python3 scripts/test_linux_7_4.py --phase gpu       # Compile all 2,947 C TUs on the GPU via daemon mode
python3 scripts/test_linux_7_4.py --phase link      # Run objtool + final vmlinux/bzImage link
python3 scripts/test_linux_7_4.py --phase qemu --extra-gpu-boots 2  # Compare CPU vs 3 GPU boots in QEMU/KVM
```

Reports are written to `.work/linux-7.4/` (`cpu_report.json`, `compile_report.json`, `link_report.json`, `qemu_comparison.json`).

### 6. Troubleshooting

- **Stale daemon after rebuilding `build/gpucc`**: Stop any leftover daemon before re-testing:
  ```bash
  pkill -f "[g]pucc --daemon" || true
  ```
- **HIP / ROCm device not found**: Verify `rocminfo` prints your `gfx*` target and your user can read/write `/dev/kfd` and `/dev/dri/renderD*`. Pass `GPU_ARCH=gfx...` explicitly if `rocminfo` lists multiple devices.
- **`hipcub` / `rocprim` / `amdgcn/bitcode` missing on non-Nix distros**: Explicitly pass `ROCM_DEVICE_LIB_PATH`, `HIPCUB_INCLUDE`, and `ROCPRIM_INCLUDE` to `make`.
- **Assembler (`as`) not found during inline asm fallback**: Ensure GNU `binutils` (`as`) is in `PATH` or set `GPUCC_AS=/path/to/as`.
- **GPU stack exhaustion on very large or deeply nested functions**: On HIP builds, `cudaLimitStackSize` defaults to `131072` bytes and can be tuned via `GPUCC_STACK_SIZE` (clamped to `16384..196608`).

---

## Upstream CUDA Benchmarks (Reference)

On an NVIDIA RTX 3090 vs a 31-vCPU EPYC 7H12 (`-j32`) reported by upstream [`kklemon/gpucc`](https://github.com/kklemon/gpucc):

| Benchmark | Workload | `gpucc` (RTX 3090) | `gcc -j32` (EPYC 7H12) | Speedup | Verification |
| --- | --- | --- | --- | --- | --- |
| **SQLite 3.47** | 2 files, 294K LOC | **~0.06 s** | ~3.8 s (`-O0`) | **~61×** | Bit-identical SQL output |
| **FFmpeg 7.1** | 1,891 files, 905K LOC | **~0.21 s** | ~7.5 s (`-O0`) | **~35×** | Bit-exact `libavutil` / `swscale` |
| **Linux 6.12.6 UP** | `x86_64`, 695 files, 614K LOC | **~0.24 s** | ~11.6 s (`-O2`) | **~47×** | Boots live in QEMU |
| **Linux 6.12.6 SMP** | `x86_64`, 1,648 files, 1.46M LOC | **~0.56 s** | ~27.6 s (`-O2`) | **~49×** | Boots live in QEMU (`-smp 2`) |

Also verified bit-identical against `gcc -O2` on `zlib`, `Lua 5.4`, `zstd`, and `mbedTLS`.

---

## How It Works

Every file in a compilation batch is concatenated into a single device buffer and processed across all SMs / Compute Units simultaneously in **10 GPU passes**, completely avoiding host round-trips during compilation:

```mermaid
flowchart LR
    VFS["Host VFS<br/>(1x H2D copy)"] --> PP["GPU Preprocessor<br/>+ Multi-PCH"] --> LEX["9-State DFA<br/>Monoid Lexer"] --> IDX["Radix-Sort<br/>Brace Indexer"] --> DECL["GPU Decl Pass<br/>+ Dead-Code BFS"] --> CG["GPU Parse -> IR<br/>-> RegAlloc -> x86-64"] --> ELF["Parallel GPU<br/>ELF64 Emitter"]
```

- **Data-Parallel Lexing & Indexing**: A monoidal 9-state DFA parallel prefix scan tokenizes the entire source buffer concurrently. A radix-sort brace indexer links tokens to lexical scopes and maps out function boundaries without sequential recursion.
- **Function-Level Parallel Codegen**: Each function across all translation units is dispatched across GPU warps / wavefronts in parallel — running recursive-descent parsing, SSA IR generation, target-independent optimization passes, linear-scan register allocation, and native `x86_64` instruction selection directly in VRAM.
- **Multi-PCH & Daemon Mode**: A resident background daemon precompiles common system/kernel headers into device binary snapshots (`Multi-PCH`), skipping redundant preprocessing across incremental compilation batches.
- **ROCm / HIP Wave32 Compat Layer**: `src/gpu_compat.cuh` wraps CUDA warp primitives (`__shfl_*`, `__ballot_sync`, `__any_sync`, `__all_sync`, `__activemask`) and hipCUB/rocPRIM equivalents for Wave32 AMDGPU execution (`-mno-wavefrontsize64`).

---

## Booting the Linux Kernel

Upstream Linux 6.12.6 SMP boot example compiled with `gpucc` and booted live under QEMU:

```text
gpucc: 1,648 files (1.46M LOC) in 0.56s (49x faster than gcc -j32)
$ qemu-system-x86_64 -kernel bzImage -initrd initramfs.cpio.gz -m 512M -smp 2 -nographic -append "console=ttyS0"

[    0.000000] Linux version 6.12.6 (gcc version 12.0.0) #1 SMP
[    0.150241] smpboot: Allowing 2 CPUs, 0 hotplug CPUs
[    0.859891] Freeing unused kernel image (initmem) memory: 1996K
/ # uname -a
Linux (none) 6.12.6 #1 SMP x86_64 GNU/Linux
```

---

## Limitations

- **Single target architecture**: Emits **`x86_64` ELF64** machine code only (no ARM64 / RISC-V backend).
- **Single source language**: Compiles **C** (C99 with selected C11/C23 and GNU/Linux kernel extensions); **C++ is not supported**.
- **Optimization ceiling**: Covers `O0` / `O1` / selected `-O2` SSA passes (`constprop`, `copyprop`, `dce`, `mem2reg`, dead-code BFS), not full GCC/LLVM `-O2`/`-O3` vectorization or LTO. Generated `vmlinux`/`bzImage` binaries are therefore larger than `gcc -O2` builds.
- **Inline assembly**: Handled via GNU `as` bridge / fallback (`src/host_asm_emit.hpp`), requiring GNU `binutils`.
- **Debug info**: Does not emit full DWARF debug information.
- **AMD ROCm focus**: Tested on **RDNA3 Wave32 (`gfx1101`)** with ROCm 7.2.4; older Wave64-only GPUs or different ROCm releases may require `GPU_ARCH` tuning and testing.

---

## Roadmap

- Improve SSA optimization passes to narrow generated binary sizes toward `gcc -O2`
- Expand `gpucc-client` drop-in compatibility for arbitrary build systems (CMake / Meson / Kbuild)
- Broaden C23 / GNU kernel dialect coverage and reduce remaining compiler heuristics

---

## Documentation

- [README.md](README.md) — 日本語版 README（開発版注意書き・導入方法詳細）
- [docs/linux-7.4.md](docs/linux-7.4.md) — Official Linux 7.4 (`7.4.0`) CPU vs GPU full parity report
- [docs/rocm-hip.md](docs/rocm-hip.md) — AMD ROCm / HIP port architecture & Ringo v4 kernel results
- [docs/architecture.md](docs/architecture.md) — Compiler pipeline & GPU pass design
- [docs/benchmarks.md](docs/benchmarks.md) — Upstream benchmark suite methodology & results
- [docs/linux-kernel.md](docs/linux-kernel.md) — Linux kernel compilation walkthrough
- [docs/daemon.md](docs/daemon.md) — Resident daemon mode & Multi-PCH architecture

---

## License

Licensed under the [MIT License](LICENSE), provided **"AS IS"** without warranty of any kind.
Upstream work: [`kklemon/gpucc`](https://github.com/kklemon/gpucc).
