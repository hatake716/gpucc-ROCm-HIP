CC := gcc
BACKEND ?= hip

OBJS := build/frontend.o build/arch_abc.o build/arch_d.o build/main.o

ifeq ($(BACKEND),hip)
HIPCC ?= hipcc
GPU_ARCH ?= $(shell rocminfo 2>/dev/null | grep -oE 'gfx[0-9]+' | head -n1 | grep -E '^gfx[0-9]+$$' || echo gfx1101)
ROCM_DEVICE_LIB_PATH ?= $(shell ls -d /nix/store/*rocm-device-libs*/amdgcn/bitcode 2>/dev/null | head -n1)
HIP_DEVLIB_FLAG := $(if $(ROCM_DEVICE_LIB_PATH),--rocm-device-lib-path=$(ROCM_DEVICE_LIB_PATH),)
HIP_INC_FLAGS := $(if $(HIPCUB_INCLUDE),-isystem $(HIPCUB_INCLUDE),) $(if $(ROCPRIM_INCLUDE),-isystem $(ROCPRIM_INCLUDE),)
HIP_LINK_FLAGS := --offload-arch=$(GPU_ARCH) -mno-wavefrontsize64 $(HIP_DEVLIB_FLAG) $(HIP_INC_FLAGS) -std=c++17 -Wno-unused-result -Wno-unused-value
HIP_COMMON_FLAGS := -x hip $(HIP_LINK_FLAGS)

all: build/gpucc build/gpucc-client

build:
	mkdir -p build

build/gpucc-client: src/gpucc_client.c | build
	$(CC) -O2 -Wall -Wextra $< -o $@

build/frontend.o: src/frontend.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/gpu_preprocess.cuh src/gpu_lexer.cuh src/gpu_struct_index.cuh | build
	$(HIPCC) -O3 $(HIP_COMMON_FLAGS) -c $< -o $@

build/arch_abc.o: src/arch_abc.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/gpu_x86_enc.cuh src/gpu_types.cuh src/gpu_decl_pass.cuh src/gpu_func_codegen.cuh src/gpu_elf.cuh | build
	$(HIPCC) -O2 $(HIP_COMMON_FLAGS) -c $< -o $@

build/arch_d.o: src/arch_d.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/gpu_x86_enc.cuh src/gpu_types.cuh src/gpu_decl_pass.cuh src/gpu_func_codegen.cuh src/gpu_ir.cuh src/gpu_parse_lean.cuh src/gpu_elf.cuh src/host_asm_emit.hpp src/host_mini_x86_asm.hpp src/host_elf_merge.hpp | build
	$(HIPCC) -O3 -mavx2 $(HIP_COMMON_FLAGS) -c $< -o $@

build/main.o: src/main.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/host_vfs.hpp | build
	$(HIPCC) -O3 -mavx2 $(HIP_COMMON_FLAGS) -c $< -o $@

build/gpucc: $(OBJS)
	$(HIPCC) -O2 $(HIP_LINK_FLAGS) $(OBJS) -o $@

else
NVCC := nvcc
GPU_ARCH ?= $(shell nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -n1 | tr -d '.' | sed 's/^/sm_/' | grep -E '^sm_[0-9]+$$' || echo sm_75)
NVCC_FLAGS := -O2 --ptxas-options=-O1 -arch=$(GPU_ARCH) -std=c++17

all: build/gpucc build/gpucc-client

build:
	mkdir -p build

build/gpucc-client: src/gpucc_client.c | build
	$(CC) -O2 -Wall -Wextra $< -o $@

build/frontend.o: src/frontend.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/gpu_preprocess.cuh src/gpu_lexer.cuh src/gpu_struct_index.cuh | build
	$(NVCC) -O3 --ptxas-options=-O3 -arch=$(GPU_ARCH) -std=c++17 -c $< -o $@

build/arch_abc.o: src/arch_abc.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/gpu_x86_enc.cuh src/gpu_types.cuh src/gpu_decl_pass.cuh src/gpu_func_codegen.cuh src/gpu_elf.cuh | build
	$(NVCC) $(NVCC_FLAGS) -c $< -o $@

build/arch_d.o: src/arch_d.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/gpu_x86_enc.cuh src/gpu_types.cuh src/gpu_decl_pass.cuh src/gpu_func_codegen.cuh src/gpu_ir.cuh src/gpu_parse_lean.cuh src/gpu_elf.cuh src/host_asm_emit.hpp src/host_mini_x86_asm.hpp src/host_elf_merge.hpp | build
	$(NVCC) -O3 -Xcompiler -O3,-mavx2 --ptxas-options=-O2 -arch=$(GPU_ARCH) -std=c++17 -c $< -o $@

build/main.o: src/main.cu src/common.cuh src/gpu_compat.cuh src/compiler_api.hpp src/host_vfs.hpp | build
	$(NVCC) -O3 -Xcompiler -O3,-mavx2 --ptxas-options=-O1 -arch=$(GPU_ARCH) -std=c++17 -c $< -o $@

build/gpucc: $(OBJS)
	$(NVCC) $(NVCC_FLAGS) $(OBJS) -o $@
endif

test: all
	@echo "==> Running C99 torture suite (Arch D)..."
	./build/gpucc tests/c99_torture.c -lm -o build/test_c99_torture && ./build/test_c99_torture
	@echo "==> Running kernel features test suite..."
	./build/gpucc -D__GNUC__=13 -funsigned-char tests/kernel_features_test.c -o build/test_kernel_features && ./build/test_kernel_features
	@echo "==> Running kernel features test suite (-fno-PIE CF_KERNEL_MODEL)..."
	./build/gpucc -D__GNUC__=13 -DTEST_KERNEL_MODEL_IF_MERGE -funsigned-char -fno-PIE -c tests/kernel_features_test.c -o build/test_kernel_features_km.o && $(CC) -no-pie build/test_kernel_features_km.o -o build/test_kernel_features_km && ./build/test_kernel_features_km
	@echo "==> Running inline asm torture suite..."
	./build/gpucc tests/asm_torture.c -o build/test_asm_torture && ./build/test_asm_torture
	@echo "==> Running hardening flags regression suite..."
	./build/gpucc -DHARDENING_KM_ONLY -mcmodel=kernel -fno-PIE -fcf-protection=branch -mindirect-branch=thunk-extern -mfunction-return=thunk-extern -mharden-sls=all -fstack-protector-strong -mstack-protector-guard=tls -mstack-protector-guard-reg=gs -mstack-protector-guard-symbol=__ref_stack_chk_guard -c tests/hardening_test.c -o build/test_hardening_km.o
	./build/gpucc -fstack-protector-strong -fcf-protection=branch -mharden-sls=all tests/hardening_test.c -o build/test_hardening_rt && ./build/test_hardening_rt
	@echo "==> Running --tu-manifest & extra -I suite..."
	bash tests/test_tu_manifest.sh
	@echo "==> All test suites passed!"

clean:
	rm -f build/*.o build/gpucc build/gpucc-client build/test_*

.PHONY: all test clean
