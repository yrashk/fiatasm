# Build and run all Fiat examples using the self-hosted Fiat assembler.
#
# Usage (from repo root):
#   make -C examples             # build all examples into examples/build/
#   make -C examples test        # build and run all examples supported on this host
#   make -C examples tensor      # build one example group
#   make -C examples test-tensor # build and run one example group
#   make -C examples clean       # remove examples/build/

CC ?= cc
OUT ?= build
HOST := $(shell uname -s)-$(shell uname -m)

ifeq ($(HOST),Darwin-arm64)
FIAT ?= ../build/fiat-macos-arm64
FIAT_TARGET = build/fiat-macos-arm64
else ifeq ($(HOST),Linux-aarch64)
FIAT ?= ../build/fiat-a64
FIAT_TARGET = build/fiat-a64
else
FIAT ?= ../build/fiat-x64
FIAT_TARGET = build/fiat-x64
endif

FIAT_CLI ?= ../build/fiat
LIBFIAT  ?= ../build/libfiat.a

QA  := $(shell command -v qemu-aarch64-static || command -v qemu-aarch64 || true)
QRV := $(shell command -v qemu-riscv64-static || command -v qemu-riscv64 || true)
A64_CC := $(shell command -v aarch64-linux-gnu-gcc || true)
LLVM_DIS := $(shell command -v llvm-dis-18 || (test -x /usr/lib/llvm-18/bin/llvm-dis && echo /usr/lib/llvm-18/bin/llvm-dis) || command -v llvm-dis || true)

GROUPS = hello types custom-isa air wasm ebpf c-interop embed-jit overlays translate elf-dwarf multi-unit tensor

.PHONY: all test clean $(GROUPS) $(addprefix test-,$(GROUPS))

all: $(GROUPS)

test: $(addprefix test-,$(GROUPS))
	@echo "examples: ALL TESTS PASSED"

clean:
	rm -rf $(OUT)

$(OUT):
	@mkdir -p $(OUT)

$(FIAT):
	$(MAKE) -C .. $(FIAT_TARGET)

$(FIAT_CLI):
	$(MAKE) -C .. build/fiat

$(LIBFIAT):
	$(MAKE) -C .. build/libfiat.a

# ---- hello (5 targets) ----
HELLO_BINS = $(OUT)/hello-x64 $(OUT)/hello-a64 $(OUT)/hello-rv64 $(OUT)/hello-macos-arm64 $(OUT)/hello.wasm
hello: $(HELLO_BINS)

$(OUT)/hello-x64: hello/hello-x64.fi hello/hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hello-a64: hello/hello-a64.fi hello/hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hello-rv64: hello/hello-rv64.fi hello/hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hello-macos-arm64: hello/hello-macos-arm64.fi hello/hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
ifeq ($(HOST),Darwin-arm64)
	chmod 755 $@
	codesign --force --sign - --timestamp=none --identifier fiat-ex-hello $@
endif
$(OUT)/hello.wasm: hello/hello-wasm.fi hello/hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-hello: hello
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/hello-x64`" = "hello from fiat"
endif
ifeq ($(HOST),Darwin-arm64)
	test "`$(OUT)/hello-macos-arm64`" = "hello from fiat"
endif
	test "`node ../tools/fiat-wasm.js $(OUT)/hello.wasm`" = "hello from fiat"
	@echo "ok  hello"

# ---- types (lib/types.fi, 3 ELF targets) ----
TYPES_BINS = $(OUT)/shapes-x64 $(OUT)/shapes-a64 $(OUT)/shapes-rv64
types: $(TYPES_BINS)

$(OUT)/shapes-%: types/shapes-%.fi types/shapes.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-types: types
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/shapes-x64`" = "types ok"
endif
	@echo "ok  types"

# ---- custom-isa (Brainfuck-to-Lira, 4 targets) ----
BF_BINS = $(OUT)/hi-x64 $(OUT)/hi-a64 $(OUT)/hi-rv64 $(OUT)/hi-macos-arm64
custom-isa: $(BF_BINS)

$(OUT)/hi-x64: custom-isa/hi-x64.fi custom-isa/hi.fi custom-isa/bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hi-a64: custom-isa/hi-a64.fi custom-isa/hi.fi custom-isa/bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hi-rv64: custom-isa/hi-rv64.fi custom-isa/hi.fi custom-isa/bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hi-macos-arm64: custom-isa/hi-macos-arm64.fi custom-isa/hi.fi custom-isa/bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
ifeq ($(HOST),Darwin-arm64)
	chmod 755 $@
	codesign --force --sign - --timestamp=none --identifier fiat-ex-bf $@
endif

test-custom-isa: custom-isa
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/hi-x64`" = "HI!"
endif
ifeq ($(HOST),Darwin-arm64)
	test "`$(OUT)/hi-macos-arm64`" = "HI!"
endif
	@echo "ok  custom-isa"

# ---- air (Metal AIR 2.5 compute kernels) ----
AIR_BINS = $(OUT)/vector_add.air $(OUT)/axpy.air $(OUT)/threshold.air
air: $(AIR_BINS)

$(OUT)/%.air: air/%.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-air: air
ifneq ($(LLVM_DIS),)
	$(LLVM_DIS) $(OUT)/vector_add.air -o /dev/null
	$(LLVM_DIS) $(OUT)/axpy.air -o /dev/null
	$(LLVM_DIS) $(OUT)/threshold.air -o /dev/null
endif
	@echo "ok  air"

# ---- wasm (WebAssembly 2.0) ----
wasm: $(OUT)/fib.wasm $(OUT)/memory_sum.wasm

$(OUT)/%.wasm: wasm/%.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-wasm: wasm
	node wasm/run.mjs $(OUT)/fib.wasm $(OUT)/memory_sum.wasm

# ---- ebpf (RFC 9669 eBPF) ----
ebpf: $(OUT)/packet_filter.o $(OUT)/packet_filter.bin

$(OUT)/packet_filter.o: ebpf/packet_filter.fi ebpf/filter_body.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/packet_filter.bin: ebpf/packet_filter_raw.fi ebpf/filter_body.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-ebpf: ebpf
	python3 ebpf/run_vm.py $(OUT)/packet_filter.bin

# ---- c-interop (ET_REL .o linked with C) ----
c-interop: $(OUT)/dot_x64.o $(OUT)/dot_a64.o

$(OUT)/dot_%.o: c-interop/dot_%.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-c-interop: c-interop
ifeq ($(HOST),Linux-x86_64)
	$(CC) -O2 c-interop/main.c $(OUT)/dot_x64.o -o $(OUT)/c-interop-x64
	$(OUT)/c-interop-x64
endif
ifneq ($(A64_CC),)
ifneq ($(QA),)
	$(A64_CC) -O2 -static c-interop/main.c $(OUT)/dot_a64.o -o $(OUT)/c-interop-a64
	$(QA) $(OUT)/c-interop-a64
endif
endif
	@echo "ok  c-interop"

# ---- embed-jit (in-process libfiat.a JIT) ----
embed-jit: $(OUT)/embed-jit

$(OUT)/embed-jit: embed-jit/jit.c $(LIBFIAT) | $(OUT)
	$(CC) -std=c99 -O2 -Wall -Wextra $< $(LIBFIAT) -o $@

test-embed-jit: embed-jit
	cd .. && examples/$(OUT)/embed-jit

# ---- overlays (--with optimization overlay) ----
overlays: $(OUT)/sum-plain $(OUT)/sum-opt

$(OUT)/sum-plain: overlays/sum_squares-x64.fi overlays/sum_squares.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/sum-opt: overlays/sum_squares-x64.fi overlays/sum_squares.fi overlays/opt-x64.fi $(FIAT) | $(OUT)
	$(FIAT) --with overlays/opt-x64.fi $< $@

test-overlays: overlays
	test `wc -c < $(OUT)/sum-opt` -lt `wc -c < $(OUT)/sum-plain`
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/sum-plain`" = "overlays ok"
	test "`$(OUT)/sum-opt`" = "overlays ok"
endif
	@echo "ok  overlays"

# ---- translate (x86-64 -> AArch64 static translation) ----
translate: $(OUT)/gcd-x64.bin $(OUT)/gcd-a64.bin

$(OUT)/gcd-%.bin: translate/gcd-%.fi translate/gcd_body.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-translate: translate
	test -s $(OUT)/gcd-x64.bin -a -s $(OUT)/gcd-a64.bin
	@echo "ok  translate"

# ---- elf-dwarf (W^X multi-segment ELF64 + DWARF + provenance note) ----
elf-dwarf: $(OUT)/counter-x64

$(OUT)/counter-x64: elf-dwarf/counter-x64.fi $(FIAT_CLI) | $(OUT)
	$(FIAT_CLI) --dwarf --provenance-note $< $@

test-elf-dwarf: elf-dwarf
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/counter-x64`" = "elf-dwarf ok: count=1"
endif
	@echo "ok  elf-dwarf"

# ---- multi-unit (use / bytes isolated units) ----
multi-unit: $(OUT)/bundle-x64

$(OUT)/bundle-x64: multi-unit/bundle-x64.fi multi-unit/payload.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-multi-unit: multi-unit
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/bundle-x64`" = "multi-unit ok"
endif
	@echo "ok  multi-unit"

# ---- tensor (portable fake tensor ISA -> AIR, x64, a64) ----
TENSOR_OUTS = \
	$(OUT)/tensor-axpy.air $(OUT)/tensor-axpy-x64.o $(OUT)/tensor-axpy-a64.o \
	$(OUT)/tensor-matmul_4x4.air $(OUT)/tensor-matmul_4x4-x64.o $(OUT)/tensor-matmul_4x4-a64.o \
	$(OUT)/tensor-matmul.air $(OUT)/tensor-matmul-x64.o $(OUT)/tensor-matmul-a64.o
tensor: $(TENSOR_OUTS)

$(OUT)/tensor-%.air: tensor/%-air.fi tensor/%.fi tensor/tensor-air.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/tensor-%-x64.o: tensor/%-x64.fi tensor/%.fi tensor/tensor-x64.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/tensor-%-a64.o: tensor/%-a64.fi tensor/%.fi tensor/tensor-a64.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test-tensor: tensor
ifneq ($(LLVM_DIS),)
	$(LLVM_DIS) $(OUT)/tensor-axpy.air -o /dev/null
	$(LLVM_DIS) $(OUT)/tensor-matmul_4x4.air -o /dev/null
	$(LLVM_DIS) $(OUT)/tensor-matmul.air -o /dev/null
endif
ifeq ($(HOST),Linux-x86_64)
	$(CC) -O2 tensor/run_cpu.c $(OUT)/tensor-axpy-x64.o $(OUT)/tensor-matmul_4x4-x64.o $(OUT)/tensor-matmul-x64.o -o $(OUT)/tensor-cpu-x64
	$(OUT)/tensor-cpu-x64
endif
ifneq ($(A64_CC),)
ifneq ($(QA),)
	$(A64_CC) -O2 -static tensor/run_cpu.c $(OUT)/tensor-axpy-a64.o $(OUT)/tensor-matmul_4x4-a64.o $(OUT)/tensor-matmul-a64.o -o $(OUT)/tensor-cpu-a64
	$(QA) $(OUT)/tensor-cpu-a64
endif
endif
	@echo "ok  tensor"
