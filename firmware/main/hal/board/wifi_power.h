/*
 * One place that switches the Wi-Fi power saving off and on again (2026-12-29). Before, each playback did it by itself: twice
 * per answer. The gaps of about 9.5 s began one or two seconds after such a switch, perhaps because of it (not proven).
 *
 * It is off while anyone holds it: a conversation (wake word until she is back to the wake word), the player (also the radio)
 * or a firmware update. The last release brings back the setting from before.
 */
#pragma once

#include <cstdint>

enum class WifiPowerUser : uint8_t { Conversation = 1, Player = 2, Update = 4 };

// Any task, also with its stack in PSRAM (no flash access here). Holding twice is the same as once.
void WifiFullPowerHold(WifiPowerUser user);
void WifiFullPowerRelease(WifiPowerUser user);

// The connection is new: makes sure that the setting is still off if someone holds it.
void WifiFullPowerRefresh();

bool WifiUpdateRunning();        // a firmware update is being downloaded
int64_t WifiPowerSwitchedMs();   // when the setting was changed the last time, ms since the start (0 = never)
bool WifiPowerSavingOn();        // what the Wi-Fi driver itself says
