/*
 * On battery: measures the current, compares the loads once (load_test.h), then keeps the load low until a cable is back:
 *  - the head does not move, so the servos stay released (they let go by themselves after each move, as always),
 *  - the LEDs show their colour very dimly, the screen is at its lowest usual brightness,
 *  - after the wake word the Wi-Fi power saving goes off a little later than the microphone comes on (LoadWifiDelayMs),
 *  - her own voice does not get the extra 20 volume steps (radio_player.cc).
 * With a cable nothing of this is done, and everything goes back to what it was. The microphone never waits.
 */
#pragma once

#include "load_test.h"

// 0 = no low-load mode: only the measurement and the comparison. idf.py -DBECKY_NO_LOW_LOAD=1
#ifndef BECKY_LOW_LOAD
#define BECKY_LOW_LOAD 1
#endif

// Instead of the 200 ms pause of the power_log task (dell_brain.cc). usb: 1 = USB power, 0 = none, -1 = not known.
void LoadControlPause(int usb, int percent);

// Any task.
void LoadControlStep(power_log::Step step);  // by PowerReportStep
bool LoadIsLow();                            // the low-load mode is on
int LoadWifiDelayMs();                       // 0 with a cable
