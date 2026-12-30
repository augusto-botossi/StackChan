/*
 * Becky's own microphone recording for the tower's ears (Phase 2, hearing; 2026-12-19).
 *
 * While the agent listens (after the wake word, and in the follow-up window) the CoreS3 records with its own
 * microphones (ES7210, the codec's input; channel 0 is the microphone, channel 1 the echo reference) into a PSRAM
 * buffer at the codec's rate (24 kHz). The Module LLM's VAD still decides when the user speaks: the agent passes its
 * ACTIVE/quiet changes to MicRecorderVad(), and the recorder remembers where speech began and ended. When the module's
 * final transcript arrives, the agent calls MicRecorderFinish(): the stretch from shortly before the first ACTIVE to
 * shortly after the last quiet is kept as "the utterance", which dell_brain sends to the tower (POST /ask_audio).
 * The module's own Whisper keeps running, as the fallback.
 */
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#ifndef MIC_RECORDER
#define MIC_RECORDER 1
#endif

// Starts recording (no-op if already running). Safe from the agent's poll task.
void MicRecorderStart();

// Stops recording and drops everything (back to Idle, or the turn was an echo/nothing).
void MicRecorderCancel();

// The module's VAD changed state. Called from the agent's poll task.
void MicRecorderVad(bool speech_active);

// True if the module's VAD reported speech of at least min_ms since the recording started (or the last reset).
bool MicRecorderHeardSpeech(int min_ms = 400);

// Forget the speech marks but keep recording (the follow-up window re-arms after "nothing heard"). With drop_before, what
// was recorded so far can no longer become part of a question (it was Becky's own voice).
void MicRecorderResetMarks(bool drop_before = false);

// Stops recording and keeps the speech stretch as the utterance for MicRecorderTake(). Returns its length in ms
// (0 = nothing usable kept).
int MicRecorderFinish();

// Hands over the kept utterance (mono 16-bit PCM) and its sample rate; empty if there is none. Clears it.
// report (optional) explains the start of the recording to the tower's log (header X-Becky-Mic), all in ms:
//   vad=4230    from the start of the recording to the VAD's report of speech
//   pre=1480    kept from before that report (usually 700)
//   len=3860    the whole kept recording
//   lost=900    cut off at the start because the question was too long for the buffer (only then)
//   resets=1    how often "nothing heard" started the search for speech again
//   since=2100  from the last of these resets to the VAD's report (only if there was one)
std::shared_ptr<std::vector<int16_t>> MicRecorderTake(int& sample_rate, std::string* report = nullptr);
