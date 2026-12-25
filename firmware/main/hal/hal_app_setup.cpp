/*
 * SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 *
 * SPDX-License-Identifier: MIT
 */
#include "hal.h"
#include <settings.h>
#include <esp_system.h>

// Network startup and voice activation may run after Mooncake has been destroyed.
// Reboot into the existing App setup UI rather than creating UI in those tasks.
[[noreturn]] void Hal::requestAppSetup()
{
    // Never marks an OTA image valid: checkPendingFirmware() has already decided that before any mode started.
    {
        Settings settings("warm_boot", true);
        settings.SetInt("app_setup", 1);
        settings.SetInt("app_index", 6);
    }
    esp_restart();
}

bool Hal::consumeAppSetupRequest()
{
    Settings settings("warm_boot", true);
    const bool requested = settings.GetInt("app_setup", 0) != 0;
    if (requested) {
        settings.SetInt("app_setup", 0);
    }
    return requested;
}
