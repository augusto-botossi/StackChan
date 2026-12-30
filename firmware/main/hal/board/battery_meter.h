/*
 * The INA226 in the robot's base (address 0x41, 10 mOhm in the battery's line): current and voltage of the battery itself. Used
 * only on battery: nothing is sent to it while a cable is there. Its settings are put back when the cable returns; nothing else
 * in this firmware uses it. Never aborts: without an answer the values are unknown. The power_log task only.
 */
#pragma once

#include "load_test.h"

power_log::Meter BatteryMeterRead();  // sets the chip up on the first call; after 5 failures it is left alone for 10 s
void BatteryMeterEnd();               // a cable is there
