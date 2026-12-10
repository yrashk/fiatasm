include ../Makefile.include

all: $(OUT)/fib.wasm $(OUT)/memory_sum.wasm

$(OUT)/%.wasm: %.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
	node run.mjs $(OUT)/fib.wasm $(OUT)/memory_sum.wasm
