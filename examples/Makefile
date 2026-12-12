# Top-level examples Makefile – descends into each example's own Makefile.
#
# Usage (from repo root):
#   make -C examples              # build all examples
#   make -C examples test         # build and run all host-supported examples
#   make -C examples tensor       # build one example directory
#   make -C examples test-tensor  # build and run one example directory
#   make -C examples clean        # clean all example build/ directories

SUBDIRS = hello bf ssa-native types custom-isa air wasm ebpf c-interop embed-jit overlays translate elf-dwarf multi-unit tensor

.PHONY: all test clean $(SUBDIRS) $(addprefix test-,$(SUBDIRS))

all: $(SUBDIRS)

test: $(addprefix test-,$(SUBDIRS))
	@echo "examples: ALL TESTS PASSED"

clean:
	@for d in $(SUBDIRS); do $(MAKE) -C $$d clean; done

$(SUBDIRS):
	$(MAKE) -C $@ all

$(addprefix test-,$(SUBDIRS)): test-%:
	$(MAKE) -C $* test
