include ../Makefile.include

all: $(OUT)/gcd-x64.bin $(OUT)/gcd-a64.bin

$(OUT)/gcd-%.bin: gcd-%.fi gcd_body.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
	test -s $(OUT)/gcd-x64.bin -a -s $(OUT)/gcd-a64.bin
	@echo "ok  translate"
