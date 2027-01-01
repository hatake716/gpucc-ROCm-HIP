#!/usr/bin/env bash
set -euo pipefail

GPUCC="./build/gpucc"
CLIENT="./build/gpucc-client"
WORK="build/test_tu_manifest_work"
rm -rf "$WORK"
mkdir -p "$WORK/shared" "$WORK/dir_a" "$WORK/dir_b" "$WORK/src"

cat > "$WORK/shared/common_defs.h" << 'EOF'
#ifndef _COMMON_DEFS_H
#define _COMMON_DEFS_H
#define PASTE2(a, b) a##b
#define PASTE(a, b) PASTE2(a, b)
#define STR1(x) #x
#define STR(x) STR1(x)
static inline int common_base_val(void) { return 7; }
#endif
EOF

cat > "$WORK/shared/wrap.h" << 'EOF'
#ifndef _WRAP_H
#define _WRAP_H
#include "priv.h"
static inline int get_wrap_priv(void) { return PRIV_VAL; }
#endif
EOF

cat > "$WORK/shared/probe_hi.h" << 'EOF'
#ifndef _PROBE_HI_H
#define _PROBE_HI_H
#if __has_include("priv.h")
#define PROBE_HAS_PRIV 1
#else
#define PROBE_HAS_PRIV 0
#endif
#endif
EOF

cat > "$WORK/dir_a/priv.h" << 'EOF'
#ifndef _PRIV_H
#define _PRIV_H
#define PRIV_VAL 111
#endif
EOF

cat > "$WORK/dir_b/priv.h" << 'EOF'
#ifndef _PRIV_H
#define _PRIV_H
#define PRIV_VAL 222
#endif
EOF

cat > "$WORK/src/tu_a.c" << 'EOF'
#include "common_defs.h"
#include "priv.h"
#include "wrap.h"
#include "probe_hi.h"

int PASTE(modsym_, __KBUILD_MODNAME)(void) { return 101; }
const char *a_basename(void) { return KBUILD_BASENAME; }
const char *a_modname(void)  { return KBUILD_MODNAME; }
const char *a_modfile(void)  { return KBUILD_MODFILE; }
const char *a_ident_s(void)  { return STR(__KBUILD_MODNAME); }
int a_direct_priv(void)      { return PRIV_VAL; }
int a_trans_priv(void)       { return get_wrap_priv() + common_base_val(); }
int a_has_priv(void)         { return PROBE_HAS_PRIV; }
EOF

cat > "$WORK/src/tu_b.c" << 'EOF'
#include "common_defs.h"
#include "wrap.h"
#include "priv.h"

int PASTE(modsym_, __KBUILD_MODNAME)(void) { return 202; }
const char *b_basename(void) { return KBUILD_BASENAME; }
const char *b_modname(void)  { return KBUILD_MODNAME; }
const char *b_modfile(void)  { return KBUILD_MODFILE; }
const char *b_ident_s(void)  { return STR(__KBUILD_MODNAME); }
int b_direct_priv(void)      { return PRIV_VAL; }
int b_trans_priv(void)       { return get_wrap_priv() + common_base_val(); }
EOF

cat > "$WORK/src/tu_c.c" << 'EOF'
#include "common_defs.h"
#include "probe_hi.h"

int PASTE(modsym_, __KBUILD_MODNAME)(void) { return 303; }
const char *c_basename(void) { return KBUILD_BASENAME; }
const char *c_modname(void)  { return KBUILD_MODNAME; }
const char *c_modfile(void)  { return KBUILD_MODFILE; }
const char *c_ident_s(void)  { return STR(__KBUILD_MODNAME); }
int c_has_priv(void)         { return PROBE_HAS_PRIV; }
#if __has_include("priv.h")
int c_direct_hi(void)        { return 1; }
#else
int c_direct_hi(void)        { return 0; }
#endif
EOF

cat > "$WORK/main_driver.c" << 'EOF'
#include <stdio.h>
#include <string.h>

extern int modsym_alpha_ident(void);
extern int modsym_beta_mod(void);
extern int modsym_gamma_core(void);

extern const char *a_basename(void);
extern const char *a_modname(void);
extern const char *a_modfile(void);
extern const char *a_ident_s(void);
extern int a_direct_priv(void);
extern int a_trans_priv(void);
extern int a_has_priv(void);

extern const char *b_basename(void);
extern const char *b_modname(void);
extern const char *b_modfile(void);
extern const char *b_ident_s(void);
extern int b_direct_priv(void);
extern int b_trans_priv(void);

extern const char *c_basename(void);
extern const char *c_modname(void);
extern const char *c_modfile(void);
extern const char *c_ident_s(void);
extern int c_has_priv(void);
extern int c_direct_hi(void);

int main(void) {
    if (strcmp(a_basename(), "alpha-base") != 0) return 1;
    if (strcmp(a_modname(),  "alpha-mod")  != 0) return 2;
    if (strcmp(a_ident_s(),  "alpha_ident") != 0) return 3;
    if (strcmp(a_modfile(),  "drivers/net/alpha-file") != 0) return 4;
    if (modsym_alpha_ident() != 101) return 5;
    if (a_direct_priv() != 111) return 6;
    if (a_trans_priv()  != 118) return 7;
    if (a_has_priv()    != 1)   return 8;

    if (strcmp(b_basename(), "beta_base") != 0) return 11;
    if (strcmp(b_modname(),  "beta-mod")  != 0) return 12;
    if (strcmp(b_ident_s(),  "beta_mod")  != 0) return 13;
    if (strcmp(b_modfile(),  "fs/beta/file") != 0) return 14;
    if (modsym_beta_mod() != 202) return 15;
    if (b_direct_priv() != 222) return 16;
    if (b_trans_priv()  != 229) return 17;

    if (strcmp(c_basename(), "gamma") != 0) return 21;
    if (strcmp(c_modname(),  "gamma-core") != 0) return 22;
    if (strcmp(c_ident_s(),  "gamma_core") != 0) return 23;
    if (strcmp(c_modfile(),  "kernel/gamma") != 0) return 24;
    if (modsym_gamma_core() != 303) return 25;
    if (c_has_priv() != 0) return 26;
    if (c_direct_hi() != 0) return 27;

    printf("TU_MANIFEST TEST: ALL PASSED\n");
    return 0;
}
EOF

printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$WORK/src/tu_a.c" "$WORK/out_1/tu_a.o" '"alpha-base"' '"alpha-mod"' 'alpha_ident' '"drivers/net/alpha-file"' "$WORK/dir_a" \
    > "$WORK/manifest.tsv"
printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$WORK/src/tu_b.c" "$WORK/out_2/nested/tu_b.o" '"beta_base"' '"beta-mod"' 'beta_mod' '"fs/beta/file"' "$WORK/dir_b" \
    >> "$WORK/manifest.tsv"
printf "%s\t%s\t%s\t%s\t%s\t%s\n" \
    "$WORK/src/tu_c.c" "$WORK/out_3/tu_c.o" '"gamma"' '"gamma-core"' 'gamma_core' '"kernel/gamma"' \
    >> "$WORK/manifest.tsv"

COMMON_FLAGS=(
    --arch=D
    "-I$WORK/shared"
    -DKBUILD_BASENAME=__GPUCC_TU_BASENAME__
    -DKBUILD_MODNAME=__GPUCC_TU_MODNAME__
    -D__KBUILD_MODNAME=__GPUCC_TU_MODIDENT__
    -DKBUILD_MODFILE=__GPUCC_TU_MODFILE__
    --tu-manifest "$WORK/manifest.tsv"
)

# 1. Direct standalone invocation
"$GPUCC" "${COMMON_FLAGS[@]}"
gcc "$WORK/main_driver.c" "$WORK/out_1/tu_a.o" "$WORK/out_2/nested/tu_b.o" "$WORK/out_3/tu_c.o" -o "$WORK/driver_direct"
"$WORK/driver_direct"

# 2. Resident daemon cold + Tier-1 warm + header invalidation check
SOCK="/tmp/gpucc_test_manifest_$$.sock"
trap ' "$CLIENT" --daemon-sock "$SOCK" --daemon-stop >/dev/null 2>&1 || true; rm -rf "$SOCK" "$WORK" ' EXIT

rm -rf "$WORK/out_1" "$WORK/out_2" "$WORK/out_3"
"$CLIENT" --daemon-sock "$SOCK" "${COMMON_FLAGS[@]}"
"$CLIENT" --daemon-sock "$SOCK" "${COMMON_FLAGS[@]}"
gcc "$WORK/main_driver.c" "$WORK/out_1/tu_a.o" "$WORK/out_2/nested/tu_b.o" "$WORK/out_3/tu_c.o" -o "$WORK/driver_daemon"
"$WORK/driver_daemon"

# Verify extra -I header edit invalidates Tier-1 snapshot properly
cat > "$WORK/dir_a/priv.h" << 'EOF'
#ifndef _PRIV_H
#define _PRIV_H
#define PRIV_VAL 333
#endif
EOF
sleep 0.05
touch "$WORK/dir_a/priv.h"
"$CLIENT" --daemon-sock "$SOCK" "${COMMON_FLAGS[@]}"
cat > "$WORK/check_inval.c" << 'EOF'
#include <stdio.h>
extern int a_direct_priv(void);
extern int a_trans_priv(void);
int main(void) {
    if (a_direct_priv() != 333 || a_trans_priv() != 340) return 1;
    printf("TU_MANIFEST DAEMON INVALIDATION: PASSED\n");
    return 0;
}
EOF
gcc "$WORK/check_inval.c" "$WORK/out_1/tu_a.o" -o "$WORK/driver_inval"
"$WORK/driver_inval"
