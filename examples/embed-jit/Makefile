include ../Makefile.include

all: $(OUT)/embed-jit

$(OUT)/embed-jit: jit.c $(LIBFIAT) | $(OUT)
	$(CC) -std=c99 -O2 -Wall -Wextra $< $(LIBFIAT) -o $@

test: all
	cd $(ROOT) && examples/embed-jit/$(OUT)/embed-jit
