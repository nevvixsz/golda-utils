GOLDA ?= golda
GOLDA_FLAGS ?= -O3 --target linux-x86_64
ENTRY := src/main.gld
BIN := build/golda-utils
PREFIX ?= /usr/local/bin

.PHONY: all build check test install install-symlinks clean

all: build

build:
	@mkdir -p build
	$(GOLDA) build $(GOLDA_FLAGS) $(ENTRY) -o $(BIN)
	@chmod +x $(BIN)

check:
	python3 scripts/check_golda.py --strict-warnings $(ENTRY)

test: build
	python3 tests/test_coreutils.py --bin $(BIN)

install: build
	install -m 0755 $(BIN) $(PREFIX)/golda-utils

install-symlinks: build
	sh scripts/install_symlinks.sh $(BIN) $(PREFIX)

clean:
	rm -rf build
