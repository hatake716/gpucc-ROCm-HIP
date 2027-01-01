#!/usr/bin/env python3
"""
Official Vanilla Linux 7.4 (7.4.0) CPU vs. GPU Compiler Parity Harness.

Downloads/verifies unmodified upstream Linux 7.4 (`linux-7.4.tar.xz`),
builds BOTH a CPU kernel (`gcc`) and a GPU kernel (`build/gpucc` on AMD ROCm/HIP)
from the EXACT SAME `.config` (`sha256` verified byte-for-byte), links with GNU
`ld.bfd` without modifying any GPU `.o`, and compares boot + comprehensive kernel
subsystem features & deterministic SHA-256 hashes under QEMU/KVM (`-smp 2`).
"""

import argparse
import collections
import concurrent.futures
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".work" / "linux-7.4"
CPU_KDIR = WORK / "cpu-build"
GPU_KDIR = WORK / "gpu-build"
TARBALL_PATH = WORK / "linux-7.4.tar.xz"
SHARED_CONFIG = WORK / "shared.config"
MANIFEST_PATH = WORK / "c_manifest.jsonl"
EMPTY_STUB_O = WORK / "empty_rel.o"
GPUCC = ROOT / "build" / "gpucc"
GPUCC_CLIENT = ROOT / "build" / "gpucc-client"

LINUX_URL = "https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.4.tar.xz"
LINUX_SHA256 = "59e4a4492710120c2bbbb4308a230137d40e5c3addfda656ef443153f02c5db6"

EXCLUDED_CC_PREFIXES = (
    "scripts/",
    "tools/",
    "arch/x86/tools/",
    "arch/x86/boot/",
    "arch/x86/realmode/",
    "arch/x86/entry/vdso/",
    "arch/x86/purgatory/",
    "drivers/firmware/efi/libstub/",
    "rust/",
)

ENABLE_CONFIGS = [
    # Storage / Block
    "BLK_DEV_NVME",
    "VIRTIO_BLK",
    "BLK_DEV_LOOP",
    # VirtIO / HW
    "VIRTIO_PCI",
    "VIRTIO_NET",
    "VIRTIO_CONSOLE",
    "HW_RANDOM_VIRTIO",
    # Filesystems
    "EXT4_FS",
    "EXT2_FS",
    "OVERLAY_FS",
    "SQUASHFS",
    "VFAT_FS",
    "ISO9660_FS",
    "FUSE_FS",
    "TMPFS",
    # Networking
    "DUMMY",
    "IPV6",
    # Crypto & AF_ALG
    "CRYPTO_USER_API",
    "CRYPTO_USER_API_HASH",
    "CRYPTO_USER_API_SKCIPHER",
    "CRYPTO_USER_API_AEAD",
    "CRYPTO_SHA256",
    "CRYPTO_SHA512",
    "CRYPTO_AES",
    "CRYPTO_CBC",
    "CRYPTO_GCM",
    "CRYPTO_CHACHA20",
    "CRYPTO_CRC32C",
    # Linux 7.4 / Core OS
    "IO_URING",
    "NTSYNC",
    "MEMCG",
    "CGROUPS",
    "USER_NS",
    "PID_NS",
    "NET_NS",
    "IPC_NS",
    "UTS_NS",
    "SECCOMP",
    "SECCOMP_FILTER",
]

DISABLE_CONFIGS = [
    "WERROR",
    "STACKPROTECTOR",
    "STACKPROTECTOR_STRONG",
    "MITIGATION_RETPOLINE",
    "MITIGATION_SLS",
    "X86_KERNEL_IBT",
    "FTRACE",
    "TRACEPOINTS",
    "RANDOMIZE_KSTACK_OFFSET",
    "DEBUG_ENTRY",
    "STACK_VALIDATION",
    "UNWINDER_ORC",
]

FATAL_LOG_RE = re.compile(
    r"Kernel panic|Oops:|BUG:|WARNING:|Call Trace:|UBSAN:|KASAN:|segfault|Bad page|general protection fault|rcu_sched|soft lockup|hung_task"
)
BENIGN_SRSO_SUBSTR = "kernel not compiled with MITIGATION_SRSO"


def req_bin(name):
    p = shutil.which(name)
    if not p:
        raise SystemExit(f"Required tool `{name}` not found in PATH. Enter `nix develop` first.")
    return p


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def parse_depfile_and_io(args):
    src = None
    out_obj = None
    depfile = None
    has_c_flag = False
    is_pp_or_asm_only = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-c":
            has_c_flag = True
        elif a in ("-E", "-S", "-v", "--version", "-dumpversion", "-dumpmachine"):
            is_pp_or_asm_only = True
        elif a == "-o" and i + 1 < len(args):
            out_obj = args[i + 1]
            i += 1
        elif a.startswith("-Wp,-MMD,"):
            depfile = a.split(",", 2)[2]
        elif a.startswith("-Wp,-MD,"):
            depfile = a.split(",", 2)[2]
        elif a in ("-MF", "-MT", "-MQ") and i + 1 < len(args):
            if a == "-MF":
                depfile = args[i + 1]
            i += 1
        elif not a.startswith("-") and a != "-":
            if a.endswith((".c", ".S", ".s")) or a == "/dev/null":
                src = a
        i += 1
    return has_c_flag, is_pp_or_asm_only, src, out_obj, depfile


def handle_capture_cc_mode():
    real_cc = os.environ.get("GPUCC_REAL_CC") or req_bin("gcc")
    args = sys.argv[2:]
    has_c, is_pp_asm, src, out_obj, depfile = parse_depfile_and_io(args)

    norm_obj = os.path.normpath(out_obj) if out_obj else ""
    norm_src = os.path.normpath(src) if src else ""

    should_delegate = (
        not has_c
        or is_pp_asm
        or not src
        or not out_obj
        or not src.endswith(".c")
        or norm_src in ("init/version-timestamp.c", ".vmlinux.export.c")
        or norm_src.startswith(".tmp_vmlinux")
        or any(norm_obj.startswith(p) or norm_src.startswith(p) for p in EXCLUDED_CC_PREFIXES)
    )

    if should_delegate:
        os.execv(real_cc, [real_cc] + args)

    if os.environ.get("GPUCC_LINK_MODE") == "1":
        sys.stderr.write(
            f"ERROR: GPUCC_LINK_MODE=1 refused compiling kernel C TU on CPU during link: {norm_src} -> {norm_obj}\n"
        )
        sys.exit(2)

    os.makedirs(os.path.dirname(os.path.abspath(out_obj)), exist_ok=True)
    shutil.copyfile(EMPTY_STUB_O, out_obj)
    if depfile:
        os.makedirs(os.path.dirname(os.path.abspath(depfile)), exist_ok=True)
        with open(depfile, "w") as df:
            df.write(f"{out_obj}: {src}\n")

    lock_path = str(MANIFEST_PATH) + ".lock"
    rec = json.dumps({"src": norm_src, "obj": norm_obj, "args": args}) + "\n"
    with open(lock_path, "a") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        with open(MANIFEST_PATH, "a") as mf:
            mf.write(rec)
        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def ensure_empty_stub_o():
    as_bin = req_bin("as")
    WORK.mkdir(parents=True, exist_ok=True)
    asm_txt = "\t.section .note.gpucc_stub,\"\",@note\n\t.local __gpucc_stub_local\n__gpucc_stub_local:\n"
    subprocess.run([as_bin, "--64", "-o", str(EMPTY_STUB_O), "-"], input=asm_txt, text=True, check=True)


def write_capture_stub_script(path: Path):
    path.write_text(f"#!/usr/bin/env bash\nexec {shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))} --capture-cc \"$@\"\n")
    path.chmod(0o755)


def kbuild_base_args():
    return [
        "ARCH=x86_64",
        f"HOSTCC={req_bin('gcc')}",
        f"LD={req_bin('ld.bfd')}",
        f"AR={req_bin('ar')}",
        f"NM={req_bin('nm')}",
        f"STRIP={req_bin('strip')}",
        f"OBJCOPY={req_bin('objcopy')}",
        f"OBJDUMP={req_bin('objdump')}",
        f"READELF={req_bin('readelf')}",
    ]


def ensure_tarball():
    WORK.mkdir(parents=True, exist_ok=True)
    if TARBALL_PATH.exists():
        got = sha256_file(TARBALL_PATH)
        if got == LINUX_SHA256:
            print(f"    Verified existing {TARBALL_PATH} (sha256={got[:16]}...)")
            return
        print(f"    Existing tarball sha256 mismatch ({got}); removing and re-fetching...")
        TARBALL_PATH.unlink()

    fallback = ROOT / ".work" / "ringo-v4" / "linux-7.4.tar.xz"
    if fallback.exists() and sha256_file(fallback) == LINUX_SHA256:
        print(f"    Copying verified local linux-7.4.tar.xz from {fallback}...")
        shutil.copy2(fallback, TARBALL_PATH)
    else:
        curl_bin = req_bin("curl")
        print(f"    Downloading {LINUX_URL}...")
        subprocess.run([curl_bin, "-fsSL", "-o", str(TARBALL_PATH), LINUX_URL], check=True)

    got = sha256_file(TARBALL_PATH)
    if got != LINUX_SHA256:
        raise SystemExit(f"SHA-256 mismatch for {TARBALL_PATH}: got {got}, expected {LINUX_SHA256}")
    print(f"    Verified official linux-7.4.tar.xz SHA-256={got}")


def phase_prepare():
    print("==> Phase 1 (prepare): Fetching & extracting official vanilla Linux 7.4...")
    ensure_tarball()
    tar_bin = req_bin("tar")
    make_bin = req_bin("make")
    gcc_bin = req_bin("gcc")

    for d in (CPU_KDIR, GPU_KDIR):
        print(f"    Extracting vanilla linux-7.4 into {d}...")
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True, exist_ok=True)
        subprocess.run([tar_bin, "-xf", str(TARBALL_PATH), "--strip-components=1", "-C", str(d)], check=True)

    print("    Generating unified x86_64 .config in cpu-build...")
    kargs = kbuild_base_args() + [f"CC={gcc_bin}"]
    subprocess.run([make_bin] + kargs + ["x86_64_defconfig"], cwd=CPU_KDIR, check=True)

    cfg_cmd = [str(CPU_KDIR / "scripts/config"), "--file", str(CPU_KDIR / ".config")]
    for opt in ENABLE_CONFIGS:
        cfg_cmd.extend(["--enable", opt])
    for opt in DISABLE_CONFIGS:
        cfg_cmd.extend(["--disable", opt])
    cfg_cmd.extend(["--enable", "UNWINDER_FRAME_POINTER"])
    subprocess.run(cfg_cmd, cwd=CPU_KDIR, check=True)

    subprocess.run([make_bin] + kargs + ["olddefconfig"], cwd=CPU_KDIR, check=True)

    cpu_cfg = CPU_KDIR / ".config"
    gpu_cfg = GPU_KDIR / ".config"
    shutil.copy2(cpu_cfg, SHARED_CONFIG)
    shutil.copy2(cpu_cfg, gpu_cfg)

    cpu_sha = sha256_file(cpu_cfg)
    gpu_sha = sha256_file(gpu_cfg)
    if cpu_sha != gpu_sha:
        raise SystemExit(f".config mismatch immediately after copy! {cpu_sha} != {gpu_sha}")

    cfg_text = cpu_cfg.read_text()
    missing_enabled = [opt for opt in ENABLE_CONFIGS if f"CONFIG_{opt}=y" not in cfg_text]
    if missing_enabled:
        print(f"    WARNING: Options not =y after olddefconfig: {missing_enabled}")
    print(f"    Unified .config locked: sha256={cpu_sha}")


def phase_cpu():
    if not (CPU_KDIR / ".config").exists():
        raise SystemExit(f"Missing {CPU_KDIR / '.config'}; run --phase prepare first")

    make_bin = req_bin("make")
    gcc_bin = req_bin("gcc")
    jobs = str(os.cpu_count() or 8)
    kargs = kbuild_base_args() + [f"CC={gcc_bin}"]

    print(f"==> Phase 2 (cpu): Building official Linux 7.4 bzImage with gcc (-j{jobs})...")
    t0 = time.perf_counter()
    subprocess.run([make_bin, f"-j{jobs}"] + kargs + ["bzImage"], cwd=CPU_KDIR, check=True)
    dt = time.perf_counter() - t0

    bz = CPU_KDIR / "arch/x86/boot/bzImage"
    vm = CPU_KDIR / "vmlinux"
    if not bz.exists() or not vm.exists():
        raise SystemExit("CPU build did not produce vmlinux/bzImage")

    cpu_cfg_sha = sha256_file(CPU_KDIR / ".config")
    if SHARED_CONFIG.exists() and cpu_cfg_sha != sha256_file(SHARED_CONFIG):
        raise SystemExit("CPU .config drifted during Kbuild!")

    gcc_ver = subprocess.check_output([gcc_bin, "--version"], text=True).splitlines()[0].strip()
    ld_ver = subprocess.check_output([req_bin("ld.bfd"), "--version"], text=True).splitlines()[0].strip()

    report_path = WORK / "cpu_report.json"
    rep = json.loads(report_path.read_text()) if report_path.exists() else {}
    rep.update({
        "kbuild_wall_s": round(dt, 3),
        "vmlinux_bytes": vm.stat().st_size,
        "bzimage_bytes": bz.stat().st_size,
        "config_sha256": cpu_cfg_sha,
        "gcc_version": gcc_ver,
        "ld_version": ld_ver,
    })
    report_path.write_text(json.dumps(rep, indent=2))
    print(f"==> CPU bzImage ready in {dt:.2f}s: vmlinux={vm.stat().st_size:,} B, bzImage={bz.stat().st_size:,} B")


def phase_capture():
    if not (GPU_KDIR / ".config").exists():
        raise SystemExit(f"Missing {GPU_KDIR / '.config'}; run --phase prepare first")

    ensure_empty_stub_o()
    stub_cc = WORK / "capture_cc.sh"
    write_capture_stub_script(stub_cc)
    if MANIFEST_PATH.exists():
        MANIFEST_PATH.unlink()

    make_bin = req_bin("make")
    gcc_bin = req_bin("gcc")
    ar_bin = req_bin("ar")
    jobs = str(os.cpu_count() or 8)

    env = os.environ.copy()
    env["GPUCC_REAL_CC"] = gcc_bin

    kargs_cap = kbuild_base_args() + [f"CC={stub_cc}"]
    kargs_real = kbuild_base_args() + [f"CC={gcc_bin}"]

    print(f"==> Phase 3 (capture): Capturing all built-in C TUs in gpu-build (-j{jobs})...")
    t0 = time.perf_counter()
    subprocess.run([make_bin, f"-j{jobs}"] + kargs_cap + ["vmlinux_a"], cwd=GPU_KDIR, env=env, check=True)
    dt1 = time.perf_counter() - t0
    t1 = time.perf_counter()
    subprocess.run([make_bin, f"-j{jobs}"] + kargs_real + ["arch/x86/kernel/vmlinux.lds"], cwd=GPU_KDIR, check=True)
    dt2 = time.perf_counter() - t1

    if SHARED_CONFIG.exists() and sha256_file(GPU_KDIR / ".config") != sha256_file(SHARED_CONFIG):
        raise SystemExit("GPU .config drifted during capture!")

    members = []
    seen_objs = set()
    for arc_rel in ("vmlinux.a", "lib/lib.a", "arch/x86/lib/lib.a"):
        arc_p = GPU_KDIR / arc_rel
        if not arc_p.exists():
            continue
        out = subprocess.check_output([ar_bin, "t", str(arc_p)], cwd=GPU_KDIR, text=True)
        for m in out.splitlines():
            m = m.strip()
            if not m:
                continue
            p_abs = Path(m) if m.startswith("/") else (GPU_KDIR / m)
            rel = os.path.normpath(str(p_abs.relative_to(GPU_KDIR)))
            if rel in seen_objs:
                continue
            seen_objs.add(rel)
            members.append((arc_rel, rel))

    manifest_map = {}
    if MANIFEST_PATH.exists():
        for line in MANIFEST_PATH.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            manifest_map[r["obj"]] = r

    c_objs = []
    non_c_objs = []
    for arc, obj in members:
        if obj in manifest_map:
            c_objs.append((arc, obj, manifest_map[obj]))
        else:
            non_c_objs.append((arc, obj))

    print(f"    Captured in {dt1 + dt2:.2f}s: total={len(members)}, built-in C={len(c_objs)}, non-C(.S/special)={len(non_c_objs)}")
    (WORK / "builtin_c_tus.json").write_text(
        json.dumps([{"arc": a, "obj": o, "src": r["src"], "args": r["args"]} for a, o, r in c_objs], indent=2)
    )
    (WORK / "builtin_non_c.json").write_text(
        json.dumps([{"arc": a, "obj": o} for a, o in non_c_objs], indent=2)
    )


def stem_ident(src_rel):
    s = Path(src_rel).stem
    return "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in s)


def parse_kbuild_tu_flags(args, src_rel):
    non_inc = []
    incs = []
    meta = {
        "basename": "",
        "modname": "",
        "modident": "",
        "modfile": "",
    }
    i = 0
    keep_single = {
        "-nostdinc",
        "-funsigned-char",
        "-fsigned-char",
        "-mno-sse",
        "-mno-sse2",
        "-mno-red-zone",
        "-fno-PIE",
        "-fno-pie",
    }
    inc_slot = None

    def record_inc(flag_kind, dir_val):
        nonlocal inc_slot
        if inc_slot is None:
            inc_slot = len(non_inc)
            non_inc.append("__INC_PLACEHOLDER__")
        incs.append((flag_kind, dir_val))

    def rewrite_kbuild_def(body):
        for prefix, mkey, macro_tok in (
            ("KBUILD_BASENAME=", "basename", "__GPUCC_TU_BASENAME__"),
            ("KBUILD_MODNAME=", "modname", "__GPUCC_TU_MODNAME__"),
            ("__KBUILD_MODNAME=", "modident", "__GPUCC_TU_MODIDENT__"),
            ("KBUILD_MODFILE=", "modfile", "__GPUCC_TU_MODFILE__"),
        ):
            if body.startswith(prefix):
                rhs = body[len(prefix):]
                if "\t" not in rhs and "\n" not in rhs:
                    meta[mkey] = rhs
                    return prefix + macro_tok
                return body
        return body

    while i < len(args):
        a = args[i]
        if a in keep_single or a.startswith("-mcmodel=") or a.startswith("-std="):
            non_inc.append(a)
        elif a in ("-I", "-isystem", "-D", "-U", "-include", "-imacros") and i + 1 < len(args):
            val = args[i + 1]
            if a in ("-I", "-isystem"):
                if "/lib/clang/" in val or "/lib/gcc/" in val or "/include-fixed" in val:
                    i += 2
                    continue
                record_inc(a, val)
                i += 2
                continue
            if a == "-D":
                if val == "WARN_CONTEXT_ANALYSIS":
                    i += 2
                    continue
                val = rewrite_kbuild_def(val)
            non_inc.extend([a, val])
            i += 1
        elif a.startswith(("-I", "-isystem", "-D", "-U")):
            if a.startswith(("-I", "-isystem")):
                if "/lib/clang/" in a or "/lib/gcc/" in a or "/include-fixed" in a:
                    i += 1
                    continue
                pref = "-isystem" if a.startswith("-isystem") else "-I"
                record_inc(pref, a[len(pref):])
                i += 1
                continue
            if a == "-DWARN_CONTEXT_ANALYSIS":
                i += 1
                continue
            if a.startswith("-D"):
                a = "-D" + rewrite_kbuild_def(a[2:])
            non_inc.append(a)
        i += 1

    non_inc.extend(["-D__GNUC__=13", "-D__GNUC_MINOR__=3", "-D__GNUC_PATCHLEVEL__=0"])
    return tuple(non_inc), tuple(incs), meta


def group_tus_for_manifest(tus):
    by_non_inc = collections.defaultdict(list)
    for it in tus:
        non_inc, incs, meta = parse_kbuild_tu_flags(it["args"], it["src"])
        by_non_inc[non_inc].append((it, incs, meta))

    raw_groups = collections.defaultdict(list)
    for non_inc, entries in by_non_inc.items():
        base_incs = collections.Counter(incs for _, incs, _ in entries).most_common(1)[0][0]
        base_len = len(base_incs)

        def build_flg(shared_incs):
            out = []
            flat_inc = [x for pair in shared_incs for x in pair]
            placed = False
            for tok in non_inc:
                if tok == "__INC_PLACEHOLDER__":
                    out.extend(flat_inc)
                    placed = True
                else:
                    out.append(tok)
            if not placed:
                out = flat_inc + out
            return tuple(out)

        base_flg = build_flg(base_incs)
        for it, incs, meta in entries:
            m = dict(meta)
            if len(incs) >= base_len and incs[:base_len] == base_incs:
                m["extra_inc_dirs"] = [val for _, val in incs[base_len:]]
                raw_groups[base_flg].append((it, m))
            else:
                m["extra_inc_dirs"] = []
                raw_groups[build_flg(incs)].append((it, m))

    ordered = []
    for flg, items_meta in sorted(raw_groups.items(), key=lambda kv: (-len(kv[1]), kv[1][0][0]["src"])):
        sub_batches = []
        seen_per_batch = []
        for entry in items_meta:
            src_key = os.path.normpath(entry[0]["src"])
            placed = False
            for sb, seen in zip(sub_batches, seen_per_batch):
                if src_key not in seen:
                    seen.add(src_key)
                    sb.append(entry)
                    placed = True
                    break
            if not placed:
                sub_batches.append([entry])
                seen_per_batch.append({src_key})
        for sb in sub_batches:
            ordered.append((flg, sb))
    ordered.sort(key=lambda kv: (-len(kv[1]), kv[1][0][0]["src"]))
    return ordered


def parse_gpucc_profile(text):
    res = {}
    m = re.search(
        r"Arch=(\w+) TUs=(\d+) Waves=(\d+) Funcs=(\d+) Tokens=(\d+) PP=([\d.]+)MB Code=([\d.]+)KB",
        text,
    )
    if m:
        res["tus"] = int(m.group(2))
        res["waves"] = int(m.group(3))
        res["funcs"] = int(m.group(4))
        res["tokens"] = int(m.group(5))
        res["pp_mb"] = float(m.group(6))
        res["code_kb"] = float(m.group(7))
    for k, v in re.findall(r"([A-Za-z0-9_+()]+)=([\d.]+)ms", text):
        res[k] = float(v)
    return res


def gpu_env():
    env = os.environ.copy()
    env["GPUCC_AS"] = req_bin("as")
    return env


def run_gpucc_batch(exe, flg, items_meta, out_dir, sock_path=None, timeout_s=180):
    out_dir.mkdir(parents=True, exist_ok=True)
    srcs = [it["src"] for it, _ in items_meta]
    outs = expected_obj_paths(srcs, out_dir)
    tsv_lines = []
    for (it, meta), out_p in zip(items_meta, outs):
        cols = [
            it["src"],
            str(out_p),
            meta["basename"],
            meta["modname"],
            meta["modident"],
            meta["modfile"],
        ] + meta.get("extra_inc_dirs", [])
        tsv_lines.append("\t".join(cols))
    tsv_path = out_dir / "tu_manifest.tsv"
    tsv_path.write_text("\n".join(tsv_lines) + "\n")

    cmd = [str(exe)]
    if sock_path is not None:
        cmd.extend(["--daemon-sock", str(sock_path)])
    cmd.extend(["--arch=D", "--profile", "--batch-size", "320"])
    cmd.extend(list(flg))
    cmd.extend(["--tu-manifest", str(tsv_path)])
    t0 = time.perf_counter()
    r = subprocess.run(cmd, cwd=GPU_KDIR, env=gpu_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout_s)
    dt = time.perf_counter() - t0
    return r, dt


def expected_obj_paths(srcs, out_dir):
    stem_counts = collections.Counter(Path(s).stem for s in srcs)
    res = []
    for idx, s in enumerate(srcs):
        st = Path(s).stem
        name = f"{idx:04d}_{st}.o" if stem_counts[st] > 1 else f"{st}.o"
        res.append(out_dir / name)
    return res


def _bench_cpu_c_compile(c_tus):
    """Apples-to-apples pure C compilation benchmark on CPU with gcc -O2 -j$(nproc)."""
    gcc_bin = req_bin("gcc")
    jobs = os.cpu_count() or 8
    bench_dir = WORK / "cpu_bench_objs"
    shutil.rmtree(bench_dir, ignore_errors=True)
    bench_dir.mkdir(parents=True, exist_ok=True)

    tasks = []
    for idx, it in enumerate(c_tus):
        args = []
        skip_next = False
        for a in it["args"]:
            if skip_next:
                skip_next = False
                continue
            if a == "-o":
                skip_next = True
                continue
            if a.startswith(("-Wp,-MMD,", "-Wp,-MD,")):
                continue
            if a == "-MF" or a == "-MT" or a == "-MQ":
                skip_next = True
                continue
            args.append(a)
        dst = bench_dir / f"{idx:04d}.o"
        tasks.append((it["src"], [gcc_bin] + args + ["-o", str(dst)]))

    def compile_one(task):
        src, cmd = task
        r = subprocess.run(cmd, cwd=CPU_KDIR, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return r.returncode, src, r.stderr.decode("utf-8", "ignore")[-300:]

    print(f"==> Benchmarking pure CPU C compile (gcc -O2 -j{jobs}) across {len(tasks)} TUs...")
    t0 = time.perf_counter()
    fails = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as ex:
        for rc, src, err in ex.map(compile_one, tasks):
            if rc != 0:
                fails.append((src, rc, err))
    dt = time.perf_counter() - t0
    shutil.rmtree(bench_dir, ignore_errors=True)
    if fails:
        raise SystemExit(f"CPU C compile benchmark failed on {len(fails)} TUs: {fails[:3]}")

    rep_p = WORK / "cpu_report.json"
    rep = json.loads(rep_p.read_text()) if rep_p.exists() else {}
    rep["cpu_c_compile_s"] = round(dt, 3)
    rep["cpu_c_tus"] = len(tasks)
    rep["cpu_c_jobs"] = jobs
    rep_p.write_text(json.dumps(rep, indent=2))
    print(f"    CPU pure C compile ({len(tasks)} TUs, -j{jobs}): {dt:.2f}s")
    return dt


def phase_gpu():
    c_path = WORK / "builtin_c_tus.json"
    if not c_path.exists():
        raise SystemExit(f"Missing {c_path}; run --phase capture first")
    if not GPUCC.exists() or not GPUCC_CLIENT.exists():
        raise SystemExit(f"Missing {GPUCC} or {GPUCC_CLIENT}; run `make -j$(nproc)` first")

    c_tus = json.loads(c_path.read_text())
    comp_dir = WORK / "compile_objs"
    shutil.rmtree(comp_dir, ignore_errors=True)
    comp_dir.mkdir(parents=True)

    sock_path = WORK / "gpucc.sock"
    if sock_path.exists():
        sock_path.unlink()

    ordered = group_tus_for_manifest(c_tus)
    print(f"==> Phase 4 (gpu): Compiling {len(c_tus)} built-in C TUs across {len(ordered)} flag groups on RX 7800 XT...")

    compiled_map = {}
    failures = []
    group_stats = []
    t_warm_start = time.perf_counter()

    try:
        for g_idx, (flg, gitems) in enumerate(ordered):
            gdir = comp_dir / f"g{g_idx:04d}"
            srcs = [it["src"] for it, _ in gitems]
            try:
                r, dt = run_gpucc_batch(GPUCC_CLIENT, flg, gitems, gdir, sock_path=sock_path, timeout_s=180)
                rc = r.returncode
            except subprocess.TimeoutExpired:
                r = None
                rc = -9
                dt = 180.0

            prof = parse_gpucc_profile(r.stdout) if (r and r.stdout) else {}
            if rc == 0:
                outs = expected_obj_paths(srcs, gdir)
                missing = [it["src"] for (it, _), p in zip(gitems, outs) if not p.exists()]
                if not missing:
                    for (it, _), p in zip(gitems, outs):
                        compiled_map[it["obj"]] = p
                    group_stats.append({"group": g_idx, "tus": len(srcs), "rc": 0, "wall_s": round(dt, 4), "prof": prof})
                    if g_idx < 5 or (g_idx + 1) % 25 == 0 or g_idx == len(ordered) - 1:
                        print(f"  [group {g_idx:3d}/{len(ordered)}] {len(srcs):4d} TUs OK in {dt:.3f}s (GPU={prof.get('GPU_Total', 0):.1f}ms)")
                    continue
                print(f"  [group {g_idx:3d}] rc=0 but missing {len(missing)} objs! Retrying per-TU...")
            else:
                err_tail = (r.stderr or r.stdout or "TIMEOUT").strip()[-400:] if r else "TIMEOUT"
                print(f"  [group {g_idx:3d}] FAILED ({len(srcs)} TUs, rc={rc}, {dt:.2f}s): {err_tail}")

            for s_idx, entry in enumerate(gitems):
                it, _ = entry
                sdir = gdir / f"iso_{s_idx:04d}"
                try:
                    sr, sdt = run_gpucc_batch(GPUCC_CLIENT, flg, [entry], sdir, sock_path=sock_path, timeout_s=30)
                    src_rc = sr.returncode
                except subprocess.TimeoutExpired:
                    sr = None
                    src_rc = -9
                    sdt = 30.0
                out_p = expected_obj_paths([it["src"]], sdir)[0]
                if src_rc == 0 and out_p.exists():
                    compiled_map[it["obj"]] = out_p
                else:
                    msg = (sr.stderr or sr.stdout or "TIMEOUT").strip()[-800:] if sr else "TIMEOUT"
                    failures.append({"src": it["src"], "obj": it["obj"], "rc": src_rc, "err": msg})
                    print(f"    FAIL TU: {it['src']} (rc={src_rc}): {msg.splitlines()[-1] if msg else ''}")
    finally:
        subprocess.run(
            [str(GPUCC_CLIENT), "--daemon-sock", str(sock_path), "--daemon-stop"],
            cwd=GPU_KDIR, env=gpu_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    warm_total_s = time.perf_counter() - t_warm_start
    print(f"==> GPU compile finished: {len(compiled_map)}/{len(c_tus)} TUs OK, {len(failures)} failed, warm_daemon_total={warm_total_s:.2f}s")

    cold_dir = WORK / "bench_cold"
    shutil.rmtree(cold_dir, ignore_errors=True)
    cold_flg, cold_items = ordered[0]
    cold_srcs = [it["src"] for it, _ in cold_items]
    cold_r, cold_dt = run_gpucc_batch(GPUCC, cold_flg, cold_items, cold_dir, sock_path=None, timeout_s=180)
    cold_prof = parse_gpucc_profile(cold_r.stdout) if cold_r.stdout else {}
    print(f"==> Group 0 ({len(cold_srcs)} TUs) benchmark: cold={cold_dt:.3f}s (GPU={cold_prof.get('GPU_Total', 0):.1f}ms) vs warm={group_stats[0]['wall_s'] if group_stats else -1:.3f}s")

    report = {
        "total_tus": len(c_tus),
        "gpu_ok": len(compiled_map),
        "gpu_fail": len(failures),
        "warm_daemon_total_s": round(warm_total_s, 3),
        "group0_cold_s": round(cold_dt, 3),
        "group0_cold_rc": cold_r.returncode,
        "group0_cold_prof": cold_prof,
        "groups": group_stats,
        "failures": failures,
    }
    (WORK / "compile_report.json").write_text(json.dumps(report, indent=2))

    if failures:
        raise SystemExit(f"{len(failures)} TUs failed GPU compilation; inspect {WORK / 'compile_report.json'}")

    sha_map = {}
    for obj_rel, src_obj in compiled_map.items():
        dst = GPU_KDIR / obj_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_obj, dst)
        sha_map[obj_rel] = sha256_file(dst)

    objtool_bin = GPU_KDIR / "tools/objtool/objtool"
    if objtool_bin.exists():
        def run_ot(obj_rel):
            p = str(GPU_KDIR / obj_rel)
            r = subprocess.run(
                [str(objtool_bin), "--hacks=jump_label", "--hacks=noinstr", "--static-call", "--uaccess", p],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            return obj_rel, r.returncode, r.stderr.strip()

        ot_t0 = time.perf_counter()
        ot_fails = []
        ot_warns = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=os.cpu_count() or 8) as ex:
            for obj_rel, rc, err in ex.map(run_ot, sorted(compiled_map.keys())):
                if rc != 0:
                    ot_fails.append((obj_rel, rc, err))
                elif err:
                    ot_warns += 1
                sha_map[obj_rel] = sha256_file(GPU_KDIR / obj_rel)
        ot_dt = time.perf_counter() - ot_t0
        print(f"==> objtool pass finished in {ot_dt:.2f}s: fail={len(ot_fails)}, warn_files={ot_warns}/{len(compiled_map)}")
        for obj_rel, rc, err in ot_fails[:15]:
            print(f"  objtool FAIL {obj_rel} rc={rc}: {err[:250]}")
        if ot_fails:
            raise SystemExit(f"objtool failed on {len(ot_fails)} GPU objects")

    (WORK / "gpu_objs_sha256.json").write_text(json.dumps(sha_map, indent=2))

    # Measure apples-to-apples pure CPU C compile time if not yet recorded
    cpu_rep_p = WORK / "cpu_report.json"
    cpu_rep = json.loads(cpu_rep_p.read_text()) if cpu_rep_p.exists() else {}
    if "cpu_c_compile_s" not in cpu_rep and (CPU_KDIR / ".config").exists():
        _bench_cpu_c_compile(c_tus)


def check_vmlinux_o_relocs(vmlinux_o: Path):
    """Verify vmlinux.o has zero true symless (symbol index 0 / missing name) non-NONE relocations."""
    readelf_bin = req_bin("readelf")
    # Run readelf -rW and check lines starting with hex offset + info; section-relative relocs have symbol names.
    p = subprocess.Popen([readelf_bin, "-rW", str(vmlinux_o)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    true_symless = 0
    examples = []
    assert p.stdout is not None
    for ln in p.stdout:
        parts = ln.split()
        # Data rows start with 16-hex offset and 16-hex info and relocation type like R_X86_64_*
        if len(parts) >= 4 and len(parts[0]) == 16 and parts[2].startswith("R_X86_64_"):
            rtype = parts[2]
            if rtype in ("R_X86_64_NONE", "R_X86_64_RELATIVE"):
                continue
            # Normal rows have: offset info type sym_value sym_name [+ addend]
            # True symless reloc has sym_value=0000000000000000 and missing/empty sym_name (e.g. "+ 0" or len < 5)
            if len(parts) < 5 or parts[4] in ("+", "-"):
                true_symless += 1
                if len(examples) < 10:
                    examples.append(ln.strip())
    rc = p.wait()
    if rc != 0:
        err = p.stderr.read() if p.stderr else ""
        raise SystemExit(f"readelf -rW failed on {vmlinux_o}: {err[:400]}")
    return true_symless, examples


def phase_link():
    sha_path = WORK / "gpu_objs_sha256.json"
    if not sha_path.exists():
        raise SystemExit(f"Missing {sha_path}; run --phase gpu first")
    pre_sha = json.loads(sha_path.read_text())

    for obj_rel, expected in pre_sha.items():
        p = GPU_KDIR / obj_rel
        if not p.exists() or sha256_file(p) != expected:
            raise SystemExit(f"Pre-link SHA-256 mismatch on {obj_rel}; re-run --phase gpu")

    stub_cc = WORK / "capture_cc.sh"
    write_capture_stub_script(stub_cc)

    for rel in ("built-in-fixup.a", "vmlinux.a", "vmlinux.o", "vmlinux.unstripped", "vmlinux", "arch/x86/boot/bzImage"):
        p = GPU_KDIR / rel
        if p.exists():
            p.unlink()

    make_bin = req_bin("make")
    jobs = str(os.cpu_count() or 8)
    env = os.environ.copy()
    env["GPUCC_REAL_CC"] = req_bin("gcc")
    env["GPUCC_LINK_MODE"] = "1"

    kargs = kbuild_base_args() + [f"CC={stub_cc}"]
    print(f"==> Phase 5 (link): Linking {len(pre_sha)} GPU-compiled C objects + .S objects into bzImage...")
    t0 = time.perf_counter()
    subprocess.run([make_bin, f"-j{jobs}"] + kargs + ["bzImage"], cwd=GPU_KDIR, env=env, check=True)
    dt = time.perf_counter() - t0

    bz = GPU_KDIR / "arch/x86/boot/bzImage"
    vm = GPU_KDIR / "vmlinux"
    vmo = GPU_KDIR / "vmlinux.o"
    if not bz.exists() or not vm.exists():
        raise SystemExit("bzImage/vmlinux was not produced!")

    changed = []
    for obj_rel, expected in pre_sha.items():
        p = GPU_KDIR / obj_rel
        if not p.exists() or sha256_file(p) != expected:
            changed.append(obj_rel)
    if changed:
        raise SystemExit(f"ERROR: {len(changed)} GPU objects overwritten during link (first 5: {changed[:5]})")

    true_symless, ex_symless = check_vmlinux_o_relocs(vmo) if vmo.exists() else (0, [])
    if true_symless > 0:
        raise SystemExit(f"ERROR: true_symless={true_symless} in vmlinux.o! Examples: {ex_symless[:5]}")

    link_info = {
        "link_wall_s": round(dt, 3),
        "gpu_objs_verified": len(pre_sha),
        "gpu_objs_overwritten": 0,
        "true_symless": true_symless,
        "vmlinux_bytes": vm.stat().st_size,
        "bzimage_bytes": bz.stat().st_size,
    }
    (WORK / "link_report.json").write_text(json.dumps(link_info, indent=2))
    print(
        f"==> Link succeeded in {dt:.2f}s! vmlinux={vm.stat().st_size:,} B, bzImage={bz.stat().st_size:,} B, "
        f"verified {len(pre_sha)}/{len(pre_sha)} GPU .o SHA256s untouched, true_symless={true_symless}"
    )


LINUX74_VERIFY_C = r'''
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/if_alg.h>
#include <linux/seccomp.h>
#include <netinet/in.h>
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/eventfd.h>
#include <sys/ioctl.h>
#include <sys/ipc.h>
#include <sys/mman.h>
#include <sys/msg.h>
#include <sys/prctl.h>
#include <sys/shm.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/timerfd.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifndef SOL_ALG
#define SOL_ALG 279
#endif
#ifndef AF_ALG
#define AF_ALG 38
#endif
#ifndef FUTEX_WAIT
#define FUTEX_WAIT 0
#endif
#ifndef FUTEX_WAKE
#define FUTEX_WAKE 1
#endif

/* Exact Linux 7.4 include/uapi/linux/ntsync.h definitions */
struct k_ntsync_sem_args {
    uint32_t count;
    uint32_t max;
};
struct k_ntsync_wait_args {
    uint64_t timeout;
    uint64_t objs;
    uint32_t count;
    uint32_t index;
    uint32_t flags;
    uint32_t owner;
    uint32_t alert;
    uint32_t pad;
};
#define K_NTSYNC_IOC_CREATE_SEM  _IOW('N', 0x80, struct k_ntsync_sem_args)
#define K_NTSYNC_IOC_SEM_RELEASE _IOWR('N', 0x81, uint32_t)
#define K_NTSYNC_IOC_WAIT_ANY    _IOWR('N', 0x82, struct k_ntsync_wait_args)
#define K_NTSYNC_IOC_SEM_READ    _IOR('N', 0x8b, struct k_ntsync_sem_args)

/* Exact Linux 7.4 include/uapi/linux/io_uring.h definitions */
struct k_io_sqring_offsets {
    uint32_t head;
    uint32_t tail;
    uint32_t ring_mask;
    uint32_t ring_entries;
    uint32_t flags;
    uint32_t dropped;
    uint32_t array;
    uint32_t resv1;
    uint64_t user_addr;
};
struct k_io_cqring_offsets {
    uint32_t head;
    uint32_t tail;
    uint32_t ring_mask;
    uint32_t ring_entries;
    uint32_t overflow;
    uint32_t cqes;
    uint32_t flags;
    uint32_t resv1;
    uint64_t user_addr;
};
struct k_io_uring_params {
    uint32_t sq_entries;
    uint32_t cq_entries;
    uint32_t flags;
    uint32_t sq_thread_cpu;
    uint32_t sq_thread_idle;
    uint32_t features;
    uint32_t wq_fd;
    uint32_t resv[3];
    struct k_io_sqring_offsets sq_off;
    struct k_io_cqring_offsets cq_off;
};
struct k_io_uring_sqe {
    uint8_t  opcode;
    uint8_t  flags;
    uint16_t ioprio;
    int32_t  fd;
    uint64_t off;
    uint64_t addr;
    uint32_t len;
    uint32_t op_flags;
    uint64_t user_data;
    uint16_t buf_index;
    uint16_t personality;
    int32_t  splice_fd_in;
    uint64_t addr3;
    uint64_t __pad2;
};
struct k_io_uring_cqe {
    uint64_t user_data;
    int32_t  res;
    uint32_t flags;
};
#define K_IORING_OFF_SQ_RING 0ULL
#define K_IORING_OFF_CQ_RING 0x8000000ULL
#define K_IORING_OFF_SQES    0x10000000ULL
#define K_IORING_ENTER_GETEVENTS (1U << 0)
#define K_IORING_OP_NOP   0
#define K_IORING_OP_READ  22
#define K_IORING_OP_WRITE 23

/* Minimal self-contained RFC 6234 SHA-256 */
typedef struct {
    uint32_t state[8];
    uint64_t bitlen;
    uint8_t  data[64];
    size_t   datalen;
} sha256_ctx;

static inline uint32_t rotr32(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }

static void sha256_transform(sha256_ctx *ctx, const uint8_t d[64]) {
    static const uint32_t k[64] = {
        0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
        0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
        0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
        0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
        0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
        0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
        0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
        0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
    };
    uint32_t m[64];
    for (int i = 0; i < 16; i++) {
        m[i] = ((uint32_t)d[i*4] << 24) | ((uint32_t)d[i*4+1] << 16) |
               ((uint32_t)d[i*4+2] << 8) | ((uint32_t)d[i*4+3]);
    }
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = rotr32(m[i-15], 7) ^ rotr32(m[i-15], 18) ^ (m[i-15] >> 3);
        uint32_t s1 = rotr32(m[i-2], 17) ^ rotr32(m[i-2], 19) ^ (m[i-2] >> 10);
        m[i] = m[i-16] + s0 + m[i-7] + s1;
    }
    uint32_t a=ctx->state[0], b=ctx->state[1], c=ctx->state[2], d0=ctx->state[3];
    uint32_t e=ctx->state[4], f=ctx->state[5], g=ctx->state[6], h=ctx->state[7];
    for (int i = 0; i < 64; i++) {
        uint32_t S1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t temp1 = h + S1 + ch + k[i] + m[i];
        uint32_t S0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
        uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        uint32_t temp2 = S0 + maj;
        h = g; g = f; f = e; e = d0 + temp1;
        d0 = c; c = b; b = a; a = temp1 + temp2;
    }
    ctx->state[0]+=a; ctx->state[1]+=b; ctx->state[2]+=c; ctx->state[3]+=d0;
    ctx->state[4]+=e; ctx->state[5]+=f; ctx->state[6]+=g; ctx->state[7]+=h;
}

static void sha256_init(sha256_ctx *ctx) {
    ctx->datalen = 0;
    ctx->bitlen = 0;
    ctx->state[0]=0x6a09e667; ctx->state[1]=0xbb67ae85; ctx->state[2]=0x3c6ef372; ctx->state[3]=0xa54ff53a;
    ctx->state[4]=0x510e527f; ctx->state[5]=0x9b05688c; ctx->state[6]=0x1f83d9ab; ctx->state[7]=0x5be0cd19;
}

static void sha256_update(sha256_ctx *ctx, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    for (size_t i = 0; i < len; i++) {
        ctx->data[ctx->datalen++] = p[i];
        if (ctx->datalen == 64) {
            sha256_transform(ctx, ctx->data);
            ctx->bitlen += 512;
            ctx->datalen = 0;
        }
    }
}

static void sha256_hex(sha256_ctx *ctx, char out[65]) {
    size_t i = ctx->datalen;
    if (ctx->datalen < 56) {
        ctx->data[i++] = 0x80;
        while (i < 56) ctx->data[i++] = 0;
    } else {
        ctx->data[i++] = 0x80;
        while (i < 64) ctx->data[i++] = 0;
        sha256_transform(ctx, ctx->data);
        memset(ctx->data, 0, 56);
    }
    ctx->bitlen += ctx->datalen * 8ULL;
    for (int j = 0; j < 8; j++) ctx->data[63 - j] = (uint8_t)(ctx->bitlen >> (j * 8));
    sha256_transform(ctx, ctx->data);
    for (int j = 0; j < 8; j++) sprintf(out + j * 8, "%08x", ctx->state[j]);
    out[64] = '\0';
}

static void sha256_buf_hex(const void *buf, size_t len, char out[65]) {
    sha256_ctx ctx;
    sha256_init(&ctx);
    sha256_update(&ctx, buf, len);
    sha256_hex(&ctx, out);
}

static int write_all(int fd, const uint8_t *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        ssize_t n = write(fd, buf + off, len - off);
        if (n < 0) { if (errno == EINTR) continue; return -1; }
        off += (size_t)n;
    }
    return 0;
}

static int read_all(int fd, uint8_t *buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        ssize_t n = read(fd, buf + off, len - off);
        if (n < 0) { if (errno == EINTR) continue; return -1; }
        if (n == 0) return -1;
        off += (size_t)n;
    }
    return 0;
}

static void test_virtio_rng(void) {
    int fd = open("/dev/hwrng", O_RDONLY);
    if (fd < 0) { printf("TEST:VIRTIO_RNG=FAIL\n"); return; }
    uint8_t buf[64] = {0};
    int ok = (read_all(fd, buf, sizeof(buf)) == 0);
    close(fd);
    int nz = 0;
    for (size_t i = 0; i < sizeof(buf); i++) nz |= (buf[i] != 0);
    printf("TEST:VIRTIO_RNG=%s\n", (ok && nz) ? "PASS" : "FAIL");
}

static void test_ntsync(void) {
    int fd = open("/dev/ntsync", O_RDWR);
    if (fd < 0) { printf("TEST:NTSYNC=FAIL\n"); return; }
    struct k_ntsync_sem_args sa = { .count = 0, .max = 2 };
    int sem = ioctl(fd, K_NTSYNC_IOC_CREATE_SEM, &sa);
    if (sem < 0) { close(fd); printf("TEST:NTSYNC=FAIL\n"); return; }
    uint32_t rel = 1, prev = 999;
    int r1 = ioctl(sem, K_NTSYNC_IOC_SEM_RELEASE, &rel);
    prev = rel;
    struct k_ntsync_sem_args sr = {0};
    int r2 = ioctl(sem, K_NTSYNC_IOC_SEM_READ, &sr);
    uint32_t obj = (uint32_t)sem;
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    ts.tv_sec += 1;
    struct k_ntsync_wait_args wa = {
        .timeout = (uint64_t)ts.tv_sec * 1000000000ULL + (uint64_t)ts.tv_nsec,
        .objs = (uint64_t)(uintptr_t)&obj,
        .count = 1,
        .index = 99,
        .owner = 1,
    };
    int r3 = ioctl(fd, K_NTSYNC_IOC_WAIT_ANY, &wa);
    struct k_ntsync_sem_args sr2 = {0};
    int r4 = ioctl(sem, K_NTSYNC_IOC_SEM_READ, &sr2);
    close(sem);
    close(fd);
    int pass = (r1 == 0 && prev == 0 && r2 == 0 && sr.count == 1 && sr.max == 2 &&
                r3 == 0 && wa.index == 0 && r4 == 0 && sr2.count == 0);
    printf("TEST:NTSYNC=%s\n", pass ? "PASS" : "FAIL");
}

static void test_loopback_sockets(void) {
    const size_t N = 262144;
    uint8_t *tx = malloc(N);
    uint8_t *rx = malloc(N);
    for (size_t i = 0; i < N; i++) tx[i] = (uint8_t)((i * 131u + 17u) ^ (i >> 5));

    /* TCP IPv4 */
    {
        char hex[65] = "FAIL";
        const char *fail_step = "socket";
        int fail_errno = 0;
        int ls = socket(AF_INET, SOCK_STREAM, 0);
        if (ls < 0) fail_errno = errno;
        struct sockaddr_in a = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
        socklen_t al = sizeof(a);
        if (ls >= 0) {
            if (bind(ls, (struct sockaddr *)&a, al) != 0) {
                fail_step = "bind"; fail_errno = errno;
            } else if (listen(ls, 4) != 0) {
                fail_step = "listen"; fail_errno = errno;
            } else if (getsockname(ls, (struct sockaddr *)&a, &al) != 0) {
                fail_step = "getsockname"; fail_errno = errno;
            } else {
                int cs = socket(AF_INET, SOCK_STREAM, 0);
                if (cs < 0) {
                    fail_step = "cs_socket"; fail_errno = errno;
                } else if (connect(cs, (struct sockaddr *)&a, al) != 0) {
                    fail_step = "connect"; fail_errno = errno;
                } else {
                    int as = accept(ls, NULL, NULL);
                    if (as < 0) {
                        fail_step = "accept"; fail_errno = errno;
                    } else {
                        pid_t pid = fork();
                        if (pid == 0) { close(as); close(ls); write_all(cs, tx, N); close(cs); _exit(0); }
                        close(cs);
                        cs = -1;
                        if (read_all(as, rx, N) == 0) {
                            sha256_buf_hex(rx, N, hex);
                        } else {
                            fail_step = "read_all"; fail_errno = errno;
                        }
                        close(as);
                        waitpid(pid, NULL, 0);
                    }
                }
                if (cs >= 0) close(cs);
            }
        }
        if (ls >= 0) close(ls);
        if (strcmp(hex, "FAIL") == 0) {
            fprintf(stderr, "DIAG: TCP_V4 fail step=%s errno=%d\n", fail_step, fail_errno);
        }
        printf("TEST:TCP_V4_SHA=%s\n", hex);
    }

    /* TCP IPv6 */
    {
        char hex[65] = "FAIL";
        const char *fail_step = "socket";
        int fail_errno = 0;
        int ls = socket(AF_INET6, SOCK_STREAM, 0);
        if (ls < 0) fail_errno = errno;
        struct sockaddr_in6 a = { .sin6_family = AF_INET6, .sin6_addr = in6addr_loopback };
        socklen_t al = sizeof(a);
        if (ls >= 0) {
            if (bind(ls, (struct sockaddr *)&a, al) != 0) {
                fail_step = "bind"; fail_errno = errno;
            } else if (listen(ls, 4) != 0) {
                fail_step = "listen"; fail_errno = errno;
            } else if (getsockname(ls, (struct sockaddr *)&a, &al) != 0) {
                fail_step = "getsockname"; fail_errno = errno;
            } else {
                int cs = socket(AF_INET6, SOCK_STREAM, 0);
                if (cs < 0) {
                    fail_step = "cs_socket"; fail_errno = errno;
                } else if (connect(cs, (struct sockaddr *)&a, al) != 0) {
                    fail_step = "connect"; fail_errno = errno;
                } else {
                    int as = accept(ls, NULL, NULL);
                    if (as < 0) {
                        fail_step = "accept"; fail_errno = errno;
                    } else {
                        pid_t pid = fork();
                        if (pid == 0) { close(as); close(ls); write_all(cs, tx, N); close(cs); _exit(0); }
                        close(cs);
                        cs = -1;
                        if (read_all(as, rx, N) == 0) {
                            sha256_buf_hex(rx, N, hex);
                        } else {
                            fail_step = "read_all"; fail_errno = errno;
                        }
                        close(as);
                        waitpid(pid, NULL, 0);
                    }
                }
                if (cs >= 0) close(cs);
            }
        }
        if (ls >= 0) close(ls);
        if (strcmp(hex, "FAIL") == 0) {
            fprintf(stderr, "DIAG: TCP_V6 fail step=%s errno=%d\n", fail_step, fail_errno);
        }
        printf("TEST:TCP_V6_SHA=%s\n", hex);
    }

    /* UDP IPv4 deterministic datagrams */
    {
        int rxs = socket(AF_INET, SOCK_DGRAM, 0);
        int txs = socket(AF_INET, SOCK_DGRAM, 0);
        struct sockaddr_in a = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
        socklen_t al = sizeof(a);
        sha256_ctx ctx; sha256_init(&ctx);
        int ok = 0;
        if (rxs >= 0 && txs >= 0 && bind(rxs, (struct sockaddr *)&a, al) == 0 &&
            getsockname(rxs, (struct sockaddr *)&a, &al) == 0) {
            ok = 1;
            for (int blk = 0; blk < 64; blk++) {
                uint8_t pkt[1024], rbuf[1024];
                memcpy(pkt, tx + blk * 1024, 1024);
                if (sendto(txs, pkt, 1024, 0, (struct sockaddr *)&a, al) != 1024 ||
                    recvfrom(rxs, rbuf, 1024, 0, NULL, NULL) != 1024) {
                    ok = 0; break;
                }
                sha256_update(&ctx, rbuf, 1024);
            }
        }
        if (rxs >= 0) close(rxs);
        if (txs >= 0) close(txs);
        if (ok) { char hex[65]; sha256_hex(&ctx, hex); printf("TEST:UDP_V4_SHA=%s\n", hex); }
        else printf("TEST:UDP_V4_SHA=FAIL\n");
    }

    free(tx); free(rx);
}

static void test_af_alg(void) {
    /* 1. AF_ALG hash sha256 */
    {
        char hex[65] = "FAIL";
        int sfd = socket(AF_ALG, SOCK_SEQPACKET, 0);
        struct sockaddr_alg sa = { .salg_family = AF_ALG, .salg_type = "hash", .salg_name = "sha256" };
        if (sfd >= 0 && bind(sfd, (struct sockaddr *)&sa, sizeof(sa)) == 0) {
            int afd = accept(sfd, NULL, 0);
            if (afd >= 0) {
                uint8_t payload[65536], out[32];
                for (size_t i = 0; i < sizeof(payload); i++) payload[i] = (uint8_t)(i * 29u + 3u);
                if (write_all(afd, payload, sizeof(payload)) == 0 && read_all(afd, out, 32) == 0) {
                    for (int i = 0; i < 32; i++) sprintf(hex + i * 2, "%02x", out[i]);
                    hex[64] = '\0';
                }
                close(afd);
            }
        }
        if (sfd >= 0) close(sfd);
        printf("TEST:AF_ALG_SHA256=%s\n", hex);
    }

    /* 2. AF_ALG skcipher cbc(aes) encrypt + decrypt verify */
    {
        char hex[65] = "FAIL";
        int sfd = socket(AF_ALG, SOCK_SEQPACKET, 0);
        struct sockaddr_alg sa = { .salg_family = AF_ALG, .salg_type = "skcipher", .salg_name = "cbc(aes)" };
        const uint8_t key[16] = {1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16};
        if (sfd >= 0 && bind(sfd, (struct sockaddr *)&sa, sizeof(sa)) == 0 &&
            setsockopt(sfd, SOL_ALG, ALG_SET_KEY, key, sizeof(key)) == 0) {
            int enc_fd = accept(sfd, NULL, 0);
            int dec_fd = accept(sfd, NULL, 0);
            if (enc_fd >= 0 && dec_fd >= 0) {
                uint8_t pt[1024], ct[1024], rt[1024];
                for (size_t i = 0; i < sizeof(pt); i++) pt[i] = (uint8_t)(i * 7u ^ 0x5a);
                char cbuf[CMSG_SPACE(4) + CMSG_SPACE(20)] = {0};
                struct iovec iov = { .iov_base = pt, .iov_len = sizeof(pt) };
                struct msghdr msg = { .msg_iov = &iov, .msg_iovlen = 1, .msg_control = cbuf, .msg_controllen = sizeof(cbuf) };
                struct cmsghdr *cmsg = CMSG_FIRSTHDR(&msg);
                cmsg->cmsg_level = SOL_ALG; cmsg->cmsg_type = ALG_SET_OP; cmsg->cmsg_len = CMSG_LEN(4);
                uint32_t op = ALG_OP_ENCRYPT; memcpy(CMSG_DATA(cmsg), &op, 4);
                cmsg = CMSG_NXTHDR(&msg, cmsg);
                cmsg->cmsg_level = SOL_ALG; cmsg->cmsg_type = ALG_SET_IV; cmsg->cmsg_len = CMSG_LEN(20);
                struct af_alg_iv *iv = (void *)CMSG_DATA(cmsg);
                iv->ivlen = 16;
                for (int i = 0; i < 16; i++) iv->iv[i] = (uint8_t)(0xa0 + i);
                if (sendmsg(enc_fd, &msg, 0) == (ssize_t)sizeof(pt) && read_all(enc_fd, ct, sizeof(ct)) == 0) {
                    iov.iov_base = ct;
                    op = ALG_OP_DECRYPT;
                    cmsg = CMSG_FIRSTHDR(&msg); memcpy(CMSG_DATA(cmsg), &op, 4);
                    if (sendmsg(dec_fd, &msg, 0) == (ssize_t)sizeof(ct) && read_all(dec_fd, rt, sizeof(rt)) == 0 &&
                        memcmp(pt, rt, sizeof(pt)) == 0) {
                        sha256_buf_hex(ct, sizeof(ct), hex);
                    }
                }
            }
            if (enc_fd >= 0) close(enc_fd);
            if (dec_fd >= 0) close(dec_fd);
        }
        if (sfd >= 0) close(sfd);
        printf("TEST:AF_ALG_AES_CBC_SHA=%s\n", hex);
    }
}

static void test_io_uring(void) {
    struct k_io_uring_params p = {0};
    int rfd = (int)syscall(SYS_io_uring_setup, 8, &p);
    if (rfd < 0) { printf("TEST:IO_URING=FAIL\nTEST:IO_URING_SHA=FAIL\n"); return; }

    size_t sq_sz = p.sq_off.array + p.sq_entries * sizeof(uint32_t);
    size_t cq_sz = p.cq_off.cqes + p.cq_entries * sizeof(struct k_io_uring_cqe);
    if (cq_sz > sq_sz) sq_sz = cq_sz;

    uint8_t *sq_ptr = mmap(NULL, sq_sz, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, rfd, K_IORING_OFF_SQ_RING);
    uint8_t *cq_ptr = mmap(NULL, cq_sz, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, rfd, K_IORING_OFF_CQ_RING);
    struct k_io_uring_sqe *sqes = mmap(NULL, p.sq_entries * sizeof(struct k_io_uring_sqe),
                                       PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, rfd, K_IORING_OFF_SQES);
    if (sq_ptr == MAP_FAILED || cq_ptr == MAP_FAILED || sqes == MAP_FAILED) {
        close(rfd);
        printf("TEST:IO_URING=FAIL\nTEST:IO_URING_SHA=FAIL\n");
        return;
    }

    uint32_t *sq_tail = (uint32_t *)(sq_ptr + p.sq_off.tail);
    uint32_t *sq_mask = (uint32_t *)(sq_ptr + p.sq_off.ring_mask);
    uint32_t *sq_array = (uint32_t *)(sq_ptr + p.sq_off.array);
    uint32_t *cq_head = (uint32_t *)(cq_ptr + p.cq_off.head);
    uint32_t *cq_tail = (uint32_t *)(cq_ptr + p.cq_off.tail);
    uint32_t *cq_mask = (uint32_t *)(cq_ptr + p.cq_off.ring_mask);
    struct k_io_uring_cqe *cqes = (struct k_io_uring_cqe *)(cq_ptr + p.cq_off.cqes);

    int tfd = open("/tmp/uring_test.dat", O_RDWR | O_CREAT | O_TRUNC, 0644);
    uint8_t wbuf[4096], rbuf[4096] = {0};
    for (size_t i = 0; i < sizeof(wbuf); i++) wbuf[i] = (uint8_t)((i * 37u + 11u) & 0xff);

    int ok = (tfd >= 0);
    /* Step 1: NOP, Step 2: WRITE, Step 3: READ */
    for (int step = 0; step < 3 && ok; step++) {
        uint32_t tail = atomic_load_explicit((_Atomic uint32_t *)sq_tail, memory_order_relaxed);
        uint32_t idx = tail & (*sq_mask);
        struct k_io_uring_sqe *sqe = &sqes[idx];
        memset(sqe, 0, sizeof(*sqe));
        sqe->user_data = (uint64_t)(100 + step);
        if (step == 0) {
            sqe->opcode = K_IORING_OP_NOP;
        } else if (step == 1) {
            sqe->opcode = K_IORING_OP_WRITE;
            sqe->fd = tfd;
            sqe->addr = (uint64_t)(uintptr_t)wbuf;
            sqe->len = sizeof(wbuf);
            sqe->off = 0;
        } else {
            sqe->opcode = K_IORING_OP_READ;
            sqe->fd = tfd;
            sqe->addr = (uint64_t)(uintptr_t)rbuf;
            sqe->len = sizeof(rbuf);
            sqe->off = 0;
        }
        sq_array[idx] = idx;
        atomic_store_explicit((_Atomic uint32_t *)sq_tail, tail + 1u, memory_order_release);

        int n = (int)syscall(SYS_io_uring_enter, rfd, 1, 1, K_IORING_ENTER_GETEVENTS, NULL, 0);
        uint32_t ch = atomic_load_explicit((_Atomic uint32_t *)cq_head, memory_order_relaxed);
        uint32_t ct = atomic_load_explicit((_Atomic uint32_t *)cq_tail, memory_order_acquire);
        if (n < 0 || ch == ct) { ok = 0; break; }
        struct k_io_uring_cqe *cqe = &cqes[ch & (*cq_mask)];
        int expected_res = (step == 0) ? 0 : (int)sizeof(wbuf);
        if (cqe->user_data != (uint64_t)(100 + step) || cqe->res != expected_res) ok = 0;
        atomic_store_explicit((_Atomic uint32_t *)cq_head, ch + 1u, memory_order_release);
    }

    if (tfd >= 0) close(tfd);
    unlink("/tmp/uring_test.dat");
    munmap(sqes, p.sq_entries * sizeof(struct k_io_uring_sqe));
    munmap(cq_ptr, cq_sz);
    munmap(sq_ptr, sq_sz);
    close(rfd);

    if (ok && memcmp(wbuf, rbuf, sizeof(wbuf)) == 0) {
        char hex[65];
        sha256_buf_hex(rbuf, sizeof(rbuf), hex);
        printf("TEST:IO_URING=PASS\nTEST:IO_URING_SHA=%s\n", hex);
    } else {
        printf("TEST:IO_URING=FAIL\nTEST:IO_URING_SHA=FAIL\n");
    }
}

static void test_ipc_events(void) {
    sha256_ctx ctx;
    sha256_init(&ctx);
    int ok = 1;

    int ep = epoll_create1(0);
    int efd = eventfd(0, EFD_NONBLOCK);
    int tfd = timerfd_create(CLOCK_MONOTONIC, TFD_NONBLOCK);
    int pfd[2] = {-1, -1};
    int sp[2] = {-1, -1};
    if (ep < 0 || efd < 0 || tfd < 0 || pipe2(pfd, 0) < 0 || socketpair(AF_UNIX, SOCK_STREAM, 0, sp) < 0) ok = 0;

    sigset_t mask; sigemptyset(&mask); sigaddset(&mask, SIGUSR1);
    sigprocmask(SIG_BLOCK, &mask, NULL);
    int sfd = signalfd(-1, &mask, SFD_NONBLOCK);
    if (sfd < 0) ok = 0;

    if (ok) {
        struct epoll_event ev = { .events = EPOLLIN };
        ev.data.u32 = 1; ok &= (epoll_ctl(ep, EPOLL_CTL_ADD, efd, &ev) == 0);
        ev.data.u32 = 2; ok &= (epoll_ctl(ep, EPOLL_CTL_ADD, tfd, &ev) == 0);
        ev.data.u32 = 3; ok &= (epoll_ctl(ep, EPOLL_CTL_ADD, sfd, &ev) == 0);
        ev.data.u32 = 4; ok &= (epoll_ctl(ep, EPOLL_CTL_ADD, pfd[0], &ev) == 0);
        ev.data.u32 = 5; ok &= (epoll_ctl(ep, EPOLL_CTL_ADD, sp[0], &ev) == 0);

        uint64_t val = 0x123456789abcdef0ULL;
        struct itimerspec its = { .it_value = {0, 1000000} };
        ok &= (write(efd, &val, 8) == 8);
        ok &= (timerfd_settime(tfd, 0, &its, NULL) == 0);
        kill(getpid(), SIGUSR1);
        const char *pmsg = "pipe-ringo-74";
        const char *smsg = "sock-ringo-74";
        ok &= (write(pfd[1], pmsg, strlen(pmsg)) == (ssize_t)strlen(pmsg));
        ok &= (write(sp[1], smsg, strlen(smsg)) == (ssize_t)strlen(smsg));

        uint32_t seen_mask = 0;
        for (int tries = 0; tries < 20 && seen_mask != 0x1fu; tries++) {
            struct epoll_event evs[8];
            int n = epoll_wait(ep, evs, 8, 200);
            if (n <= 0) continue;
            for (int i = 0; i < n; i++) {
                uint32_t id = evs[i].data.u32;
                seen_mask |= (1u << (id - 1));
                if (id == 1) {
                    uint64_t r = 0; if (read(efd, &r, 8) == 8) sha256_update(&ctx, &r, 8);
                } else if (id == 2) {
                    uint64_t expir = 0; if (read(tfd, &expir, 8) == 8) sha256_update(&ctx, &expir, 8);
                } else if (id == 3) {
                    struct signalfd_siginfo si;
                    if (read(sfd, &si, sizeof(si)) == sizeof(si)) sha256_update(&ctx, &si.ssi_signo, 4);
                } else if (id == 4) {
                    char b[32] = {0}; ssize_t rn = read(pfd[0], b, sizeof(b));
                    if (rn > 0) sha256_update(&ctx, b, (size_t)rn);
                } else if (id == 5) {
                    char b[32] = {0}; ssize_t rn = read(sp[0], b, sizeof(b));
                    if (rn > 0) sha256_update(&ctx, b, (size_t)rn);
                }
            }
        }
        if (seen_mask != 0x1fu) ok = 0;
        sha256_update(&ctx, &seen_mask, 4);
    }

    if (ep >= 0) close(ep);
    if (efd >= 0) close(efd);
    if (tfd >= 0) close(tfd);
    if (sfd >= 0) close(sfd);
    if (pfd[0] >= 0) close(pfd[0]);
    if (pfd[1] >= 0) close(pfd[1]);
    if (sp[0] >= 0) close(sp[0]);
    if (sp[1] >= 0) close(sp[1]);

    /* SysV SHM + MSG */
    int shmid = shmget(IPC_PRIVATE, 4096, IPC_CREAT | 0600);
    int msqid = msgget(IPC_PRIVATE, IPC_CREAT | 0600);
    if (shmid < 0 || msqid < 0) ok = 0;
    if (ok) {
        char *shm = shmat(shmid, NULL, 0);
        if (shm == (void *)-1) { ok = 0; }
        else {
            strcpy(shm, "sysv-shm-ok");
            sha256_update(&ctx, shm, 11);
            shmdt(shm);
        }
        struct { long mtype; char mtext[16]; } mq = { 1, "sysv-msg-ok" }, rq = {0};
        if (msgsnd(msqid, &mq, 12, 0) != 0 || msgrcv(msqid, &rq, 12, 1, 0) != 12) ok = 0;
        else sha256_update(&ctx, rq.mtext, 12);
    }
    if (shmid >= 0) shmctl(shmid, IPC_RMID, NULL);
    if (msqid >= 0) msgctl(msqid, IPC_RMID, NULL);

    if (ok) { char hex[65]; sha256_hex(&ctx, hex); printf("TEST:IPC_EVENT_SHA=%s\n", hex); }
    else printf("TEST:IPC_EVENT_SHA=FAIL\n");
}

struct futex_state {
    _Atomic uint32_t turn;
    _Atomic uint32_t seq;
    uint64_t acc;
};

static void *futex_worker(void *arg) {
    struct futex_state *st = arg;
    for (uint32_t i = 0; i < 10000; i++) {
        while (atomic_load_explicit(&st->turn, memory_order_acquire) != 1u) {
            syscall(SYS_futex, &st->turn, FUTEX_WAIT, 0u, NULL, NULL, 0);
        }
        uint32_t s = atomic_fetch_add_explicit(&st->seq, 1u, memory_order_relaxed);
        st->acc = st->acc * 1315423911ULL + (s ^ 0x9e3779b9u);
        atomic_store_explicit(&st->turn, 0u, memory_order_release);
        syscall(SYS_futex, &st->turn, FUTEX_WAKE, 1, NULL, NULL, 0);
    }
    return NULL;
}

static void test_futex_smp(void) {
    struct futex_state st = { .turn = 0, .seq = 1, .acc = 0x123456789abcdef0ULL };
    pthread_t th;
    if (pthread_create(&th, NULL, futex_worker, &st) != 0) {
        printf("TEST:FUTEX_SMP_SHA=FAIL\n");
        return;
    }
    for (uint32_t i = 0; i < 10000; i++) {
        while (atomic_load_explicit(&st.turn, memory_order_acquire) != 0u) {
            syscall(SYS_futex, &st.turn, FUTEX_WAIT, 1u, NULL, NULL, 0);
        }
        uint32_t s = atomic_fetch_add_explicit(&st.seq, 1u, memory_order_relaxed);
        st.acc = st.acc * 6364136223846793005ULL + s;
        atomic_store_explicit(&st.turn, 1u, memory_order_release);
        syscall(SYS_futex, &st.turn, FUTEX_WAKE, 1, NULL, NULL, 0);
    }
    pthread_join(th, NULL);
    uint8_t out[12];
    uint32_t final_seq = atomic_load(&st.seq);
    memcpy(out, &st.acc, 8);
    memcpy(out + 8, &final_seq, 4);
    char hex[65];
    sha256_buf_hex(out, sizeof(out), hex);
    printf("TEST:FUTEX_SMP_SHA=%s\n", hex);
}

static void test_namespaces(void) {
    struct utsname u0 = {0};
    uname(&u0);
    pid_t pid = fork();
    if (pid == 0) {
        if (unshare(CLONE_NEWUTS | CLONE_NEWIPC) != 0) _exit(1);
        if (sethostname("ringo-ns-test", 13) != 0) _exit(2);
        struct utsname u1 = {0};
        uname(&u1);
        _exit(strcmp(u1.nodename, "ringo-ns-test") == 0 ? 0 : 3);
    }
    int status = -1;
    waitpid(pid, &status, 0);
    struct utsname u2 = {0};
    uname(&u2);
    int ok = (pid > 0 && WIFEXITED(status) && WEXITSTATUS(status) == 0 && strcmp(u0.nodename, u2.nodename) == 0);
    printf("TEST:NAMESPACES=%s\n", ok ? "PASS" : "FAIL");
}

static void test_seccomp(void) {
    pid_t pid = fork();
    if (pid == 0) {
        if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0) _exit(1);
        struct sock_filter filter[] = {
            BPF_STMT(BPF_LD | BPF_W | BPF_ABS, (offsetof(struct seccomp_data, arch))),
            BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, AUDIT_ARCH_X86_64, 1, 0),
            BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_KILL_PROCESS),
            BPF_STMT(BPF_LD | BPF_W | BPF_ABS, (offsetof(struct seccomp_data, nr))),
            BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, SYS_getuid, 0, 1),
            BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ERRNO | EPERM),
            BPF_STMT(BPF_RET | BPF_K, SECCOMP_RET_ALLOW),
        };
        struct sock_fprog prog = { .len = (unsigned short)(sizeof(filter) / sizeof(filter[0])), .filter = filter };
        if (prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &prog) != 0) _exit(2);
        errno = 0;
        long r = syscall(SYS_getuid);
        _exit((r == -1 && errno == EPERM) ? 0 : 3);
    }
    int status = -1;
    waitpid(pid, &status, 0);
    printf("TEST:SECCOMP=%s\n", (pid > 0 && WIFEXITED(status) && WEXITSTATUS(status) == 0) ? "PASS" : "FAIL");
}

static void test_mmap_cow(void) {
    size_t sz = 4096 * 8;
    uint8_t *p = mmap(NULL, sz, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (p == MAP_FAILED) { printf("TEST:MMAP_COW_SHA=FAIL\n"); return; }
    for (size_t i = 0; i < sz; i++) p[i] = (uint8_t)(i * 3u + 5u);
    pid_t pid = fork();
    if (pid == 0) {
        for (size_t i = 0; i < sz; i += 4096) p[i] ^= 0xffu;
        _exit(0);
    }
    int status = -1;
    waitpid(pid, &status, 0);
    int ok = (WIFEXITED(status) && WEXITSTATUS(status) == 0);
    if (ok && mprotect(p, sz, PROT_READ) != 0) ok = 0;
    if (ok) {
        char hex[65];
        sha256_buf_hex(p, sz, hex);
        printf("TEST:MMAP_COW_SHA=%s\n", hex);
    } else {
        printf("TEST:MMAP_COW_SHA=FAIL\n");
    }
    munmap(p, sz);
}

int main(void) {
    test_virtio_rng();
    test_ntsync();
    test_loopback_sockets();
    test_af_alg();
    test_io_uring();
    test_ipc_events();
    test_futex_smp();
    test_namespaces();
    test_seccomp();
    test_mmap_cow();
    return 0;
}
'''


def _build_qemu_initramfs():
    bb = Path(req_bin("busybox"))
    gcc_bin = req_bin("gcc")
    readelf_bin = req_bin("readelf")
    mkfs_ext2 = req_bin("mkfs.ext2")

    rootfs = WORK / "initramfs_root"
    shutil.rmtree(rootfs, ignore_errors=True)
    for d in ("bin", "sbin", "lib", "lib64", "proc", "sys", "sys/fs/cgroup", "dev", "tmp", "mnt", "mnt_vda", "mnt_ov", "mnt_loop", "etc", "run"):
        (rootfs / d).mkdir(parents=True, exist_ok=True)

    dst_bb = rootfs / "bin" / "busybox"
    shutil.copy2(bb, dst_bb, follow_symlinks=True)
    dst_bb.chmod(0o755)

    applets = subprocess.check_output([str(bb), "--list"], text=True).splitlines()
    for ap in applets:
        ap = ap.strip()
        if not ap or ap == "busybox":
            continue
        p_bin = rootfs / "bin" / ap
        if not p_bin.exists():
            os.symlink("busybox", p_bin)
        p_sbin = rootfs / "sbin" / ap
        if not p_sbin.exists():
            os.symlink("../bin/busybox", p_sbin)

    # Compile self-contained C verification helper
    verify_c = WORK / "linux74_verify.c"
    verify_c.write_text(LINUX74_VERIFY_C)
    verify_bin = rootfs / "bin" / "linux74_verify"
    subprocess.run([gcc_bin, "-O2", "-Wall", "-pthread", str(verify_c), "-o", str(verify_bin)], check=True)
    verify_bin.chmod(0o755)

    # Pre-create deterministic 2 MiB ext2 image for loopback mount check
    loop_img = rootfs / "etc" / "loop_ext2.img"
    subprocess.run(["truncate", "-s", "2M", str(loop_img)], check=True)
    subprocess.run([mkfs_ext2, "-q", "-F", str(loop_img)], check=True)

    # Collect runtime dynamic loader & shared libs for BOTH busybox and linux74_verify
    so_paths = set()
    for exe in (bb, verify_bin):
        interp_out = subprocess.check_output([readelf_bin, "-p", ".interp", str(exe)], text=True)
        for m in re.finditer(r"(/[^\s]+\.so[^\s]*)", interp_out):
            so_paths.add(m.group(1))
        ldd_out = subprocess.check_output(["ldd", str(exe)], text=True)
        for m in re.finditer(r"(/[^\s]+\.so[^\s]*)", ldd_out):
            so_paths.add(m.group(1))

    for sp_str in sorted(so_paths):
        sp = Path(sp_str)
        if not sp.exists():
            raise SystemExit(f"Missing runtime shared library: {sp}")
        exact_dst = rootfs / sp_str.lstrip("/")
        exact_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sp, exact_dst, follow_symlinks=True)
        lib_dst = rootfs / "lib" / sp.name
        if not lib_dst.exists():
            shutil.copy2(sp, lib_dst, follow_symlinks=True)
        if sp.name.startswith("ld-linux"):
            ld64_dst = rootfs / "lib64" / sp.name
            if not ld64_dst.exists():
                shutil.copy2(sp, ld64_dst, follow_symlinks=True)

    init_script = r"""#!/bin/busybox sh
export PATH=/bin:/sbin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
mount -t tmpfs tmpfs /tmp
dmesg -n 1

echo "TEST:UNAME_R=$(uname -r)"
echo "TEST:UNAME_M=$(uname -m)"
echo "TEST:NPROC=$(nproc)"
echo "TEST:ONLINE_CPUS=$(cat /sys/devices/system/cpu/online 2>/dev/null || echo missing)"

PCI_HASH=$(for d in /sys/bus/pci/devices/*; do
    [ -r "$d/vendor" ] && echo "$(cat "$d/vendor"):$(cat "$d/device")"
done | sort | sha256sum | awk '{print $1}')
echo "TEST:PCI_HASH=$PCI_HASH"

if mount -t cgroup2 none /sys/fs/cgroup 2>/dev/null && [ -e /sys/fs/cgroup/cgroup.controllers ] && grep -q ' cgroup2 ' /proc/mounts; then
    echo "TEST:CGROUP2=PASS"
    C2_CTRLS=$(tr ' ' '\n' < /sys/fs/cgroup/cgroup.controllers | grep -v '^$' | sort | tr '\n' ',' | sed 's/,$//')
    echo "TEST:CGROUP2_CONTROLLERS=$C2_CTRLS"
else
    echo "TEST:CGROUP2=FAIL"
    echo "TEST:CGROUP2_CONTROLLERS=none"
fi

PROC_FS_HASH=$(sort /proc/filesystems | sha256sum | awk '{print $1}')
echo "TEST:PROC_FS_HASH=$PROC_FS_HASH"

CRYPTO_CNT=$(awk -F: '/^name[[:space:]]*:/{gsub(/^[[:space:]]+|[[:space:]]+$/,"",$2); print $2}' /proc/crypto | sort -u | wc -l)
CRYPTO_LIST_HASH=$(awk '
    /^name[[:space:]]*:/ { gsub(/^name[[:space:]]*:[[:space:]]*/, ""); n=$0 }
    /^driver[[:space:]]*:/ { gsub(/^driver[[:space:]]*:[[:space:]]*/, ""); printf "%s|%s\n", n, $0 }
' /proc/crypto | sort -u | sha256sum | awk '{print $1}')
echo "TEST:CRYPTO_ALGOS=$CRYPTO_CNT"
echo "TEST:CRYPTO_LIST_HASH=$CRYPTO_LIST_HASH"

if ip link set lo up && ping -c 2 -W 2 127.0.0.1 >/dev/null 2>&1; then
    echo "TEST:LOOPBACK_V4=PASS"
else
    echo "TEST:LOOPBACK_V4=FAIL"
fi

ip link add dummy0 type dummy 2>/dev/null || true
if ip link set dummy0 up 2>/dev/null && ip link show dummy0 | grep -q 'UP'; then
    echo "TEST:DUMMY_NET=PASS"
else
    echo "TEST:DUMMY_NET=FAIL"
fi

awk 'BEGIN{s="0123456789abcde\n"; for(i=0;i<65536;i++) printf "%s", s}' > /tmp/t.bin
sync
TMP_SHA=$(sha256sum /tmp/t.bin | awk '{print $1}')
echo "TEST:TMPFS_SHA=$TMP_SHA"
[ -n "$TMP_SHA" ] && [ "$(wc -c < /tmp/t.bin)" = "1048576" ] && echo "TEST:TMPFS=PASS" || echo "TEST:TMPFS=FAIL"
rm -f /tmp/t.bin

# OverlayFS copy-up & whiteout
mkdir -p /tmp/ov_low /tmp/ov_up /tmp/ov_wrk
echo "lower-base-v74" > /tmp/ov_low/base.txt
echo "drop-me" > /tmp/ov_low/remove.txt
if mount -t overlay overlay -o lowerdir=/tmp/ov_low,upperdir=/tmp/ov_up,workdir=/tmp/ov_wrk /mnt_ov; then
    cat /mnt_ov/base.txt > /tmp/ov_check
    echo "upper-copyup-v74" >> /mnt_ov/base.txt
    rm -f /mnt_ov/remove.txt
    if [ ! -e /mnt_ov/remove.txt ]; then
        cat /mnt_ov/base.txt >> /tmp/ov_check
        OV_SHA=$(sha256sum /tmp/ov_check | awk '{print $1}')
        umount /mnt_ov
        echo "TEST:OVERLAYFS=PASS"
        echo "TEST:OVERLAYFS_SHA=$OV_SHA"
    else
        umount /mnt_ov
        echo "TEST:OVERLAYFS=FAIL"
        echo "TEST:OVERLAYFS_SHA=FAIL"
    fi
else
    echo "TEST:OVERLAYFS=FAIL"
    echo "TEST:OVERLAYFS_SHA=FAIL"
fi

# Loopback ext2 mount/write/remount-ro
cp /etc/loop_ext2.img /tmp/loop_rw.img
if mount -t ext2 -o loop /tmp/loop_rw.img /mnt_loop; then
    seq 1 1500 > /mnt_loop/loop_data.txt
    EXP_L=$(sha256sum /mnt_loop/loop_data.txt | awk '{print $1}')
    sync
    umount /mnt_loop
    if mount -t ext2 -o loop,ro /tmp/loop_rw.img /mnt_loop; then
        READ_L=$(sha256sum /mnt_loop/loop_data.txt | awk '{print $1}')
        umount /mnt_loop
        echo "TEST:LOOP_EXT2_SHA=$READ_L"
        [ -n "$READ_L" ] && [ "$READ_L" = "$EXP_L" ] && echo "TEST:LOOP_EXT2=PASS" || echo "TEST:LOOP_EXT2=FAIL"
    else
        echo "TEST:LOOP_EXT2_SHA=FAIL"
        echo "TEST:LOOP_EXT2=FAIL"
    fi
else
    echo "TEST:LOOP_EXT2_SHA=FAIL"
    echo "TEST:LOOP_EXT2=FAIL"
fi

# NVMe ext4
for i in 1 2 3 4 5; do
    [ -b /dev/nvme0n1 ] && [ -b /dev/vda ] && break
    sleep 1
done

EXT4_NVME_RES=FAIL
EXT4_NVME_SHA=FAIL
if [ -b /dev/nvme0n1 ] && mount -t ext4 /dev/nvme0n1 /mnt; then
    (seq 1 2000; echo "linux-7.4-nvme-ext4") > /mnt/check.dat
    EXP_N=$(sha256sum /mnt/check.dat | awk '{print $1}')
    sync
    echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
    READ_N=$(sha256sum /mnt/check.dat | awk '{print $1}')
    umount /mnt
    EXT4_NVME_SHA="$READ_N"
    [ -n "$READ_N" ] && [ "$READ_N" = "$EXP_N" ] && EXT4_NVME_RES=PASS
fi
echo "TEST:EXT4_NVME_SHA=$EXT4_NVME_SHA"
echo "TEST:EXT4_NVME=$EXT4_NVME_RES"

# VirtIO-blk ext4
EXT4_VDA_RES=FAIL
EXT4_VDA_SHA=FAIL
if [ -b /dev/vda ] && mount -t ext4 /dev/vda /mnt_vda; then
    (seq 1 2000; echo "linux-7.4-virtio-ext4") > /mnt_vda/check.dat
    EXP_V=$(sha256sum /mnt_vda/check.dat | awk '{print $1}')
    sync
    echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
    READ_V=$(sha256sum /mnt_vda/check.dat | awk '{print $1}')
    umount /mnt_vda
    EXT4_VDA_SHA="$READ_V"
    [ -n "$READ_V" ] && [ "$READ_V" = "$EXP_V" ] && EXT4_VDA_RES=PASS
fi
echo "TEST:EXT4_VIRTIO_SHA=$EXT4_VDA_SHA"
echo "TEST:EXT4_VIRTIO=$EXT4_VDA_RES"

# C verification binary (VirtIO-RNG, NTSYNC, TCP/UDP v4/v6, AF_ALG, io_uring, IPC, futex SMP, namespaces, seccomp, mmap COW)
/bin/linux74_verify || echo "TEST:VERIFY_BIN=FAIL"

WORK_HASH=$( (seq 1 5000 | awk '{s+=$1*$1} END{print s}'; seq 1 2000 | gzip -n -c | gunzip -c | sha256sum) | sha256sum | awk '{print $1}' )
echo "TEST:WORKLOAD_HASH=$WORK_HASH"

ERR_CNT=$(dmesg | grep -v 'kernel not compiled with MITIGATION_SRSO' | grep -E -c 'Kernel panic|Oops:|BUG:|WARNING:|Call Trace:|UBSAN:|KASAN:|segfault|Bad page|general protection fault|rcu_sched|soft lockup|hung_task' || true)
echo "TEST:DMESG_ERRORS=$ERR_CNT"
echo "TEST:LINUX74_TEST_COMPLETE=OK"
sleep 1
poweroff -f
"""
    init_p = rootfs / "init"
    init_p.write_text(init_script)
    init_p.chmod(0o755)

    initrd_path = WORK / "initramfs.cpio.gz"
    p_find = subprocess.Popen(["find", ".", "-print0"], cwd=rootfs, stdout=subprocess.PIPE)
    p_cpio = subprocess.Popen(["cpio", "--null", "-o", "-H", "newc", "--quiet"], cwd=rootfs, stdin=p_find.stdout, stdout=subprocess.PIPE)
    assert p_find.stdout is not None and p_cpio.stdout is not None
    p_find.stdout.close()
    with open(initrd_path, "wb") as f_out:
        p_gzip = subprocess.Popen(["gzip", "-9"], stdin=p_cpio.stdout, stdout=f_out)
        p_cpio.stdout.close()
        rc_gzip = p_gzip.wait()
    rc_cpio = p_cpio.wait()
    rc_find = p_find.wait()
    if rc_find != 0 or rc_cpio != 0 or rc_gzip != 0:
        raise SystemExit(f"Failed creating initramfs: find={rc_find} cpio={rc_cpio} gzip={rc_gzip}")
    shutil.rmtree(rootfs, ignore_errors=True)
    return initrd_path


def _run_one_qemu(label, kernel_path: Path, initrd_path: Path, qemu_bin: str):
    mkfs_ext4 = req_bin("mkfs.ext4")
    nvme_img = WORK / f"test_nvme_{label}.img"
    vda_img = WORK / f"test_vda_{label}.img"
    for img in (nvme_img, vda_img):
        if img.exists():
            img.unlink()
        subprocess.run(["truncate", "-s", "16M", str(img)], check=True)
        subprocess.run([mkfs_ext4, "-q", "-F", str(img)], check=True)

    log_path = WORK / f"qemu_{label}.log"
    if log_path.exists():
        log_path.unlink()

    cmd = [
        qemu_bin,
        "-enable-kvm",
        "-cpu", "host",
        "-smp", "2",
        "-m", "1024M",
        "-kernel", str(kernel_path),
        "-initrd", str(initrd_path),
        "-drive", f"file={nvme_img},format=raw,if=none,id=nvme0",
        "-device", "nvme,serial=nvme0test,drive=nvme0",
        "-drive", f"file={vda_img},format=raw,if=none,id=vda0",
        "-device", "virtio-blk-pci,drive=vda0",
        "-device", "virtio-net-pci",
        "-device", "virtio-rng-pci",
        "-device", "virtio-serial-pci",
        "-device", "virtconsole,name=org.linux74.test",
        "-append", "console=ttyS0,115200 8250.nr_uarts=4 panic=-1 rdinit=/init",
        "-display", "none",
        "-monitor", "none",
        "-serial", f"file:{log_path}",
        "-no-reboot",
    ]
    t0 = time.perf_counter()
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
    dt = time.perf_counter() - t0
    ser_text = log_path.read_text(errors="replace") if log_path.exists() else ""
    ser_text_norm = ser_text.replace("\r\n", "\n").replace("\r", "")

    markers = {}
    for m in re.finditer(r"^TEST:([A-Z0-9_]+)=(.*)$", ser_text_norm, re.MULTILINE):
        markers[m.group(1)] = m.group(2).strip()

    fatal_lines = [
        ln for ln in ser_text_norm.splitlines()
        if BENIGN_SRSO_SUBSTR not in ln and FATAL_LOG_RE.search(ln)
    ]
    return {
        "label": label,
        "kernel_path": str(kernel_path),
        "bzimage_bytes": kernel_path.stat().st_size,
        "qemu_rc": r.returncode,
        "wall_s": round(dt, 3),
        "markers": markers,
        "console_fatal_count": len(fatal_lines),
        "console_fatal_lines": fatal_lines[:10],
        "log_path": str(log_path),
    }


def phase_qemu(extra_gpu_boots=0):
    qemu_bin = req_bin("qemu-system-x86_64")
    if not Path("/dev/kvm").exists():
        raise SystemExit("/dev/kvm not available")

    cpu_bz = CPU_KDIR / "arch/x86/boot/bzImage"
    gpu_bz = GPU_KDIR / "arch/x86/boot/bzImage"
    if not cpu_bz.exists():
        raise SystemExit(f"CPU bzImage not found at {cpu_bz}; run --phase cpu first")
    if not gpu_bz.exists():
        raise SystemExit(f"GPU bzImage not found at {gpu_bz}; run --phase link first")

    cpu_cfg_sha = sha256_file(CPU_KDIR / ".config")
    gpu_cfg_sha = sha256_file(GPU_KDIR / ".config")
    if cpu_cfg_sha != gpu_cfg_sha:
        raise SystemExit(f".config mismatch: CPU={cpu_cfg_sha} != GPU={gpu_cfg_sha}")

    print("==> Phase 6 (qemu): Building comprehensive verification initramfs...")
    initrd_path = _build_qemu_initramfs()
    print(f"    initramfs={initrd_path} ({initrd_path.stat().st_size:,} B)")

    print("==> Running QEMU/KVM check on CPU-built official Linux 7.4...")
    cpu_res = _run_one_qemu("cpu", cpu_bz, initrd_path, qemu_bin)
    print(f"    CPU finished in {cpu_res['wall_s']:.2f}s (rc={cpu_res['qemu_rc']}, complete={cpu_res['markers'].get('LINUX74_TEST_COMPLETE')})")

    print("==> Running QEMU/KVM check on GPU-built official Linux 7.4...")
    gpu_res = _run_one_qemu("gpu", gpu_bz, initrd_path, qemu_bin)
    print(f"    GPU finished in {gpu_res['wall_s']:.2f}s (rc={gpu_res['qemu_rc']}, complete={gpu_res['markers'].get('LINUX74_TEST_COMPLETE')})")

    pass_keys = [
        "CGROUP2", "LOOPBACK_V4", "DUMMY_NET", "TMPFS", "OVERLAYFS", "LOOP_EXT2",
        "EXT4_NVME", "EXT4_VIRTIO", "VIRTIO_RNG", "NTSYNC", "IO_URING",
        "NAMESPACES", "SECCOMP",
    ]
    exact_match_keys = [
        "UNAME_R", "UNAME_M", "NPROC", "ONLINE_CPUS", "PCI_HASH",
        "CGROUP2_CONTROLLERS", "PROC_FS_HASH", "CRYPTO_ALGOS", "CRYPTO_LIST_HASH",
        "TMPFS_SHA", "OVERLAYFS_SHA", "LOOP_EXT2_SHA", "EXT4_NVME_SHA", "EXT4_VIRTIO_SHA",
        "TCP_V4_SHA", "TCP_V6_SHA", "UDP_V4_SHA",
        "AF_ALG_SHA256", "AF_ALG_AES_CBC_SHA", "IO_URING_SHA",
        "IPC_EVENT_SHA", "FUTEX_SMP_SHA", "MMAP_COW_SHA", "WORKLOAD_HASH",
    ]

    cm, gm = cpu_res["markers"], gpu_res["markers"]
    checks = {
        "config_sha256_match": cpu_cfg_sha == gpu_cfg_sha,
        "cpu_complete": cm.get("LINUX74_TEST_COMPLETE") == "OK" and cm.get("VERIFY_BIN") != "FAIL",
        "gpu_complete": gm.get("LINUX74_TEST_COMPLETE") == "OK" and gm.get("VERIFY_BIN") != "FAIL",
        "zero_dmesg_errors": cm.get("DMESG_ERRORS") == "0" and gm.get("DMESG_ERRORS") == "0",
        "zero_console_fatals": cpu_res["console_fatal_count"] == 0 and gpu_res["console_fatal_count"] == 0,
    }
    for k in pass_keys:
        checks[f"pass_{k.lower()}"] = (cm.get(k) == "PASS" and gm.get(k) == "PASS")
    for k in exact_match_keys:
        cv, gv = cm.get(k), gm.get(k)
        checks[f"match_{k.lower()}"] = bool(cv) and cv != "FAIL" and cv != "missing" and cv == gv

    extra_runs = []
    for ei in range(extra_gpu_boots):
        er = _run_one_qemu(f"gpu_stab{ei+1}", gpu_bz, initrd_path, qemu_bin)
        em = er["markers"]
        stab_ok = (
            er["qemu_rc"] == 0
            and em.get("LINUX74_TEST_COMPLETE") == "OK"
            and em.get("VERIFY_BIN") != "FAIL"
            and em.get("DMESG_ERRORS") == "0"
            and er["console_fatal_count"] == 0
            and all(em.get(k) == "PASS" for k in pass_keys)
            and all(em.get(k) == cm.get(k) for k in exact_match_keys)
        )
        checks[f"gpu_stability_boot_{ei+1}"] = stab_ok
        extra_runs.append(er)

    report = {
        "config_sha256": cpu_cfg_sha,
        "cpu": cpu_res,
        "gpu": gpu_res,
        "extra_gpu_boots": extra_runs,
        "checks": checks,
        "all_passed": all(checks.values()),
    }
    (WORK / "qemu_comparison.json").write_text(json.dumps(report, indent=2))

    print("\n=== Official Linux 7.4 QEMU/KVM Comparison: CPU (gcc) vs GPU (gpucc RX 7800 XT) ===")
    print(f"  Unified .config SHA256 : {cpu_cfg_sha[:16]}... (IDENTICAL)")
    print(f"  bzImage size (bytes)   | CPU={cpu_res['bzimage_bytes']:,}           | GPU={gpu_res['bzimage_bytes']:,}")
    print(f"  Boot+Test wall (s)     | CPU={cpu_res['wall_s']:<20.3f} | GPU={gpu_res['wall_s']:<20.3f}")
    for k in pass_keys + exact_match_keys:
        cv = str(cm.get(k))
        gv = str(gm.get(k))
        if len(cv) > 20:
            cv = cv[:16] + "..."
        if len(gv) > 20:
            gv = gv[:16] + "..."
        print(f"  {k:<22s} | CPU={cv:<20s} | GPU={gv:<20s}")
    print(f"  DMESG_ERRORS           | CPU={str(cm.get('DMESG_ERRORS')):<20s} | GPU={str(gm.get('DMESG_ERRORS')):<20s}")
    print(f"  CONSOLE_FATALS         | CPU={str(cpu_res['console_fatal_count']):<20s} | GPU={str(gpu_res['console_fatal_count']):<20s}")

    failed = [k for k, ok in checks.items() if not ok]
    if failed:
        raise SystemExit(f"QEMU comparison FAILED checks: {failed}")
    print("==> Official Linux 7.4 parity check: ALL FEATURES & HASHES BIT-IDENTICAL!")


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--capture-cc":
        handle_capture_cc_mode()
        return

    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--phase",
        choices=["prepare", "cpu", "capture", "gpu", "link", "qemu", "all"],
        required=True,
    )
    ap.add_argument("--extra-gpu-boots", type=int, default=2)
    args = ap.parse_args()

    if args.phase == "prepare":
        phase_prepare()
    elif args.phase == "cpu":
        phase_cpu()
    elif args.phase == "capture":
        phase_capture()
    elif args.phase == "gpu":
        phase_gpu()
    elif args.phase == "link":
        phase_link()
    elif args.phase == "qemu":
        phase_qemu(extra_gpu_boots=args.extra_gpu_boots)
    elif args.phase == "all":
        phase_prepare()
        phase_cpu()
        phase_capture()
        phase_gpu()
        phase_link()
        phase_qemu(extra_gpu_boots=args.extra_gpu_boots)


if __name__ == "__main__":
    main()
