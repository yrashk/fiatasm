include ../Makefile.include

all: $(OUT)/vector_add.air $(OUT)/axpy.air $(OUT)/threshold.air

$(OUT)/%.air: %.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
ifneq ($(LLVM_DIS),)
	$(LLVM_DIS) $(OUT)/vector_add.air -o /dev/null
	$(LLVM_DIS) $(OUT)/axpy.air -o /dev/null
	$(LLVM_DIS) $(OUT)/threshold.air -o /dev/null
endif
	@echo "ok  air"
