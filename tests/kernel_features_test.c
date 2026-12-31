#include <stdio.h>
#include <stdint.h>
#include <stdarg.h>
#include <string.h>

extern void __compiletime_assert_999(void); // MUST NEVER BE REFERENCED!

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
#endif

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
    // -funsigned-char check
    char ch = (char)200;
    if ((int)ch != 200) fails++;
    fails += test_kernel_builtins(12);

    if (fails == 0) {
        printf("KERNEL FEATURES TEST: ALL PASSED\n");
        return 0;
    }
    printf("KERNEL FEATURES TEST: %d FAILED\n", fails);
    return 1;
}
