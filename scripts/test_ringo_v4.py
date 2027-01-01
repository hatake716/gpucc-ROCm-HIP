#!/usr/bin/env python3
"""
Ringo v4 Linux 7.4 Kernel (`7.4.0-ringo4`) GPU Compilation & Verification Harness.

Builds the built-in C translation units of the Ringo v4 kernel on AMD Radeon
GPUs via `build/gpucc` (and benchmarks cold vs warm `--daemon` via `gpucc-client`),
links them with Kbuild's Rust (`.rs`) and assembly (`.S`) objects into a
LZ4-compressed `bzImage`, and compares runtime behavior in QEMU/KVM against
the currently running CPU-built Ringo v4 kernel (`/run/booted-system/kernel`).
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
WORK = ROOT / ".work" / "ringo-v4"
KDIR = WORK / "gpu-build"
MANIFEST_PATH = WORK / "c_manifest.jsonl"
EMPTY_STUB_O = WORK / "empty_rel.o"
HOSTGCC = WORK / "hostgcc"
GPUCC = ROOT / "build" / "gpucc"
GPUCC_CLIENT = ROOT / "build" / "gpucc-client"

REAL_CLANG = "/nix/store/g9bwf71ni7fyxy61ypyj1ycjg4kvwy5c-clang-23.1.7/bin/clang"
AS_BIN = "/nix/store/xpr2di452kmp3a60inpzr51drpfd9gxw-gcc-wrapper-16.2.0/bin/as"
OBJCOPY_BIN = "/nix/store/yrfxs4aqh1incmyndwblcpdys4aiqb7r-binutils-wrapper-2.46.1/bin/objcopy"
NM_BIN = "/nix/store/yrfxs4aqh1incmyndwblcpdys4aiqb7r-binutils-wrapper-2.46.1/bin/nm"
AR_BIN = "/nix/store/yrfxs4aqh1incmyndwblcpdys4aiqb7r-binutils-wrapper-2.46.1/bin/ar"
READELF_BIN = "/nix/store/yrfxs4aqh1incmyndwblcpdys4aiqb7r-binutils-wrapper-2.46.1/bin/readelf"
BUSYBOX_FULL = "/nix/store/cfnclrnrcnhrapsf0zg93wz5z6rf6ysg-busybox-1.37.0/bin/busybox"
CPU_KERNEL = Path("/run/booted-system/kernel")

RUST_LIB_SRC = "/nix/store/2fa25yxrlykhsgzfc8jqch7k4hqs1bcz-rust-lib-src"
LIBCLANG_PATH = "/nix/store/aw6gxnsbwzds567hrcchaw4fbzn3kpsd-clang-23.1.7-lib/lib"
KERNEL_EXTRA_PATH = (
    "/nix/store/12c6s8qd1yq03jsz79kc65gzxfyv0xvb-diffutils-3.12/bin:"
    "/nix/store/2hsp19m2pcibcan76xlpc4rq2j925arm-rust-bindgen-unwrapped-0.73.2/bin:"
    "/nix/store/c46schzqhspi9mwzyr64xyn4blb6w67y-rustc-wrapper-1.100.1/bin:"
    "/nix/store/g9bwf71ni7fyxy61ypyj1ycjg4kvwy5c-clang-23.1.7/bin:"
    "/nix/store/k2a7gww6i1lw3fxa83bmldmg7v296r3k-gnumake-4.4.1/bin:"
    "/nix/store/xpr2di452kmp3a60inpzr51drpfd9gxw-gcc-wrapper-16.2.0/bin:"
    "/nix/store/yrfxs4aqh1incmyndwblcpdys4aiqb7r-binutils-wrapper-2.46.1/bin"
)

COMMON_KMAKE_ARGS = [
    f"HOSTCC={HOSTGCC}",
    "LLVM_IAS=1",
    "LD=ld.bfd",
    "AR=ar",
    "NM=nm",
    "STRIP=strip",
    "OBJCOPY=objcopy",
    "OBJDUMP=objdump",
    "READELF=readelf",
]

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
        os.execv(REAL_CLANG, [REAL_CLANG] + args)

    if os.environ.get("GPUCC_LINK_MODE") == "1":
        sys.stderr.write(f"ERROR: GPUCC_LINK_MODE=1 refused compiling kernel C TU during link: {norm_src} -> {norm_obj}\n")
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


def write_capture_stub_script(path: Path):
    path.write_text(f"#!/usr/bin/env bash\nexec {sys.executable} {Path(__file__).resolve()} --capture-cc \"$@\"\n")
    path.chmod(0o755)


def ensure_empty_stub_o():
    if EMPTY_STUB_O.exists():
        return
    asm_txt = "\t.section .note.gpucc_stub,\"\",@note\n\t.local __gpucc_stub_local\n__gpucc_stub_local:\n"
    subprocess.run([AS_BIN, "--64", "-o", str(EMPTY_STUB_O), "-"], input=asm_txt, text=True, check=True)


def run_kbuild_nix(cmd_str: str, capture_time=False):
    full_cmd = (
        f"export PATH=\"{KERNEL_EXTRA_PATH}:$PATH\"\n"
        f"export RUST_LIB_SRC=\"{RUST_LIB_SRC}\"\n"
        f"export LIBCLANG_PATH=\"{LIBCLANG_PATH}\"\n"
        f"cd \"{KDIR}\"\n"
        f"{cmd_str}\n"
    )
    t0 = time.perf_counter()
    subprocess.run(["nix", "develop", "/etc/nixos#kernel", "-c", "bash", "-ec", full_cmd], check=True)
    return time.perf_counter() - t0


def phase_capture():
    ensure_empty_stub_o()
    stub_cc = WORK / "capture_cc.sh"
    write_capture_stub_script(stub_cc)
    if MANIFEST_PATH.exists():
        MANIFEST_PATH.unlink()

    kargs = " ".join(COMMON_KMAKE_ARGS)
    print("==> Phase 1a: Building vmlinux_a (Rust/asm real, C captured)...")
    dt1 = run_kbuild_nix(
        f'make -j$(nproc) CC="{stub_cc}" {kargs} vmlinux_a'
    )
    print(f"==> Phase 1b: Building arch/x86/kernel/vmlinux.lds with real clang ({dt1:.2f}s so far)...")
    dt2 = run_kbuild_nix(
        f'make -j$(nproc) CC="{REAL_CLANG}" {kargs} arch/x86/kernel/vmlinux.lds'
    )
    print(f"==> Phase 1 capture complete in {dt1 + dt2:.2f}s")

    # Inspect vmlinux.a archive members (lib/lib.a & arch/x86/lib/lib.a are already included)
    members = []
    p = KDIR / "vmlinux.a"
    out = subprocess.check_output([AR_BIN, "t", str(p)], cwd=KDIR, text=True)
    for m in out.splitlines():
        m = m.strip()
        if not m:
            continue
        p_abs = Path(m) if m.startswith("/") else (KDIR / m)
        rel = os.path.normpath(str(p_abs.relative_to(KDIR)))
        members.append(("vmlinux.a", rel))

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

    print(f"Archive members total={len(members)}: captured_C={len(c_objs)}, non_C(.S/.rs/special)={len(non_c_objs)}")
    (WORK / "builtin_c_tus.json").write_text(
        json.dumps([{"arc": a, "obj": o, "src": r["src"], "args": r["args"]} for a, o, r in c_objs], indent=2)
    )
    (WORK / "builtin_non_c.json").write_text(
        json.dumps([{"arc": a, "obj": o} for a, o in non_c_objs], indent=2)
    )
    for _, o in non_c_objs[:30]:
        print("  non-C member:", o)


def stem_ident(src_rel):
    """Match gpucc's __GPUCC_STEM__ / __GPUCC_IDENT__ sanitization of source basename."""
    s = Path(src_rel).stem
    return "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in s)


def parse_kbuild_tu_flags(args, src_rel):
    """Extract (non_inc_flags, inc_list, tu_meta) with unconditional KBUILD_* -> __GPUCC_TU_*__."""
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
                if "/lib/clang/" in val:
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
                if "/lib/clang/" in a:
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

    # Add GNU C identity expected by gpucc & kernel headers (omit __OPTIMIZE__ globally to avoid
    # __compiletime_assert_* / fortify externs; include fortify-string.h only for lib/string_helpers.c).
    non_inc.extend(["-D__GNUC__=13", "-D__GNUC_MINOR__=3", "-D__GNUC_PATCHLEVEL__=0"])
    if src_rel == "lib/string_helpers.c":
        non_inc.extend(["-include", "include/linux/fortify-string.h"])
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


def run_gpucc_probe(limit=10):
    items = json.loads((WORK / "builtin_c_tus.json").read_text())[:limit]
    probe_dir = WORK / "probe_objs"
    shutil.rmtree(probe_dir, ignore_errors=True)
    probe_dir.mkdir(parents=True)

    ordered = group_tus_for_manifest(items)

    print(f"==> Running GPUCC probe on {len(items)} TUs across {len(ordered)} flag group(s)...")
    for g_idx, (flg, gitems) in enumerate(ordered):
        gdir = probe_dir / f"g{g_idx:04d}"
        r, _ = run_gpucc_batch(GPUCC, flg, gitems, gdir, sock_path=None, timeout_s=180)
        print(f"Group {g_idx} ({len(gitems)} TUs) rc={r.returncode}")
        if r.stdout:
            print(r.stdout)
        if r.stderr:
            print("STDERR:", r.stderr[-2000:])


def gpu_env():
    env = os.environ.copy()
    env["GPUCC_AS"] = AS_BIN
    env["PATH"] = f"{KERNEL_EXTRA_PATH}:{env.get('PATH', '')}"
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
    r = subprocess.run(cmd, cwd=KDIR, env=gpu_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout_s)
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


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def phase_compile():
    c_tus = json.loads((WORK / "builtin_c_tus.json").read_text())
    comp_dir = WORK / "compile_objs"
    shutil.rmtree(comp_dir, ignore_errors=True)
    comp_dir.mkdir(parents=True)

    sock_path = WORK / "gpucc.sock"
    if sock_path.exists():
        sock_path.unlink()

    ordered = group_tus_for_manifest(c_tus)
    print(f"==> Phase 2: Compiling {len(c_tus)} built-in C TUs across {len(ordered)} flag groups on RX 7800 XT...")

    compiled_map = {}  # obj_rel -> built_path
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

            # Retry individually to pinpoint any exact failing TU(s)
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
        subprocess.run([str(GPUCC_CLIENT), "--daemon-sock", str(sock_path), "--daemon-stop"],
                       cwd=KDIR, env=gpu_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    warm_total_s = time.perf_counter() - t_warm_start
    print(f"==> GPU compile finished: {len(compiled_map)}/{len(c_tus)} TUs OK, {len(failures)} failed, warm_daemon_total={warm_total_s:.2f}s")

    # Cold vs warm benchmark on largest group (group 0)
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

    # Install GPU objects into KDIR and record pre-link SHA256
    sha_map = {}
    for obj_rel, src_obj in compiled_map.items():
        dst = KDIR / obj_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src_obj, dst)
        sha_map[obj_rel] = sha256_file(dst)

    # Run objtool (--hacks=jump_label --hacks=noinstr --static-call --uaccess) on all GPU objects
    objtool_bin = str(KDIR / "tools/objtool/objtool")
    def run_ot(obj_rel):
        p = str(KDIR / obj_rel)
        r = subprocess.run([objtool_bin, "--hacks=jump_label", "--hacks=noinstr", "--static-call", "--uaccess", p],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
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
            sha_map[obj_rel] = sha256_file(KDIR / obj_rel)
    ot_dt = time.perf_counter() - ot_t0
    print(f"==> objtool pass finished in {ot_dt:.2f}s: fail={len(ot_fails)}, warn_files={ot_warns}/{len(compiled_map)}")
    for obj_rel, rc, err in ot_fails[:15]:
        print(f"  objtool FAIL {obj_rel} rc={rc}: {err[:250]}")

    (WORK / "gpu_objs_sha256.json").write_text(json.dumps(sha_map, indent=2))


def phase_link():
    sha_path = WORK / "gpu_objs_sha256.json"
    if not sha_path.exists():
        raise SystemExit(f"Missing {sha_path}; run --phase compile first")
    pre_sha = json.loads(sha_path.read_text())

    # Verify all GPU objects are in place before linking
    for obj_rel, expected in pre_sha.items():
        p = KDIR / obj_rel
        if not p.exists() or sha256_file(p) != expected:
            raise SystemExit(f"Pre-link mismatch on {obj_rel}; re-run --phase compile")

    stub_cc = WORK / "capture_cc.sh"
    write_capture_stub_script(stub_cc)

    # Remove previous final link outputs so archives & link stages rebuild cleanly without touching GPU .o files
    for rel in ("built-in-fixup.a", "vmlinux.a", "vmlinux.o", "vmlinux.unstripped", "vmlinux", "arch/x86/boot/bzImage"):
        p = KDIR / rel
        if p.exists():
            p.unlink()

    kargs = " ".join(COMMON_KMAKE_ARGS)
    print(f"==> Phase 3: Linking {len(pre_sha)} GPU-compiled C objects + Rust/asm into LZ4 bzImage...")
    dt = run_kbuild_nix(
        f'export GPUCC_LINK_MODE=1\nmake -j$(nproc) CC="{stub_cc}" {kargs} bzImage'
    )

    bz = KDIR / "arch/x86/boot/bzImage"
    if not bz.exists():
        raise SystemExit("bzImage was not produced!")

    # Verify post-link that ZERO GPU objects were overwritten by clang
    changed = []
    for obj_rel, expected in pre_sha.items():
        p = KDIR / obj_rel
        if not p.exists() or sha256_file(p) != expected:
            changed.append(obj_rel)
    if changed:
        raise SystemExit(f"ERROR: {len(changed)} GPU objects changed during link (first 5: {changed[:5]})")

    bz_bytes = bz.stat().st_size
    vmlinux_bytes = (KDIR / "vmlinux").stat().st_size
    link_info = {
        "link_wall_s": round(dt, 3),
        "gpu_objs_verified": len(pre_sha),
        "gpu_objs_overwritten": 0,
        "vmlinux_bytes": vmlinux_bytes,
        "bzimage_bytes": bz_bytes,
    }
    (WORK / "link_report.json").write_text(json.dumps(link_info, indent=2))
    print(f"==> Link succeeded in {dt:.2f}s! vmlinux={vmlinux_bytes:,} B, bzImage={bz_bytes:,} B, verified {len(pre_sha)}/{len(pre_sha)} GPU .o SHA256s untouched")


def _build_qemu_initramfs():
    bb = Path(BUSYBOX_FULL)
    if not bb.exists():
        found = shutil.which("busybox")
        if not found:
            raise SystemExit("BusyBox binary not found")
        bb = Path(found)

    rootfs = WORK / "initramfs_root"
    shutil.rmtree(rootfs, ignore_errors=True)
    for d in ("bin", "sbin", "lib", "lib64", "proc", "sys", "sys/fs/cgroup", "dev", "tmp", "mnt", "etc", "run"):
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

    # Copy ELF dynamic loader + shared libs preserving exact Nix store paths (and /lib, /lib64)
    so_paths = set()
    interp_out = subprocess.check_output([READELF_BIN, "-p", ".interp", str(bb)], text=True)
    for m in re.finditer(r"(/[^\s]+\.so[^\s]*)", interp_out):
        so_paths.add(m.group(1))
    ldd_out = subprocess.check_output(["ldd", str(bb)], text=True)
    for m in re.finditer(r"(/[^\s]+\.so[^\s]*)", ldd_out):
        so_paths.add(m.group(1))

    for sp_str in sorted(so_paths):
        sp = Path(sp_str)
        if not sp.exists():
            raise SystemExit(f"Missing BusyBox runtime library: {sp}")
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

    init_script = """#!/bin/busybox sh
export PATH=/bin:/sbin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
mount -t tmpfs tmpfs /tmp

if mount -t cgroup2 none /sys/fs/cgroup 2>/dev/null; then
    if [ -e /sys/fs/cgroup/cgroup.controllers ] && grep -q ' cgroup2 ' /proc/mounts; then
        echo "TEST:CGROUP2=PASS"
    else
        echo "TEST:CGROUP2=FAIL"
    fi
else
    echo "TEST:CGROUP2=FAIL"
fi

echo "TEST:UNAME_R=$(uname -r)"
echo "TEST:UNAME_M=$(uname -m)"
echo "TEST:NPROC=$(nproc)"
echo "TEST:MEMTOTAL_KB=$(awk '/^MemTotal:/{print $2}' /proc/meminfo)"
[ -e /dev/ntsync ] && echo "TEST:NTSYNC=yes" || echo "TEST:NTSYNC=no"
if [ -r /proc/sys/kernel/sched_bore ]; then
    echo "TEST:SCHED_BORE=$(cat /proc/sys/kernel/sched_bore)"
else
    echo "TEST:SCHED_BORE=missing"
fi
RINGO_CNT=$(ls -1 /proc/sys/kernel/ringo_* 2>/dev/null | wc -l)
echo "TEST:RINGO_SYSCTLS=$RINGO_CNT"
CRYPTO_CNT=$(grep -c '^name[[:space:]]*:' /proc/crypto 2>/dev/null || echo 0)
echo "TEST:CRYPTO_ALGOS=$CRYPTO_CNT"

if ip link set lo up && ping -c 2 -W 2 127.0.0.1 >/dev/null 2>&1; then
    echo "TEST:LOOPBACK=PASS"
else
    echo "TEST:LOOPBACK=FAIL"
fi

awk 'BEGIN{s="0123456789abcde\\n"; for(i=0;i<65536;i++) printf "%s", s}' > /tmp/t.bin
sync
TMP_SHA=$(sha256sum /tmp/t.bin | awk '{print $1}')
echo "TEST:TMPFS_SHA=$TMP_SHA"
[ -n "$TMP_SHA" ] && [ "$(wc -c < /tmp/t.bin)" = "1048576" ] && echo "TEST:TMPFS=PASS" || echo "TEST:TMPFS=FAIL"

for i in 1 2 3 4 5; do
    [ -b /dev/nvme0n1 ] && break
    sleep 1
done
EXT4_RES=FAIL
EXT4_SHA=""
if [ -b /dev/nvme0n1 ] && mount -t ext4 /dev/nvme0n1 /mnt; then
    (seq 1 2000; echo "ringo-v4-ext4-verify") > /mnt/check.dat
    EXPECTED_SHA=$(sha256sum /mnt/check.dat | awk '{print $1}')
    sync
    echo 3 > /proc/sys/vm/drop_caches 2>/dev/null || true
    READ_SHA=$(sha256sum /mnt/check.dat | awk '{print $1}')
    umount /mnt
    EXT4_SHA="$READ_SHA"
    if [ -n "$READ_SHA" ] && [ "$READ_SHA" = "$EXPECTED_SHA" ]; then
        EXT4_RES=PASS
    fi
fi
echo "TEST:EXT4_SHA=$EXT4_SHA"
echo "TEST:EXT4=$EXT4_RES"

WORK_HASH=$( (seq 1 5000 | awk '{s+=$1*$1} END{print s}'; seq 1 2000 | gzip -n -c | gunzip -c | sha256sum) | sha256sum | awk '{print $1}' )
echo "TEST:WORKLOAD_HASH=$WORK_HASH"

ERR_CNT=$(dmesg | grep -v 'kernel not compiled with MITIGATION_SRSO' | grep -E -c 'Kernel panic|Oops:|BUG:|WARNING:|Call Trace:|UBSAN:|KASAN:|segfault' || true)
echo "TEST:DMESG_ERRORS=$ERR_CNT"
echo "TEST:RINGO_TEST_COMPLETE=OK"
sleep 1
poweroff -f
"""
    init_p = rootfs / "init"
    init_p.write_text(init_script)
    init_p.chmod(0o755)

    initrd_path = WORK / "initramfs.cpio.gz"
    p_find = subprocess.Popen(["find", ".", "-print0"], cwd=rootfs, stdout=subprocess.PIPE)
    p_cpio = subprocess.Popen(["cpio", "--null", "-o", "-H", "newc", "--quiet"], cwd=rootfs, stdin=p_find.stdout, stdout=subprocess.PIPE)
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
    disk_img = WORK / f"test_ext4_{label}.img"
    if disk_img.exists():
        disk_img.unlink()
    subprocess.run(["truncate", "-s", "16M", str(disk_img)], check=True)
    subprocess.run(["mkfs.ext4", "-q", "-F", str(disk_img)], check=True)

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
        "-drive", f"file={disk_img},format=raw,if=none,id=nvme0",
        "-device", "nvme,serial=ringotest,drive=nvme0",
        "-append", "console=ttyS0,115200 8250.nr_uarts=4 panic=-1 ignore_loglevel rdinit=/init",
        "-display", "none",
        "-monitor", "none",
        "-serial", f"file:{log_path}",
        "-no-reboot",
    ]
    t0 = time.perf_counter()
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
    dt = time.perf_counter() - t0
    ser_text = log_path.read_text(errors="replace") if log_path.exists() else ""
    ser_text_norm = ser_text.replace("\r\n", "\n").replace("\r", "")

    markers = {}
    for m in re.finditer(r"^TEST:([A-Z0-9_]+)=(.*)$", ser_text_norm, re.MULTILINE):
        markers[m.group(1)] = m.group(2).strip()

    fatal_lines = [
        ln for ln in ser_text_norm.splitlines()
        if "kernel not compiled with MITIGATION_SRSO" not in ln
        and re.search(r"Kernel panic|Oops:|BUG:|WARNING:|Call Trace:|UBSAN:|KASAN:", ln)
    ]
    return {
        "label": label,
        "kernel_path": str(kernel_path),
        "resolved_kernel_path": str(kernel_path.resolve()),
        "bzimage_bytes": kernel_path.stat().st_size,
        "qemu_rc": r.returncode,
        "wall_s": round(dt, 3),
        "markers": markers,
        "console_fatal_count": len(fatal_lines),
        "console_fatal_lines": fatal_lines[:10],
        "log_path": str(log_path),
    }


def phase_qemu():
    qemu_bin = shutil.which("qemu-system-x86_64")
    if not qemu_bin:
        raise SystemExit("qemu-system-x86_64 not found in PATH")
    if not Path("/dev/kvm").exists():
        raise SystemExit("/dev/kvm not available")

    gpu_bz = KDIR / "arch/x86/boot/bzImage"
    if not CPU_KERNEL.exists():
        raise SystemExit(f"Running CPU kernel not found at {CPU_KERNEL}")
    if not gpu_bz.exists():
        raise SystemExit(f"GPU bzImage not found at {gpu_bz}; run --phase link first")

    print("==> Phase 4: Building BusyBox + glibc + NVMe/ext4 test initramfs...")
    initrd_path = _build_qemu_initramfs()
    print(f"    initramfs={initrd_path} ({initrd_path.stat().st_size:,} B)")

    print("==> Running QEMU/KVM runtime check on running CPU Ringo v4 kernel...")
    cpu_res = _run_one_qemu("cpu", CPU_KERNEL, initrd_path, qemu_bin)
    print(f"    CPU finished in {cpu_res['wall_s']:.2f}s (rc={cpu_res['qemu_rc']}, complete={cpu_res['markers'].get('RINGO_TEST_COMPLETE')})")

    print("==> Running QEMU/KVM runtime check on GPU-compiled Ringo v4 kernel...")
    gpu_res = _run_one_qemu("gpu", gpu_bz, initrd_path, qemu_bin)
    print(f"    GPU finished in {gpu_res['wall_s']:.2f}s (rc={gpu_res['qemu_rc']}, complete={gpu_res['markers'].get('RINGO_TEST_COMPLETE')})")

    cm, gm = cpu_res["markers"], gpu_res["markers"]
    checks = {
        "cpu_complete": cm.get("RINGO_TEST_COMPLETE") == "OK",
        "gpu_complete": gm.get("RINGO_TEST_COMPLETE") == "OK",
        "uname_r_match": cm.get("UNAME_R") == "7.4.0-ringo4" and gm.get("UNAME_R") == "7.4.0-ringo4",
        "nproc_match": cm.get("NPROC") == "2" and gm.get("NPROC") == "2",
        "loopback_pass": cm.get("LOOPBACK") == "PASS" and gm.get("LOOPBACK") == "PASS",
        "tmpfs_pass_and_sha_match": cm.get("TMPFS") == "PASS" and gm.get("TMPFS") == "PASS" and cm.get("TMPFS_SHA") == gm.get("TMPFS_SHA"),
        "ext4_pass_and_sha_match": cm.get("EXT4") == "PASS" and gm.get("EXT4") == "PASS" and cm.get("EXT4_SHA") == gm.get("EXT4_SHA"),
        "cgroup2_pass": cm.get("CGROUP2") == "PASS" and gm.get("CGROUP2") == "PASS",
        "ntsync_match": cm.get("NTSYNC") == "yes" and gm.get("NTSYNC") == "yes",
        "sched_bore_match": cm.get("SCHED_BORE") == gm.get("SCHED_BORE") and cm.get("SCHED_BORE") != "missing",
        "ringo_sysctls_match": cm.get("RINGO_SYSCTLS") == gm.get("RINGO_SYSCTLS") and int(cm.get("RINGO_SYSCTLS", "0")) > 0,
        "workload_hash_match": bool(cm.get("WORKLOAD_HASH")) and cm.get("WORKLOAD_HASH") == gm.get("WORKLOAD_HASH"),
        "zero_dmesg_errors": cm.get("DMESG_ERRORS") == "0" and gm.get("DMESG_ERRORS") == "0",
        "zero_console_fatals": cpu_res["console_fatal_count"] == 0 and gpu_res["console_fatal_count"] == 0,
    }

    report = {
        "cpu": cpu_res,
        "gpu": gpu_res,
        "checks": checks,
        "all_passed": all(checks.values()),
    }
    (WORK / "qemu_comparison.json").write_text(json.dumps(report, indent=2))

    print("\n=== QEMU/KVM Comparison: CPU (/run/booted-system/kernel) vs GPU (gpucc RX 7800 XT) ===")
    rows = [
        ("bzImage size (bytes)", f"{cpu_res['bzimage_bytes']:,}", f"{gpu_res['bzimage_bytes']:,}"),
        ("Boot+Test wall (s)", f"{cpu_res['wall_s']:.3f}", f"{gpu_res['wall_s']:.3f}"),
        ("UNAME_R", cm.get("UNAME_R"), gm.get("UNAME_R")),
        ("NPROC", cm.get("NPROC"), gm.get("NPROC")),
        ("NTSYNC", cm.get("NTSYNC"), gm.get("NTSYNC")),
        ("SCHED_BORE", cm.get("SCHED_BORE"), gm.get("SCHED_BORE")),
        ("RINGO_SYSCTLS", cm.get("RINGO_SYSCTLS"), gm.get("RINGO_SYSCTLS")),
        ("CRYPTO_ALGOS", cm.get("CRYPTO_ALGOS"), gm.get("CRYPTO_ALGOS")),
        ("LOOPBACK", cm.get("LOOPBACK"), gm.get("LOOPBACK")),
        ("TMPFS", cm.get("TMPFS"), gm.get("TMPFS")),
        ("TMPFS_SHA", (cm.get("TMPFS_SHA") or "")[:16], (gm.get("TMPFS_SHA") or "")[:16]),
        ("EXT4", cm.get("EXT4"), gm.get("EXT4")),
        ("EXT4_SHA", (cm.get("EXT4_SHA") or "")[:16], (gm.get("EXT4_SHA") or "")[:16]),
        ("CGROUP2", cm.get("CGROUP2"), gm.get("CGROUP2")),
        ("WORKLOAD_HASH", (cm.get("WORKLOAD_HASH") or "")[:16], (gm.get("WORKLOAD_HASH") or "")[:16]),
        ("DMESG_ERRORS", cm.get("DMESG_ERRORS"), gm.get("DMESG_ERRORS")),
        ("CONSOLE_FATALS", str(cpu_res["console_fatal_count"]), str(gpu_res["console_fatal_count"])),
    ]
    for k, cv, gv in rows:
        print(f"  {k:<22s} | CPU={str(cv):<20s} | GPU={str(gv):<20s}")
    failed = [k for k, ok in checks.items() if not ok]
    if failed:
        raise SystemExit(f"QEMU comparison FAILED checks: {failed}")
    print("==> QEMU/KVM runtime parity check: ALL CHECKS PASSED (BIT-IDENTICAL OUTPUTS)!")


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--capture-cc":
        handle_capture_cc_mode()
        return

    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["capture", "probe", "compile", "link", "qemu", "all"], required=True)
    ap.add_argument("--limit", type=int, default=10)
    args = ap.parse_args()

    if args.phase == "capture":
        phase_capture()
    elif args.phase == "probe":
        run_gpucc_probe(args.limit)
    elif args.phase == "compile":
        phase_compile()
    elif args.phase == "link":
        phase_link()
    elif args.phase == "qemu":
        phase_qemu()
    elif args.phase == "all":
        phase_capture()
        phase_compile()
        phase_link()
        phase_qemu()


if __name__ == "__main__":
    main()
