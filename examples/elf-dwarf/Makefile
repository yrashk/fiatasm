include ../Makefile.include

all: $(OUT)/counter-x64

$(OUT)/counter-x64: counter-x64.fi $(FIAT_CLI) | $(OUT)
	$(FIAT_CLI) --dwarf --provenance-note $< $@

test: all
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/counter-x64`" = "elf-dwarf ok: count=1"
endif
	@echo "ok  elf-dwarf"
