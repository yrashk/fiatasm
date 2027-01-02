# Default `make` builds build/fiat (needs only a C compiler and make); `make fiat0` builds only the C bootstrap.
# Linux `make check` also needs Python 3, Node, QEMU user-mode (AArch64 and RISC-V),
# the AArch64 GNU cross-compiler, Unicorn, SPIR-V Tools and a Vulkan CPU driver.
# Debian/Ubuntu: apt install gcc make python3 nodejs qemu-user-static gcc-aarch64-linux-gnu spirv-tools libvulkan-dev mesa-vulkan-drivers && pip install unicorn z3-solver
# The CI AIR oracle uses llvm-18 and AIR_LLVM_BIN=/usr/lib/llvm-18/bin.
# Apple silicon `make check` needs Python 3, Node and the standard macOS tools.
# `make wave7` needs Z3 and Unicorn on either host.
CC = cc
F = build/fiat0
QA ?= $(shell command -v qemu-aarch64-static || command -v qemu-aarch64 || echo qemu-aarch64-static)
QRV ?= $(shell command -v qemu-riscv64-static || command -v qemu-riscv64 || echo qemu-riscv64-static)
HOST = $(shell uname -s)-$(shell uname -m)
MAC_SRC = src/fiat-macos-arm64.fi
MAC = build/fiat-macos-arm64
REPL = build/fiat-repl
REPL_GUESTS = build/fiat-repl-linux-a64 build/fiat-repl-linux-x64 build/fiat-repl-linux-rv64
REPL_ISA ?= rv64
REPL_GUEST_arm64 = build/fiat-repl-linux-a64
REPL_GUEST_x86-64 = build/fiat-repl-linux-x64
REPL_GUEST_rv64 = build/fiat-repl-linux-rv64
FIAT_QEMU_IMAGE ?= fiat-repl-qemu:local

all: build/fiat
fiat0: build/fiat0
build/fiat0: seed/fiat0.c
	@mkdir -p build
	test `wc -l < seed/fiat0.c` -le 1000
	$(CC) -std=c99 -O2 -Wall -Wextra -o $@ $<
build/fiat0-san: seed/fiat0.c
	@mkdir -p build
	$(CC) -std=c99 -g -O1 -fsanitize=address,undefined -fno-sanitize-recover=undefined -o $@ $<
ifeq ($(HOST),Darwin-arm64)
HOST_FIAT = $(MAC)
LIBFIAT_ARCH = a64
CHECKS = $(COMMON_CHECKS) machocheck wasm aircheck spirvcheck tileircheck examples-check twins settle replcheck m7
REPL_SRC = src/fiat-repl-macos-arm64.fi
REPL_ASM = $(MAC)
REPL_VERIFY = codesign --verify --strict $(REPL)
smoke: machocheck
fiat: $(MAC)
	python3 tests/run.py $(MAC)
selfhost: $(MAC)
	$(call assemble_macos,$(MAC),$(MAC_SRC),$(MAC)-b)
	$(call assemble_macos,$(MAC)-b,$(MAC_SRC),$(MAC)-c)
	cmp $(MAC) $(MAC)-b
	cmp $(MAC)-b $(MAC)-c
cross: $(MAC) build/fiat-x64 build/fiat-a64 build/fiat-rv64
	$(MAC) src/fiat-x64.fi build/macos-to-x64
	$(MAC) src/fiat-a64.fi build/macos-to-a64
	$(MAC) src/fiat-rv64.fi build/macos-to-rv64
	cmp build/fiat-x64 build/macos-to-x64
	cmp build/fiat-a64 build/macos-to-a64
	cmp build/fiat-rv64 build/macos-to-rv64
machocheck: $(MAC)
	otool -l $(MAC) > /dev/null
	codesign --verify --strict $(MAC)
	@set -e; dir=$$(mktemp -d); trap 'rm -rf "$$dir"' 0; \
	printf 'emit 1, arg(0), 10\n' > "$$dir/in.fi"; \
	printf 'stale output to truncate\n' > "$$dir/out"; \
	printf 'fiat lux\n' > "$$dir/want"; \
	$(MAC) "$$dir/in.fi" "$$dir/out" 'fiat lux'; \
	cmp "$$dir/want" "$$dir/out"

# Use a fresh inode for the signed executable and a fixed identifier for byte identity.
define assemble_macos
	@set -e; tmp=$$(mktemp "$(3).XXXXXX"); trap 'rm -f "$$tmp"' 0; \
	$(1) $(2) "$$tmp"; \
	chmod 755 "$$tmp"; \
	codesign --force --sign - --timestamp=none --identifier fiatasm "$$tmp"; \
	mv -f "$$tmp" $(3)
endef

$(MAC): $(MAC_SRC) src/*.fi lib/*.fi build/fiat0
	$(call assemble_macos,$(F),$<,$@)
$(REPL): $(REPL_SRC) src/*.fi lib/*.fi $(REPL_ASM)
	$(call assemble_macos,$(REPL_ASM),$<,$@)
else
HOST_FIAT = build/fiat-x64
CHECKS = check-core check-proofs check-models check-ssa check-means check-ports
CORE_CHECKS = isa elfcheck libfiat search withcheck optcheck m7 m8 wave3 wave4 wave6 types flow lux blocks lexer memcheck lexdump blockdump embed wasm aircheck spirvcheck examples-check twins settle semantics observe translate reverse
ifeq ($(HOST),Linux-x86_64)
REPL_SRC = src/fiat-repl-linux-x64.fi
REPL_ASM = build/fiat-x64
CORE_CHECKS += replcheck build/fiat-repl-linux-a64 wasm-integer-check
else ifeq ($(HOST),Linux-aarch64)
LIBFIAT_ARCH = a64
REPL_SRC = src/fiat-repl-linux-a64.fi
REPL_ASM = build/fiat-a64
else ifeq ($(HOST),Linux-riscv64)
LIBFIAT_ARCH = rv64
endif
ifneq ($(REPL_SRC),)
$(REPL): $(REPL_SRC) src/*.fi lib/*.fi $(REPL_ASM)
	$(REPL_ASM) $< $@
endif
smoke: lux
fiat: build/fiat-x64 build/fiat-a64 build/fiat-rv64
	python3 tests/run.py build/fiat-x64
	python3 tests/run.py $(QA) build/fiat-a64
	python3 tests/run.py $(QRV) build/fiat-rv64
selfhost: build/fiat-x64
	build/fiat-x64 src/fiat-x64.fi build/fiat-x64-b
	build/fiat-x64-b src/fiat-x64.fi build/fiat-x64-c
	cmp build/fiat-x64 build/fiat-x64-b
	cmp build/fiat-x64-b build/fiat-x64-c
	test `wc -c < build/fiat-x64` -le 65536
cross: build/fiat-x64 build/fiat-a64 build/fiat-rv64 $(MAC).unsigned
	build/fiat-x64 src/fiat-a64.fi build/x64-to-a64
	build/fiat-x64 src/fiat-rv64.fi build/x64-to-rv64
	$(QA) build/fiat-a64 src/fiat-x64.fi build/a64-to-x64
	$(QA) build/fiat-a64 src/fiat-a64.fi build/a64-to-a64
	$(QA) build/fiat-a64 src/fiat-rv64.fi build/a64-to-rv64
	$(QRV) build/fiat-rv64 src/fiat-x64.fi build/rv64-to-x64
	$(QRV) build/fiat-rv64 src/fiat-a64.fi build/rv64-to-a64
	$(QRV) build/fiat-rv64 src/fiat-rv64.fi build/rv64-to-rv64
	cmp build/fiat-x64 build/a64-to-x64
	cmp build/fiat-x64 build/rv64-to-x64
	cmp build/fiat-a64 build/x64-to-a64
	cmp build/fiat-a64 build/a64-to-a64
	cmp build/fiat-a64 build/rv64-to-a64
	cmp build/fiat-rv64 build/x64-to-rv64
	cmp build/fiat-rv64 build/a64-to-rv64
	cmp build/fiat-rv64 build/rv64-to-rv64
	build/fiat-x64 $(MAC_SRC) build/x64-to-macos
	$(QA) build/fiat-a64 $(MAC_SRC) build/a64-to-macos
	$(QRV) build/fiat-rv64 $(MAC_SRC) build/rv64-to-macos
	cmp $(MAC).unsigned build/x64-to-macos
	cmp $(MAC).unsigned build/a64-to-macos
	cmp $(MAC).unsigned build/rv64-to-macos
endif

ifneq ($(REPL_SRC),)
repl: $(REPL) repl-guests
repl-guests: $(REPL_GUESTS) build/fiat-qemu
build/fiat-repl-linux-%: src/fiat-repl-linux-%.fi src/*.fi lib/*.fi $(REPL_ASM)
	$(REPL_ASM) $< $@
build/fiat-qemu: tools/fiat-qemu.sh
	@mkdir -p build
	cp $< $@
	chmod 755 $@
repl-qemu: $(REPL_GUEST_$(REPL_ISA)) build/fiat-qemu
	FIAT_QEMU_IMAGE="$(FIAT_QEMU_IMAGE)" sh build/fiat-qemu "$(REPL_ISA)" "$(REPL_GUEST_$(REPL_ISA))"
repl-qemu-image:
	docker build --tag "$(FIAT_QEMU_IMAGE)" - < tools/repl-qemu.Dockerfile
replqemucheck: $(REPL) repl-guests
	FIAT_QEMU_IMAGE="$(FIAT_QEMU_IMAGE)" python3 tests/repl_qemu.py $(REPL)
replcheck: $(REPL) build/fiat-qemu
	$(REPL_VERIFY)
	@set -e; dir=$$(mktemp -d); trap 'rm -rf "$$dir"' 0; \
	$(F) $(REPL_SRC) "$$dir/seed"; \
	$(REPL_ASM) $(REPL_SRC) "$$dir/native"; \
	cmp "$$dir/seed" "$$dir/native"
	python3 tests/repl.py $(REPL)
endif

# CI partitions the same targets as check. Keep the platform-specific checks above.
COMMON_CHECKS = fiat0 lint conform fiat selfhost cross
.PHONY: check-core check-proofs check-models check-ssa check-means check-ports
check-core: $(COMMON_CHECKS) $(CORE_CHECKS) check-helpers
check-proofs: prove-lowering propertycheck
check-models: prove-models
check-ssa: ssacheck prove-sequences
check-means: means
check-ports: portcheck
# Agent inner loop. Only check prints ALL GREEN.
.PHONY: check-site check-quick check-local check-local-plan check-helpers check-meaning check-proof check-model check-ssa-case port-db
check-helpers:
	python3 tests/local_check.py
check-quick: conform lint selfhost
check-site: build/fiat.wasm
	python3 spikes/property_report_test.py
	tools/site/playground/image/base check
	python3 tools/site/build
	@find build/site/assets -type f \( -name '*.js' -o -name '*.mjs' \) \
		-exec sh -ec 'for file do node --input-type=module --check < "$$file" || { echo "$$file" >&2; exit 1; }; done' sh {} +
check-local-plan:
	@python3 tools/local_checks.py
check-local:
	@targets=$$(python3 tools/local_checks.py) || exit 1; \
	echo "$(MAKE) $$targets"; $(MAKE) $$targets

# ARCH is a native target. RULE names a native instruction for mcheck,
# or a portable Lira operation for the lowering proof.
.PHONY: check-rule-args
check-rule-args:
	@test -n "$(ARCH)" && test -n "$(RULE)" || { echo 'Specify ARCH and RULE'; exit 2; }
check-proof: check-rule-args build/fiat build/fiatm
	python3 tools/prove.py --arch "$(ARCH)" --rule "$(RULE)"
check-model: check-rule-args build/fiat build/fiatm
	python3 spikes/prove_models.py --arch "$(ARCH)" --rule "$(RULE)"
check-ssa-case: build/fiat
	@test -n "$(CASE)" || { echo 'Specify CASE'; exit 2; }
	python3 spikes/prove_ssa.py build/fiat -k "$(CASE)"
check-meaning: check-rule-args build/fiat build/fiatm
	python3 tools/mcheck.py "$(ARCH)" --tests 3 --rule "$(RULE)"
port-db:
	@python3 tools/port_db.py "$(ARCH)"

# Concurrent clients otherwise each learn the same cold decoder. Disassembling
# an empty file loads or learns the tables without decoding any instructions.
.PHONY: check-decoders
check-decoders: build/fiat build/fiatm
	@set -e; for a in x64 a64 rv64; do build/fiatm dis lib/$$a.fi /dev/null; done
ifneq ($(filter check check-core check-ssa wave7,$(MAKECMDGOALS)),)
ifneq ($(HOST),Darwin-arm64)
isa optcheck wave6 reverse prove-lowering prove-sequences prove-models ssacheck: | check-decoders
endif
endif
check: $(CHECKS)
	@echo ALL GREEN
conform: fiat0
	python3 tests/run.py $(F)
# Engine ports (docs/PORTS.md): every port must pass the cases and rebuild the self-hosted cores byte for byte.
PORTS = ports/python/fiat-py ports/c/fiat-c ports/cpp/fiat-cpp
ifneq ($(shell command -v cargo),)
PORTS += ports/rust/fiat-rust
endif
NODE_MAJOR := $(shell node -p "process.versions.node.split('.')[0]" 2>/dev/null)
ifeq ($(shell test "$(NODE_MAJOR)" -ge 22 2>/dev/null && echo y),y)
PORTS += ports/ts/fiat-ts
endif
LAKE := $(shell command -v lake 2>/dev/null || { [ -x "$$HOME/.elan/bin/lake" ] && echo "$$HOME/.elan/bin/lake"; })
ifneq ($(LAKE),)
LEAN_PORT = ports/lean/fiat-lean
PORTS += $(LEAN_PORT)
endif
# Rule databases and generated encoders on the cores' libraries (docs/RULEDB.md, docs/ENCODERS.md): slow, not in check.
encodercheck: fiat0
	@set -e; for t in x64 a64 rv64; do \
	  db=$$(python3 tools/port_db.py $$t); \
	  python3 tests/ruledb_check.py --lib lib/$$t.fi --db "$$db"; \
	  python3 tests/encoder_check.py --lib lib/$$t.fi --db "$$db" ports/python/fiat-py ports/c/fiat-c ports/cpp/fiat-cpp ports/rust/fiat-rust ports/ts/fiat-ts $(LEAN_PORT); \
	done
# Optional in-process backend. The language interpreters remain standalone.
MEANING_SRC = tools/fm/function.c tools/fm/compile.c tools/fm/records.c
MEANING_DEPS = $(MEANING_SRC) tools/fm/*.h ports/common/meaning.h ports/c/include/fiat/compile.h ports/c/include/fiat/meaning.h ports/c/include/fiat/dag.h
NODE_INCLUDE ?= /usr/include/node
build/libmeaning.so: $(MEANING_DEPS)
	@mkdir -p build
	$(CC) -std=c99 -Wall -Wextra -O3 -fPIC -shared $(MEANING_SRC) -o $@
build/meaning.node: $(MEANING_DEPS) ports/ts/compile.c
	@mkdir -p build
	$(CC) -std=c99 -Wall -Wextra -O3 -fPIC -shared -I$(NODE_INCLUDE) $(MEANING_SRC) ports/ts/compile.c -o $@
.PHONY: meaning-dag-check
meaning-dag-check: build/fiat build/fiatm build/libmeaning.so
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; \
	  python3 tools/function_dag.py > "$$tmp"; cmp "$$tmp" tools/fm/function_dag.h
	python3 tests/meaning_dag_check.py
.PHONY: meaning-compile-check
meaning-compile-check: build/fiatm build/libmeaning.so build/meaning.node
	$(CC) -std=c99 -O2 -Wall -Wextra -Iports/c/include tests/meaning_api/lower.c -Lbuild -lmeaning -o build/meaning-lower
	LD_LIBRARY_PATH=build:$$LD_LIBRARY_PATH build/meaning-lower
	FP_COMPILE=1 python3 tests/meaning_api_check.py ports/c/fiat-c ports/cpp/fiat-cpp ports/python/fiat-py ports/rust/fiat-rust ports/ts/fiat-ts $(LEAN_PORT)
.PHONY: meaning-api-check host-api-check
meaning-api-check: build/fiatm
	python3 tests/meaning_api_check.py $(PORTS)
host-api-check: fiat0
	python3 tests/host_api_check.py $(PORTS)
portcheck: fiat0 build/fiatm meaning-api-check host-api-check
	python3 tests/function_check.py $(PORTS)
	@set -e; dir=$$(mktemp -d); trap 'rm -rf "$$dir"' 0; \
	for t in x64 a64 rv64; do $(F) src/fiat-$$t.fi "$$dir/c-$$t"; done; \
	for p in $(PORTS); do \
	  python3 tests/run.py $$p; \
	  for t in x64 a64 rv64; do \
	    $$p src/fiat-$$t.fi "$$dir/p-$$t"; \
	    cmp "$$dir/c-$$t" "$$dir/p-$$t"; echo "$$p: fiat-$$t identical"; \
	  done; \
	done
	python3 tests/ruledb_check.py $(PORTS)
	python3 tests/encoder_check.py ports/python/fiat-py ports/c/fiat-c ports/cpp/fiat-cpp ports/rust/fiat-rust ports/ts/fiat-ts $(LEAN_PORT)
	python3 tests/run.py ports/python/fiat-py-backend
	python3 tests/model_check.py $(PORTS)
	python3 tests/codegen_check.py $(PORTS)
	python3 tests/query_check.py $(PORTS)
	python3 tests/means_check.py $(PORTS)
# Port speed guard (tools/port_perf.py): no port slower than 1.3x its baseline. Not in check: timing needs an idle machine.
portperf: fiat0
	python3 tools/port_perf.py $(PORTS)
build/fiat-x64: src/fiat-x64.fi src/*.fi lib/*.fi lib/gen/*.fi build/fiat0
	$(F) $< $@
build/fiat-a64: src/fiat-a64.fi src/*.fi lib/*.fi lib/gen/*.fi build/fiat0
	$(F) $< $@
build/fiat-rv64: src/fiat-rv64.fi src/*.fi lib/*.fi lib/gen/*.fi build/fiat0
	$(F) $< $@
$(MAC).unsigned: $(MAC_SRC) src/*.fi lib/*.fi lib/gen/*.fi build/fiat0
	$(F) $< $@
build/%: spikes/%.fi lib/*.fi lib/gen/*.fi build/fiat0
	$(F) $< $@
build/%.bin: spikes/%.fi lib/*.fi lib/gen/*.fi build/fiat0
	$(F) $< $@
lux: build/lux-x64 build/lux-a64
	test "`build/lux-x64`" = "fiat lux"
	test "`$(QA) build/lux-a64`" = "fiat lux"
blocks: build/blocks-x64 build/blocks-a64
	test "`build/blocks-x64 | tr -d '\n'`" = "************"
	test "`$(QA) build/blocks-a64 | tr -d '\n'`" = "************"
build/lexer-x64 build/lexer-a64 build/embed-x64.bin build/embed-a64.bin: spikes/lexer.fi
lexer: build/lexer-x64 build/lexer-a64
	python3 spikes/lexcheck.py
memcheck: build/memcheck-x64 build/memcheck-a64
	test "`build/memcheck-x64`" = "mem ok"
	test "`$(QA) build/memcheck-a64`" = "mem ok"
lexdump: build/lexdump-x64 build/lexdump-a64
	python3 spikes/lexdump_check.py
blockdump: build/blockdump-x64 build/blockdump-a64
	python3 spikes/blockdump_check.py
embed: build/embed-x64.bin build/embed-a64.bin
	gcc -O2 -w -o build/embed-x64 spikes/embed.c && build/embed-x64 build/embed-x64.bin
	aarch64-linux-gnu-gcc -O2 -w -static -o build/embed-a64 spikes/embed.c && $(QA) build/embed-a64 build/embed-a64.bin
LIBFIAT_ARCH ?= x64
WASM_SRC = tools/fm/wasm.c tools/fm/wasm_jit.c
WASM_RULES = lib/wasm-simd.fi lib/wasm-simd-int.fi lib/wasm-simd-fp.fi \
             lib/wasm-simd-int-lira.fi lib/wasm-simd-fp-lira.fi \
             lib/wasm-entry.fi lib/wasm-reg32.fi lib/wasm-cache-x64.fi lib/wasm-peephole-x64.fi lib/wasm-pin-x64.fi \
             lib/wasm-dispatch-x64.fi lib/wasm-affine-x64.fi lib/wasm-loop-x64.fi lib/wasm-switch-x64.fi lib/wasm-scan-x64.fi lib/wasm-insert-x64.fi lib/wasm-copy-x64.fi lib/wasm-transfer-x64.fi lib/wasm-bits-x64.fi \
             lib/wasm-class-x64.fi lib/wasm-stride-x64.fi lib/wasm-pixels-x64.fi lib/wasm-map-x64.fi lib/wasm-tables.fi lib/wasm-float.fi lib/wasm-fp.fi \
             lib/wasm-trunc.fi $(foreach arch,x64 a64 rv64,lib/wasm-fp-$(arch).fi) lib/gen/x64-sse.fi \
             lib/std.fi lib/types.fi lib/wasm-on-lira.fi \
             $(foreach arch,x64 a64 rv64,lib/lira-$(arch).fi lib/$(arch).fi lib/gen/$(arch)-ext.fi)
build/wasm_rules.h: $(WASM_RULES)
	@mkdir -p build
	@{ for f in $^; do \
		printf '{ "%s", %s, (const unsigned char[]){\n' "$$f" "$$(wc -c < "$$f")"; \
		od -An -tx1 -v "$$f" | awk '{for(i=1;i<=NF;i++) printf "0x%s,", $$i; print ""}'; \
		echo '} },'; done; } > $@
build/libfiatwasm.so: $(WASM_SRC) build/wasm_rules.h $(wildcard tools/fm/wasm*.h) src/libfiat.c include/fiat.h build/libfiat_blob_$(LIBFIAT_ARCH).h
	$(CC) -std=c99 -O2 -Wall -Wextra -fPIC -shared -Ibuild -DFIAT_BLOB_HEADER=\"libfiat_blob_$(LIBFIAT_ARCH).h\" -o $@ $(WASM_SRC) src/libfiat.c
.PHONY: wasm-binary-check
wasm-binary-check: build/libfiatwasm.so
	python3 tools/gen_wasm_decode.py --check
	python3 tests/wasm_binary.py $(WASM_SUITE)
	python3 spikes/wasm_leb_check.py
.PHONY: wasm-integer-check
wasm-integer-check: wasm-binary-check build/fiat0
	$(CC) -std=c99 -Wall -Wextra -O2 tests/wasm_embed.c -Lbuild -lfiatwasm -Wl,-rpath,'$$ORIGIN' -o build/wasm_embed
	build/wasm_embed
	python3 spikes/wasm_bits_check.py
	python3 spikes/wasm_signed_check.py
	python3 spikes/wasm_memory_check.py
	python3 spikes/wasm_bulk_check.py
	python3 spikes/wasm_tables_check.py
	python3 spikes/wasm_trunc_check.py
	python3 spikes/wasm_fp_x64_check.py
	python3 spikes/wasm_fp_a64_check.py
	python3 spikes/wasm_fp_rv64_check.py
	python3 tests/wasm_integer.py
	python3 tests/wasm_state.py
	python3 tests/wasm_bits.py
	python3 tests/wasm_series.py
	python3 tests/wasm_class.py
	python3 tests/wasm_stride.py
	python3 tests/wasm_pixels.py
	python3 tests/wasm_start.py
	python3 tests/wasm_linked.py
ifneq ($(strip $(WASM_SUITE)),)
	python3 tests/wasm_execution.py $(WASM_SUITE)
endif
.PHONY: wasm-sanitize
wasm-sanitize: build/fiat0
	build/fiat0 tests/wasm_vector.fi build/wasm_vector.wasm
	$(CC) -std=c99 -g -O1 -DFW_RUNTIME_ONLY -fno-omit-frame-pointer -fsanitize=address,undefined \
		tests/wasm_attach.c $(WASM_SRC) -o build/wasm_attach_san
	build/wasm_attach_san build/wasm_vector.wasm $(if $(WASM_SUITE),$(WASM_SUITE)/*.wasm)

WASM_JOBS ?= 1
.PHONY: wasm-core-check
wasm-core-check: build/libfiatwasm.so build/fiat0
	python3 tools/gen_wasm_decode.py --check
	python3 -u tests/wasm_execution.py --strict --jobs $(WASM_JOBS) $(WASM_SUITE)

.PHONY: wasm-selfhost
wasm-selfhost: build/fiat.wasm build/libfiatwasm.so build/fiat-x64
	python3 tests/wasm_selfhost.py
wasm: build/fiat0
	$(F) spikes/wasm.fi build/sum.wasm
	node -e 'const m=require("fs").readFileSync("build/sum.wasm");WebAssembly.instantiate(m).then(x=>process.exit(x.instance.exports.sum(100)==5050?0:1))'
twins: build/fiat0-san $(HOST_FIAT)
	ASAN_OPTIONS=detect_leaks=0 python3 spikes/twins.py build/fiat0-san 600 1 $(HOST_FIAT)
settle: build/fiat
	python3 spikes/settle.py
semantics reverse: build/fiat build/fiatm
	python3 spikes/$@.py
# The three targets are independent: one process each, run at once, output shown in a fixed order.
means: build/fiat build/fiatm
	@pids=; for a in rv64 a64 x64; do \
	  { python3 tools/mcheck.py $$a --tests 300 && python3 tools/mcheck.py $$a --plant; } > build/means-$$a.log 2>&1 & \
	  pids="$$pids $$!"; \
	done; \
	rc=0; for p in $$pids; do wait $$p || rc=1; done; \
	for a in rv64 a64 x64; do echo "python3 tools/mcheck.py $$a --tests 300 && python3 tools/mcheck.py $$a --plant"; \
	  cat build/means-$$a.log; done; \
	exit $$rc
translate: build/fiat0
	python3 spikes/translate.py
observe: build/fiat build/fiat-x64
	python3 spikes/observe.py
lint:
	python3 tools/lint.py
	python3 tools/isa_coverage.py --check
regen-isa:
	python3 tools/extract_isa_spec.py rv64 a64 x64 wasm tileir llvm
	python3 tools/gen_isa_rules.py --all
update-isa-specs:
	python3 tools/update_isa_specs.py --all --regen
gen-isa: build/fiat0
	python3 spikes/gen_isa_diff.py
tileircheck: build/fiat0
	python3 spikes/gen_isa_diff.py tileir
isa: build/fiat0 build/fiat build/fiatm
	python3 spikes/isa_diff.py
	python3 spikes/operand_roundtrip.py
	python3 spikes/gen_isa_diff.py
.PHONY: llvmcheck
llvmcheck: build/fiat0 build/fiat build/fiatm
	python3 spikes/llvm_check.py
	python3 spikes/llvm_oracle_check.py
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_strength.py > "$$tmp"; cmp "$$tmp" tools/llvm_strength.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_masks.py > "$$tmp"; cmp "$$tmp" tools/llvm_masks.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_simd.py > "$$tmp"; cmp "$$tmp" tools/llvm_simd.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_simd_regions.py > "$$tmp"; cmp "$$tmp" tools/llvm_simd_regions.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_simd_blocks.py > "$$tmp"; cmp "$$tmp" tools/llvm_simd_blocks.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_bitstream.py > "$$tmp"; cmp "$$tmp" tools/llvm_bitstream.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_unary.py > "$$tmp"; cmp "$$tmp" tools/llvm_unary.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_memory.py > "$$tmp"; cmp "$$tmp" tools/llvm_memory.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_address_graphs.py > "$$tmp"; cmp "$$tmp" tools/llvm_address_graphs.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_strides.py > "$$tmp"; cmp "$$tmp" tools/llvm_strides.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_post.py > "$$tmp"; cmp "$$tmp" tools/llvm_post.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_regions.py > "$$tmp"; cmp "$$tmp" tools/llvm_regions.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_guards.py > "$$tmp"; cmp "$$tmp" tools/llvm_guards.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_grammar.py > "$$tmp"; cmp "$$tmp" tools/llvm_grammar.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_regional.py > "$$tmp"; cmp "$$tmp" tools/llvm_regional.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_mixed.py > "$$tmp"; cmp "$$tmp" tools/llvm_mixed.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_demand.py > "$$tmp"; cmp "$$tmp" tools/llvm_demand.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_compat.py > "$$tmp"; cmp "$$tmp" tools/llvm_compat.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_emit_reps.py > "$$tmp"; cmp "$$tmp" tools/llvm_emit_reps.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_parameters.py > "$$tmp"; cmp "$$tmp" tools/llvm_parameters.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_observers.py > "$$tmp"; cmp "$$tmp" tools/llvm_observers.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_machine.py > "$$tmp"; cmp "$$tmp" tools/llvm_machine.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_layout.py > "$$tmp"; cmp "$$tmp" tools/llvm_layout.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_outputs.py > "$$tmp"; cmp "$$tmp" tools/llvm_outputs.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_representations.py > "$$tmp"; cmp "$$tmp" tools/llvm_representations.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_compact.py > "$$tmp"; cmp "$$tmp" tools/llvm_compact.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_flexible.py > "$$tmp"; cmp "$$tmp" tools/llvm_flexible.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_fp_forms.py > "$$tmp"; cmp "$$tmp" tools/llvm_fp_forms.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_schedule.py > "$$tmp"; cmp "$$tmp" tools/llvm_schedule.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_carry.py > "$$tmp"; cmp "$$tmp" tools/llvm_carry.h
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; python3 tools/llvm_joint.py > "$$tmp"; cmp "$$tmp" tools/llvm_joint.h
aircheck: build/fiat0 $(HOST_FIAT)
	python3 spikes/air_check.py $(HOST_FIAT) $(if $(AIR_LLVM_BIN),--llvm-bin "$(AIR_LLVM_BIN)")
air-metal: build/fiat0 $(HOST_FIAT)
	python3 spikes/air_check.py $(HOST_FIAT) --metal
air-gpu: build/fiat0 $(HOST_FIAT)
	python3 spikes/air_check.py $(HOST_FIAT) --gpu
elfcheck: build/fiat build/fiat-x64 build/fiat-a64
	python3 spikes/elf_check.py
LIBFIAT_TARGETS = x64 a64 rv64
$(LIBFIAT_TARGETS:%=build/libfiat-%.bin): build/libfiat-%.bin: src/libfiat-%.fi src/*.fi lib/*.fi build/fiat0
	$(F) $< $@
$(LIBFIAT_TARGETS:%=build/libfiat_blob_%.h): build/libfiat_blob_%.h: build/libfiat-%.bin
	@{ echo 'static const unsigned char fiat_blob_bytes[] = {'; od -An -tx1 -v $< | awk '{for(i=1;i<=NF;i++) printf "0x%s,", $$i; print ""}'; echo '}; static const size_t fiat_blob_size = sizeof fiat_blob_bytes;'; } > $@
FM_SRC = tools/fm/fiatm.c tools/fm/means.c tools/fm/vm.c tools/fm/sim.c tools/fm/serve.c tools/fm/mach.c tools/fm/ieee.c tools/fm/dis.c tools/fm/dis_main.c tools/fm/lift.c tools/fm/smt.c tools/fm/synth.c tools/fm/function.c
build/fiatm: $(FM_SRC) $(MEANING_DEPS)
	@mkdir -p build
	$(CC) -std=c99 -O2 -Wall -Wextra -o $@ $(FM_SRC) -lm
build/libfiat.a: src/libfiat.c include/fiat.h build/libfiat_blob_$(LIBFIAT_ARCH).h
	$(CC) -std=c99 -O2 -Wall -Wextra -Ibuild -DFIAT_BLOB_HEADER=\"libfiat_blob_$(LIBFIAT_ARCH).h\" -c src/libfiat.c -o build/libfiat-$(LIBFIAT_ARCH).o
	ar rcs $@ build/libfiat-$(LIBFIAT_ARCH).o
# The C port's library: every source but its two mains (ports/c may split its sources).
PORT_C_SRC = $(filter-out ports/c/src/main.c ports/c/src/genrun.c,$(wildcard ports/c/src/*.c))
build/fiat: src/fiat_cli.c src/cli_output.h include/fiat.h build/libfiat.a $(PORT_C_SRC) $(wildcard ports/c/include/fiat/*.h ports/c/src/*.h)
	$(CC) -std=c99 -O2 -Wall -Wextra -Iports/c/include src/fiat_cli.c $(PORT_C_SRC) build/libfiat.a -pthread -o $@
libfiat: build/libfiat.a build/fiat-x64 build/libfiat_blob_a64.h
	$(CC) -std=c99 -O2 -Wall -Wextra spikes/libfiat_test.c build/libfiat.a -o build/libfiat_test-x64
	build/libfiat_test-x64 10000 build/fiat-x64
	aarch64-linux-gnu-gcc -std=c99 -O2 -Wall -Wextra -Ibuild -DFIAT_BLOB_HEADER=\"libfiat_blob_a64.h\" -c src/libfiat.c -o build/libfiat-a64.o
	aarch64-linux-gnu-gcc -std=c99 -O2 -Wall -Wextra -static spikes/libfiat_test.c build/libfiat-a64.o -o build/libfiat_test-a64
	$(QA) build/libfiat_test-a64 200 build/fiat-x64
search: build/fiat build/fiat0 build/fiat-x64 build/fiat-a64
	python3 spikes/search_check.py
withcheck: build/fiat build/fiat0 build/fiat-x64 build/fiat-a64 build/fiat-rv64
	python3 spikes/with_check.py
.PHONY: propertycheck propertycheck-positive propertycheck-negative
build/prop_choices.so: tools/prop_choices.c
	@mkdir -p build
	$(CC) -std=c99 -Wall -Wextra -O2 -fPIC -shared $< -o $@
propertycheck: propertycheck-positive propertycheck-negative
build/property_vulkan: tools/property_vulkan.c | build
	$(CC) -std=c99 -O2 -Wall -Wextra -o $@ $< -lvulkan
propertycheck-positive propertycheck-negative: build/fiat build/fiatm build/prop_choices.so build/property_vulkan
propertycheck-positive:
	$(if $(PROPERTY_REPORT),: > "$(PROPERTY_REPORT)")
	$(if $(PROPERTY_REPORT),FIAT_PROPERTY_REPORT=$(PROPERTY_REPORT)) python3 tools/property_invalid.py $(if $(PROPERTY_SHARD),--shard $(PROPERTY_SHARD))
	$(if $(PROPERTY_REPORT),FIAT_PROPERTY_REPORT=$(PROPERTY_REPORT)) python3 tools/property_check.py --audit $(if $(PROPERTY_SHARD),--shard $(PROPERTY_SHARD))
propertycheck-negative:
	python3 spikes/property_report_test.py
	python3 spikes/property_check_test.py

optcheck: build/fiat build/fiat0 build/fiatm
	python3 spikes/opt_check.py
bench-opt: build/fiat
	python3 tools/bench_opt.py
m7: build/fiat
	python3 tests/run.py build/fiat --session
	python3 spikes/m7_check.py
build/fiatd: src/fiatd.c include/fiat.h build/libfiat.a
	$(CC) -std=c99 -O2 -Wall -Wextra -pthread src/fiatd.c build/libfiat.a -o $@
build/fiat-client: src/fiatc.c src/cli_output.h include/fiat.h build/libfiat.a
	$(CC) -std=c99 -O2 -Wall -Wextra src/fiatc.c build/libfiat.a -o $@
m8: build/fiat0 build/fiat build/fiatd build/fiat-client
	python3 spikes/cli_check.py
	python3 spikes/m8_check.py
wave3: build/fiat0 build/fiat-x64
	python3 spikes/wave3_check.py
build/fiat.wasm: src/fiat-wasm.fi src/*.fi lib/*.fi build/fiat0
	$(F) $< $@
wave4: build/fiat.wasm build/fiat-x64
	build/fiat-x64 src/fiat-wasm.fi build/fiat-wasm-from-x64
	cmp build/fiat.wasm build/fiat-wasm-from-x64
	node tools/fiat-wasm.js build/fiat.wasm src/fiat-x64.fi build/fiat-x64-from-wasm
	cmp build/fiat-x64 build/fiat-x64-from-wasm
	node tools/fiat-wasm.js build/fiat.wasm src/fiat-wasm.fi build/fiat-wasm-from-wasm
	cmp build/fiat.wasm build/fiat-wasm-from-wasm
wave6: build/fiat build/fiatm
	python3 spikes/lsp_check.py
synthcheck: build/fiat build/fiatm
	python3 tests/synth_check.py
	python3 tests/function_check.py
.PHONY: functioncheck
functioncheck: build/fiat build/fiatm
	@set -e; tmp=$$(mktemp); trap 'rm -f "$$tmp"' 0; \
	  python3 tools/function_patterns.py > "$$tmp"; cmp "$$tmp" tools/fm/function_patterns.h; \
	  python3 tools/function_folds.py > "$$tmp"; cmp "$$tmp" tools/fm/function_folds.h; \
	  python3 tools/function_regions.py > "$$tmp"; cmp "$$tmp" tools/fm/function_regions.h; \
	  python3 tools/function_costs.py > "$$tmp"; cmp "$$tmp" tools/fm/function_costs.h; \
	  python3 tools/function_latches.py; \
	  python3 tools/function_factor.py > "$$tmp"; cmp "$$tmp" tools/fm/function_factor.h; \
	  python3 tools/function_induce.py > "$$tmp"; cmp "$$tmp" tools/fm/function_induce.h; \
	  python3 tools/function_recurrences.py --check-emission > "$$tmp"; cmp "$$tmp" tools/fm/function_recurrences.h; \
	  python3 tools/function_grammar.py --check-emission > "$$tmp"; cmp "$$tmp" tools/fm/function_grammar.h; \
	  python3 tools/function_coupled.py --check-emission > "$$tmp"; cmp "$$tmp" tools/fm/function_coupled.h; \
	  python3 tools/function_memory.py > "$$tmp"; cmp "$$tmp" tools/fm/function_memory.h; \
	  python3 tools/function_maps.py --check-emission > "$$tmp"; cmp "$$tmp" tools/fm/function_maps.h
	python3 benchmarks/meaning/run.py --count 1000 --repeat 0 --partitions
	python3 benchmarks/meaning/buffers.py --count 10000 --trials 0 --repeat 0
	python3 benchmarks/meaning/systems.py --trials 0 --repeat 0
	python3 benchmarks/meaning/systems.py --trials 0 --repeat 0 --rank size
	python3 benchmarks/meaning/calls.py --trials 0 --repeat 1
	python3 benchmarks/meaning/calls.py --trials 0 --repeat 1 --policy size
costcheck: build/fiat
	python3 tools/cost_check.py
.PHONY: prove-lowering prove-sequences prove-models synthcheck costcheck
wave7: prove-lowering prove-sequences prove-models
prove-lowering: build/fiat build/fiatm
	python3 spikes/prove_check.py
	python3 spikes/prove_immediates.py
	python3 spikes/prove_rv_literals.py
	python3 spikes/prove_memory.py
	python3 spikes/prove_branches.py
	python3 spikes/prove_compare.py
	python3 spikes/prove_syscalls.py
	python3 spikes/prove_devices.py
	python3 spikes/prove_stack.py
prove-sequences: build/fiat build/fiatm
	python3 spikes/prove_sequences.py
prove-models: build/fiat build/fiatm
	python3 spikes/prove_models.py
spirvcheck: $(HOST_FIAT) build/fiat0
	python3 spikes/spirv_check.py $(HOST_FIAT)
examples: $(HOST_FIAT) build/fiat build/libfiat.a
	$(MAKE) -C examples all
examples-test: $(HOST_FIAT) build/fiat build/libfiat.a
	$(MAKE) -C examples test
examples-check: $(HOST_FIAT) build/fiat build/libfiat.a
	$(MAKE) -C examples test
	$(MAKE) -C examples clean
	python3 tools/examples_check.py $(HOST_FIAT)
.PHONY: flow
flow: build/fiat0 build/fiat-x64
	python3 tests/flow.py "$(QA)" "$(QRV)"
types: build/fiat0 build/fiat-x64
	python3 spikes/types_check.py
ssacheck: build/fiat0 build/fiat-x64 build/fiat build/fiatm
	python3 tests/ssa/run.py --self $(F)
	python3 spikes/ssa_fuzz.py $(F) 40 1
	python3 tests/ssa/batches.py
	python3 spikes/prove_ssa.py build/fiat
site:
	python3 tools/site/build
clean:
	rm -rf build
	$(MAKE) -C examples clean
build/memcheck-x64 build/memcheck-a64: src/*.fi spikes/memcheck.fi
build/lexdump-x64 build/lexdump-a64: src/*.fi spikes/lexdump.fi
build/blockdump-x64 build/blockdump-a64: src/*.fi spikes/blockdump.fi
.PHONY: all fiat0 smoke check lint portcheck portperf encodercheck regen-isa update-isa-specs gen-isa tileircheck isa aircheck air-metal air-gpu spirvcheck examples examples-test examples-check elfcheck libfiat search withcheck optcheck bench-opt m7 m8 wave3 wave4 wave6 wave7 types ssacheck conform fiat selfhost cross machocheck lux blocks lexer memcheck lexdump blockdump embed wasm twins settle semantics observe translate reverse site clean replcheck means

# Optional whole-module compiler. Keep LLVM out of the bootstrap.
LLVM_CONFIG ?= llvm-config
# Optional scalar leaf experiment. ABI order is result, then argument registers.
LEAF_DEPS = build/fiat build/fiatm lib/llvm.fi lib/gen/llvm-ext.fi tools/llvm_leaf.py tools/llvm_leaf_graph.py tools/llvm_leaf_regions.py tools/llvm_covers.py tools/function_costs.py tools/function_folds.py tools/function_dag.py tools/llvm_strength.py tools/means.py
build/llvm_leaf.h: $(LEAF_DEPS) lib/ebpf.fi lib/gen/ebpf-ext.fi
	python3 tools/llvm_leaf.py ebpf exit r0 r1 r2 r3 r4 r5 > $@.tmp && mv $@.tmp $@
build/llvm-leaf: tools/llvm_leaf.cpp build/llvm_leaf.h
	$(CXX) $$($(LLVM_CONFIG) --cxxflags) -std=c++20 -O2 -Ibuild $< \
	  $$($(LLVM_CONFIG) --ldflags --libs --link-shared core bitreader) -o $@
build/leaf-rv64/llvm_leaf.h: $(LEAF_DEPS) lib/rv64.fi lib/gen/rv64-ext.fi
	mkdir -p $(@D)
	python3 tools/llvm_leaf.py rv64 'jalr x0, x1, 0' x10 x11 x12 x13 x14 x15 --arg 0 > $@.tmp && mv $@.tmp $@
build/llvm-leaf-rv64: tools/llvm_leaf.cpp build/leaf-rv64/llvm_leaf.h
	$(CXX) $$($(LLVM_CONFIG) --cxxflags) -std=c++20 -O2 -Ibuild/leaf-rv64 $< \
	  $$($(LLVM_CONFIG) --ldflags --libs --link-shared core bitreader) -o $@
.PHONY: llvm-leaf-check
llvm-leaf-check: build/llvm-leaf build/llvm-leaf-rv64
	python3 spikes/llvm_leaf_check.py

build/llvm-placement: benchmarks/meaning/backedges.h benchmarks/meaning/windows.h
build/llvm-placement: EXTRA_PLACEMENT = -DFIAT_PLACEMENT_BENCH
build/llvm-object build/llvm-placement: tools/llvm_object.cpp tools/llvm_count_forms.h build/libmeaning.so tools/llvm_elf.h tools/llvm_native.h tools/llvm_spills.h tools/llvm_private.h tools/llvm_guards.h tools/llvm_post.h tools/llvm_abi.h tools/llvm_fp.h tools/llvm_fp_forms.h tools/llvm_vector.h tools/llvm_packed.h tools/llvm_bitstream_match.h tools/llvm_bitstream.h tools/llvm_unary.h tools/llvm_simd_blocks.h tools/llvm_simd_regions.h tools/llvm_simd.h tools/llvm_masks.h tools/fm/register_forms.h tools/llvm_strength.h tools/llvm_memory.h tools/llvm_address_graphs.h tools/llvm_strides.h tools/llvm_regions.h tools/llvm_grammar.h tools/llvm_regional.h tools/llvm_mixed.h tools/llvm_demand.h tools/llvm_compat_match.h tools/llvm_compat.h tools/llvm_emit_reps.h tools/llvm_regional_match.h tools/llvm_parameters.h tools/llvm_observers.h tools/llvm_machine.h tools/llvm_layout.h tools/llvm_outputs.h tools/llvm_representations.h tools/llvm_compact.h tools/llvm_flexible.h tools/llvm_loops.h tools/llvm_cycles.h tools/llvm_carry.h tools/llvm_schedule.h tools/llvm_joint.h tools/llvm_loop_plan.h
	$(CXX) $$($(LLVM_CONFIG) --cxxflags) -std=c++20 -pthread -fexceptions -O2 -Iports/c/include $(EXTRA_PLACEMENT) $< \
	  -Lbuild -lmeaning -Wl,-rpath,'$$ORIGIN' $$($(LLVM_CONFIG) --ldflags --libs --link-shared core bitreader analysis) -o $@
# Optional x86-64 allocation experiment. Only this binary links CodeGen.
build/llvm-allocation: tools/llvm_object.cpp benchmarks/meaning/sqlite_pbqp.h build/llvm-object
	$(CXX) $$($(LLVM_CONFIG) --cxxflags) -std=c++20 -pthread -fexceptions -O2 -Iports/c/include -DFIAT_PBQP_BENCH $< \
	  -Lbuild -lmeaning -Wl,-rpath,'$$ORIGIN' $$($(LLVM_CONFIG) --ldflags --libs --link-shared core bitreader analysis native codegen) -o $@
.PHONY: llvm-object-check
llvm-object-check: build/llvm-object llvm-leaf-check
	$(CXX) $$($(LLVM_CONFIG) --cxxflags) -std=c++20 -fexceptions spikes/llvm_post_check.cpp \
	  -Lbuild -lmeaning -Wl,-rpath,'$$ORIGIN' $$($(LLVM_CONFIG) --ldflags --libs --link-shared core) -o build/llvm-post-check
	build/llvm-post-check
	python3 spikes/llvm_object_check.py
	python3 spikes/llvm_simd_check.py
	python3 spikes/llvm_simd_region_check.py
	python3 spikes/llvm_simd_block_check.py
	python3 spikes/llvm_bitstream_check.py
	python3 spikes/llvm_counts_check.py
	python3 spikes/llvm_updates_check.py
	python3 spikes/llvm_address_views_check.py
	python3 spikes/llvm_cpuid_check.py
	python3 spikes/llvm_triangle_check.py
	python3 spikes/llvm_cycles_check.py
	python3 spikes/llvm_private_check.py
	python3 spikes/llvm_guard_check.py

# Offline x86-64 experiment. No production compiler target depends on it.
build/oracle-blocks: benchmarks/meaning/blocks.cpp
	mkdir -p build
	$(CXX) $$($(LLVM_CONFIG) --cxxflags) -std=c++20 -fexceptions -O2 $< \
	  $$($(LLVM_CONFIG) --ldflags --libs --link-shared core irreader) -o $@
.PHONY: block-oracle-check
block-oracle-check: build/fiat build/llvm-object build/oracle-blocks
	python3 benchmarks/meaning/blocks.py build/block-test
	python3 benchmarks/meaning/replay_blocks.py --verify build/block-test/measured.csv
