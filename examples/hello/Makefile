include ../Makefile.include

all: $(OUT)/hello-x64 $(OUT)/hello-a64 $(OUT)/hello-rv64 $(OUT)/hello-macos-arm64 $(OUT)/hello.wasm

$(OUT)/hello-x64: hello-x64.fi hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hello-a64: hello-a64.fi hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hello-rv64: hello-rv64.fi hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hello-macos-arm64: hello-macos-arm64.fi hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
ifeq ($(HOST),Darwin-arm64)
	chmod 755 $@
	codesign --force --sign - --timestamp=none --identifier fiat-ex-hello $@
endif
$(OUT)/hello.wasm: hello-wasm.fi hello.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/hello-x64`" = "hello from fiat"
endif
ifeq ($(HOST),Darwin-arm64)
	test "`$(OUT)/hello-macos-arm64`" = "hello from fiat"
endif
	test "`node $(ROOT)/tools/fiat-wasm.js $(OUT)/hello.wasm`" = "hello from fiat"
	@echo "ok  hello"
