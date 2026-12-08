# Native tests for the hardware-independent firmware core.
CXX ?= g++
SAN ?= -fsanitize=address,undefined -fno-omit-frame-pointer
CXXFLAGS ?= -std=c++17 -O1 -g -Wall -Wextra -Wpedantic -Wconversion -Werror $(SAN)
CORE := lib/hotfire_core/src
BUILD := build

$(BUILD)/test_core: test/native/test_core.cpp $(CORE)/protocol.cpp $(CORE)/interlock.cpp $(CORE)/*.h
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) -I$(CORE) -DGOLDEN_DIR='"$(CURDIR)/../tests/golden"' \
	    test/native/test_core.cpp $(CORE)/protocol.cpp $(CORE)/interlock.cpp -o $@

.PHONY: test clean
test: $(BUILD)/test_core
	./$(BUILD)/test_core

clean:
	rm -rf $(BUILD)
