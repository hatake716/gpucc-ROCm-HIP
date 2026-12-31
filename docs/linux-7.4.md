# Official Linux 7.4 (`7.4.0`) Full Feature & Hash Parity on AMD ROCm / HIP

This document records the end-to-end build, link, and QEMU/KVM runtime parity verification of **official upstream Linux 7.4 (`7.4.0`)** compiled by **`gpucc`** on an **AMD Radeon RX 7800 XT** (`gfx1101`, RDNA3 Wave32, ROCm 7.2.4) against a baseline built with **`gcc (GCC) 16.2.0`** from an **identical `.config`**.

Every built-in C translation unit (**2,947 / 2,947**), `objtool` pass, kernel link, and all **44 / 44** QEMU/KVM feature and SHA-256 parity checks pass with **zero `dmesg` errors**, **zero console fatals**, and **100% bit-identical hashes** across CPU and 3 consecutive GPU boots.

---

## Verification Environment & Inputs

| Component | Specification |
|---|---|
| **Upstream Source** | Official `linux-7.4.tar.xz` (SHA-256 `59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6`) |
| **Unified `.config` SHA-256** | `a8d0b4ee5b14da5ea5a02b693ce6a0f6fede3b96d8ad02feecb92542fca16a6a` (identical between CPU & GPU) |
| **GPU Target & Toolchain** | AMD Radeon RX 7800 XT (`gfx1101`, Wave32), ROCm 7.2.4 / AMD Clang `22.0.0`, [`flake.nix`](../flake.nix) |
| **CPU Reference Toolchain** | `gcc (GCC) 16.2.0 -j16`, `GNU ld (GNU Binutils) 2.46.1` |
| **Automation Harness** | [`scripts/test_linux_7_4.py`](../scripts/test_linux_7_4.py) |

---

## Compiler & Runtime Fixes Added for Official Linux 7.4 Parity

Bringing all 2,947 built-in C translation units of official vanilla Linux 7.4 to full subsystem and SHA-256 parity (including eBPF interpreter `seccomp`, IPv4/IPv6 loopback TCP, `ntsync`, `overlayfs`, `io_uring`, and VirtIO networking) resolved the following compiler gaps:

1. **GNU Labels-as-Values (`&&label`), Computed `goto *expr;`, and In-Place Range Reloc Overwrite**
   - Added `IR_JMP_R64` (`jmp *%reg`) and local non-`.L` `__gpucc_lbl_*` emission for address-taken `IR_CLABEL`s across [`src/gpu_x86_enc.cuh`](../src/gpu_x86_enc.cuh), [`src/host_mini_x86_asm.hpp`](../src/host_mini_x86_asm.hpp), [`src/gpu_ir.cuh`](../src/gpu_ir.cuh), [`src/host_asm_emit.hpp`](../src/host_asm_emit.hpp), [`src/gpu_func_codegen.cuh`](../src/gpu_func_codegen.cuh), and [`src/arch_d.cu`](../src/arch_d.cu).
   - Updated `emit_global_init()` and `write_data_scalar()` in [`src/gpu_decl_pass.cuh`](../src/gpu_decl_pass.cuh) to overwrite overlapping designated array relocation slots in place (e.g., `jumptable[256] __annotate_jump_table` in `kernel/bpf/core.c`'s `___bpf_prog_run`, producing cleanly overridden relocations in `.rela.data.rel.ro.c_jump_table`), enabling `CONFIG_SECCOMP` BPF execution with zero faults.
2. **Accurate `_Generic` / `__builtin_choose_expr` / Statement-Expression `typeof()` Resolution (`src/gpu_decl_pass.cuh`)**
   - Updated `resolve_expr_type_id()` so `TK_GENERIC` and `TK_BUILTIN_CHOOSE_EXPR` consume their closing `)` before continuing the postfix chain (`->`, `.`, `[]`, `()`), stopped cast-type branches at expression end, and handled GNU `({ ...; expr; })` statement-expression blocks.
   - Fixes `WRITE_ONCE(inet_sk(sk)->inet_num, port)` in `net/ipv4/inet_hashtables.c` (`inet_bind_hash`) so `skc_num` is written as a 16-bit store (`mov %ax,(%rcx)`) rather than an 8-byte store clobbering `sk_family` and `sk_state`, resolving `-EINVAL` on TCP IPv4/IPv6 `listen()`.
3. **C99 Brace-Elision, Empty Incomplete Arrays, and Dynamic `offsetof()` Guards (`src/gpu_decl_pass.cuh`, `src/gpu_func_codegen.cuh`)**
   - Added C99 brace-elision support in `emit_global_init()` and `gen_local_init()` for unbraced nested aggregate/array initializers (`struct page_pool_params pp_params = { 0 };` in VirtIO-net RX page pools).
   - Returned `0` elements for empty `{}` incomplete array initializers (`count_init_array_len` and `k_arch_d_decl_pass_warp`).
   - Verified every `[idx]` inside `TK_BUILTIN_OFFSETOF` for compile-time constancy in `ConstEval` and `is_range_pure_const()` so dynamic `offsetof(struct net_generic, ptr[gen_ptrs])` never folds to `0`.
   - Added constant folding for `LINK_STATIC` `field_mask()` / `field_multiplier()`, `WARN_ON_ONCE` const-bool recognition, and `SF_USED` preservation via `is_referenced |= 16u`.
4. **Preprocessor Scaling, Alias-Hopped Hidesets, IR Arena Compaction & Reachability (`src/gpu_preprocess.cuh`, `src/arch_d.cu`, `src/gpu_func_codegen.cuh`)**
   - Expanded preprocessor scratch (`exp_scratch_sz = 1 MiB`), added zero-scratch `#param` stringify fast paths, and separated caller hidesets from alias-hopped hidesets.
   - Added GPU IR arena compaction + retry loops (`compact_and_retry_ir`) for both `-99` arena overflows and `-98` per-function `est_ir` overflows (scaling `est_ir` up to `512 * 1024u`).
   - Expanded `k_classify_inline4` (`do { ... } while (0)`, 3 passes with `tlen <= 128`, aggregate parameter support, `inline_depth <= 4`), refined `k_post_ir_*` static-var spans and top-level `asm` reachability, and compacted dead local-function data relocations.

---

## Build & Link Benchmark Comparison

| Metric | CPU Baseline (`gcc 16.2.0 -j16`) | GPU (`gpucc`, RX 7800 XT) | Notes |
|---|---:|---:|---|
| **Built-in C TUs Compiled** | `2,947 / 2,947` | **`2,947 / 2,947` (`0` failed)** | Across `187` Kbuild flag groups |
| **Pure C Compilation Wall Time** | `179.237 s` | **`40.991 s` (warm daemon)** | **4.37× speedup** over 16-job `gcc` |
| **Sum of Per-Group `GPU_Total`** | — | `37,687.17 ms` | `224,236` funcs · `561,979,904` tokens · `2,550.79 MB` PP · `45,679.2 KB` code |
| **Largest Flag Group (Group 0: 1,369 TUs)** | — | Cold: `4.875 s` (`GPU=4,461.97 ms`) · Warm: `4.877 s` (`GPU=4,451.75 ms`) | Cold Wall: `4,764.05 ms` · Warm Wall: `4,813.12 ms` |
| **Full Kbuild / Link Wall Time** | `204.407 s` (full Kbuild) | `24.093 s` (`LD=ld.bfd` link) | **`2,947 / 2,947` GPU `.o` SHA-256s verified untouched** (`0` overwritten) |
| **`objtool` Validation** | Passed in Kbuild | **`fail = 0` (`29.06 s`)** | `--hacks=jump_label --hacks=noinstr --static-call --uaccess` (`warn_files = 1,814 / 2,947`) |
| **`vmlinux.o` Relocation Audit** | — | **`true_symless = 0`** | Zero unresolved/symless non-`NONE` relocations |
| **`vmlinux` / `bzImage` Size** | `37,081,856 B` / `11,802,112 B` | `105,668,536 B` / `20,051,456 B` | Unoptimized `-O0`/`-O1` GPU codegen vs GCC `-O2` |

---

## QEMU/KVM Runtime & Hash Parity (CPU vs. 3 Consecutive GPU Boots)

Executed via `python3 scripts/test_linux_7_4.py --phase qemu --extra-gpu-boots 2` under `-enable-kvm -cpu host -smp 2 -m 1024M` with NVMe (`ext4`), VirtIO-blk (`ext4`), VirtIO-net, VirtIO-rng, and VirtIO-serial devices (`all_passed: true`, **44 / 44 checks passed**, `config_sha256_match: true`):

| Check / Hash | CPU (`gcc`) | GPU Boot 1 (`gpu`) | GPU Boot 2 (`gpu_stab1`) | GPU Boot 3 (`gpu_stab2`) |
|---|---:|---:|---:|---:|
| **QEMU Boot + Test Wall Time** | `3.618 s` (`rc=0`) | `4.637 s` (`rc=0`) | `4.563 s` (`rc=0`) | `4.599 s` (`rc=0`) |
| **`DMESG_ERRORS` / `CONSOLE_FATALS`** | `0` / `0` | `0` / `0` | `0` / `0` | `0` / `0` |
| **`UNAME_R` / `UNAME_M` / `NPROC` / `ONLINE_CPUS`** | `7.4.0` / `x86_64` / `2` / `0-1` | `7.4.0` / `x86_64` / `2` / `0-1` | `7.4.0` / `x86_64` / `2` / `0-1` | `7.4.0` / `x86_64` / `2` / `0-1` |
| **`CGROUP2`** | `PASS` (`cpu,cpuset,hugetlb,io,memory,misc,pids,rdma`) | `PASS` (identical) | `PASS` (identical) | `PASS` (identical) |
| **`LOOPBACK_V4` / `DUMMY_NET`** | `PASS` / `PASS` | `PASS` / `PASS` | `PASS` / `PASS` | `PASS` / `PASS` |
| **`TMPFS` / `OVERLAYFS` / `LOOP_EXT2`** | `PASS` / `PASS` / `PASS` | `PASS` / `PASS` / `PASS` | `PASS` / `PASS` / `PASS` | `PASS` / `PASS` / `PASS` |
| **`EXT4_NVME` / `EXT4_VIRTIO`** | `PASS` / `PASS` | `PASS` / `PASS` | `PASS` / `PASS` | `PASS` / `PASS` |
| **`VIRTIO_RNG` / `NTSYNC` / `IO_URING`** | `PASS` / `PASS` / `PASS` | `PASS` / `PASS` / `PASS` | `PASS` / `PASS` / `PASS` | `PASS` / `PASS` / `PASS` |
| **`NAMESPACES` / `SECCOMP`** | `PASS` / `PASS` | `PASS` / `PASS` | `PASS` / `PASS` | `PASS` / `PASS` |
| **`CRYPTO_ALGOS`** | `30` | `30` | `30` | `30` |
| **`PCI_HASH`** | `07e4205e...8178444` | `07e4205e...8178444` | `07e4205e...8178444` | `07e4205e...8178444` |
| **`PROC_FS_HASH`** | `7f254cc9...54d24e9f` | `7f254cc9...54d24e9f` | `7f254cc9...54d24e9f` | `7f254cc9...54d24e9f` |
| **`CRYPTO_LIST_HASH`** | `8698500b...847dc11b` | `8698500b...847dc11b` | `8698500b...847dc11b` | `8698500b...847dc11b` |
| **`TMPFS_SHA`** | `107b265e...43603339` | `107b265e...43603339` | `107b265e...43603339` | `107b265e...43603339` |
| **`OVERLAYFS_SHA`** | `e1e89261...120a483` | `e1e89261...120a483` | `e1e89261...120a483` | `e1e89261...120a483` |
| **`LOOP_EXT2_SHA`** | `123a6249...89fb9d80d` | `123a6249...89fb9d80d` | `123a6249...89fb9d80d` | `123a6249...89fb9d80d` |
| **`EXT4_NVME_SHA`** | `dabc78a4...627d7512` | `dabc78a4...627d7512` | `dabc78a4...627d7512` | `dabc78a4...627d7512` |
| **`EXT4_VIRTIO_SHA`** | `47ea483d...82d7ceeb` | `47ea483d...82d7ceeb` | `47ea483d...82d7ceeb` | `47ea483d...82d7ceeb` |
| **`TCP_V4_SHA`** | `7a7e188b...1cc0dd50ba` | `7a7e188b...1cc0dd50ba` | `7a7e188b...1cc0dd50ba` | `7a7e188b...1cc0dd50ba` |
| **`TCP_V6_SHA`** | `7a7e188b...1cc0dd50ba` | `7a7e188b...1cc0dd50ba` | `7a7e188b...1cc0dd50ba` | `7a7e188b...1cc0dd50ba` |
| **`UDP_V4_SHA`** | `0d8d9f73...d464e364` | `0d8d9f73...d464e364` | `0d8d9f73...d464e364` | `0d8d9f73...d464e364` |
| **`AF_ALG_SHA256`** | `39669354...a30e6ca5` | `39669354...a30e6ca5` | `39669354...a30e6ca5` | `39669354...a30e6ca5` |
| **`AF_ALG_AES_CBC_SHA`** | `0826ef37...3db29548c` | `0826ef37...3db29548c` | `0826ef37...3db29548c` | `0826ef37...3db29548c` |
| **`IO_URING_SHA`** | `4e441a35...4057205ec` | `4e441a35...4057205ec` | `4e441a35...4057205ec` | `4e441a35...4057205ec` |
| **`IPC_EVENT_SHA`** | `102204ee...9bba4d49c` | `102204ee...9bba4d49c` | `102204ee...9bba4d49c` | `102204ee...9bba4d49c` |
| **`FUTEX_SMP_SHA`** | `929364f0...f485d242` | `929364f0...f485d242` | `929364f0...f485d242` | `929364f0...f485d242` |
| **`MMAP_COW_SHA`** | `3dee0c46...1387bf9d8` | `3dee0c46...1387bf9d8` | `3dee0c46...1387bf9d8` | `3dee0c46...1387bf9d8` |
| **`WORKLOAD_HASH`** | `926201c2...71fb67da` | `926201c2...71fb67da` | `926201c2...71fb67da` | `926201c2...71fb67da` |

<details>
<summary>Full 64-character SHA-256 digests (identical across CPU and GPU boots 1–3)</summary>

| Metric | SHA-256 Digest |
|---|---|
| `PCI_HASH` | `07e4205e332915b87e2a1a39f72fd8c2ad4d77a926db3137fc8e5c9e98178444` |
| `PROC_FS_HASH` | `7f254cc95de26208249674efd4b2866765e56ef4d8350a2806ef173254d24e9f` |
| `CRYPTO_LIST_HASH` | `8698500b2609adb81116d71cbc1d320ca59e92d3be5bc9af364627fb847dc11b` |
| `TMPFS_SHA` | `107b265e8f4929e55502f5983fa1aeecf470db365011336380497fbf43603339` |
| `OVERLAYFS_SHA` | `e1e892617dad4c28d349bdb4f3ff1ec65184a6422df60b0bda2c3439a120a483` |
| `LOOP_EXT2_SHA` | `123a62492188c25fed39dd119a4c03de7a17c6740d63efe9ed1578689fb9d80d` |
| `EXT4_NVME_SHA` | `dabc78a42a7c17df701cd9974f264ee0017ee229ffc5d0e973e60fe1627d7512` |
| `EXT4_VIRTIO_SHA` | `47ea483d32c4a67009301e940d501f171feac3f475acae97c90f3c2c82d7ceeb` |
| `TCP_V4_SHA` | `7a7e188bbe721c0ba357476918077fc239309bff43c9b5153798c51cc0dd50ba` |
| `TCP_V6_SHA` | `7a7e188bbe721c0ba357476918077fc239309bff43c9b5153798c51cc0dd50ba` |
| `UDP_V4_SHA` | `0d8d9f731989dc2adae65548af1bcfaf77e9394b11db864da357420fd464e364` |
| `AF_ALG_SHA256` | `396693544aec4e6257230f12dbe694b32c2cd73fdc80a08acb233288a30e6ca5` |
| `AF_ALG_AES_CBC_SHA` | `0826ef3708cc7d0c1823a6228a65cdbacf196ca277c5c26754c7c3d3db29548c` |
| `IO_URING_SHA` | `4e441a3533bb2c10cd5649981d395744213e09a336746b5a3458fee4057205ec` |
| `IPC_EVENT_SHA` | `102204ee06022a04d30d1ac0d4192a239f88a3ad7676d4b6841b5a39bba4d49c` |
| `FUTEX_SMP_SHA` | `929364f09828d7b79ae392393364917df53c42cf060b8944b905df90f485d242` |
| `MMAP_COW_SHA` | `3dee0c46165f0eb38ff6d9decbd18d31ff78a02c7fc9999fc45be8b1387bf9d8` |
| `WORKLOAD_HASH` | `926201c2c739aec0ecdbc7b54104f0bd0e5dadc87f0d9062381a298771fb67da` |

</details>

---

## Reproducing the Full Official Linux 7.4 Verification

```bash
# 1. Enter the ROCm 7.2.4 / HIP shell, build gpucc, and run the compiler test suites
nix develop
make -j$(nproc)
make test

# 2. Download/prepare official Linux 7.4, build CPU baseline, compile 2,947 TUs on GPU, link, and verify 3x QEMU/KVM parity
python3 scripts/test_linux_7_4.py --phase all --extra-gpu-boots 2
```
