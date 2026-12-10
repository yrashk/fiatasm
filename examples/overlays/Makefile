include ../Makefile.include

all: $(OUT)/sum-plain $(OUT)/sum-opt

$(OUT)/sum-plain: sum_squares-x64.fi sum_squares.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/sum-opt: sum_squares-x64.fi sum_squares.fi opt-x64.fi $(FIAT) | $(OUT)
	$(FIAT) --with opt-x64.fi $< $@

test: all
	test `wc -c < $(OUT)/sum-opt` -lt `wc -c < $(OUT)/sum-plain`
ifeq ($(HOST),Linux-x86_64)
	test "`$(OUT)/sum-plain`" = "overlays ok"
	test "`$(OUT)/sum-opt`" = "overlays ok"
endif
	@echo "ok  overlays"
