# Native builds of the firmware: unit tests and the firmware-in-the-loop run.
# The ESP32 image itself is built with PlatformIO (`pio run`).
CXX ?= g++
SAN ?= -fsanitize=address,undefined -fno-omit-frame-pointer
CXXFLAGS ?= -std=c++17 -O1 -g -Wall -Wextra -Wpedantic -Wconversion -Werror $(SAN)
CORE := lib/hotfire_core/src
STAND := lib/hotfire_stand/src
BUILD := build
INC := -I$(CORE) -I$(STAND) -Itest/support
CORE_SRC := $(CORE)/protocol.cpp $(CORE)/interlock.cpp
STAND_SRC := $(STAND)/hx711.cpp $(STAND)/max31855.cpp $(STAND)/calibration.cpp $(STAND)/stand.cpp
HEADERS := $(wildcard $(CORE)/*.h $(STAND)/*.h test/support/*.h)

$(BUILD)/test_core: test/native/test_core.cpp $(CORE_SRC) $(HEADERS)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) -I$(CORE) -DGOLDEN_DIR='"$(CURDIR)/../tests/golden"' \
	    test/native/test_core.cpp $(CORE_SRC) -o $@

$(BUILD)/test_stand: test/stand/test_stand.cpp $(CORE_SRC) $(STAND_SRC) $(HEADERS)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) $(INC) test/stand/test_stand.cpp $(CORE_SRC) $(STAND_SRC) -o $@

$(BUILD)/sitl: sitl/sitl.cpp $(CORE_SRC) $(STAND_SRC) $(HEADERS)
	@mkdir -p $(BUILD)
	$(CXX) $(CXXFLAGS) $(INC) sitl/sitl.cpp $(CORE_SRC) $(STAND_SRC) -o $@

.PHONY: test sitl clean
test: $(BUILD)/test_core $(BUILD)/test_stand
	./$(BUILD)/test_core
	./$(BUILD)/test_stand

sitl: $(BUILD)/sitl

clean:
	rm -rf $(BUILD)
