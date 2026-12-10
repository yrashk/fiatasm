include ../Makefile.include

all: $(OUT)/shapes-x64 $(OUT)/shapes-a64 $(OUT)/shapes-rv64

$(OUT)/shapes-%: shapes-%.fi shapes.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/shapes-x64`" = "types ok"
endif
	@echo "ok  types"
