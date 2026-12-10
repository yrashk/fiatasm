include ../Makefile.include

all: $(OUT)/packet_filter.o $(OUT)/packet_filter.bin

$(OUT)/packet_filter.o: packet_filter.fi filter_body.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@
$(OUT)/packet_filter.bin: packet_filter_raw.fi filter_body.fi $(FIAT) | $(OUT)
	$(FIAT) $< $@

test: all
	python3 run_vm.py $(OUT)/packet_filter.bin
