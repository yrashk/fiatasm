include ../Makefile.include

all: $(OUT)/hi-x64 $(OUT)/hi-a64 $(OUT)/hi-rv64 $(OUT)/hi-macos-arm64

$(OUT)/hi-x64: hi-x64.fi hi.fi bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hi-a64: hi-a64.fi hi.fi bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hi-rv64: hi-rv64.fi hi.fi bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/hi-macos-arm64: hi-macos-arm64.fi hi.fi bf.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
ifeq ($(HOST),Darwin-arm64)
	chmod 755 $@
	codesign --force --sign - --timestamp=none --identifier fiat-ex-bf $@
endif

test: all
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/hi-x64`" = "HI!"
endif
ifeq ($(HOST),Darwin-arm64)
	test "`$(OUT)/hi-macos-arm64`" = "HI!"
endif
	@echo "ok  custom-isa"
