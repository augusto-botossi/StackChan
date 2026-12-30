/*
 * Becky RAM report (diagnostic, log only; 2026-12-19). Shows where the CoreS3's internal RAM goes:
 *   RamReportFull(): internal / DMA / PSRAM heap summary, every task's stack (size, internal or PSRAM, bytes used),
 *                    and whether the Bluetooth controller runs. Called by the power_log task 60 s after boot and then
 *                    every 5 minutes (also shows whether idle free RAM keeps falling).
 *   RamReportWindowStart() / RamReportWindowEnd(what): the lowest free internal RAM between the two calls
 *                    (ESP-IDF's local minimum monitor), around each /ask_audio upload and each playback.
 * While a window is open, heap_caps_get_minimum_free_size() (and the SystemInfo "minimal sram" line) report the
 * window's lowest value, not the lowest since boot. No flash access: safe from PSRAM-stack tasks.
 * RAM_REPORT 0 turns it all off.
 */
#pragma once

#ifndef RAM_REPORT
#define RAM_REPORT 1
#endif

void RamReportFull(const char* when);
void RamReportWindowStart();
int RamReportWindowEnd(const char* what);  // returns the lowest value in KB, 0 if no window was open
