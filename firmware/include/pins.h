// ESP32-DevKitC (ESP32-WROOM-32) pin map. Strapping pins (0, 2, 5, 12, 15)
// are avoided for anything that must be in a known state at boot, and the
// relay pin is one that stays low through reset.
#pragma once

#define HF_PIN_HX711_DOUT 16
#define HF_PIN_HX711_SCK 17

#define HF_PIN_TC_SCK 18
#define HF_PIN_TC_MISO 19
#define HF_PIN_TC_CS 4

#define HF_PIN_RELAY 26       // drives the relay through a logic-level MOSFET
#define HF_PIN_ARMED_LAMP 27
#define HF_PIN_KEY 32         // to GND through the key switch, internal pull-up
#define HF_PIN_CONTINUITY 33  // opto output, low when the igniter loop is closed

#define HF_SERIAL_BAUD 921600
