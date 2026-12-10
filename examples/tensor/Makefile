include ../Makefile.include

KERNELS  = axpy matmul_4x4 matmul
AIR_OUTS = $(addprefix $(OUT)/,$(addsuffix .air,$(KERNELS)))
SPV_OUTS = $(addprefix $(OUT)/,$(addsuffix .spv,$(KERNELS)))
X64_OUTS = $(addprefix $(OUT)/,$(addsuffix -x64.o,$(KERNELS)))
A64_OUTS = $(addprefix $(OUT)/,$(addsuffix -a64.o,$(KERNELS)))

all: $(AIR_OUTS) $(SPV_OUTS) $(X64_OUTS) $(A64_OUTS)

$(OUT)/%.air: %-air.fi %.fi tensor-air.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/%.spv: %-spirv.fi %.fi tensor-spirv.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/%-x64.o: %-x64.fi %.fi tensor-x64.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/%-a64.o: %-a64.fi %.fi tensor-a64.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
ifneq ($(LLVM_DIS),)
	for f in $(AIR_OUTS); do $(LLVM_DIS) $$f -o /dev/null; done
endif
ifneq ($(SPIRV_VAL),)
	for f in $(SPV_OUTS); do $(SPIRV_VAL) --target-env vulkan1.1 $$f; done
endif
ifeq ($(HOST),Linux-x86_64)
	$(CC) -O2 run_cpu.c $(X64_OUTS) -o $(OUT)/tensor-cpu-x64
	$(OUT)/tensor-cpu-x64
endif
ifneq ($(A64_CC),)
ifneq ($(QA),)
	$(A64_CC) -O2 -static run_cpu.c $(A64_OUTS) -o $(OUT)/tensor-cpu-a64
	$(QA) $(OUT)/tensor-cpu-a64
endif
endif
	@echo "ok  tensor"
