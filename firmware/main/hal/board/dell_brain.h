/*
 * Becky "Dell brain" client (stage 1): ask the home server for an answer over plain HTTP.
 * Server: becky_server.py on the Dell, POST /ask_text, body {"question": "...", "facts": {...}},
 * the response body is the plain text to speak.
 *
 * Rules learned earlier: network work runs in a FreeRTOS priority-1 task, plain HTTP only (no TLS),
 * no retry storm.
 */
#pragma once
#include <cmath>
#include <string>

// Stage 3: the Dell answers the real questions (handleAsrResult), with a fallback to the on-module LLM.
// 0 = old behaviour, everything stays on the module.
#ifndef DELL_BRAIN_ASSISTANT
#define DELL_BRAIN_ASSISTANT 1  // 1 = Dell brain with fallback; 0 = no Wi-Fi, no Dell (A/B crash test only).
#endif

// Consecutive failed questions before Becky announces the internal module LLM and switches to it.
#ifndef DELL_BRAIN_FAILURES_BEFORE_FALLBACK
#define DELL_BRAIN_FAILURES_BEFORE_FALLBACK 2
#endif

// While in internal-module mode, check /health this often (ms) and go back to the Dell silently when it answers.
// 0 = never come back until the next reboot.
#ifndef DELL_BRAIN_PROBE_MS
#define DELL_BRAIN_PROBE_MS 120000
#endif

// Log battery level and charging state every 5 s (priority-1 task), to catch power dips behind the random resets.
#ifndef DELL_BRAIN_POWER_LOG
#define DELL_BRAIN_POWER_LOG 1
#endif

// Stage 1/2 boot self test (one fixed question + speech at boot). Do not enable together with DELL_BRAIN_ASSISTANT.
#ifndef DELL_BRAIN_BOOT_TEST
#define DELL_BRAIN_BOOT_TEST 0
#endif

// Isolation test for the speech path: 1 = skip Wi-Fi and the Dell completely, 3 s after the agent starts speak one
// fixed sentence. Set back to 0 for the real boot test.
#ifndef DELL_BRAIN_SPEAK_ONLY_TEST
#define DELL_BRAIN_SPEAK_ONLY_TEST 0
#endif

// Measurement only: after the first call, repeat calls with Wi-Fi power save ON/OFF (about 80 s).
#ifndef DELL_BRAIN_PS_EXPERIMENT
#define DELL_BRAIN_PS_EXPERIMENT 0  // the measurement is done (2026-11-17); set 1 to repeat it
#endif

struct DellFacts {
    const char* town    = nullptr;
    const char* country = nullptr;
    const char* time    = nullptr;  // leave null: the server uses its own clock
    float temperature_c = NAN;
    float humidity_pct  = NAN;
    float co2_ppm       = NAN;
    float altitude_m    = NAN;
    double lat          = NAN;
    double lon          = NAN;
};

struct DellBrainResult {
    bool ok           = false;  // transport OK and HTTP 200
    int http_status   = 0;
    int total_ms      = 0;      // wall time of the whole request
    int connect_ms    = -1;     // until the TCP connection was open (-1 = not seen)
    int sent_ms       = -1;     // until the request headers were sent
    int first_data_ms = -1;     // until the first response bytes arrived
    std::string error;          // esp_err name or short reason when !ok
    std::string action;         // value of the X-Becky-Action response header ("radio_play"), empty if none
};

// Blocking. Call only from a task, never from the UI/mooncake loop or the offline agent poll task.
// Wi-Fi must already be connected. timeout_ms is the esp_http_client socket timeout (per operation).
DellBrainResult DellBrainAsk(const DellFacts& facts, const std::string& question, std::string& answer,
                             int timeout_ms = 5000);

// Stage 1: creates a priority-1 task that connects Wi-Fi (saved credentials), sends one fixed question
// with fixed facts, and logs the answer and the time it took. No speech.
void DellBrainStartBootTest();

// Stage 3: hand a question to the worker task (non-blocking). Returns false when the Dell cannot be used right now
// (worker not ready, internal-module mode, worker still busy): the caller then uses the on-module LLM. When true, the
// worker later calls GetHAL().deliverBrainResult(turn_id, ...) with the text to speak.
bool DellBrainSubmit(uint32_t turn_id, const std::string& question);

// GET /health, true on HTTP 200. Blocking, Wi-Fi must be up.
bool DellBrainHealth(int timeout_ms = 3000);

// Entry point called when the offline agent starts: starts the stage 3 worker (DELL_BRAIN_ASSISTANT) and/or the boot test.
void DellBrainStart();
