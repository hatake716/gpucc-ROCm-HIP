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
  <strong>日本語</strong> | <a href="README.en.md">English</a>
</p>

> [!CAUTION]
> **【重要】開発版ソフトウェア・自己責任での導入について**
>
> 本リポジトリは、NVIDIA CUDA 向け GPU C コンパイラ [`kklemon/gpucc`](https://github.com/kklemon/gpucc) を **AMD ROCm / HIP（RDNA3 Wave32）** へ移植し、Linux カーネル構築向けの C99 / GNU C 拡張対応を進めている **開発版（実験的実装）** です。
> - **導入・利用はすべて自己責任でお願いします**: ビルド、テスト、カーネル構築、実機または仮想環境での起動を含む一切の操作は利用者の自己責任にて実施してください。
> - **無保証・本番環境非推奨**: [MIT ライセンス](LICENSE) に基づき **「現状有姿（AS IS）」・無保証** で提供されます。十分なバックアップのない環境や本番環境での使用、ホスト OS の起動カーネルの安易な置き換えは推奨しません。
> - **ハードウェア / ドライバ依存**: 動作はご利用の ROCm バージョン、GPU アーキテクチャ（`gfx*`）、カーネルの `/dev/kfd` ドライバ、メモリ / VRAM 容量に大きく依存します。

# gpucc (ROCm / HIP 版)

**プリプロセス・字句解析・構文解析・IR 生成・最適化・レジスタ割り当て・ELF64 オブジェクト出力までの一連のコンパイル処理を GPU 上で並列実行し、標準の `x86_64` ELF64 オブジェクトファイルを生成する GPU 並列 C コンパイラです。**

オリジナルの [`kklemon/gpucc`](https://github.com/kklemon/gpucc) をベースに **AMD ROCm / HIP バックエンド**（**Radeon RX 7800 XT / `gfx1101` Wave32**・**ROCm 7.2.4 / AMD Clang 22.0.0** で検証）を実装し、さらに GNU / Linux カーネル構文拡張を追加したことで、**公式上流 Linux 7.4（`7.4.0`）の C 翻訳単位 2,947 ファイルすべて** を GPU でコンパイル・`GNU ld` でリンク・`objtool` エラー `0` 件で通過させ、**`gcc 16.2.0` CPU ビルドとの QEMU/KVM 実行結果・ハッシュ 100% 完全一致** を確認しています。

> [!NOTE]
> ROCm/HIP 移植の技術詳細および公式 Linux 7.4 検証の全記録は [ROCm / HIP 移植ノート](docs/rocm-hip.md) および [公式 Linux 7.4 完全一致検証レポート](docs/linux-7.4.md) を参照してください。

---

## 公式 Linux 7.4 (`7.4.0`) CPU vs GPU 完全一致検証サマリー

検証環境: **AMD Ryzen 7 5700X3D** + **AMD Radeon RX 7800 XT（`gfx1101`）**。公式上流ソース `linux-7.4.tar.xz`（SHA-256: `59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6`）および **完全に同一の `.config`**（SHA-256: `a8d0b4ee5b14da5ea5a02b693ce6a0f6fede3b96d8ad02feecb92542fca16a6a`）で比較しました。

| 項目 | CPU ビルド (`gcc 16.2.0`, `-j16`) | GPU ビルド (`gpucc`, RX 7800 XT / `gfx1101`) |
| --- | --- | --- |
| Built-in C 翻訳単位 (TU) | `2,947 / 2,947` 成功 | **`2,947 / 2,947` 成功（失敗 `0`）** |
| C コンパイル所要時間（`187` フラグ群） | `179.237 s`（Kbuild 全体 `204.407 s`） | **`40.991 s` ウォームデーモン（16並列 `gcc` 比 `4.37×` 高速）** |
| GPU カーネル実行時間合計 | — | `37,687.17 ms`（`224,236` 関数 / `561,979,904` トークン / PP `2,550.79 MB`） |
| Group 0（`1,369` TU）コールド / ウォーム | — | `4.875 s`（`GPU 4,461.97 ms`） / `4.877 s`（`GPU 4,451.75 ms`） |
| `objtool` 検証 | — | **`fail = 0`**（`29.06 s`, `warn_files = 1,814 / 2,947`） |
| `vmlinux` / `bzImage` サイズ | `37,081,856 B` / `11,802,112 B` | `105,668,536 B` / `20,051,456 B`（`true_symless = 0`） |
| リンク後の GPU `.o` 保全 | — | **`2,947 / 2,947` 全 SHA-256 無変更**（`link_wall = 24.093 s`） |
| QEMU/KVM 実行検証 | 起動 `3.618 s` | **連続 3 回ブートで `44 / 44` 項目 PASS**（`4.637 s`, `4.563 s`, `4.599 s`） |
| `DMESG_ERRORS` / `CONSOLE_FATALS` | `0` / `0` | GPU 全 3 ブートとも **`0` / `0`** |

全 13 サブシステム機能（`CGROUP2`, `LOOPBACK_V4`, `DUMMY_NET`, `TMPFS`, `OVERLAYFS`, `LOOP_EXT2`, `EXT4_NVME`, `EXT4_VIRTIO`, `VIRTIO_RNG`, `NTSYNC`, `IO_URING`, `NAMESPACES`, `SECCOMP`）が PASS し、全 18 ハッシュ（`PCI_HASH`, `PROC_FS_HASH`, `CRYPTO_ALGOS=30` / `CRYPTO_LIST_HASH`, `TMPFS_SHA`, `OVERLAYFS_SHA`, `LOOP_EXT2_SHA`, `EXT4_NVME_SHA`, `EXT4_VIRTIO_SHA`, `TCP_V4_SHA`, `TCP_V6_SHA`, `UDP_V4_SHA`, `AF_ALG_SHA256`, `AF_ALG_AES_CBC_SHA`, `IO_URING_SHA`, `IPC_EVENT_SHA`, `FUTEX_SMP_SHA`, `MMAP_COW_SHA`, `WORKLOAD_HASH`）が CPU と GPU（1〜3 回目すべて）でビット完全一致しました。

また、カスタムカーネル **`Ringo v4`（`7.4.0-ringo4`）** でも built-in C `2,562 / 2,562` TU を **`29.172 s`**（137 フラグ群, `objtool fail=0`, `bzImage = 19,727,360 B` vs CPU `18,981,888 B`）で構築し、QEMU/KVM での完全一致を確認しています（詳細: [docs/rocm-hip.md](docs/rocm-hip.md), [docs/linux-7.4.md](docs/linux-7.4.md)）。

さらに純 C 版カーネル構成 **`Ringo v4` (`7.4.0-ringo4-gpucc`)** では、built-in C `2,567 / 2,567` TU（`35.771 s`, `137` フラグ群, `true_symless = 0`, `vmlinux = 105,423,056 B`, `bzImage = 19,452,928 B`, `link_wall = 23.978 s`）について、`objtool` 検証を `fail = 0` で通過し、built-in `objtool` 警告も従来の `487 / 2,567` ファイル・`1,647` 件（うち `unreachable instruction` `1,539` 件）から **`81 / 2,567` ファイル・`375` 件（うち `unreachable instruction` `268` 件 `-82.6%`）**（ビルダー計測 `warn_files = 72 / 2,567`）へ大幅に削減し、全 `.o` の `.rodata`/`.data` セクション超過・重複 `0` 件を達成しました。モジュール側でも in-tree ローダブルモジュール **`10,852 / 10,852` リーフ C TU**（`526.89 s`, `1,545` フラグ群, `objtool fail = 0`, `warn_files = 70 / 10,852`）、`*.mod.c` / `scripts/module-common.c` **`4,465 / 4,465` TU**（`__GPUCC_MODSTEM__` / `__GPUCC_MODIDENT__` により `4,465` → `2` フラグ群へ集約し `547.234 s` → **`139.291 s`** へ約 `3.9×` 高速化、GPU `.o` 上書き `0`、`modpost = 6.489 s`、`4,464 / 4,464` `.ko` リンク `13.747 s`、`host_lsmod_coverage = 161 / 162`）、および out-of-tree モジュール `v4l2loopback` を含む **計 `4,465` `.ko` モジュール / `17,887` C TU を失敗 `0` で GPU 一括構築** し、QEMU/KVM 実起動検証（**`3.349 s` PASS**, `UNAME_R = 7.4.0-ringo4-gpucc`, `DMESG_ERRORS = 0`, `fatal_lines = 0`, `RINGO_SYSCTLS = 22`, `PROC_VIEWS = 7`）にて GPU ビルド済みモジュールのライブ `modprobe`（`zram`, `v4l2loopback`, `sch_cake`）および `ntsync`, `bore-io`, `ringo_teo`, `cgroup2`, `loopback`, `tmpfs`, `ext4`, `WORKLOAD_HASH` の正常動作を確認しています。

---

## 最新の主な更新内容

- **Linux 7.4 実機カーネル互換性修正＆Arch D IR ピープホール最適化 (`src/arch_d.cu`, `src/gpu_decl_pass.cuh`, `src/gpu_func_codegen.cuh`, `src/gpu_ir.cuh`, `src/gpu_preprocess.cuh`, `src/gpu_x86_enc.cuh`, `tests/kernel_features_test.c`)**:
  - NixOS 実機（Radeon RX 7800 XT ×2 / `7.4.0-ringo4-gpucc`）起動検証で見つかったコード生成バグを解消しました：`hidinput_configure_usage` 大型ローカルフレーム解放によるカーネルスタックオーバーフロー修正、`efi_partition` 等に向けたループ・`goto` 境界での定数伝播無効化と `u32` ラップアラウンド／構造体渡し修正、`pmdp_establish` のインライン asm 小型構造体レジスタ渡し修正、`nft_verdict_init` の `unsigned` 負値 `case` 分岐修正、静的初期化子の重複リロケーション統合、および `-Werror=unused-parameter` 等への構文・プリプロセッサ互換修正。
  - Arch D IR オプティマイザ（`opt_regalloc_warp`）を拡張しました：`has_asm` 関数への Step 1 ピープホール安全適用（Step 2 レジスタ割付前の `has_asm || has_setjmp` ガード維持）、`IR_CLABEL` 分岐先保護（`asm goto` 含む）、2 のべき乗 `IMUL_RRI64`→`IR_SHL_I64` 変換、`PUSH RAX; <rhs>; POP RCX` 汎用除去、Step 1D `TEST_RR64/32` 統合（GNU 三項演算子 `a ?: b` 用の `mark_jcc_preserve_rax` bit 1 ガード付き）、Step 1E 構造体オフセット畳み込み（`ADD_RI64 + LOAD`）、Step 3F レジスタコピー付きロード畳み込み（`MOV RAX, reg; LOAD [RAX+d]`）。
  - 実機 RX 7800 XT 上の `7.4.0-ringo4-gpucc` ハイブリッドカーネル検証にて、`vmlinux` サイズ **`111,003,248 B` → `90,059,456 B` (`-18.9%`)**・`bzImage` **`20,972,544 B` → `18,523,136 B` (`-11.7%`)**・QEMU/KVM **`2.738 s` (`DMESG_ERRORS=0`)**・実機ブート（`kernel 633 ms`）とブート後 ROCm/HIP 実行を確認しています。
- **RDNA3 ISA (`gfx1101`) 正確性・スピル抑制・デーモン VRAM 管理 (`src/gpu_compat.cuh`, `src/arch_d.cu`, `src/gpu_parse_lean.cuh`, `src/main.cu`, `src/gpucc_client.c`)**:
  - AMD RDNA3 ISA リファレンス（Sec. 8.3 / 16.5）に基づき `s_dcache_inv` 直後へ `s_waitcnt lgkmcnt(0)` を追加し、SMEM 無効化完了を保証しました。
  - `S_GETREG_B32`（`HW_ID1 = 23`）から `SE_ID[20:18] | SA_ID[16] | WGP_ID[13:10]` を直接抽出する `gpu_get_smid()`（Sec. 3.4.8）、64-bit リアルタイムクロック `gpu_wall_clock64()` と 20-bit `SHADER_CYCLES` マスク差分 `gpu_cycle_delta()`（Sec. 3.4.10）、7-bit `S_SLEEP`（`SIMM16` 最大 `127`, Sec. 5.1 / 16.5）へ対応しました。
  - `GPUCC_LAUNCH_BOUNDS` による RDNA3 レジスタスピル抑制、デーモンモード時の VRAM プール動的解放閾値見直し（`GPUCC_AS`・`GPUCC_STACK_SIZE` 環境変数引き継ぎ）、および `gpucc-client` 異常切断時の診断メッセージ出力を追加しました。
- **カーネル Hardening フラグ対応と回帰テスト追加 (`src/common.cuh`, `src/main.cu`, `src/gpu_ir.cuh`, `src/gpu_x86_enc.cuh`, `src/host_mini_x86_asm.hpp`, `src/host_asm_emit.hpp`, `tests/hardening_test.c`, `Makefile`)**:
  - `-fcf-protection=branch`（`endbr64` / `nocf_check`）、`-mindirect-branch=thunk-extern`（retpoline）、`-mfunction-return=thunk-extern`（rethunk）、`-mharden-sls=all`（`int3`）、`-fstack-protector-strong` + `-mstack-protector-guard-reg=gs`（`no_stack_protector` 含む）を実装しました。
  - 新規 [`tests/hardening_test.c`](tests/hardening_test.c) を `make test` に組み込み、`objtool --link --ibt --retpoline --rethunk --sls --orc --stackval --no-unreachable` 警告 `0` 件およびスタックスマッシュ検出（`sig=6`）を検証しています。
- **`.rodata`/`.rela.rodata`・`.data` 4 MiB 上限 & fail-loud オーバーフロー検出・WMI 文字列・属性対応 (`src/gpu_types.cuh`, `src/gpu_decl_pass.cuh`, `src/gpu_elf.cuh`, `src/arch_abc.cu`, `src/arch_d.cu`)**:
  - WMI 括弧付き文字列、`.rodata` / `.rela.rodata` 出力、関数属性（`noreturn`, `always_inline`, `nocf_check`, `no_stack_protector`）、および Multi-PCH `gpu_build_multi_pch` での `.rodata` 末尾ゼロ初期化を修正しました。
  - `CF_KERNEL_MODEL` の `MAX_DATA_TU` を `4 MiB` 確保して `kernel/printk/printk.o`（`_printk_rb_static_infos` 2.75 MiB + `_descs` 768 KiB）を収容し、`TuEnv.data_overflow`・`tu_alloc_aligned`・`k_check_real_asm` による fail-loud オーバーフロー検出を実装しました。
- **ELF / `objtool` 互換性・制御フロー剪定・深いインライン展開 (`src/host_elf_merge.hpp`, `src/gpu_func_codegen.cuh`, `src/arch_d.cu`)**:
  - `rewrite_c_jump_table_reloc` を追加し、`.data.rel.ro.c_jump_table` 向けローカルシンボル再配置を `STT_SECTION + addend` へ正規化しました。
  - `__builtin_unreachable()` / `__builtin_trap()`・式文・文式・`TK_IF`・`TK_DO`（純定数 `while (0)` / `while (1)` 畳み込み含む）・`TK_WHILE`・`TK_FOR` で `stmt_terminated` を厳密伝播させ、built-in `objtool` の `unreachable instruction` 警告を `1,539` → `268` 件（`-82.6%`）へ削減しました。
  - `is_inline_asm == 1` の `inline_depth` 上限を `8` → `24`（`depth < 160`）、custom section 参照 `static __always_inline` 展開上限を `4096` トークンへ拡大し、`PAR_SEQ` 並列分割で外部定数ローカルが変化した際の逐次フォールバックを追加しました（`arch_atomic64_or` / `instrument_atomic_check_alignment` / `ibt_selftest` を解消）。
- **`*.mod.c` (`modfinal`) グループ集約マクロ (`src/gpu_preprocess.cuh`)**:
  - `__GPUCC_MODSTEM__` / `__GPUCC_MODIDENT__` マクロを追加し、モジュールごとの `-DKBUILD_MODNAME` 違いを共通フラグ群へ集約可能にしました（`4,465` → `2` グループ、`modfinal` 時間 `547.2 s` → `139.3 s`）。
- **基盤強化（プリプロセッサ拡張・定数伝播・AMDGPU 実行安定性）**:
  - C23 `__VA_OPT__`・24-bit マクロ索引（TU あたり最大 `589,824` マクロ）・大規模展開 `huge_mode`、括弧付き左辺値 / インライン asm オペランド追跡 (`is_token_lval_mut`)、`CF_KERNEL_MODEL` `if` マージ前方 `goto` 対応、ストリーミング `AsmStrCursor`、未参照外部シンボル除去、`cudaLimitStackSize = 131072` 引き上げ (`GPUCC_STACK_SIZE`) を含みます。

---

## 導入方法（詳細）

### 1. 動作要件

- **OS / アーキテクチャ**: `x86_64` Linux
- **CPU**: AVX2 対応 CPU（[`Makefile`](Makefile) でホスト側 `arch_d.o` / `main.o` を `-O3 -mavx2` でビルドします）
- **GPU（既定の ROCm/HIP バックエンド `BACKEND=hip`）**:
  - Wave32 モード（`-mno-wavefrontsize64`）対応 AMD Radeon GPU（検証済み: RDNA3 `gfx1101`）
  - ROCm / HIP 環境（`hipcc`, `rocminfo`, `hipcub`, `rocprim`, `rocm-device-libs`）
  - `/dev/kfd` および `/dev/dri` への読み書き権限（`render` / `video` グループ所属）
- **GPU（上流 NVIDIA CUDA バックエンド `BACKEND=cuda` を使う場合）**:
  - NVIDIA GPU（フォールバック `sm_75` 以上）および CUDA Toolkit（`nvcc`）
- **ホストツールチェーン**: `gcc`, GNU `binutils`（`ld`, `as`）, `make`, `python3`
- **Linux 7.4 カーネル検証スクリプト（`scripts/test_linux_7_4.py`）実行時の追加要件**:
  - `qemu-system-x86_64`（`/dev/kvm` 有効環境）, `flex`, `bison`, `bc`, `perl`, `openssl`, `elfutils`（`libelf`）, `e2fsprogs`（`mkfs.ext4`）, `busybox`, `curl`, `xz`, `cpio`, `gzip`, `lz4`, `zstd`

### 2. 方法 A: Nix Flake を使う導入手順（推奨）

リポジトリ内の [`flake.nix`](flake.nix) に、検証済みの ROCm / HIP 環境（`rocmPackages.clr`, `rocmPackages.hipcub`, `rocmPackages.rocprim`, `rocmPackages.rocminfo`）、ホストツールチェーン、QEMU およびカーネル構築用ツール一式が定義されており、`HIPCUB_INCLUDE` / `ROCPRIM_INCLUDE` / `ROCM_CLR_PATH` / `ROCM_DEVICE_LIB_PATH` などの環境変数も自動設定されます。

```bash
# 1. リポジトリを取得
git clone https://github.com/hatake716/gpucc-ROCm-HIP.git
cd gpucc-ROCm-HIP

# 2. Nix 開発シェルに入る
nix develop

# 3. ビルドと自己テストを実行
make -j$(nproc)
make test
```

対話シェルに入らず 1 コマンドでビルドとテストを実行することもできます。

```bash
nix develop . --command bash -lc 'make -j$(nproc) && make test'
```

`Makefile` は既定で `rocminfo` から `gfx*` を自動検出し、取得できない場合は `gfx1101` にフォールバックします。別の Radeon GPU アーキテクチャを明示指定する場合は `GPU_ARCH` を渡してください。

```bash
nix develop . --command bash -lc 'make -j$(nproc) GPU_ARCH=gfx1100 && make test'
```

`make test` を実行すると以下 5 つのテストスイートが GPU でコンパイル・検証され、全件パスすることを確認できます。
- `tests/c99_torture.c` -> `C99 TORTURE SUITE: 39 PASSED, 0 FAILED`
- `tests/kernel_features_test.c` -> `KERNEL FEATURES TEST: ALL PASSED`
- `tests/kernel_features_test.c` (`-fno-PIE` `CF_KERNEL_MODEL`) -> `KERNEL FEATURES TEST: ALL PASSED`
- `tests/asm_torture.c` -> `INLINE ASM TORTURE SUITE: ALL PASSED`
- `tests/hardening_test.c`（`-mcmodel=kernel` IBT/Retpoline/Rethunk/SLS/SSP オブジェクト生成 + ランタイムスタック保護検出） -> `HARDENING TEST SUITE: ALL PASSED (sig=6 code=0)`

### 3. 方法 B: Nix を使わない一般的な Linux での導入手順

Ubuntu / Debian / Arch Linux / Fedora など Nix 以外の環境で導入する手順です。

#### 手順 1: 依存パッケージの準備
以下をインストールしてください（パッケージ名は各ディストリビューションの ROCm パッケージ体系に合わせて読み替えてください）。
- **ビルド基礎**: `gcc`, `binutils`, `make`, `python3`
- **ROCm / HIP**: `hipcc`, `rocminfo`, `hipcub`, `rocprim`, `rocm-device-libs`（`amdgcn/bitcode` を含むパッケージ）
- **Linux 7.4 カーネル比較テストも行う場合**: `qemu-system-x86_64`, `flex`, `bison`, `bc`, `perl`, `openssl`, `libelf`（開発ヘッダ）, `e2fsprogs`, `busybox`, `curl`, `xz`, `cpio`, `gzip`, `lz4`, `zstd`

#### 手順 2: GPU デバイス権限の確認
`/dev/kfd` と `/dev/dri/render*` へアクセスできることを確認し、`rocminfo` で対象 GPU が認識されているか確認します。

```bash
ls -l /dev/kfd /dev/dri/render*
rocminfo | grep -E "Name:|gfx"
```

権限エラーが出る場合は、現在のユーザーを `render` と `video` グループへ追加し、再ログインしてください。

```bash
sudo usermod -aG render,video "$USER"
```

#### 手順 3: パスを指定してビルド & テスト
ROCm が `/opt/rocm` 等にある場合は、環境のパスに合わせて [`Makefile`](Makefile) の変数を上書きしてビルドします。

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

- インラインアセンブリ出力・フォールバック（`src/host_asm_emit.hpp`）で使う GNU アセンブラ `as` は、実行時に `GPUCC_AS` 環境変数を優先し、未指定時は `PATH` から検索されます。非標準パスの `as` を使う場合は `export GPUCC_AS=/path/to/as` を指定してください。

#### （参考）NVIDIA CUDA バックエンドを使う場合

```bash
make BACKEND=cuda GPU_ARCH=sm_86 -j$(nproc)
make test
```
（`BACKEND=cuda` 時は `nvidia-smi` から `GPU_ARCH` を自動検出し、未検出時は `sm_75` にフォールバックします。）

### 4. 基本的な使い方とデーモンモード

```bash
# 単体 C ソースを GPU でコンパイルしてリンク実行
./build/gpucc tests/c99_torture.c -lm -o build/test_c99_torture
./build/test_c99_torture

# 複数ファイルを一括コンパイル（GPU 起動コストを償却）
./build/gpucc -O2 -c src1.c src2.c src3.c

# Linux カーネル互換フラグを指定してオブジェクト出力
./build/gpucc -D__GNUC__=13 -funsigned-char -c kernel_unit.c -o kernel_unit.o
```

Linux Kbuild のように数百〜数千ファイルを複数グループに分けて連続ビルドする場合は、`build/gpucc --daemon` と `build/gpucc-client` を用いた常駐デーモンモードを利用できます（詳細: [docs/daemon.md](docs/daemon.md)）。

### 5. 公式 Linux 7.4 カーネル比較テストの実行方法 (`scripts/test_linux_7_4.py`)

[`scripts/test_linux_7_4.py`](scripts/test_linux_7_4.py) はリポジトリ直下の作業ディレクトリ `.work/linux-7.4/`（gitignore 対象）に公式 `linux-7.4.tar.xz` を展開して検証を行います。**ホスト OS の `/boot` や稼働中カーネルには一切変更を加えません。**

```bash
# 全工程を一括実行（準備 -> CPU ビルド -> フラグ取得 -> GPU ビルド -> リンク -> QEMU 3回ブート比較）
nix develop . --command bash -lc 'python3 scripts/test_linux_7_4.py --phase all --extra-gpu-boots 2'
```

フェーズごとに個別実行することもできます。

```bash
python3 scripts/test_linux_7_4.py --phase prepare   # linux-7.4.tar.xz 取得・展開と initramfs 用ツール配置
python3 scripts/test_linux_7_4.py --phase cpu       # gcc による CPU ベースラインビルド
python3 scripts/test_linux_7_4.py --phase capture   # Kbuild フラグ群のキャプチャ
python3 scripts/test_linux_7_4.py --phase gpu       # デーモンモードで 2,947 TU を GPU コンパイル
python3 scripts/test_linux_7_4.py --phase link      # objtool 検査と vmlinux / bzImage リンク
python3 scripts/test_linux_7_4.py --phase qemu --extra-gpu-boots 2  # QEMU/KVM 上で CPU vs GPU 3回ブート比較
```

各フェーズの結果 JSON は `.work/linux-7.4/`（`cpu_report.json`, `compile_report.json`, `link_report.json`, `qemu_comparison.json`）に出力されます。

### 6. トラブルシューティング

- **`build/gpucc` 再ビルド後に古いデーモンが残っている場合**:
  テストやカーネルビルドの前に既存のデーモンプロセスを停止してください。
  ```bash
  pkill -f "[g]pucc --daemon" || true
  ```
- **HIP / GPU デバイスが認識されない・権限エラーになる場合**:
  `rocminfo` で `gfx*` ターゲットが出力されるか、および `/dev/kfd` と `/dev/dri/renderD*` のパーミッションを確認してください。複数 GPU がある環境では `GPU_ARCH=gfx...` を明示指定してください。
- **Nix 以外の環境でビットコードやヘッダが見つからない場合**:
  `ROCM_DEVICE_LIB_PATH`（`amdgcn/bitcode` ディレクトリ）、`HIPCUB_INCLUDE`、`ROCPRIM_INCLUDE` を `make` 引数で明示指定してください。
- **`as` が見つからないエラーが出る場合**:
  GNU `binutils` の `as` に `PATH` が通っているか確認するか、`GPUCC_AS=/path/to/as` を設定してください。
- **大規模関数コンパイル時に GPU スタック不足が起きる場合**:
  HIP ビルド時は既定で `cudaLimitStackSize = 131072` バイトを確保していますが、非常に深い／巨大な関数をコンパイルする場合は `GPUCC_STACK_SIZE` 環境変数（`16384`〜`196608` バイト）で調整できます。

---

## 仕組み

1 バッチ内のすべてのソースファイルを単一のデバイスメモリバッファへ結合し、コンパイラ全工程を **10 段階の GPU パス** として全 SM / Compute Unit 上で同時並列実行します。

```mermaid
flowchart LR
    VFS["Host VFS<br/>(1x H2D copy)"] --> PP["GPU Preprocessor<br/>+ Multi-PCH"] --> LEX["9-State DFA<br/>Monoid Lexer"] --> IDX["Radix-Sort<br/>Brace Indexer"] --> DECL["GPU Decl Pass<br/>+ Dead-Code BFS"] --> CG["GPU Parse -> IR<br/>-> RegAlloc -> x86-64"] --> ELF["Parallel GPU<br/>ELF64 Emitter"]
```

- **データ並列字句解析・インデクシング**: 9 状態 DFA のモノイド並列プレフィックススキャンによりソース全体を同時にトークン化し、基数ソートに基づく括弧インデクサで関数境界とレキシカルスコープを特定します。
- **関数単位の並列コード生成**: すべての翻訳単位に含まれる全関数を Warp / Wavefront へ並列割り当てし、再帰下降パース・SSA IR 生成・最適化パス・線形スキャンレジスタ割り当て・`x86_64` 命令選択を VRAM 上で実行します。
- **Multi-PCH とデーモンモード**: 常駐デーモンが共通ヘッダを事前コンパイル済みスナップショット（`Multi-PCH`）として VRAM 上に保持し、大量の翻訳単位で重複プリプロセスを削減します。
- **ROCm / HIP Wave32 互換レイヤ**: `src/gpu_compat.cuh` により CUDA Warp プリミティブ（`__shfl_*`, `__ballot_sync`, `__any_sync`, `__all_sync`, `__activemask`）および hipCUB / rocPRIM を AMDGPU Wave32（`-mno-wavefrontsize64`）へ抽象化しています。

---

## 上流 CUDA ベンチマーク参考値

上流リポジトリ [`kklemon/gpucc`](https://github.com/kklemon/gpucc) で報告されている NVIDIA RTX 3090 vs 31-vCPU EPYC 7H12 (`-j32`) のベンチマーク結果です。

| ベンチマーク | 規模 | `gpucc` (RTX 3090) | `gcc -j32` (EPYC 7H12) | 速度比 | 検証 |
| --- | --- | --- | --- | --- | --- |
| **SQLite 3.47** | 2 files, 294K LOC | **~0.06 s** | ~3.8 s (`-O0`) | **~61×** | SQL 出力ビット完全一致 |
| **FFmpeg 7.1** | 1,891 files, 905K LOC | **~0.21 s** | ~7.5 s (`-O0`) | **~35×** | `libavutil` / `swscale` ビット完全一致 |
| **Linux 6.12.6 UP** | `x86_64`, 695 files, 614K LOC | **~0.24 s** | ~11.6 s (`-O2`) | **~47×** | QEMU でライブ起動 |
| **Linux 6.12.6 SMP** | `x86_64`, 1,648 files, 1.46M LOC | **~0.56 s** | ~27.6 s (`-O2`) | **~49×** | QEMU でライブ起動 (`-smp 2`) |

`zlib`, `Lua 5.4`, `zstd`, `mbedTLS` でも `gcc -O2` とのビット完全一致が検証されています。

---

## 制限事項

- **ターゲットアーキテクチャ**: **`x86_64` ELF64** のみ出力可能（ARM64 / RISC-V 非対応）。
- **対応言語**: **C 言語**（C99 + 一部 C11/C23 および GNU/Linux カーネル拡張）のみ対応（**C++ 非対応**）。
- **最適化水準**: `O0` / `O1` / 一部の `-O2` SSA パス（`constprop`, `copyprop`, `dce`, `mem2reg`, dead-code BFS）に対応していますが、GCC / LLVM `-O2`/`-O3` 相当の高度なベクトル化や LTO は実装していません。そのため生成される `vmlinux` / `bzImage` は `gcc -O2` より大きくなります。
- **インラインアセンブリ**: `src/host_asm_emit.hpp` 経由でホスト側の GNU `as` と連携するため GNU `binutils` が必要です。
- **デバッグ情報**: 完全な DWARF デバッグ情報の出力には非対応です。
- **ROCm 検証範囲**: ROCm 7.2.4 環境の **RDNA3 Wave32（`gfx1101`）** で動作・完全一致を確認していますが、Wave64 専用世代や他の ROCm バージョンでは `GPU_ARCH` 指定や追加検証が必要になる場合があります。

---

## 今後の予定 (Roadmap)

- 生成バイナリサイズ縮小に向けた SSA 最適化パスの拡充
- CMake / Meson / Kbuild 向け `gpucc-client` ドロップイン互換性の向上
- C23 / GNU カーネル拡張の網羅性向上

---

## ドキュメント一覧

- [README.en.md](README.en.md) — English README
- [docs/linux-7.4.md](docs/linux-7.4.md) — 公式 Linux 7.4 (`7.4.0`) CPU vs GPU 完全一致検証レポート
- [docs/rocm-hip.md](docs/rocm-hip.md) — AMD ROCm / HIP 移植設計・Ringo v4 検証記録
- [docs/architecture.md](docs/architecture.md) — コンパイラパイプライン・GPU パス設計（英語）
- [docs/benchmarks.md](docs/benchmarks.md) — 上流ベンチマーク手法と結果（英語）
- [docs/linux-kernel.md](docs/linux-kernel.md) — Linux カーネルコンパイル解説（英語）
- [docs/daemon.md](docs/daemon.md) — 常駐デーモンモード & Multi-PCH 解説（英語）

---

## ライセンス

[MIT License](LICENSE)（無保証・現状有姿で提供）。
上流プロジェクト: [`kklemon/gpucc`](https://github.com/kklemon/gpucc)
