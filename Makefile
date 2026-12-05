CXX ?= g++
CPPFLAGS ?= -Isrc
CXXFLAGS ?= -O3 -DNDEBUG -std=c++17 -Wall -Wextra -Wpedantic
LDLIBS := -fopenmp
# LeakSanitizer cannot run under ptrace in the managed runner. Outside that
# runner, enable it explicitly with: make sanitize ASAN_OPTIONS=detect_leaks=1
ASAN_OPTIONS ?= detect_leaks=0
# LLVM's OpenMP runtime + Archer describe OpenMP barriers to ThreadSanitizer.
# GCC/libgomp can report false races even in a synchronized omp parallel-for.
# Install/provide clang, libomp and Archer for this optional diagnostic target.
# LLVM documentation: https://github.com/llvm/llvm-project/tree/main/openmp/tools/archer
TSAN_CXX ?= clang++
TSAN_EXTRA_FLAGS ?=
TSAN_RUNNER ?=
CORE := src/graph.cpp src/sequential.cpp src/parallel.cpp src/batch.cpp src/prepare.cpp
HEADERS := src/ppsp.hpp

.PHONY: all test sanitize tsan native clean milestone2 orionet test-orionet
all: build/ppsp

build:
	mkdir -p build

build/ppsp: $(CORE) src/main.cpp $(HEADERS) | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -fopenmp $(CORE) src/main.cpp -o $@ $(LDLIBS)

build/test_ppsp: $(CORE) tests/test_ppsp.cpp $(HEADERS) | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -fopenmp $(CORE) tests/test_ppsp.cpp -o $@ $(LDLIBS)

test: build/ppsp build/test_ppsp
	OMP_DYNAMIC=FALSE ./build/test_ppsp
	python3 tests/test_cli.py ./build/ppsp
	python3 tests/test_workflow.py ./build/ppsp

tsan: | build
	$(TSAN_CXX) $(CPPFLAGS) -O1 -g -std=c++17 -fopenmp -fno-omit-frame-pointer -fsanitize=thread -fPIE -pie $(TSAN_EXTRA_FLAGS) $(CORE) tests/tsan_smoke.cpp -o build/test_tsan -fopenmp
	TSAN_OPTIONS=halt_on_error=1:ignore_noninstrumented_modules=1 OMP_DYNAMIC=FALSE $(TSAN_RUNNER) ./build/test_tsan

# Local code acceptance: full tests, 1,000-query checks and the E1-E5 smoke run.
# Full-scale/multi-laptop experiments use scripts/run_experiments.py separately.
milestone2: test
	python3 scripts/check_milestone.py --binary ./build/ppsp --output results/milestone2

sanitize: | build
	$(CXX) $(CPPFLAGS) -O1 -g -std=c++17 -fopenmp -fno-omit-frame-pointer -fsanitize=address,undefined $(CORE) tests/test_ppsp.cpp -o build/test_sanitize $(LDLIBS)
	ASAN_OPTIONS=$(ASAN_OPTIONS) OMP_DYNAMIC=FALSE ./build/test_sanitize --quick

native: | build
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -march=native -fopenmp $(CORE) src/main.cpp -o build/ppsp-native $(LDLIBS)

# One integrated CLI, including unmodified upstream kernels as optional modes.
# Fetch the pinned source first: python3 scripts/fetch_orionet.py
ORIONET_COMMIT := c4acb32098df6b7c81247655947b8228e8f924b0
ORIONET_HEADERS := $(wildcard external/Orionet/*.h)
ORIONET_ADAPTERS := adapters/orionet_single.cpp adapters/orionet_multi.cpp
ORIONET_OBJECTS := $(patsubst src/%.cpp,build/orionet/%.o,$(CORE)) build/orionet/main.o build/orionet/orionet_single.o build/orionet/orionet_multi.o
ORIONET_FLAGS := $(CPPFLAGS) $(CXXFLAGS) -march=native -mcx16 -pthread -fopenmp -DPDC_WITH_ORIONET -DPDC_ORIONET_COMMIT='"$(ORIONET_COMMIT)"' -Iexternal/Orionet -Iexternal/Orionet/parlaylib/include
orionet: build/ppsp-orionet

build/orionet:
	mkdir -p build/orionet

build/orionet/%.o: src/%.cpp $(HEADERS) | build/orionet
	$(CXX) $(ORIONET_FLAGS) -MMD -MP -c $< -o $@

build/orionet/orionet_single.o: adapters/orionet_single.cpp adapters/orionet_common.hpp $(HEADERS) $(ORIONET_HEADERS) | build/orionet
	$(CXX) $(ORIONET_FLAGS) -MMD -MP -c $< -o $@

build/orionet/orionet_multi.o: adapters/orionet_multi.cpp adapters/orionet_common.hpp $(HEADERS) $(ORIONET_HEADERS) | build/orionet
	$(CXX) $(ORIONET_FLAGS) -MMD -MP -c $< -o $@

build/ppsp-orionet: $(ORIONET_OBJECTS)
	python3 scripts/fetch_orionet.py --check
	$(CXX) $(ORIONET_OBJECTS) -pthread -fopenmp -o $@

test-orionet: build/ppsp-orionet
	python3 tests/test_orionet.py ./build/ppsp-orionet

-include $(ORIONET_OBJECTS:.o=.d)

clean:
	rm -rf build
