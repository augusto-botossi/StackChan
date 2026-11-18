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

// Set to 0 to compile the boot-time self test out.
#ifndef DELL_BRAIN_BOOT_TEST
#define DELL_BRAIN_BOOT_TEST 1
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
};

// Blocking. Call only from a task, never from the UI/mooncake loop or the offline agent poll task.
// Wi-Fi must already be connected. timeout_ms is the esp_http_client socket timeout (per operation).
DellBrainResult DellBrainAsk(const DellFacts& facts, const std::string& question, std::string& answer,
                             int timeout_ms = 5000);

// Stage 1: creates a priority-1 task that connects Wi-Fi (saved credentials), sends one fixed question
// with fixed facts, and logs the answer and the time it took. No speech.
void DellBrainStartBootTest();
