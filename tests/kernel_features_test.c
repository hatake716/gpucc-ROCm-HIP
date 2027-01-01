#include <stdio.h>
#include <stdint.h>
#include <stdarg.h>
#include <string.h>
#include <stdlib.h>

extern void __compiletime_assert_999(void); // MUST NEVER BE REFERENCED!
extern void __gpucc_unreachable_tail(void); // MUST NEVER BE REFERENCED (pruned after noreturn)!

// 1. Custom sections (code + data + const rodata)
__attribute__((section(".init.text")))
int init_fn(int x) { return x * 3 + 1; }

__attribute__((section(".init.data")))
int init_var = 42;

typedef int (*initcall_t)(int);
static const initcall_t __used_initcall __attribute__((used, section(".initcall6.init"))) = init_fn;

// 2. Weak symbol + alias
__attribute__((weak))
int weak_func(void) { return 111; }

int real_target(int a) { return a + 77; }
int alias_target(int a) __attribute__((alias("real_target")));

// 3. Variadic function (under -mno-sse MUST have ZERO xmm instructions!)
int sum_var(int n, ...) {
    va_list ap;
    va_start(ap, n);
    int s = 0;
    for (int i = 0; i < n; i++) s += va_arg(ap, int);
    va_end(ap);
    return s;
}

// 4. GNU range & nested designators
struct Pair { int a; int b; };
struct Outer { struct Pair p; int arr[4]; };
static struct Outer g_outer = {
    .p.a = 10,
    .p.b = 20,
    .arr = { [1 ... 3] = 99 }
};

// 4b. WMI parenthesized char[] string initializer + SF_TOP_CONST .rodata vs mutable .data
struct wmi_device_id_test {
    const char guid_string[37];
    int flags;
};
static const struct wmi_device_id_test wmi_ids_ro[] = {
    { ("05122C01-7D05-4138-843F-6B7B58C5A211"), 1 },
    { (("A2345678-1234-5678-9ABC-DEF012345678")), 2 },
    { "", 0 },
};
static int g_mut_val = 7;
static const int g_ro_val = 123;
static const int *g_mut_ptr_to_const = &g_ro_val;
static const int * const g_ro_ptr_to_ro = &g_ro_val;

// 4c. Zero-param .pushsection inline asm helper (stac/clac pattern) & __always_inline -> .init.text
static __inline__ void zero_param_pushsec_helper(void) {
    __asm__ __volatile__("1: nop\n\t.pushsection .rodata.pushsec_test,\"a\"\n\t.long 1b - .\n\t.popsection" ::: "memory");
}

static __inline__ __attribute__((__always_inline__)) int always_inl_init_helper(int x) {
    return init_fn(x) + 1;
}

__attribute__((section(".init.text")))
int init_caller_of_always_inl(int x) {
    return always_inl_init_helper(x);
}

__attribute__((__noreturn__))
static void fatal_noreturn_helper(int code) {
    exit(code);
}

static int test_noreturn_switch(int v) {
    switch (v) {
        case 0: return 10;
        case 1: return 20;
        default:
            fatal_noreturn_helper(9);
            __gpucc_unreachable_tail();
    }
    __gpucc_unreachable_tail();
    return 0;
}

__attribute__((noinline))
static unsigned long echo_pos_noinline(unsigned long p) {
    return p;
}

static __inline__ __attribute__((__always_inline__)) unsigned long always_inl_echo_pos(unsigned long p) {
    if (__builtin_constant_p(p))
        return p + 10000UL;
    return echo_pos_noinline(p);
}

__attribute__((noinline))
static unsigned long test_bpf_pack_forward_goto(int n, int runtime_x) {
    unsigned long pos;
    for (int i = 0; i < n; i++) {
        pos = (unsigned long)(runtime_x + 17);
        goto found_free_area;
    }
    pos = 0;
found_free_area:
    return always_inl_echo_pos(pos);
}

__attribute__((noinline))
static unsigned long test_err_forward_goto(int runtime_x) {
    int err = 0;
    if (runtime_x > 0) {
        err = 7;
        goto out_err;
    }
out_err:
    return always_inl_echo_pos((unsigned long)err);
}

__attribute__((noinline))
static unsigned long test_switch_case_const_inval(int sel) {
    unsigned long v = 5;
    unsigned long ret = 99;
    switch (sel) {
        case 1:
            v = 0;
            break;
        case 2:
            ret = always_inl_echo_pos(v);
            break;
        default:
            break;
    }
    return ret;
}

__attribute__((noinline))
static unsigned long test_stmt_expr_goto_inval(int runtime_x) {
    return ({
        unsigned long p;
        if (runtime_x > 0) {
            p = 24;
            goto se_lbl;
        }
        p = 0;
se_lbl:
        always_inl_echo_pos(p);
    });
}

// 5. __builtin_constant_p + dead branch elimination + _Generic + __auto_type + overflow builtins
int test_kernel_builtins(int runtime_x) {
    int fails = 0;

    // Constant branch MUST be eliminated so __compiletime_assert_999 is NEVER emitted!
    if (0) {
        __compiletime_assert_999();
    }
    if (!__builtin_constant_p(123 + 456)) {
        __compiletime_assert_999();
    }
    if (__builtin_constant_p(runtime_x)) {
        __compiletime_assert_999();
    }
    int c1 = __builtin_constant_p(42) ? 10 : (__compiletime_assert_999(), 20);
    if (c1 != 10) fails++;

    int c2 = __builtin_choose_expr(sizeof(long) == 8, 55, (__compiletime_assert_999(), 66));
    if (c2 != 55) fails++;

    if (!__builtin_types_compatible_p(int, signed int)) fails++;
    if (__builtin_types_compatible_p(int, long)) fails++;

    // _Generic
    long lv = 5;
    int g1 = _Generic((runtime_x), int: 1, long: 2, default: 3);
    int g2 = _Generic((lv),        int: 1, long: 2, default: 3);
    if (g1 != 1 || g2 != 2) fails++;

    // __auto_type
    __auto_type ax = runtime_x + 5;
    if (ax != runtime_x + 5) fails++;

    // __builtin_ffs / ffsll
    if (__builtin_ffs(0) != 0) fails++;
    if (__builtin_ffs(1) != 1) fails++;
    if (__builtin_ffs(8) != 4) fails++;
    if (__builtin_ffsll(1ULL << 40) != 41) fails++;

    // __builtin_add/sub/mul_overflow
    uint32_t ures = 0;
    if (!__builtin_add_overflow(0xFFFFFFFFu, 1u, &ures) || ures != 0) fails++;
    if (__builtin_add_overflow(10u, 20u, &ures) || ures != 30) fails++;
    if (!__builtin_sub_overflow(0u, 1u, &ures)) fails++;
    int32_t sres = 0;
    if (!__builtin_add_overflow(0x7FFFFFFF, 1, &sres)) fails++;
    if (__builtin_mul_overflow(100, 200, &sres) || sres != 20000) fails++;

    // __builtin_memcpy / memset / strlen
    char buf[16];
    __builtin_memset(buf, 0, 16);
    __builtin_memcpy(buf, "kernel", 7);
    if (__builtin_strlen(buf) != 6) fails++;
    if (__builtin_memcmp(buf, "kernel", 7) != 0) fails++;

    // Regression test for Linux `for_class_mod_mem_type`: parenthesized loop vars
    // (`enum T (type) = 0; ...; (type)++`) must NOT remain const-folded across iterations.
    enum mod_mem_t {
        MM_TEXT = 0, MM_DATA = 1, MM_RODATA = 2, MM_RO_AFTER_INIT = 3,
        MM_INIT_TEXT = 4, MM_INIT_DATA = 5, MM_INIT_RODATA = 6, MM_NUM = 7
    };
    int text_mask = 0, data_mask = 0;
    for (enum mod_mem_t (t) = 0; (t) < MM_NUM; (t)++) {
        if ((t) == MM_TEXT || (t) == MM_INIT_TEXT)
            text_mask |= (1 << (t));
    }
    for (enum mod_mem_t (t) = 0; (t) < MM_NUM; (t)++) {
        if (!((t) == MM_TEXT || (t) == MM_INIT_TEXT))
            data_mask |= (1 << (t));
    }
    if (text_mask != ((1 << 0) | (1 << 4))) fails++;
    if (data_mask != ((1 << 1) | (1 << 2) | (1 << 3) | (1 << 5) | (1 << 6))) fails++;

    // Also verify prefix `++(v)`, `&(v)`, `(v) += 2`, and inline asm output `"+r"(v)` in loops.
    int pv = 0, psum = 0;
    while (pv < 5) {
        if (pv == 3) psum += 100;
        ++(pv);
    }
    if (psum != 100 || pv != 5) fails++;

    int av = 0, asum = 0;
    for (int k = 0; k < 4; k++) {
        int *p = &(av);
        if (av == 2) asum += 50;
        (*p)++;
    }
    if (asum != 50 || av != 4) fails++;

    int asm_v = 0, asm_sum = 0;
    for (int k = 0; k < 4; k++) {
        if (asm_v == 2) asm_sum += 25;
        __asm__ volatile("addl $1, %0" : "+r"(asm_v));
    }
    if (asm_sum != 25 || asm_v != 4) fails++;

    // Regression test for block-scope static `__ADDRESSABLE`-style pointer with
    // `__used__` and `__section__` attributes after `*` in pointer declarator.
    static const void * __attribute__((__used__)) __attribute__((__section__(".rodata.addr_keep")))
        addr_keep_ptr = (const void *)&test_kernel_builtins;
    (void)addr_keep_ptr;

#ifdef TEST_KERNEL_MODEL_IF_MERGE
    // Regression test for `dma_direct_alloc` pattern: forward `goto` inside an
    // unrelated `if` must not poison constant propagation of untouched locals.
    extern void __gpucc_unreachable_dma_uncached(void);
    int keep_false = 0;
    int jumped_val = 0;
    if (runtime_x > 100) {
        if (runtime_x > 200) {
            jumped_val = 1;
            goto skip_mid;
        }
        return fails + 1000;
    }
skip_mid:
    jumped_val += 0;
    if (keep_false)
        __gpucc_unreachable_dma_uncached();

    // Regression test for setup_cet: uninitialized `_Bool` assigned a straight-line
    // compile-time false value, followed by stmt-expr/labels, must remain constant 0.
    extern void __gpucc_unreachable_ibt_selftest(void);
    _Bool late_const_false;
    late_const_false = 0 && (runtime_x > 0);
    int se_r = ({
        __label__ t_yes;
        int r = 0;
        if (runtime_x > 0) goto t_yes;
        r = 1;
    t_yes:
        r;
    });
    if (se_r != 0) fails++;
    if (late_const_false && (__gpucc_unreachable_ibt_selftest(), 1))
        return fails + 2000;

    // Regression test for uninitialized local assigned different constants across goto.
    int uninit_err;
    if (runtime_x > 0) {
        uninit_err = 9;
        goto uninit_done;
    }
    uninit_err = 0;
uninit_done:
    if (uninit_err != 9) fails++;
#endif

    if (test_bpf_pack_forward_goto(1, runtime_x) != (unsigned long)(runtime_x + 17)) fails++;
    unsigned long z_pack = test_bpf_pack_forward_goto(0, runtime_x);
    if (z_pack != 0UL && z_pack != 10000UL) fails++;
    if (test_err_forward_goto(runtime_x) != 7UL) fails++;
    if (test_err_forward_goto(-1) != 0UL) fails++;
    if (test_switch_case_const_inval(2) != 5UL) fails++;
    if (test_switch_case_const_inval(1) != 99UL) fails++;
    if (test_stmt_expr_goto_inval(runtime_x) != 24UL) fails++;
    if (test_stmt_expr_goto_inval(-1) != 0UL) fails++;

#ifdef TEST_KERNEL_MODEL_IF_MERGE
    // Regression test for gen_stmt `local++;` fast-path invalidating const-prop across labels
    extern void __gpucc_unreachable_postinc_lbl(void);
    int pc_i = 0;
    if (runtime_x > 100) goto pc_lbl;
    pc_i++;
pc_lbl:
    if (pc_i != 1) fails++;
#endif

    // Regression test: constant float-to-int cast ((unsigned int)1e2) without runtime XMM ops
    if (((unsigned int)1e2) != 100u || ((int)1e2) != 100) fails++;

    return fails;
}

typedef __uint128_t test_u128_t;
typedef __int128    test_s128_t;

__attribute__((noinline))
static int test_int128_ops(volatile uint64_t a64, volatile uint32_t mul32,
                           volatile uint64_t b64, volatile int shift_amt) {
    int fails = 0;

    // 1. amd_iommu_make_clear_dte pattern: 128-bit |=, &=, ^= preserving bits 64..127
    test_u128_t d0 = ((test_u128_t)0x0123456789abcdefULL << 64) | 0x0000000000000001ULL;
    test_u128_t i0 = ((test_u128_t)0xfedcba9876543210ULL << 64) | 0x0000000000000080ULL;
    test_u128_t r_or = d0;
    r_or |= i0;
    if ((uint64_t)(r_or >> 64) != 0xffffffffffffffffULL || (uint64_t)r_or != 0x81ULL) fails++;
    test_u128_t r_and = r_or;
    r_and &= ((test_u128_t)0x0000ffff0000ffffULL << 64) | 0xffULL;
    if ((uint64_t)(r_and >> 64) != 0x0000ffff0000ffffULL || (uint64_t)r_and != 0x81ULL) fails++;
    test_u128_t r_xor = r_and;
    r_xor ^= ((test_u128_t)0x0000ffff00000000ULL << 64) | 0x01ULL;
    if ((uint64_t)(r_xor >> 64) != 0x000000000000ffffULL || (uint64_t)r_xor != 0x80ULL) fails++;

    // 2. mul_u64_u32_add_u64_shr pattern: ((u128)a * mul + b) >> shift
    uint64_t mul_res = (uint64_t)((((test_u128_t)a64 * mul32) + b64) >> shift_amt);
    if (mul_res != 0x0000000200000001ULL) fails++;

    // Also carry from low 64-bit add into high 64-bit word
    volatile uint64_t max64 = 0xffffffffffffffffULL;
    test_u128_t carry_sum = ((test_u128_t)max64 * 2u) + 5ULL;
    // (2^64 - 1)*2 + 5 = 2^65 + 3 -> hi=2, lo=3
    if ((uint64_t)(carry_sum >> 64) != 2ULL || (uint64_t)carry_sum != 3ULL) fails++;

    // 3. vruntime_eligible pattern: avg >= (__int128)key * load
    volatile int64_t avg_pos = 1000LL;
    volatile int64_t avg_neg = -1000LL;
    volatile int64_t key_neg = -0x4000000000000000LL;
    volatile int64_t key_pos =  0x4000000000000000LL;
    volatile long    load_big = 1024L;
    if (!(avg_neg >= (test_s128_t)key_neg * load_big)) fails++;
    if (  avg_pos >= (test_s128_t)key_pos * load_big ) fails++;

    volatile int64_t key_sm = -5LL;
    volatile long    load_sm = 2L;
    if ( (avg_neg >= (test_s128_t)key_sm * load_sm) ) fails++; // -1000 >= -10 is false
    volatile int64_t avg_m5 = -5LL;
    if (!(avg_m5  >= (test_s128_t)key_sm * load_sm)) fails++; // -5 >= -10 is true

    // Equal high halves with unsigned bit63 difference in low half (signed & unsigned cmp)
    test_u128_t eq_hi_small = ((test_u128_t)5ULL << 64) | 1ULL;
    test_u128_t eq_hi_biglo = ((test_u128_t)5ULL << 64) | 0x8000000000000001ULL;
    if (!(eq_hi_small < eq_hi_biglo) || !(eq_hi_biglo > eq_hi_small)) fails++;
    if ( (eq_hi_biglo <= eq_hi_small) || (eq_hi_small >= eq_hi_biglo)) fails++;
    test_s128_t seq_hi_a = -((test_s128_t)1 << 65) + 1;                  // -2*2^64 + 1 (hi = -2, lo = 1)
    test_s128_t seq_hi_c = -((test_s128_t)1 << 64) - 5;                  // -2^64 - 5   (hi = -2, lo = -5)
    if (!(seq_hi_a < seq_hi_c) || !(seq_hi_c > seq_hi_a)) fails++;
    if ( (seq_hi_c <= seq_hi_a) || (seq_hi_a >= seq_hi_c)) fails++;

    // 4. Full 128x128 multiply with non-zero high halves & signed negatives
    test_u128_t m1 = ((test_u128_t)3ULL << 64) | 5ULL;
    test_u128_t m2 = ((test_u128_t)7ULL << 64) | 11ULL;
    test_u128_t mprod = m1 * m2; // hi = 3*11 + 5*7 = 68, lo = 55
    if ((uint64_t)(mprod >> 64) != 68ULL || (uint64_t)mprod != 55ULL) fails++;
    test_s128_t sm1 = -((test_s128_t)1 << 64) - 3; // -(2^64 + 3)
    test_s128_t sm2 = 4;
    test_s128_t smprod = sm1 * sm2; // -(4*2^64 + 12)
    if (smprod != -((test_s128_t)4 << 64) - 12) fails++;
    test_s128_t sm3 = -2;
    test_s128_t smnegneg = sm1 * sm3; // 2*2^64 + 6
    if ((test_u128_t)smnegneg != (((test_u128_t)2ULL << 64) | 6ULL)) fails++;

    // 5. Addition, subtraction with borrow, shifts (0, 1, 63, 64, 65, 127) & signed arith shr
    test_u128_t s_a = ((test_u128_t)5ULL << 64) | 1ULL;
    test_u128_t s_b = 3ULL;
    test_u128_t s_diff = s_a - s_b; // borrow: hi = 4, lo = ~1ULL
    if ((uint64_t)(s_diff >> 64) != 4ULL || (uint64_t)s_diff != 0xfffffffffffffffeULL) fails++;
    test_u128_t sh0 = s_a << 0;
    test_u128_t sh1 = s_a << 1;
    test_u128_t sh63 = s_a << 63;
    test_u128_t sh64 = s_a << 64;
    test_u128_t sh65 = s_a << 65;
    test_u128_t sh127 = s_a << 127;
    if (sh0 != s_a) fails++;
    if ((uint64_t)(sh1 >> 64) != 10ULL || (uint64_t)sh1 != 2ULL) fails++;
    if ((uint64_t)(sh63 >> 64) != 0x8000000000000000ULL || (uint64_t)sh63 != 0x8000000000000000ULL) fails++;
    if ((uint64_t)(sh64 >> 64) != 1ULL || (uint64_t)sh64 != 0ULL) fails++;
    if ((uint64_t)(sh65 >> 64) != 2ULL || (uint64_t)sh65 != 0ULL) fails++;
    if ((uint64_t)(sh127 >> 64) != 0x8000000000000000ULL || (uint64_t)sh127 != 0ULL) fails++;

    if ((uint64_t)(sh127 >> 127) != 1ULL || (uint64_t)(sh65 >> 65) != 1ULL) fails++;
    if ((uint64_t)(sh63 >> 63) != 1ULL || (uint64_t)(sh63 >> 64) != 0x8000000000000000ULL) fails++;

    // Unsigned logical right shift of aligned unsigned __int128 (Linux u128 style)
    typedef unsigned __int128 test_linux_u128_t __attribute__((aligned(16)));
    test_linux_u128_t lu_sh63 = (((test_linux_u128_t)5ULL << 64) | 1ULL) << 63;
    test_linux_u128_t lu_r63 = lu_sh63 >> 63;
    test_linux_u128_t lu_r64 = lu_sh63 >> 64;
    if ((uint64_t)(lu_r63 >> 64) != 1ULL || (uint64_t)lu_r63 != 1ULL) fails++;
    if ((uint64_t)(lu_r64 >> 64) != 0ULL || (uint64_t)lu_r64 != 0x8000000000000000ULL) fails++;

    volatile test_s128_t neg_sh = -((test_s128_t)1 << 65); // -2 * 2^64
    if ((neg_sh >> 1) != -((test_s128_t)1 << 64)) fails++;
    if ((neg_sh >> 63) != -4) fails++;
    if ((neg_sh >> 64) != -2) fails++;
    if ((neg_sh >> 127) != -1) fails++;

    // 6. Unary -, ~, !, ++x, --x, x++, x--
    test_u128_t u_one = ((test_u128_t)0ULL << 64) | 1ULL;
    test_s128_t neg_one = -(test_s128_t)u_one;
    if ((uint64_t)(neg_one >> 64) != ~0ULL || (uint64_t)neg_one != ~0ULL) fails++;
    test_u128_t inv = ~u_one;
    if ((uint64_t)(inv >> 64) != ~0ULL || (uint64_t)inv != ~1ULL) fails++;
    test_u128_t hi_only = ((test_u128_t)1ULL << 64);
    test_u128_t zero128 = 0;
    if ((!hi_only) != 0 || (!zero128) != 1) fails++;

    test_u128_t inc_v = ((test_u128_t)1ULL << 64) | 0xffffffffffffffffULL; // lo = all 1s, hi = 1
    test_u128_t post_old = inc_v++;
    if (post_old != (((test_u128_t)1ULL << 64) | 0xffffffffffffffffULL)) fails++;
    if ((uint64_t)(inc_v >> 64) != 2ULL || (uint64_t)inc_v != 0ULL) fails++;
    test_u128_t post_old2 = inc_v--;
    if ((uint64_t)(post_old2 >> 64) != 2ULL || (uint64_t)inc_v != 0xffffffffffffffffULL || (uint64_t)(inc_v >> 64) != 1ULL) fails++;
    test_u128_t pre_new = ++inc_v;
    if ((uint64_t)(pre_new >> 64) != 2ULL || (uint64_t)pre_new != 0ULL) fails++;
    pre_new = --inc_v;
    if ((uint64_t)(pre_new >> 64) != 1ULL || (uint64_t)pre_new != 0xffffffffffffffffULL) fails++;

    // 7. Widening casts & ConstEval non-truncation of ((u128)1 << 64)
    volatile int64_t sm1_64 = -1LL;
    volatile uint64_t um_64 = 0xffffffffffffffffULL;
    test_u128_t w_s2u = (test_u128_t)sm1_64;
    test_s128_t w_u2s = (test_s128_t)um_64;
    if ((uint64_t)(w_s2u >> 64) != ~0ULL || (uint64_t)w_s2u != ~0ULL) fails++;
    if ((uint64_t)(w_u2s >> 64) != 0ULL || (uint64_t)w_u2s != ~0ULL) fails++;
    test_u128_t ct_sh = ((test_u128_t)1 << 64);
    if ((uint64_t)(ct_sh >> 64) != 1ULL || (uint64_t)ct_sh != 0ULL) fails++;

    // 8. Ternary cond ? x128 : 0 and cond ? 0 : x128
    volatile int c1 = 1, c0 = 0;
    test_u128_t t1 = c1 ? ct_sh : 0;
    test_u128_t t0 = c0 ? ct_sh : 0;
    test_u128_t t2 = c1 ? 0 : ct_sh;
    test_u128_t t3 = c0 ? 0 : ct_sh;
    if (t1 != ct_sh || t0 != 0 || t2 != 0 || t3 != ct_sh) fails++;

    return fails;
}

// Regression test: >24 / >32 / >64 parameters (DML32 / amdgpu pattern: mix GP, SSE, stack & output ptrs)
static double dml_like_65params(
    int g0, double d0, float f0, int g1, double d1, float f1,
    int g2, double d2, float f2, int g3, double d3, float f3,
    int g4, double d4, float f4, int g5, double d5, float f5,
    int g6, double d6, float f6, int g7, double d7, float f7,
    int *out24, double *out25, float *out26, unsigned char *out27,
    int g8, double d8, float f8, int *out31,
    int g9, double d9, float f9, unsigned int *out35,
    int g10, double d10, float f10, double *out39,
    int g11, int g12, int g13, int g14, int g15, int g16, int g17, int g18,
    int g19, int g20, int g21, int g22, int g23, int g24, int g25, int g26,
    int g27, int g28, int g29, double d11, float f11,
    int *out61, double *out62, unsigned char *out63, int *out64);

static __inline__ int test_inline_20params(
    int p0, int p1, int p2, int p3, int p4,
    int p5, int p6, int p7, int p8, int p9,
    int p10, int p11, int p12, int p13, int p14,
    int p15, int p16, int p17, int p18, int p19) {
    return p0 + p16 + p17 + p18 + p19;
}

__attribute__((noinline))
static int call_dml_like_65(void) {
    int fails = 0;
    int o24 = 0, o31 = 0, o61 = 0, o64 = 0;
    double o25 = 0.0, o39 = 0.0, o62 = 0.0;
    float o26 = 0.0f;
    unsigned char o27 = 0, o63 = 0;
    unsigned int o35 = 0;
    double res = dml_like_65params(
        1, 1.5, 0.5f, 2, 2.5, 1.5f,
        3, 3.5, 2.5f, 4, 4.5, 3.5f,
        5, 5.5, 4.5f, 6, 6.5, 5.5f,
        7, 7.5, 6.5f, 8, 8.5, 7.5f,
        &o24, &o25, &o26, &o27,
        9, 9.5, 8.5f, &o31,
        10, 10.5, 9.5f, &o35,
        11, 11.5, 10.5f, &o39,
        12, 13, 14, 15, 16, 17, 18, 19,
        20, 21, 22, 23, 24, 25, 26, 27,
        28, 29, 30, 12.25, 11.25f,
        &o61, &o62, &o63, &o64);
    if (o24 != 25 || o25 != 11.0 || o26 != 9.0f || o27 != 46) fails++;
    if (o31 != 9 || o35 != 10u || o39 != 22.0) fails++;
    if (o61 != 30 || o62 != 23.5 || o63 != 99 || o64 != (12 + 29)) fails++;
    if (res != (double)(1 + 8 + 19 + 30) + 1.5 + 12.25) fails++;
    if (test_inline_20params(1,0,0,0,0, 0,0,0,0,0, 0,0,0,0,0, 0,2,3,4,5) != 15) fails++;
    return fails;
}

__attribute__((noinline))
static double dml_like_65params(
    int g0, double d0, float f0, int g1, double d1, float f1,
    int g2, double d2, float f2, int g3, double d3, float f3,
    int g4, double d4, float f4, int g5, double d5, float f5,
    int g6, double d6, float f6, int g7, double d7, float f7,
    int *out24, double *out25, float *out26, unsigned char *out27,
    int g8, double d8, float f8, int *out31,
    int g9, double d9, float f9, unsigned int *out35,
    int g10, double d10, float f10, double *out39,
    int g11, int g12, int g13, int g14, int g15, int g16, int g17, int g18,
    int g19, int g20, int g21, int g22, int g23, int g24, int g25, int g26,
    int g27, int g28, int g29, double d11, float f11,
    int *out61, double *out62, unsigned char *out63, int *out64) {
    *out24 = g0 + g7 + g8 + g1 - 2 + 7;
    *out25 = d0 + d8;
    *out26 = f0 + f8;
    *out27 = (unsigned char)(g3 + g4 + g5 + g6 + 24);
    *out31 = g8;
    *out35 = (unsigned int)g9;
    *out39 = d10 + (double)f10;
    *out61 = g29;
    *out62 = d11 + (double)f11;
    *out63 = (unsigned char)99;
    *out64 = g11 + g28;
    return (double)(g0 + g7 + g18 + g29) + d0 + d11 + (d1 - d1) + (f1 - f1) + (d2 - d2) + (f2 - f2) +
           (d3 - d3) + (f3 - f3) + (d4 - d4) + (f4 - f4) + (d5 - d5) + (f5 - f5) + (d6 - d6) + (f6 - f6) +
           (d7 - d7) + (f7 - f7) + (d9 - d9) + (f9 - f9) + (g2 - g2) + (g10 - g10) + (g12 - g12) +
           (g13 - g13) + (g14 - g14) + (g15 - g15) + (g16 - g16) + (g17 - g17) + (g19 - g19) +
           (g20 - g20) + (g21 - g21) + (g22 - g22) + (g23 - g23) + (g24 - g24) + (g25 - g25) +
           (g26 - g26) + (g27 - g27);
}

// Regression test: u32 promoted local ++/-- upper-32-bit zero extension & Step 3A peephole
__attribute__((noinline))
static int test_u32_wrap_promoted(volatile uint32_t init_max, volatile uint32_t init_zero) {
    int fails = 0;
    uint32_t u = init_max;
    uint32_t sum = 0;
    for (int i = 0; i < 4; i++) sum += u;
    u++;
    uint64_t wrapped_inc = (uint64_t)u;
    if (wrapped_inc != 0ULL || sum != 0xfffffffcU) fails++;

    uint32_t u2 = init_zero;
    uint32_t sum2 = 0;
    for (int i = 0; i < 4; i++) sum2 += u2;
    u2--;
    uint64_t wrapped_dec = (uint64_t)u2;
    if (wrapped_dec != 0xffffffffULL || sum2 != 0U) fails++;

    uint32_t u3 = init_max;
    uint32_t r3 = ++u3;
    if ((uint64_t)u3 != 0ULL || (uint64_t)r3 != 0ULL) fails++;
    return fails;
}

__attribute__((noinline))
static int ret_7_helper(void) { return 7; }

// Regression test: if_mrg else-if condition mutation & && / || / ?: branch_depth soundness
__attribute__((noinline))
static int test_const_prop_control_flow(volatile int c_false, volatile int c_true) {
    int fails = 0;
    int x = 0;
    if (c_false) {
        x = 99;
    } else if ((x = ret_7_helper()) > 10) {
        x = 88;
    }
    if (x != 7) fails++;

    int xe = 0;
    int observed_in_else = -1;
    if (c_false) {
        xe = 99;
    } else if ((xe = ret_7_helper()) > 10) {
        xe = 88;
    } else {
        observed_in_else = xe;
    }
    if (observed_in_else != 7 || xe != 7) fails++;

    int a = 0;
    if (c_false && (a = 5)) {}
    if (a != 0) fails++;
    if (c_true && (a = 5)) {}
    if (a != 5) fails++;

    int b = 0;
    if (c_true || (b = 6)) {}
    if (b != 0) fails++;
    if (c_false || (b = 6)) {}
    if (b != 6) fails++;

    int w = 0;
    int tv1 = (c_false ? (w = 5) : (w = 9));
    if (tv1 != 9 || w != 9) fails++;
    int w2 = 0;
    int tv2 = (c_true ? (w2 = 5) : (w2 = 9));
    if (tv2 != 5 || w2 != 5) fails++;

    return fails;
}

struct many_cdata_entry { const char *name; int id; };
#define MANY_CDATA_1(n) \
    static struct many_cdata_entry many_cd_##n \
        __attribute__((used, section(".test_cdata_many"))) = { "e" #n, (n) };
#define MANY_CDATA_10(p) \
    MANY_CDATA_1(p##0) MANY_CDATA_1(p##1) MANY_CDATA_1(p##2) MANY_CDATA_1(p##3) MANY_CDATA_1(p##4) \
    MANY_CDATA_1(p##5) MANY_CDATA_1(p##6) MANY_CDATA_1(p##7) MANY_CDATA_1(p##8) MANY_CDATA_1(p##9)
#define MANY_CDATA_100(p) \
    MANY_CDATA_10(p##0) MANY_CDATA_10(p##1) MANY_CDATA_10(p##2) MANY_CDATA_10(p##3) MANY_CDATA_10(p##4) \
    MANY_CDATA_10(p##5) MANY_CDATA_10(p##6) MANY_CDATA_10(p##7) MANY_CDATA_10(p##8) MANY_CDATA_10(p##9)
MANY_CDATA_100(1) MANY_CDATA_100(2) MANY_CDATA_100(3)
MANY_CDATA_100(4) MANY_CDATA_100(5) MANY_CDATA_100(6)

#define TEST_STR1(x...) #x
#define TEST_STR(x...) TEST_STR1(x)
#define TEST_ENTRY REC
#define TEST_TP_PRINTK(fmt, args...) "\"" fmt "\", " TEST_STR(args)
#define TEST_HEX_E 0x1e
#define TEST_PLUS +
#define TEST_MINUS -

struct big_4k_probe { char buf[4096]; };

static inline void inner_map_with_asm_and_label(
    unsigned long *bits, unsigned int *out_max, int *out_code,
    int type, int c, int extra) {
    if (type < 0)
        goto done;
    *out_max = (unsigned int)(type + c + extra);
    *out_code = c & 0xff;
    asm volatile("" : "+r"(extra) : "r"(c) : "memory");
    bits[0] |= (1UL << (unsigned int)(extra & 31));
done:
    return;
}

static inline void outer_map_clear_like(
    unsigned long *bits, unsigned int *out_max, int *out_code,
    int type, int c, int extra) {
    inner_map_with_asm_and_label(bits, out_max, out_code, type, c, extra);
    bits[1] &= ~(1UL << (unsigned int)(c & 31));
}

__attribute__((noinline))
static unsigned long stack_reuse_callee(int sel, unsigned long *bits, unsigned int *out_max, int *out_code, unsigned long caller_sp) {
    unsigned long my_sp = 0;
    asm volatile("mov %%rsp, %0" : "=r"(my_sp));
    unsigned long delta = (caller_sp > my_sp) ? (caller_sp - my_sp) : 0;
    unsigned long sz_probe = sizeof((struct big_4k_probe){}.buf);
    if (sz_probe != 4096UL) return 999999UL;

#define SR_CASE(n) \
    case (n): outer_map_clear_like(bits, out_max, out_code, (n) & 3, (n), (n) + 1); break;
#define SR_CASE10(p) \
    SR_CASE((p)+0) SR_CASE((p)+1) SR_CASE((p)+2) SR_CASE((p)+3) SR_CASE((p)+4) \
    SR_CASE((p)+5) SR_CASE((p)+6) SR_CASE((p)+7) SR_CASE((p)+8) SR_CASE((p)+9)

    switch (sel) {
        SR_CASE10(0)  SR_CASE10(10) SR_CASE10(20) SR_CASE10(30) SR_CASE10(40)
        SR_CASE10(50) SR_CASE10(60) SR_CASE10(70) SR_CASE10(80) SR_CASE10(90)
        case 200: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 1); break; }
        case 201: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 2); break; }
        case 202: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 3); break; }
        case 203: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 4); break; }
        case 204: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 5); break; }
        case 205: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 6); break; }
        case 206: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 7); break; }
        case 207: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 8); break; }
        case 208: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 9); break; }
        case 209: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 10); break; }
        case 210: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 11); break; }
        case 211: { struct { char b[256]; } tmp = {0}; tmp.b[0] = (char)sel; outer_map_clear_like(bits, out_max, out_code, 1, tmp.b[0], 12); break; }
        default: break;
    }
#undef SR_CASE10
#undef SR_CASE
    return delta;
}

__attribute__((noinline))
static int test_stack_frame_reuse(void) {
    int fails = 0;
    unsigned long bits[2] = { 0UL, ~0UL };
    unsigned int mx = 0;
    int code = 0;
    unsigned long sp = 0;
    asm volatile("mov %%rsp, %0" : "=r"(sp));
    unsigned long delta = stack_reuse_callee(37, bits, &mx, &code, sp);
    if (delta == 0 || delta >= 1024UL) fails++;
    if (mx != (unsigned int)((37 & 3) + 37 + 38) || code != 37) fails++;
    if (bits[0] != (1UL << (38 & 31)) || bits[1] != ~(1UL << (37 & 31))) fails++;
    unsigned long delta2 = stack_reuse_callee(205, bits, &mx, &code, sp);
    if (delta2 == 0 || delta2 >= 1024UL) fails++;
    if (code != 205 || mx != (unsigned int)(1 + 205 + 6)) fails++;
    return fails;
}

extern void undefined_if_not_eliminated(void);

static int g_se_val_a = 11;
static int g_se_val_b = 22;

__attribute__((noinline))
static int fill_two_ptrs(int **p1, int **p2) {
    *p1 = &g_se_val_a;
    *p2 = &g_se_val_b;
    return 1;
}

__attribute__((noinline))
static int fill_one_ptr(int **p) {
    *p = &g_se_val_a;
    return 1;
}

struct ptr_fill_ops {
    int (*fill)(int **p);
};

__attribute__((noinline))
static int set_nonzero_int(int *out) {
    *out = 3;
    return 1;
}

__attribute__((noinline))
static int inc_counter_ret1(int *cnt) {
    (*cnt)++;
    return 1;
}

__attribute__((noinline))
static void mutate_ptr_val(int *p, int v) {
    *p = v;
}

__attribute__((noinline))
static int ret_zero_fn(void) { return 0; }

__attribute__((noinline))
static int ret_one_fn(void) { return 1; }

__attribute__((noinline))
static int efi_partition_like(void) {
    int *gpt = NULL;
    int *ptes = NULL;
    if (!fill_two_ptrs(&gpt, &ptes) || !gpt || !ptes) {
        return -1;
    }
    return *gpt + *ptes;
}

__attribute__((noinline))
static int test_const_bool_se_and_addr_taken(void) {
    int fails = 0;

    // 1. Exact efi_partition() reproducer
    if (efi_partition_like() != 33) fails++;

    // 2. && after side effect
    int err = 0;
    int hit_and = 0;
    if (set_nonzero_int(&err) && err) hit_and = 1;
    if (hit_and != 1 || err != 3) fails++;

    // 3. Bitwise & after side effect
    int m = 0;
    int hit_band = 0;
    if (set_nonzero_int(&m) & m) hit_band = 1;
    if (hit_band != 1 || m != 3) fails++;

    // 4. Assignment in LHS of || and &&
    int x = 0;
    if ((x = ret_7_helper()) == 0 || !x) fails++;
    int y = 0;
    int ok_y = 0;
    if ((y = ret_7_helper()) && y) ok_y = 1;
    if (ok_y != 1 || y != 7) fails++;

    // 5. Indirect call & member function-pointer call in LHS of ||
    int *p1 = NULL;
    int (*fn)(int **) = fill_one_ptr;
    if (!(*fn)(&p1) || !p1) fails++;
    if (!p1 || *p1 != 11) fails++;

    int *p2 = NULL;
    struct ptr_fill_ops ops = { fill_one_ptr };
    if (!ops.fill(&p2) || !p2) fails++;
    if (!p2 || *p2 != 11) fails++;

    // 6. Mixed && 1 ||
    int r = (ret_zero_fn() && 1 || ret_one_fn());
    if (r != 1) fails++;

    // 7. Address-taken local re-assigned constant
    int v = 0;
    int *pv = &v;
    v = 0;
    mutate_ptr_val(pv, 42);
    if (v == 0) fails++;
    if (v != 42) fails++;

    // 8. Positive fold test (side effect still runs once, dead branch eliminated)
    int cnt = 0;
    if (inc_counter_ret1(&cnt) && 0) {
        undefined_if_not_eliminated();
    }
    if (cnt != 1) fails++;
    int ok_or = 0;
    if (inc_counter_ret1(&cnt) || 1) {
        ok_or = 1;
    }
    if (ok_or != 1 || cnt != 2) fails++;

    return fails;
}

// 9. Inline asm 1/2/4/8-byte struct/union register operands ("r", "=r", "+r")
typedef struct { uint8_t v; } test_u8_wrap_t;
typedef union  { uint16_t v; uint8_t b[2]; } test_u16_wrap_t;
typedef struct { uint32_t v; } test_u32_wrap_t;
typedef struct { uint64_t pmd; } test_pmd_t;

__attribute__((noinline))
static test_pmd_t emulate_pmdp_establish(test_pmd_t *pmdp, test_pmd_t pmd) {
    test_pmd_t old = pmd;
    asm volatile("xchgq %0, %1" : "+r"(old), "+m"(*pmdp) : : "memory");
    return old;
}

__attribute__((noinline))
static int test_inline_asm_small_struct_regs(void) {
    int fails = 0;

    // 8-byte non-canonical xchg (exact pmdp_establish reproducer)
    test_pmd_t mem = { 0x800000010fe008e7ULL };
    test_pmd_t nw  = { 0x80000001880008e7ULL };
    test_pmd_t ret = emulate_pmdp_establish(&mem, nw);
    if (ret.pmd != 0x800000010fe008e7ULL || mem.pmd != 0x80000001880008e7ULL) fails++;

    // Direct input ("r") and output ("=r") for 8-byte struct
    test_pmd_t in8 = { 0x8000123456789abcULL }, out8 = { 0 };
    asm volatile("movq %1, %0" : "=r"(out8) : "r"(in8));
    if (out8.pmd != in8.pmd) fails++;

    // 1-byte struct: +r, =r, r
    test_u8_wrap_t s1_in = { 0xA5 }, s1_out = { 0 }, s1_rw = { 0x10 };
    asm volatile("movb %1, %0" : "=q"(s1_out) : "q"(s1_in));
    asm volatile("addb $7, %0" : "+q"(s1_rw));
    if (s1_out.v != 0xA5 || s1_rw.v != 0x17) fails++;

    // 2-byte union: +r, =r, r
    test_u16_wrap_t s2_in = { .v = 0xBEEF }, s2_out = { .v = 0 }, s2_rw = { .v = 0x1230 };
    asm volatile("movw %1, %0" : "=r"(s2_out) : "r"(s2_in));
    asm volatile("addw $4, %0" : "+r"(s2_rw));
    if (s2_out.v != 0xBEEF || s2_rw.v != 0x1234) fails++;

    // 4-byte struct: +r, =r, r
    test_u32_wrap_t s4_in = { 0xDEADCAFEU }, s4_out = { 0 }, s4_rw = { 0x100U };
    asm volatile("movl %1, %0" : "=r"(s4_out) : "r"(s4_in));
    asm volatile("addl $55, %0" : "+r"(s4_rw));
    if (s4_out.v != 0xDEADCAFEU || s4_rw.v != 0x137U) fails++;

    return fails;
}

// 10. switch(uint32_t) with negative enum cases & constant/lean/full paths (nft_verdict_init)
enum test_nft_verdicts {
    T_NFT_CONTINUE = -1,
    T_NFT_BREAK    = -2,
    T_NFT_JUMP     = -3,
    T_NFT_GOTO     = -4,
    T_NFT_RETURN   = -5,
};

__attribute__((noinline))
static int switch_u32_lean(uint32_t code) {
    switch (code) {
        case T_NFT_CONTINUE: return 11;
        case T_NFT_BREAK:    return 22;
        case T_NFT_JUMP:     return 33;
        case T_NFT_GOTO:     return 44;
        case T_NFT_RETURN:   return 55;
        case 0:              return 100;
        case 1:              return 101;
        default:             return -22;
    }
}

__attribute__((noinline))
static int switch_u32_full(uint32_t code) {
    asm volatile("" ::: "memory");
    switch (code) {
        case T_NFT_CONTINUE: return 11;
        case T_NFT_BREAK:    return 22;
        case T_NFT_JUMP:     return 33;
        case T_NFT_GOTO:     return 44;
        case T_NFT_RETURN:   return 55;
        case 0:              return 100;
        case 1:              return 101;
        default:             return -22;
    }
}

__attribute__((noinline))
static int switch_u32_range(uint32_t code) {
    asm volatile("" ::: "memory");
    switch (code) {
        case -5 ... -1: return 77;
        default:        return -1;
    }
}

__attribute__((noinline))
static int switch_i32_u32lit(int32_t v) {
    asm volatile("" ::: "memory");
    switch (v) {
        case 0xffffffffU: return 88;
        default:          return -1;
    }
}

__attribute__((noinline))
static int test_switch_unsigned_neg_cases(void) {
    int fails = 0;

    if (switch_u32_lean((uint32_t)T_NFT_CONTINUE) != 11) fails++;
    if (switch_u32_lean((uint32_t)T_NFT_JUMP) != 33) fails++;
    if (switch_u32_lean((uint32_t)T_NFT_RETURN) != 55) fails++;
    if (switch_u32_lean(1u) != 101 || switch_u32_lean(99u) != -22) fails++;

    if (switch_u32_full((uint32_t)T_NFT_CONTINUE) != 11) fails++;
    if (switch_u32_full((uint32_t)T_NFT_JUMP) != 33) fails++;
    if (switch_u32_full((uint32_t)T_NFT_RETURN) != 55) fails++;
    if (switch_u32_full(1u) != 101 || switch_u32_full(99u) != -22) fails++;

    if (switch_u32_range((uint32_t)T_NFT_JUMP) != 77) fails++;
    if (switch_u32_range(0u) != -1) fails++;

    if (switch_i32_u32lit(-1) != 88 || switch_i32_u32lit(0) != -1) fails++;

    // Constant-switch fast path ambiguity guard
    int const_hit = 0;
    switch ((uint32_t)-3) {
        case -3: const_hit = 1; break;
        default: const_hit = 0; break;
    }
    if (const_hit != 1) fails++;

    return fails;
}

// 11. Static designated char* array (>32 + trailing NULL) & struct field override dedup relocs
static int tfn_a(void) { return 1; }
static int tfn_b(void) { return 2; }
static int tfn_c(void) { return 3; }
static int tfn_d(void) { return 4; }

static const char *const test_quirk_names[] = {
    [0] = "q0",   [1] = "q1",   [2] = "q2",   [3] = "q3",
    [4] = "q4",   [5] = "q5",   [6] = "q6",   [7] = "q7",
    [8] = "q8",   [9] = "q9",   [10] = "q10", [11] = "q11",
    [12] = "q12", [13] = "q13", [14] = "q14", [15] = "q15",
    [16] = "q16", [17] = "q17", [18] = "q18", [19] = "q19",
    [20] = "q20", [21] = "q21", [22] = "q22", [23] = "q23",
    [24] = "q24", [25] = "q25", [26] = "q26", [27] = "q27",
    [28] = "q28", [29] = "q29", [30] = "q30", [31] = "q31",
    [32] = "q32", [33] = "q33",
    NULL
};

struct test_fb_ops {
    int (*f1)(void);
    int (*f2)(void);
    int (*f3)(void);
};

static const struct test_fb_ops test_fb = {
    .f1 = tfn_a,
    .f2 = tfn_b,
    .f3 = tfn_c,
    .f2 = tfn_d,
    .f3 = NULL,
};

__attribute__((noinline))
static int test_static_init_dedup_relocs(void) {
    int fails = 0;
    if (strcmp(test_quirk_names[0], "q0") != 0) fails++;
    if (strcmp(test_quirk_names[31], "q31") != 0) fails++;
    if (strcmp(test_quirk_names[32], "q32") != 0) fails++;
    if (strcmp(test_quirk_names[33], "q33") != 0) fails++;
    if (test_quirk_names[34] != NULL) fails++;
    if (test_fb.f1 != tfn_a || test_fb.f1() != 1) fails++;
    if (test_fb.f2 != tfn_d || test_fb.f2() != 4) fails++;
    if (test_fb.f3 != NULL) fails++;
    return fails;
}

// 12. Peephole optimizations (inline-asm fn, !x TEST+JCC, struct offset fold, pow2 imul->shl, push/pop, asm goto)
struct peep_inner {
    uint16_t tag;
    int32_t  delta;
};
struct peep_outer {
    uint64_t hdr;
    struct peep_inner in;
    uint8_t  flags;
};

__attribute__((noinline))
static int peep_inline_asm_branch_and_fold(const struct peep_outer *p, uint64_t idx, int toggle) {
    asm volatile("" ::: "memory");
    if (!p)
        return -1;
    if (!toggle && p->in.tag == 0)
        return -2;
    uint64_t scaled = idx * 8ULL + (uint64_t)p->in.delta + (uint64_t)(p->in.tag) + (uint64_t)(p->flags);
    int64_t x = (int64_t)(p->hdr) + (int64_t)scaled;
    int sum = (int)(x + (int64_t)(idx * 1ULL));
    if (!!toggle)
        sum += 100;
    return sum;
}

__attribute__((noinline))
static int peep_asm_goto_clabel_guard(int x) {
    if (x == 77)
        goto hit;
    __asm__ goto("nop" : : : : hit);
    return x + 1;
hit:
    return x + 1000;
}

__attribute__((noinline))
static int peep_gnu_elvis(int z, int nz, int a, int b) {
    int fails = 0;
    if (((!z) ?: 7) != 1) fails++;
    if (((!nz) ?: 7) != 7) fails++;
    if (((a == b) ?: 9) != 1) fails++;
    return fails;
}

__attribute__((noinline))
static int test_peephole_regressions(void) {
    int fails = 0;
    struct peep_outer st = { 10ULL, { 5u, 20 }, 3u };
    if (peep_inline_asm_branch_and_fold(NULL, 3ULL, 1) != -1) fails++;
    if (peep_inline_asm_branch_and_fold(&st, 2ULL, 1) != (10 + 16 + 20 + 5 + 3 + 2 + 100)) fails++;
    struct peep_outer st0 = { 10ULL, { 0u, 20 }, 3u };
    if (peep_inline_asm_branch_and_fold(&st0, 2ULL, 0) != -2) fails++;
    if (peep_asm_goto_clabel_guard(77) != 1077) fails++;
    if (peep_asm_goto_clabel_guard(5) != 6) fails++;
    fails += peep_gnu_elvis(0, 5, 3, 3);
    return fails;
}

int main(void) {
    int fails = 0;
    if (init_fn(10) != 31) fails++;
    if (init_var != 42) fails++;
    if (__used_initcall(7) != 22) fails++;
    if (weak_func() != 111) fails++;
    if (alias_target(23) != 100) fails++;
    if (sum_var(4, 10, 20, 30, 40) != 100) fails++;
    if (g_outer.p.a != 10 || g_outer.p.b != 20 || g_outer.arr[0] != 0 || g_outer.arr[1] != 99 || g_outer.arr[3] != 99) fails++;
    // WMI parenthesized string initializers (global & local)
    char local_wmi[16] = ("local-wmi");
    const struct wmi_device_id_test local_wmi_st = { .guid_string = ("11112222-3333-4444-5555-666677778888"), .flags = 5 };
    if (strcmp(wmi_ids_ro[0].guid_string, "05122C01-7D05-4138-843F-6B7B58C5A211") != 0) fails++;
    if (strcmp(wmi_ids_ro[1].guid_string, "A2345678-1234-5678-9ABC-DEF012345678") != 0) fails++;
    if (wmi_ids_ro[2].guid_string[0] != '\0') fails++;
    if (strcmp(local_wmi, "local-wmi") != 0 || strcmp(local_wmi_st.guid_string, "11112222-3333-4444-5555-666677778888") != 0) fails++;
    if (*g_mut_ptr_to_const != 123 || *g_ro_ptr_to_ro != 123 || g_mut_val != 7) fails++;
    g_mut_ptr_to_const = &g_mut_val;
    if (*g_mut_ptr_to_const != 7) fails++;
    zero_param_pushsec_helper();
    if (init_caller_of_always_inl(5) != 17) fails++;
    if (test_noreturn_switch(0) != 10 || test_noreturn_switch(1) != 20) fails++;
    // -funsigned-char check
    char ch = (char)200;
    if ((int)ch != 200) fails++;
    if (many_cd_100.id != 100 || strcmp(many_cd_100.name, "e100") != 0) fails++;
    if (many_cd_699.id != 699 || strcmp(many_cd_699.name, "e699") != 0) fails++;
    if (strcmp(TEST_STR(TEST_ENTRY->comm), "REC->comm") != 0) fails++;
    if (strcmp(TEST_STR(&TEST_ENTRY->comm), "&REC->comm") != 0) fails++;
    if (strcmp(TEST_STR((TEST_ENTRY->prev_state & 1)), "(REC->prev_state & 1)") != 0) fails++;
    if (strcmp(TEST_TP_PRINTK("pid=%d comm=%s", TEST_ENTRY->pid, TEST_ENTRY->comm),
               "\"pid=%d comm=%s\", REC->pid, REC->comm") != 0) fails++;
    if ((TEST_HEX_E+1) != 31 || (1 TEST_PLUS+2) != 3 || (5 TEST_MINUS-2) != 7) fails++;
    fails += test_kernel_builtins(12);
    fails += test_int128_ops(0x8000000000000000ULL, 4u, 0x0000000100000000ULL, 32);
    fails += call_dml_like_65();
    fails += test_u32_wrap_promoted(0xffffffffU, 0U);
    fails += test_const_prop_control_flow(0, 1);
    fails += test_stack_frame_reuse();
    fails += test_const_bool_se_and_addr_taken();
    fails += test_inline_asm_small_struct_regs();
    fails += test_switch_unsigned_neg_cases();
    fails += test_static_init_dedup_relocs();
    fails += test_peephole_regressions();

    if (fails == 0) {
        printf("KERNEL FEATURES TEST: ALL PASSED\n");
        return 0;
    }
    printf("KERNEL FEATURES TEST: %d FAILED\n", fails);
    return 1;
}
