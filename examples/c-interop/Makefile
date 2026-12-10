include ../Makefile.include

all: $(OUT)/dot_x64.o $(OUT)/dot_a64.o

$(OUT)/dot_%.o: dot_%.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
ifeq ($(HOST),Linux-x86_64)
	$(CC) -O2 main.c $(OUT)/dot_x64.o -o $(OUT)/c-interop-x64
	$(OUT)/c-interop-x64
endif
ifneq ($(A64_CC),)
ifneq ($(QA),)
	$(A64_CC) -O2 -static main.c $(OUT)/dot_a64.o -o $(OUT)/c-interop-a64
	$(QA) $(OUT)/c-interop-a64
endif
endif
	@echo "ok  c-interop"
