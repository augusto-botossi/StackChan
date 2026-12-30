/*
 * Why did the robot restart, and how was the power? For the tower's log only ("[power]"), never for the model.
 *
 * X-Becky-Restart, once for each restart, until the tower has confirmed it (up to three wait):
 *   reset=9          esp_reset_reason() at this start (9 = brownout)
 *   on=04; off=08    AXP2101 power-on and power-off source (registers 0x20, 0x21), hex: of the last time the power chip itself
 *   status=2041        switched, so they can be older than this restart; status = registers 0x00 and 0x01
 *   dropped=2        restarts before this one that had no more room
 *   run=12           the run before the restart: its number since the memory was last lost, or run=unknown
 *   up=5400          its last sign of life, seconds after its start
 *   step=mic_begin   the last thing it began, see power_log.h, and
 *   for=120          how long before the last sign of life, ms
 *   percent, ext     battery level, 1 = external power
 *   bat, sys, bus    lowest battery, system and USB voltage of that run, mV
 *   endbat, ...      the same for its last 5 seconds
 * A value that is not known is left out. The run is kept in RTC memory: it survives a crash, a watchdog and a restart, not a
 * power loss, and perhaps not every brownout (then: run=unknown).
 * Voltages are measured every 200 ms, and only while Becky runs: a shorter dip does not show.
 *
 * X-Becky-Crash, once, from the core dump in flash:
 *   task=mic_rec; pc=4200abcd; cause=28; addr=00000000; app=55289f342; bad=1; trace=4200abcd,42001234
 *   (app = start of the crashed build's ELF SHA-256, bad = the trace is damaged)
 *
 * X-Becky-Power, with each question: bat, sys, bus, percent, ext now (at most 200 ms old), and lowbat, lowsys, lowbus =
 * the lowest since the question before.
 *
 * X-Becky-Regs, once per start, and the reports while on battery: see power_live.h.
 *
 * The tower confirms with the response header X-Becky-Got: restart, crash, regs. An older server does not: then all is sent again.
 */
#pragma once

#include "power_log.h"
#include "power_live.h"

#include <string>

void PowerReportBoot();  // once, first thing in app_main

// The power chip's registers, before anything writes to it; -1 = not read.
void PowerReportPowerChip(int status0, int status1, int on_source, int off_source);

// The power chip's registers 0x22-0x27 as found (-1 = not read), and what became of 0x23. Once, at the start.
void PowerReportRegs(const int (&first)[6], const power_log::SwitchOff& off);

// What she begins to do. Any task; a few microseconds, no allocation, no flash.
void PowerReportStep(power_log::Step step);

// A measurement (mV, %, 1/0; -1 = not known), from the power_log task.
void PowerReportSample(int bat_mv, int sys_mv, int bus_mv, int percent, int external);

// The Dell worker only (internal stack: these read or write flash). ReadCrash: once, before the first request.
void PowerReportReadCrash();
void PowerReportGot(const char* confirmed);  // the value of X-Becky-Got

std::string PowerReportRestart();            // "" = nothing to tell
std::string PowerReportCrash();
std::string PowerReportRegsText();
std::string PowerReportQuestion();
void PowerReportQuestionReached();           // the tower has answered it

// Reports to the tower while on battery (power_live.cc). usb: 1 = USB power, 0 = none, -1 = not known.
void PowerLiveStart();
void PowerLiveSample(int bat_mv, int sys_mv, int percent, int usb);  // from the power_log task
void PowerLiveStep(power_log::Step step);                            // by PowerReportStep
void PowerLiveMeter(const power_log::Volts& v, const power_log::Meter& m, int percent);  // on battery, every 50 ms, load_control.cc
void PowerLiveStage(const power_log::StageResult& r);                                    // a stage of the comparison is over
