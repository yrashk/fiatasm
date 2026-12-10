include ../Makefile.include

all: $(OUT)/bundle-x64

$(OUT)/bundle-x64: bundle-x64.fi payload.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/bundle-x64`" = "multi-unit ok"
endif
	@echo "ok  multi-unit"
