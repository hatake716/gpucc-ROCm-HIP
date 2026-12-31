#ifndef HARDENING_KM_ONLY
#include <stdio.h>
extern int fork(void);
extern void _exit(int status);
extern int waitpid(int pid, int *wstatus, int options);
#else
extern unsigned long __ref_stack_chk_guard;
extern void __stack_chk_fail(void) __attribute__((noreturn));
extern void __x86_return_thunk(void);
extern void __x86_indirect_thunk_r10(void);
extern void __x86_indirect_thunk_rax(void);
#endif

static int add1_fn(int x) { return x + 1; }

__attribute__((nocf_check))
int nocf_fn(int x) {
    return x + 42;
}

__attribute__((no_stack_protector))
int nossp_fn(int x) {
    return x * 3;
}

int cgoto_fn(int idx, int v) {
    static const void * const jt[2] __attribute__((section(".data.rel.ro.c_jump_table"))) = {
        &&l0, &&l1
    };
    goto *jt[idx & 1];
l0:
    return v + 10;
l1:
    return v + 20;
}

#ifndef HARDENING_KM_ONLY
__attribute__((noinline))
static int guarded_fn(int idx) {
    volatile char buf[16];
    buf[idx & 15] = 7;
    return buf[idx & 15] + nossp_fn(2);
}

__attribute__((noinline))
static void smash_canary(int off, unsigned long val) {
    volatile unsigned long buf[2];
    buf[0] = 1;
    buf[1] = 2;
    ((volatile unsigned long *)buf)[off] = val;
}

int main(void) {
    int (*fp)(int) = add1_fn;
    if (guarded_fn(2) != 13 || nocf_fn(8) != 50 || cgoto_fn(1, 5) != 25 || fp(41) != 42) {
        printf("HARDENING TEST FAILED: functional check\n");
        return 1;
    }
    fflush(stdout);
    int pid = fork();
    if (pid == 0) {
        smash_canary(3, 0xdeadbeefUL);
        smash_canary(4, 0xdeadbeefUL);
        _exit(0);
    }
    int st = 0;
    waitpid(pid, &st, 0);
    int sig = st & 0x7f;
    int code = (st >> 8) & 0xff;
    if (sig != 0 || code != 0) {
        printf("HARDENING TEST SUITE: ALL PASSED (sig=%d code=%d)\n", sig, code);
        return 0;
    }
    printf("HARDENING TEST FAILED: canary smash not detected (st=0x%x)\n", st);
    return 1;
}
#endif
