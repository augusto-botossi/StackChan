/*
 * Becky radio player: plays the Dell's /radio/stream (raw 16 kHz mono 16-bit PCM, upsampled to the codec's 24 kHz) on the CoreS3 speaker.
 *
 * Flow: the Dell answers "play some jazz" with a spoken text ("Playing Jazz FM.") and the HTTP
 * header X-Becky-Action: radio_play. dell_brain.cc calls RadioPlayerArm(); when that text has been spoken
 * (OfflineAgentModule::handleMelottsFinished) the agent calls RadioPlayerStart(). The agent stays in State::Speaking
 * while the music plays (wake words and recognition results are ignored then), and a touch on the screen or the
 * head sensor stops it; the agent then returns to Idle (wake word).
 *
 * Speech mode (Phase 2, 2026-12-17): a Portuguese answer comes in Becky's own voice (Kitsune "emilia" on the Dell).
 * The Dell adds the header X-Becky-Speech: pt; dell_brain.cc calls SpeechPlayerArm(); OfflineAgentModule::speakNow()
 * then plays /speech/stream (same PCM format) instead of sending the text to MeloTTS. A short
 * prebuffer; it ends with the stream. If the connection breaks, the rest is asked for once more (2026-12-29). Touch stops it like the radio.
 */
#pragma once

#include <functional>
#include <string>

#include "speech_markers.h"

#ifndef RADIO_PLAYER
#define RADIO_PLAYER 1
#endif

#ifndef RADIO_STREAM_URL
#define RADIO_STREAM_URL "http://192.168.50.100:8090/radio/stream"
#endif

#ifndef SPEECH_STREAM_URL
#define SPEECH_STREAM_URL "http://192.168.50.100:8090/speech/stream"
#endif

// The Dell asked for the radio. Valid for 60 s (the announcement must be spoken first).
void RadioPlayerArm();

// True once if RadioPlayerArm() was called less than 60 s ago; clears the flag.
bool RadioPlayerTakeArmed();

// Starts the reader, player and touch watcher tasks. Returns false if already running or out of memory.
// on_stopped is called once, from the player task, after everything has stopped (touch, stream lost, error).
bool RadioPlayerStart(std::function<void()> on_stopped);

// The Dell's answer comes in Becky's own voice (X-Becky-Speech header). Valid for 60 s.
void SpeechPlayerArm();

// True once if SpeechPlayerArm() was called less than 60 s ago; clears the flag.
bool SpeechPlayerTakeArmed();

// Plays /speech/stream once, on the CoreS3 speaker. Returns false if the player is busy or out of memory.
// on_stopped(got_audio) is called once, from the player task; got_audio == false means nothing arrived (404, no Wi-Fi):
// the caller then lets MeloTTS read the text.
bool SpeechPlayerStart(std::function<void(bool got_audio)> on_stopped);

// Where the speech being played is: thinking or answering (speech_markers.h). Safe from any task.
SpeechPhase SpeechPlayerPhase();

// Asks the player to stop (safe from any task). Stops the radio and the speech alike.
void RadioPlayerStop();

bool RadioPlayerActive();  // radio or speech playing

// The Wi-Fi link for the tower's log, sent as the header X-Becky-Wifi with each question and speech request, e.g.
// "rssi=-67; ch=6; last_min=-81; last_empty=2": signal now (dBm) and channel; then, once an answer has been played,
// the weakest signal during the last one and how often its sound buffer ran empty (100 ms each). Empty if unknown.
std::string WifiReport();

// Plays a short soft two-note chime on the CoreS3 speaker ("the Dell is still thinking"). Returns at once (own task).
// Does nothing while the radio plays or while a chime is still sounding. Safe from any task; no Application audio service needed.
void WaitCuePlay();
