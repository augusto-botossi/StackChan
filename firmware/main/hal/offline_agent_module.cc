// offline_agent_module.cc
#include "offline_agent_module.h"
#include "board/radio_player.h"
#include "board/mic_recorder.h"
#include "board/dell_brain.h"
#include "board/hal_bridge.h"
#include "board/power_report.h"
#include "board/load_control.h"
#include "board/wifi_power.h"
#include <assets/assets.h>

// A short sound when the Dell has not answered yet, so the silence does not feel like a hang. Quick answers (time,
// date, local sensors: about 1 s) never hear it. 0 turns it off.
#ifndef OFFLINE_AGENT_EXT_CUE_MS
#define OFFLINE_AGENT_EXT_CUE_MS 2500
#endif
// Pause that ends a question, in seconds.
#ifndef OFFLINE_AGENT_END_OF_SPEECH_S
#define OFFLINE_AGENT_END_OF_SPEECH_S 0.9
#endif

// The thinking face appears together with the wait chime.
#ifndef OFFLINE_AGENT_THINKING_FACE_MS
#define OFFLINE_AGENT_THINKING_FACE_MS 2500
#endif

// The agent gives up on the Dell: Wi-Fi wait 5 s + connect and first data (10 s each) must fit.
#ifndef OFFLINE_AGENT_EXT_TIMEOUT_MS
#define OFFLINE_AGENT_EXT_TIMEOUT_MS 25000
#endif

#include <ArduinoJson.hpp>
#include <mooncake_log.h>
#include <esp_random.h>
#include <esp_timer.h>
#include <system_info.h>
#include <algorithm>
#include <cctype>
#include <utility>
#include <vector>

#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

static const char* _tag = "OfflineAgent";

// StackFlow's own retry ceiling for its self-spawned tokenizer subprocess
// is 300 attempts - we saw llm.setup take 20-30+ seconds in practice,
// and once observed it exceed 45s (cold tokenizer start), hence 90s.
static constexpr uint32_t kSetupTimeoutMs = 90000;

// Total follow-up window budget - the actual, authoritative time we're
// willing to keep listening for a follow-up utterance, not just a
// rarely-triggered safety net. Needed because ASR's own "nothing heard"
// timeout fires much faster than useful for a real conversational
// pause - confirmed via testing: it returned an empty result within
// ~2 seconds of the window opening, far too fast for a person to
// notice a response ended and decide to reply. handleAsrResult() keeps
// re-arming (re-sending "work") on each empty result until this whole
// budget elapses, rather than giving up on the first one.
//
// Bumped 10000 -> 15000 -> 20000. The first bump addressed a genuine
// estimate-undercounting concern. This second bump is informed by
// direct evidence that ruled OUT that theory for the case that
// prompted it: VAD's own live state (see handleVadState()'s diagnostic
// logging) showed clean, accurate, continuous silence for the FULL
// window after a very long response - no sign Becky's speaker audio
// was leaking into the mic (which would show as spurious ACTIVE
// readings), and no sign of a mistimed window opening. The simpler
// remaining explanation: a long, information-dense response likely
// just needs more real human thinking/reaction time to formulate a
// follow-up than a short one does - not a timing/estimate bug.
static constexpr uint32_t kFollowUpWindowMs = 20000;

// If the user is speaking when kFollowUpWindowMs runs out (VAD ACTIVE), the window stays open until
// they stop, then a little longer for whisper to return the transcript - but never longer than this
// overrun in total, in case VAD gets stuck on ACTIVE.
static constexpr uint32_t kFollowUpSpeechOverrunMs = 15000;
static constexpr uint32_t kFollowUpAsrGraceMs = 3000;

// Brief buffer between "estimated speech duration elapsed" and actually
// re-arming vad/whisper - see the usage site in update() for the full
// reasoning (confirmed acoustic echo/tail from Becky's own speaker).
// Starting value, not empirically tuned yet - may need adjustment based
// on further testing.
static constexpr uint32_t kAcousticSettlingMs = 800;

// True once the updated module-llm/melotts_finish_helper_v2 is installed on the Module LLM. That helper also reports the
// real end of speech that never involves the on-module LLM (Dell answers), but only after the audio queue has stayed empty
// for its settle time, i.e. LATER than the estimate for short and medium answers. So the firmware cannot wait to "see" a
// real signal before trusting the helper: with this set, the estimate is only a long backstop from the very first answer.
// Set to false if the helper is not installed (the turn is then ended by the estimate alone).
static constexpr bool kFinishHelperInstalled = true;

struct OfflineAgentModule::Impl {
    uart_port_t uart_num;
    std::string rx_buffer;  // accumulates partial lines between reads
    std::mutex tx_mutex;    // UART writes can come from update() and from
                             // the send*() helpers - keep them from
                             // interleaving, same lesson learned the hard
                             // way on the Tab5 firmware's send_frame().
};

// ---------------------------------------------------------------------
// Construction / lifecycle
// ---------------------------------------------------------------------

OfflineAgentModule::OfflineAgentModule(uart_port_t uart_num, int baud_rate, int tx_pin, int rx_pin)
{
    _impl = new Impl();
    _impl->uart_num = uart_num;

    uart_config_t uart_config = {
        .baud_rate = baud_rate,
        .data_bits = UART_DATA_8_BITS,
        .parity    = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    uart_param_config(uart_num, &uart_config);
    uart_set_pin(uart_num, tx_pin, rx_pin, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
    // Buffer sized generously - messages are now small (no audio data
    // crosses this link anymore, Module LLM plays its own TTS output),
    // but keeping this size costs nothing and leaves margin.
    uart_driver_install(uart_num, 8192, 8192, 0, nullptr, 0);

    mclog::tagInfo(_tag, "UART ready on port {}", (int)uart_num);

    // No audio codec dependency anymore - Module LLM plays its own TTS
    // output through its own onboard speaker (melotts configured with
    // response_format "sys.pcm" and enoutput:false). CoreS3 never
    // touches audio at all in this pipeline, in either direction.
}

OfflineAgentModule::~OfflineAgentModule()
{
    uart_driver_delete(_impl->uart_num);
    delete _impl;
}

void OfflineAgentModule::setState(State newState)
{
    if (newState == _state) return;
    State old = _state;
    _state = newState;
    // Wi-Fi power saving stays off from the wake word until she is back to it, instead of off and on with each answer.
    // On battery it goes off a little after the wake word (update()), not together with the microphone: the recording does not
    // need the Wi-Fi.
    _wifi_full_power_at_ms = 0;
    const int wifi_delay_ms = old == State::Idle && newState == State::Listening ? LoadWifiDelayMs() : 0;
    if (newState == State::Idle) {
        WifiFullPowerRelease(WifiPowerUser::Conversation);
    } else if (wifi_delay_ms > 0) {
        _wifi_full_power_at_ms = std::max<uint32_t>(1, (uint32_t)(esp_timer_get_time() / 1000) + wifi_delay_ms);
    } else {
        WifiFullPowerHold(WifiPowerUser::Conversation);
    }
    // Becky's own recording of the question (tower's ears): on while she listens. Processing keeps it (handleAsrResult
    // has already kept the utterance with MicRecorderFinish()); any other state drops it.
    if (newState == State::Listening || newState == State::FollowUp) {
        MicRecorderStart();
        PowerReportStep(power_log::Step::Listening);
    } else if (newState != State::Processing) {
        MicRecorderCancel();
    }
    if (newState == State::Idle) PowerReportStep(power_log::Step::Ready);
    if (newState == State::Speaking) PowerReportStep(power_log::Step::Playing);
    if (_state_change_cb) {
        _state_change_cb(old, newState);
    }
}

// ---------------------------------------------------------------------
// Low-level send/receive helpers
// ---------------------------------------------------------------------

// Shared between setupLlm() (sent as the actual "prompt" field) and the
// context-window reset logic (its own length is the post-reset
// baseline for _conversation_char_estimate) - kept as one definition so
// they can never silently drift apart.
//
// KEEP THIS SHORT. The model's prefill window is kModelPrefillWindow tokens (256 with the p256 model; it was 128 with Int4) and this prompt (plus ~13 tokens of chat
// template) comes out of it on EVERY turn - what is left is all the room the user's words and any
// sensor/GPS reading get. The previous version (about 47 tokens with the contraction examples) left
// room for only ~73 user tokens, which a name plus a full sensor sentence overran. See
// prompt_user_token_budget().
// The last sentence is there because of a measured difference (24 answers per wording, new prompts):
// without it the model ignored an attached position reading 2 times in 6 ("You are currently situated
// in the heart of Europe...") and refused once ("I do not have the capability to provide real-time
// temperature readings"); with it, 18 of 18 weather/temperature/position answers used the reading.
static const std::string kSystemPrompt =
    "You are Becky, a friendly voice assistant. "
    "Do not use contractions. "
    "Answer in at most three short sentences unless asked for more. "
    "You have sensors; use the readings given with a question.";

// The language model on the Module LLM and the size of its prefill window (how many prompt tokens it
// can take in at once; system prompt and chat template included). Measured with
// module-llm/probes/probe_prompt_length.py, 6 trials per length: the Int4 model (128-token window)
// answered normally up to 128 tokens and derailed from 129; the p256 model (256-token window) was
// clean up to 255, had 1 bad answer in 6 at 256, and derailed from 257. The p256 model is slower
// (first word about 3.6 s against 1.7 s, 3.57 tok/s against 4.63 tok/s) - accepted on purpose for the
// roomier prompt. To go back: "qwen2.5-1.5B-Int4-ax630c" and a window of 128 (git tag
// becky-flashed-2026-10-04 is the last build on the Int4 model).
static const char* const kLlmModel = "qwen2.5-1.5B-p256-ax630c";
static constexpr size_t kModelPrefillWindow = 256;

static std::string new_request_id()
{
    // Simple enough for our purposes - StackFlow only seems to echo
    // this back for correlation, not enforce uniqueness across a
    // session. A counter would work just as well; using esp_random()
    // avoids adding a static counter to worry about thread-safety on.
    char buf[9];
    snprintf(buf, sizeof(buf), "%08x", (unsigned int)esp_random());
    return std::string(buf);
}

// Sends one JSON object, building it with ArduinoJson to stay
// consistent with the rest of this codebase (per json_helper.cpp).
static std::string build_request(const std::string& work_id, const std::string& action,
                                  const std::string& object,
                                  std::function<void(ArduinoJson::JsonObject)> fill_data = nullptr)
{
    ArduinoJson::JsonDocument doc;
    doc["request_id"] = new_request_id();
    doc["work_id"] = work_id;
    doc["action"] = action;
    if (!object.empty()) {
        doc["object"] = object;
    }
    if (fill_data) {
        auto data = doc["data"].to<ArduinoJson::JsonObject>();
        fill_data(data);
    }
    std::string out;
    ArduinoJson::serializeJson(doc, out);
    out += "\n";
    return out;
}

void OfflineAgentModule::sendLlmInference(const std::string& text)
{
    std::lock_guard<std::mutex> lock(_impl->tx_mutex);
    std::string req = build_request(_llm_work_id, "inference", "llm.utf-8.stream",
        [&](ArduinoJson::JsonObject data) {
            data["delta"] = text;
            data["index"] = 0;
            data["finish"] = true;
        });
    uart_write_bytes(_impl->uart_num, req.data(), req.size());
    mclog::tagInfo(_tag, "-> llm inference: {}", text);
}

// NOTE: contractions like "I'm" being spoken as "I delta am" was a
// real, confirmed MeloTTS text-normalization bug - previously worked
// around here by expanding contractions in the text ourselves before
// sending it to melotts. That workaround is no longer possible: melotts
// is now chained directly to the LLM's own output (see setupMelotts()),
// so its text never passes through our code again. The system prompt
// in setupLlm() now asks the LLM itself to avoid contractions instead -
// less reliable than direct text rewriting, but the only lever chaining
// leaves us.

// MeloTTS mispronounces contractions ("I'm" came out as "I delta am"), and a text we speak ourselves does pass
// through our code, so expand them here (same table as the old direct-to-melotts design).
static std::string expand_contractions(const std::string& text)
{
    static const std::vector<std::pair<std::string, std::string>> kContractions = {
        {"I'm", "I am"}, {"I've", "I have"}, {"I'll", "I will"}, {"I'd", "I would"},
        {"you're", "you are"}, {"you've", "you have"}, {"you'll", "you will"}, {"you'd", "you would"},
        {"we're", "we are"}, {"we've", "we have"}, {"we'll", "we will"}, {"we'd", "we would"},
        {"they're", "they are"}, {"they've", "they have"}, {"they'll", "they will"}, {"they'd", "they would"},
        {"he's", "he is"}, {"he'll", "he will"}, {"he'd", "he would"},
        {"she's", "she is"}, {"she'll", "she will"}, {"she'd", "she would"},
        {"it's", "it is"}, {"it'll", "it will"},
        {"that's", "that is"}, {"that'll", "that will"},
        {"what's", "what is"}, {"who's", "who is"}, {"here's", "here is"}, {"there's", "there is"},
        {"let's", "let us"},
        {"don't", "do not"}, {"doesn't", "does not"}, {"didn't", "did not"},
        {"can't", "cannot"}, {"couldn't", "could not"},
        {"won't", "will not"}, {"wouldn't", "would not"},
        {"isn't", "is not"}, {"aren't", "are not"}, {"wasn't", "was not"}, {"weren't", "were not"},
        {"shouldn't", "should not"}, {"haven't", "have not"}, {"hasn't", "has not"}, {"hadn't", "had not"},
    };

    std::string result = text;
    for (const auto& [contraction, expansion] : kContractions) {
        for (const std::string& variant :
             {contraction, std::string(1, (char)toupper((unsigned char)contraction[0])) + contraction.substr(1)}) {
            size_t pos = 0;
            while ((pos = result.find(variant, pos)) != std::string::npos) {
                std::string replacement = expansion;
                if (isupper((unsigned char)variant[0])) {
                    replacement[0] = (char)toupper((unsigned char)replacement[0]);
                }
                result.replace(pos, variant.size(), replacement);
                pos += replacement.size();
            }
        }
    }
    return result;
}

// Object used to feed text to melotts. melotts was set up with input ["tts.utf-8.stream", <llm work_id>], so the
// matching explicit input is the stream object (same {delta,index,finish} shape as llm.utf-8.stream). If a probe
// shows that melotts stays silent, set this to false to use the old bare-string "tts.utf-8" form instead.
static constexpr bool kSpeakViaStreamObject = true;

void OfflineAgentModule::sendMelottsInference(const std::string& text)
{
    std::lock_guard<std::mutex> lock(_impl->tx_mutex);
    std::string req;
    if (kSpeakViaStreamObject) {
        req = build_request(_melotts_work_id, "inference", "tts.utf-8.stream",
            [&](ArduinoJson::JsonObject data) {
                data["delta"] = text;
                data["index"] = 0;
                data["finish"] = true;
            });
    } else {
        ArduinoJson::JsonDocument doc;
        doc["request_id"] = new_request_id();
        doc["work_id"] = _melotts_work_id;
        doc["action"] = "inference";
        doc["object"] = "tts.utf-8";
        doc["data"] = text;  // bare string, not an object
        ArduinoJson::serializeJson(doc, req);
        req += "\n";
    }
    uart_write_bytes(_impl->uart_num, req.data(), req.size());
    mclog::tagInfo(_tag, "-> melotts inference ({}): {}", kSpeakViaStreamObject ? "stream" : "plain", text);
}

void OfflineAgentModule::deliverExternalResult(uint32_t turn_id, const std::string& speak_text, bool then_run_local)
{
    std::lock_guard<std::mutex> lock(_ext_mutex);
    _ext_has_result = true;
    _ext_result_id = turn_id;
    _ext_result_speak = speak_text;
    _ext_result_run_local = then_run_local;
}

// Poll task only: a turn that starts here and not from an ASR result (the announcement before a local answer ended).
void OfflineAgentModule::startLocalTurn(const std::string& text)
{
    setState(State::Processing);
    _turn_started_ms = esp_timer_get_time() / 1000;
    _last_llm_activity_ms = _turn_started_ms;
    _llm_turn_finished = false;
    _estimated_speech_ms = 0;
    _runaway_handled = false;
    _finish_queued = false;
    processWithLocalLlm(text);
}

bool OfflineAgentModule::requestSpeak(const std::string& text)
{
    if (_state == State::Uninitialized || text.empty()) return false;
    std::lock_guard<std::mutex> lock(_speak_mutex);
    _pending_speak = text;
    _pending_speak_ms = esp_timer_get_time() / 1000;
    return true;
}

// Poll task only. Speaks a text that did not come from the on-module LLM.
// Rough duration of a spoken text on the Module LLM speaker (MeloTTS, speaker_speed 0.9), in ms.
// Calibrated with stopwatch readings: one sentence of 22 words ~ 7.3 s, "I do not know that." ~ 1.5 s, and a
// 7-sentence agenda full of times and acronyms (242 chars) ~ 32 s. Every sentence ends with a pause, acronyms
// (AM, PM, AI, FRD-COR) are spelled letter by letter and numbers digit by digit, so length alone under-counts.
// The safety margin grows with the duration because being late on a long answer is what makes her hear herself.
static uint32_t estimate_speech_ms(const std::string& text)
{
    constexpr float kBaseMs = 1000.0f;   // start latency
    constexpr float kWordMs = 330.0f;
    constexpr float kAcronymLetterMs = 220.0f;
    constexpr float kDigitMs = 250.0f;
    constexpr float kCommaMs = 250.0f;
    constexpr float kSentenceMs = 650.0f;

    float raw = kBaseMs;
    size_t i = 0;
    const size_t n = text.size();
    while (i < n) {
        while (i < n && (text[i] == ' ' || text[i] == '\n' || text[i] == '\t')) ++i;
        const size_t start = i;
        while (i < n && text[i] != ' ' && text[i] != '\n' && text[i] != '\t') ++i;
        if (i == start) break;
        size_t letters = 0, upper = 0, digits = 0, core_len = 0;
        for (size_t k = start; k < i; ++k) {
            const unsigned char c = static_cast<unsigned char>(text[k]);
            if (c >= 'A' && c <= 'Z') { ++letters; ++upper; ++core_len; }
            else if (c >= 'a' && c <= 'z') { ++letters; ++core_len; }
            else if (c >= '0' && c <= '9') { ++digits; ++core_len; }
            else if (c == ':' || c == '-') { ++core_len; }
            else if (c >= 0x80) { ++letters; ++core_len; }   // non-ASCII letters: count as ordinary word text
        }
        if (digits > 0) {
            raw += std::max(350.0f, digits * kDigitMs);
        } else if (letters >= 2 && upper == letters) {
            raw += letters * kAcronymLetterMs;
        } else if (core_len > 0) {
            raw += kWordMs + (core_len > 6 ? (core_len - 6) * 30.0f : 0.0f);
        }
        const char last = text[i - 1];
        if (last == ',' || last == ';' || last == ':') raw += kCommaMs;
        if (last == '.' || last == '!' || last == '?') raw += kSentenceMs;
    }
    const float margin = 1.10f + std::min(0.20f, raw / 150000.0f);
    return static_cast<uint32_t>(raw * margin);
}

void OfflineAgentModule::speakNow(const std::string& raw)
{
    const std::string text = expand_contractions(raw);
    const uint32_t now = esp_timer_get_time() / 1000;
    mclog::tagInfo(_tag, "Speaking a ready-made text ({} chars)", text.size());

    // Same bookkeeping as the end of an LLM turn, so the finish helper's signal (or the fallback timer) ends it.
    _explicit_speech_turn = true;
    _melotts_relink_due_ms = 0;
    _accumulated_llm_text = text;  // lets the echo guard recognise Becky's own words in the follow-up window
    _llm_turn_finished = true;
    _runaway_handled = false;
    _finish_queued = false;
    _turn_started_ms = now;
    _last_llm_activity_ms = now;
    _llm_finished_ms = now;
    // Fallback only (the helper normally ends the turn): capped at 90 s.
    // Measured with a stopwatch at speaker_speed 0.9: about 0.4 s + 0.06 s per character (113 chars = 7.3 s,
    // 80 chars = 5.4 s, 16 chars = 1.4 s; a few readings ran up to 0.3 s per character on short phrases).
    // estimate_speech_ms() models the engine (words, spelled-out acronyms, numbers, commas, sentence pauses) with a
    // margin that grows with length: a 242-character, 7-sentence agenda took about 32 s (the old 2 s + 75 ms/char
    // gave 20 s, her own voice was then heard as a "question" in the follow-up window).
    uint32_t est = estimate_speech_ms(text);
    // Once the helper has delivered a real end-of-playback signal, the helper ends the turn and this timer is only a
    // backstop for the case where it misses one (it must not fire first and open the follow-up window while she talks).
    if (kFinishHelperInstalled || _helper_signal_seen) est += est / 2 + 6000;
    _estimated_speech_ms = est > 90000 ? 90000 : est;

    // Breadcrumbs: if the device ever freezes here, the last line printed shows which step it never finished.
    mclog::tagInfo(_tag, "speakNow 1/4: caption");
    if (_speech_text_cb) _speech_text_cb(text);
    mclog::tagInfo(_tag, "speakNow 2/4: unlink");
    sendLinkAction("unlink", _melotts_work_id, _llm_work_id);
    if (SpeechPlayerTakeArmed()) {
        // The Dell is making this answer in Becky's own voice: play it on the CoreS3 speaker instead of MeloTTS. The
        // player's end ends the turn (update()), so the MeloTTS timer is off.
        _own_voice_text      = text;
        _own_voice_ended     = false;
        _own_voice_got_audio = false;
        _estimated_speech_ms = 0;
        if (SpeechPlayerStart([this](bool got_audio) {
                _own_voice_got_audio = got_audio;
                _own_voice_ended     = true;
            })) {
            _own_voice_active = true;
            mclog::tagInfo(_tag, "speakNow 3/4: Becky's own voice (/speech/stream on the CoreS3 speaker)");
            setState(State::Speaking);
            mclog::tagInfo(_tag, "speakNow done");
            return;
        }
        mclog::tagError(_tag, "Could not start the speech player - the module reads the text");
        _estimated_speech_ms = est > 90000 ? 90000 : est;
    }
    mclog::tagInfo(_tag, "speakNow 3/4: melotts input");
    sendMelottsInference(text);
    mclog::tagInfo(_tag, "speakNow 4/4: state -> Speaking");
    setState(State::Speaking);
    mclog::tagInfo(_tag, "speakNow done");
}

void OfflineAgentModule::sendWorkAction(const std::string& work_id)
{
    std::lock_guard<std::mutex> lock(_impl->tx_mutex);
    // Bare {"work_id":..., "action":"work"} - no "object" field, no
    // "data" field. Confirmed via direct testing (test_pause_resume.py)
    // to reliably force an already-set-up vad/asr task into its
    // "awake"/listening state, the same state kws normally triggers.
    std::string req = build_request(work_id, "work", "");
    uart_write_bytes(_impl->uart_num, req.data(), req.size());
    mclog::tagInfo(_tag, "-> {} work", work_id);
}

void OfflineAgentModule::sendPauseAction(const std::string& work_id)
{
    std::lock_guard<std::mutex> lock(_impl->tx_mutex);
    // Confirmed via testing: genuinely stops the task's mic
    // subscription entirely (not just a log statement) - see
    // main_asr.cpp / main_vad.cpp's task_pause().
    std::string req = build_request(work_id, "pause", "");
    uart_write_bytes(_impl->uart_num, req.data(), req.size());
    mclog::tagInfo(_tag, "-> {} pause", work_id);
}

void OfflineAgentModule::sendLinkAction(const std::string& action, const std::string& work_id,
                                        const std::string& target_work_id)
{
    // link/unlink's own "data" field is a bare string (the work_id to
    // connect to/from), not an object - build_request()'s fill_data
    // lambda always produces an object, so this constructs the request
    // directly instead, matching README.md's own documented example.
    std::lock_guard<std::mutex> lock(_impl->tx_mutex);
    ArduinoJson::JsonDocument doc;
    doc["request_id"] = new_request_id();
    doc["work_id"] = work_id;
    doc["action"] = action;
    doc["object"] = "work_id";
    doc["data"] = target_work_id;
    std::string req;
    ArduinoJson::serializeJson(doc, req);
    req += "\n";
    uart_write_bytes(_impl->uart_num, req.data(), req.size());
    mclog::tagInfo(_tag, "-> {} {} {} {}", work_id, action, "work_id", target_work_id);
}

void OfflineAgentModule::startFollowUpWindow()
{
    _followup_started_ms = esp_timer_get_time() / 1000;
    _vad_active = false;  // a stale ACTIVE from before the window must not hold it open
    _vad_changed_ms = 0;
    _followup_hold_logged = false;
    sendWorkAction(_vad_work_id);
    sendWorkAction(_asr_work_id);
    mclog::tagInfo(_tag, "Follow-up window started - listening without wake word");
}

// True when the follow-up window may close now. Before kFollowUpWindowMs: never (the callers handle
// that). After it: only if the user is not speaking and has not just stopped (whisper needs a moment
// to return the transcript), or once the overrun budget is used up.
bool OfflineAgentModule::followUpMayClose(uint32_t elapsed_ms)
{
    if (elapsed_ms < kFollowUpWindowMs) return false;
    if (elapsed_ms >= kFollowUpWindowMs + kFollowUpSpeechOverrunMs) return true;
    const uint32_t now = esp_timer_get_time() / 1000;
    const bool speaking = _vad_active || (now - _vad_changed_ms) < kFollowUpAsrGraceMs;
    if (speaking && !_followup_hold_logged) {
        _followup_hold_logged = true;
        mclog::tagInfo(_tag, "Follow-up window reached its limit ({}ms) while speech is in progress - "
                             "keeping it open until the speaker finishes",
                       elapsed_ms);
    }
    return !speaking;
}

void OfflineAgentModule::endFollowUpWindow()
{
    sendPauseAction(_vad_work_id);
    sendPauseAction(_asr_work_id);
}

// Blocking read of exactly one newline-delimited JSON line, or empty
// string on timeout. Mirrors the pattern already proven out in
// test_native_pipeline.py / test_native_llm.py, just in C++/UART
// instead of Python/TCP.
static std::string read_line_blocking(uart_port_t uart_num, std::string& rx_buffer, uint32_t timeout_ms)
{
    uint32_t waited = 0;
    const uint32_t step_ms = 20;
    while (true) {
        auto nl = rx_buffer.find('\n');
        if (nl != std::string::npos) {
            std::string line = rx_buffer.substr(0, nl);
            rx_buffer.erase(0, nl + 1);
            return line;
        }
        if (waited >= timeout_ms) {
            return "";
        }
        uint8_t chunk[512];
        int len = uart_read_bytes(uart_num, chunk, sizeof(chunk), pdMS_TO_TICKS(step_ms));
        if (len > 0) {
            rx_buffer.append(reinterpret_cast<char*>(chunk), len);
        } else {
            waited += step_ms;
        }
    }
}

// ---------------------------------------------------------------------
// Startup sequence
// ---------------------------------------------------------------------

bool OfflineAgentModule::start(uint32_t readiness_timeout_ms)
{
    if (!waitForReady(readiness_timeout_ms)) {
        mclog::tagError(_tag, "Module LLM never became ready within {}ms", readiness_timeout_ms);
        return false;
    }

    cleanupStaleTasks();

    if (!setupKws())      { mclog::tagError(_tag, "kws.setup failed"); return false; }
    if (!setupVad())      { mclog::tagError(_tag, "vad.setup failed"); return false; }
    if (!setupAsr())      { mclog::tagError(_tag, "asr.setup failed"); return false; }
    if (!setupLlm())      { mclog::tagError(_tag, "llm.setup failed"); return false; }
    if (!setupMelotts())  { mclog::tagError(_tag, "melotts.setup failed"); return false; }

    _conversation_char_estimate = kSystemPrompt.size();
    setState(State::Idle);
    mclog::tagInfo(_tag, "Startup complete - idle, listening for wake word");
    return true;
}

bool OfflineAgentModule::waitForReady(uint32_t timeout_ms)
{
    // Module LLM boots its own independent Linux system - this can
    // take a genuinely long time relative to CoreS3's own near-instant
    // boot. Poll with a harmless taskinfo call rather than assuming any
    // fixed delay.
    uint32_t waited = 0;
    const uint32_t retry_interval_ms = 500;
    while (waited < timeout_ms) {
        {
            std::lock_guard<std::mutex> lock(_impl->tx_mutex);
            std::string req = build_request("kws", "taskinfo", "");
            uart_write_bytes(_impl->uart_num, req.data(), req.size());
        }
        std::string line = read_line_blocking(_impl->uart_num, _impl->rx_buffer, retry_interval_ms);
        if (!line.empty()) {
            mclog::tagInfo(_tag, "Module LLM responded - ready");
            return true;
        }
        waited += retry_interval_ms;
    }
    return false;
}

// Reads lines until one whose own "work_id" field exactly matches
// expected_work_id arrives, or the deadline passes - discarding
// anything else along the way. Confirmed necessary as a real fix, not
// just caution: without this, cleanupStaleTasks()'s own reads (below)
// were the likely SOURCE of stale messages that went on to poison
// later setup calls in do_setup() - e.g. a delayed exit acknowledgment
// read here, but actually consumed one step too late, left the REAL
// exit ack sitting in the buffer for some later, unrelated read to
// misinterpret as its own response.
static std::string read_matching_line(uart_port_t uart_num, std::string& rx_buffer,
                                       uint32_t timeout_ms, const std::string& expected_work_id)
{
    uint32_t start_ms = esp_timer_get_time() / 1000;
    while (true) {
        uint32_t elapsed_ms = (esp_timer_get_time() / 1000) - start_ms;
        if (elapsed_ms >= timeout_ms) return "";
        std::string resp = read_line_blocking(uart_num, rx_buffer, timeout_ms - elapsed_ms);
        if (resp.empty()) return "";

        ArduinoJson::JsonDocument doc;
        if (ArduinoJson::deserializeJson(doc, resp)) continue;
        std::string candidate_work_id = doc["work_id"] | "";
        if (candidate_work_id != expected_work_id) continue;
        return resp;
    }
}

void OfflineAgentModule::cleanupStaleTasks()
{
    // Learned the hard way during the native pipeline tests: previous
    // sessions (a crash, a power cycle mid-conversation) can leave
    // kws/vad/asr/llm/melotts tasks running, and re-running setup
    // without closing them first hits "task full" (error code -21).
    // "asr" kept alongside "whisper" for this one transition, in case
    // an old sense-voice task is still lingering from before the
    // switch - harmless no-op via taskinfo if nothing's there.
    const char* units[] = {"kws", "vad", "asr", "whisper", "llm", "melotts"};
    for (const char* unit : units) {
        std::string request_line;
        {
            std::lock_guard<std::mutex> lock(_impl->tx_mutex);
            request_line = build_request(unit, "taskinfo", "");
            uart_write_bytes(_impl->uart_num, request_line.data(), request_line.size());
        }
        // taskinfo's own response echoes the unit name (not a numbered
        // work_id) as its "work_id" field - e.g. querying "kws" gets
        // back a response with work_id "kws".
        std::string resp = read_matching_line(_impl->uart_num, _impl->rx_buffer, 5000, unit);
        if (resp.empty()) continue;

        ArduinoJson::JsonDocument doc;
        if (ArduinoJson::deserializeJson(doc, resp)) continue;
        if (!doc["data"].is<ArduinoJson::JsonArray>()) continue;

        for (auto work_id_val : doc["data"].as<ArduinoJson::JsonArray>()) {
            std::string work_id = work_id_val.as<std::string>();
            mclog::tagInfo(_tag, "Closing stale task: {}", work_id);
            std::lock_guard<std::mutex> lock(_impl->tx_mutex);
            std::string exit_req = build_request(work_id, "exit", "");
            uart_write_bytes(_impl->uart_num, exit_req.data(), exit_req.size());
            // exit's own response echoes back the exact work_id we sent
            // it for - validate rather than blindly discarding "the
            // next line", the same fix applied here as everywhere else.
            read_matching_line(_impl->uart_num, _impl->rx_buffer, 5000, work_id);
        }
    }
}

// Shared helper: send a setup request, wait (patiently) for a response,
// check its error code, and return the assigned work_id on success.
// Every setup call in this codebase has empirically taken anywhere
// from a couple seconds to 90+ seconds (see llm.setup investigation),
// so kSetupTimeoutMs is deliberately generous.
static bool do_setup(uart_port_t uart_num,
                     std::string& rx_buffer, std::mutex& tx_mutex,
                     const std::string& work_id, const std::string& object,
                     std::function<void(ArduinoJson::JsonObject)> fill_data,
                     std::string& out_work_id)
{
    std::string req;
    {
        std::lock_guard<std::mutex> lock(tx_mutex);
        ArduinoJson::JsonDocument doc;
        doc["request_id"] = "setup";
        doc["work_id"] = work_id;
        doc["action"] = "setup";
        doc["object"] = object;
        auto data = doc["data"].to<ArduinoJson::JsonObject>();
        fill_data(data);
        std::string body;
        ArduinoJson::serializeJson(doc, body);
        body += "\n";
        req = body;
        uart_write_bytes(uart_num, req.data(), req.size());
    }

    // Validate each response actually belongs to THIS request before
    // accepting it - confirmed directly as a real, serious bug without
    // this check: every setup call reuses the same literal request_id
    // ("setup"), so a stale message still sitting in the buffer (e.g. a
    // delayed exit acknowledgment from cleanupStaleTasks() moments
    // earlier) could get misread as an unrelated unit's setup response.
    // Observed concretely: kws's setup response contained "llm.1003",
    // llm's contained "kws.1004", melotts's contained "llm.1007" - the
    // wake word was then never recognized at all (chime played, but
    // _kws_work_id held the wrong value, so handleLine()'s matching
    // logic never fired), despite kws itself working correctly.
    // Loops past anything that doesn't start with the expected
    // "<unit>." prefix, respecting the overall timeout budget across
    // however many stale lines need skipping.
    std::string expected_prefix = work_id + ".";
    uint32_t start_ms = esp_timer_get_time() / 1000;
    while (true) {
        uint32_t elapsed_ms = (esp_timer_get_time() / 1000) - start_ms;
        if (elapsed_ms >= kSetupTimeoutMs) {
            mclog::tagError(_tag, "{} setup: no matching response within {}ms", work_id, kSetupTimeoutMs);
            return false;
        }
        std::string resp = read_line_blocking(uart_num, rx_buffer, kSetupTimeoutMs - elapsed_ms);
        if (resp.empty()) {
            mclog::tagError(_tag, "{} setup: no response within {}ms", work_id, kSetupTimeoutMs);
            return false;
        }

        ArduinoJson::JsonDocument doc;
        if (ArduinoJson::deserializeJson(doc, resp)) {
            mclog::tagError(_tag, "{} setup: failed to parse a response line, skipping", work_id);
            continue;
        }
        std::string candidate_work_id = doc["work_id"] | "";
        if (candidate_work_id.rfind(expected_prefix, 0) != 0) {
            mclog::tagInfo(_tag, "{} setup: ignoring stale/unrelated response (work_id={})", work_id, candidate_work_id);
            continue;
        }

        int error_code = doc["error"]["code"] | -1;
        if (error_code != 0) {
            mclog::tagError(_tag, "{} setup: error code {}", work_id, error_code);
            return false;
        }
        out_work_id = candidate_work_id;
        mclog::tagInfo(_tag, "{} setup succeeded: {}", work_id, out_work_id);
        return true;
    }
}

bool OfflineAgentModule::setupKws()
{
    return do_setup(_impl->uart_num, _impl->rx_buffer, _impl->tx_mutex,
        "kws", "kws.setup",
        [](ArduinoJson::JsonObject data) {
            data["model"] = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01";
            data["response_format"] = "kws.bool";
            data["input"] = "sys.pcm";
            data["enoutput"] = true;
            // Switched from "HELLO" to "HELLO BECKY" - a short, common
            // word like "HELLO" alone is genuinely prone to false
            // triggers from ambient conversation or audiobook/media
            // playback, since the sound simply occurs more often by
            // coincidence. A longer, more distinctive phrase (using the
            // robot's own name) is standard practice for reducing false
            // accepts - not yet empirically confirmed how well this
            // specific phrase performs with this KWS model, worth
            // watching over real use.
            data["kws"] = "HELLO BECKY";
        },
        _kws_work_id);
}

bool OfflineAgentModule::setupVad()
{
    return do_setup(_impl->uart_num, _impl->rx_buffer, _impl->tx_mutex,
        "vad", "vad.setup",
        [&](ArduinoJson::JsonObject data) {
            data["model"] = "silero-vad";
            // How long a pause ends the question, in seconds (the unit's default is 0.5: "Think carefully ..." and a
            // short breath was taken as the whole question, 2026-12-28). Every answer starts later by the difference.
            data["silero_vad.min_silence_duration"] = OFFLINE_AGENT_END_OF_SPEECH_S;
            data["response_format"] = "vad.bool";
            auto input = data["input"].to<ArduinoJson::JsonArray>();
            input.add("sys.pcm");
            input.add(_kws_work_id);
            data["enoutput"] = true;
        },
        _vad_work_id);
}

bool OfflineAgentModule::setupAsr()
{
    // Switched from sense-voice-small-10s (the "asr" unit) to
    // whisper-tiny (a SEPARATE unit, "whisper" - confirmed via
    // main_whisper.cpp: StackFlow("whisper"), not the same unit with a
    // swappable model despite the Arduino library sharing a struct name
    // for both).
    //
    // Switched tiny -> base after a controlled, side-by-side A/B test
    // (compare_asr_models.py) across sense-voice-small-10s and all
    // three whisper sizes on the same phrases: on simple phrases all
    // four performed equivalently, but on a proper-noun test case
    // ("Ted Lasso"), only whisper-base and whisper-small transcribed
    // it correctly - both sense-voice and whisper-tiny got it wrong
    // ("Ted Blaso" / "Ted Lazo"). Chose base over small since both
    // succeeded on this test but base is meaningfully smaller (259MB
    // vs 567MB) and faster per official benchmarks.
    //
    // response_format uses ".stream" so whisper emits the same
    // {"delta":..., "finish":..., "index":...} shape sense-voice used,
    // matching what handleLine()/handleAsrResult() already parse - the
    // documented default ("asr.utf-8", no stream) instead returns a
    // single plain string, which our existing parsing wouldn't handle.
    // Confirmed working correctly in real use with whisper-tiny; not
    // yet separately re-confirmed with base specifically, though the
    // mechanism (StackFlow's universal "stream" substring check) is
    // model-independent, so this should carry over directly.
    //
    // "language" is required for whisper (not used by sense-voice).
    return do_setup(_impl->uart_num, _impl->rx_buffer, _impl->tx_mutex,
        "whisper", "whisper.setup",
        [&](ArduinoJson::JsonObject data) {
            data["model"] = "whisper-base";
            data["response_format"] = "asr.utf-8.stream";
            auto input = data["input"].to<ArduinoJson::JsonArray>();
            input.add("sys.pcm");
            input.add(_kws_work_id);
            input.add(_vad_work_id);
            data["language"] = "en";
            data["enoutput"] = true;
        },
        _asr_work_id);
}

bool OfflineAgentModule::setupLlm()
{
    // Fields confirmed required by Riker's corrected payload - omitting
    // any of these was the original cause of the "config_body error"
    // we spent so long chasing before realizing it wasn't a crash.
    return do_setup(_impl->uart_num, _impl->rx_buffer, _impl->tx_mutex,
        "llm", "llm.setup",
        [](ArduinoJson::JsonObject data) {
            data["model"] = kLlmModel;
            data["response_format"] = "llm.utf-8.stream";
            data["input"] = "llm.utf-8";
            data["enoutput"] = true;
            data["max_token_len"] = 1023;
            // Sampling. The unit's own log shows it applies request values (top_p 0.9 arrives
            // intact) but ships with enable_temperature / enable_repetition_penalty OFF, so
            // temperature and any penalty were inert and only top-k=10 sampling was active -
            // a plausible cause of the repetition stutter ("smooth, smooth, smooth", "for for")
            // and of the runaway loops. Verify in the journal: the last "load config" block
            // after a setup must show these flags as true. Values are untuned starting points.
            data["enable_temperature"] = true;
            data["temperature"] = 0.6;
            data["enable_repetition_penalty"] = true;
            data["repetition_penalty"] = 1.1;
            data["penalty_window"] = 50;
            data["top_p"] = 0.9;
            data["prompt"] = kSystemPrompt;
        },
        _llm_work_id);
}

bool OfflineAgentModule::setupMelotts()
{
    // Chained directly to the LLM's own work_id ("tts.utf-8.stream"
    // input chained to llm_work_id) - matching M5Stack's own official
    // Voice Assistant reference pattern, rather than us collecting the
    // LLM's full response and sending ONE explicit melotts inference
    // call afterward. Confirmed directly via probe_melotts_chaining.py:
    // on a typical multi-sentence response, speech started ~3.1s after
    // the prompt was sent, while the LLM didn't finish generating the
    // full text until ~54.7s in - a genuine ~51.6s of previously-silent
    // waiting time recovered. StackFlow feeds melotts tokens as the LLM
    // produces them internally, entirely within Module LLM - this
    // requires setupLlm() to have already run (see start()) so
    // _llm_work_id exists.
    //
    // Real trade-off worth being explicit about: since melotts now
    // receives the LLM's raw output directly (never passing through
    // our own code again), we can no longer preprocess the text before
    // synthesis - specifically, the contraction-expansion workaround
    // (fixing MeloTTS mispronouncing contractions) no longer applies at
    // all. Best available mitigation: ask the LLM itself, via the
    // system prompt, to avoid contractions (see setupLlm()) - less
    // reliable than direct text rewriting, but the only lever chaining
    // leaves us.
    //
    // response_format "sys.pcm" + enoutput:false unchanged - still the
    // correct official pattern, still zero audio data crossing the
    // UART link in either direction.
    //
    // KNOWN, TEMPORARY side effect of doing this in isolation (Step 1
    // of 2): our Speaking-state duration estimate (see
    // handleLlmDelta()) is still anchored to when the LLM FINISHES
    // generating, not when speech actually starts (~3s in per the
    // probe) - meaning follow-up-window timing will be measurably off
    // until Step 2 (redesigning the state-transition/estimate logic
    // for chained playback) is done as a separate, dedicated follow-up.
    return do_setup(_impl->uart_num, _impl->rx_buffer, _impl->tx_mutex,
        "melotts", "melotts.setup",
        [this](ArduinoJson::JsonObject data) {
            data["model"] = "melotts-en-us";
            data["response_format"] = "sys.pcm";
            auto input = data["input"].to<ArduinoJson::JsonArray>();
            input.add("tts.utf-8.stream");
            input.add(_llm_work_id);
            data["voice"] = "alloy";
            data["enoutput"] = false;
        },
        _melotts_work_id);
}

// ---------------------------------------------------------------------
// Runtime update loop
// ---------------------------------------------------------------------

void OfflineAgentModule::update()
{
    if (_state == State::Uninitialized) return;

    static uint32_t last_heartbeat = 0;
    uint32_t now = esp_timer_get_time() / 1000;
    if (_wifi_full_power_at_ms != 0 && (int32_t)(now - _wifi_full_power_at_ms) >= 0) {
        _wifi_full_power_at_ms = 0;
        if (_state != State::Idle) WifiFullPowerHold(WifiPowerUser::Conversation);
    }
    bool heartbeat_fired = (now - last_heartbeat > 5000);
    if (heartbeat_fired) {
        last_heartbeat = now;
        mclog::tagInfo(_tag, "heartbeat - state={}, rx_buffer size={}", (int)_state, _impl->rx_buffer.size());
        SystemInfo::PrintHeapStats();
    }

    // Non-blocking: only consume what's already buffered/available.
    // Messages are all small now (no audio data crosses this link),
    // so there's no risk of this loop spending long stretches parsing
    // a single huge line the way melotts's audio chunks used to.
    uint8_t chunk[1024];
    int len = uart_read_bytes(_impl->uart_num, chunk, sizeof(chunk), 0);
    if (len > 0) {
        _impl->rx_buffer.append(reinterpret_cast<char*>(chunk), len);
    }

    // Process every complete line currently buffered WITHOUT erasing
    // after each one - erase() is O(remaining buffer size), so doing it
    // once per line is real, avoidable overhead. Kept as a reasonable
    // micro-optimization, but NOT the fix for the long-response delay
    // problem - confirmed by testing (identical ~120s result after
    // applying this alone). The actual cause is UART bandwidth: every
    // chunk still carries the full (unused) audio payload, and 115200
    // baud is a hard, non-configurable ceiling (see header comment) -
    // see the _turn_started_ms / _estimated_speech_ms logic below,
    // which is the real fix.
    size_t search_start = 0;
    size_t last_processed_end = 0;
    size_t nl;
    while ((nl = _impl->rx_buffer.find('\n', search_start)) != std::string::npos) {
        if (nl > last_processed_end) {
            std::string line = _impl->rx_buffer.substr(last_processed_end, nl - last_processed_end);
            if (!line.empty()) {
                handleLine(line);
            }
        }
        last_processed_end = nl + 1;
        search_start = last_processed_end;
    }
    if (last_processed_end > 0) {
        _impl->rx_buffer.erase(0, last_processed_end);
    }

    // Re-link melotts a few seconds after a runaway answer was cut off (it was unlinked so the
    // looping text would stop being spoken - see handleLlmRunaway()).
    // The radio has stopped (touch, lost stream, error): back to the wake word.
    if (_music_active && _music_ended.load()) {
        _music_active = false;
        _music_ended  = false;
        mclog::tagInfo(_tag, "Radio stopped - back to the wake word");
        endFollowUpWindow();  // vad/asr stay dormant until the next wake word
        if (_music_stop_cb) _music_stop_cb();
        setState(State::Idle);
    }

    // An answer in Becky's own voice has ended (or never arrived).
    if (_own_voice_active && _own_voice_ended.load()) {
        _own_voice_active = false;
        _own_voice_ended  = false;
        // _head_touched as well: a touch in the player's last moments no longer reaches the player.
        const bool head_touched = _head_touched.exchange(false);
        if (head_touched || SpeechPlayerPhase() == SpeechPhase::Stopped) {
            stopByTouch();
        } else if (_own_voice_got_audio.load()) {
            mclog::tagInfo(_tag, "Own-voice answer finished");
            handleMelottsFinished(true);  // same end as MeloTTS: radio if armed, else the follow-up window
        } else {
            mclog::tagError(_tag, "No audio from /speech/stream - the module reads the text instead");
            uint32_t est = estimate_speech_ms(_own_voice_text);
            if (kFinishHelperInstalled || _helper_signal_seen) est += est / 2 + 6000;
            _estimated_speech_ms = est > 90000 ? 90000 : est;
            _llm_finished_ms     = esp_timer_get_time() / 1000;
            sendMelottsInference(_own_voice_text);
        }
        _own_voice_text.clear();
    }

    // A turn spoken with requestSpeak() has ended (state left Speaking): link melotts back to the LLM shortly.
    if (_explicit_speech_turn && _state != State::Speaking) {
        _explicit_speech_turn = false;
        _melotts_relink_due_ms = (esp_timer_get_time() / 1000) + 300;
        if (_melotts_relink_due_ms == 0) _melotts_relink_due_ms = 1;
    }

    // Text handed over by requestSpeak(): start it when idle, drop it if it waited too long.
    {
        std::string to_speak;
        {
            std::lock_guard<std::mutex> lock(_speak_mutex);
            if (!_pending_speak.empty()) {
                const uint32_t waited = (esp_timer_get_time() / 1000) - _pending_speak_ms;
                if (_state == State::Idle) {
                    to_speak = std::move(_pending_speak);
                    _pending_speak.clear();
                } else if (waited > 15000) {
                    mclog::tagError(_tag, "Dropping a queued text: agent was busy (state={}) for {} ms", (int)_state,
                                    waited);
                    _pending_speak.clear();
                }
            }
        }
        if (!to_speak.empty()) speakNow(to_speak);
    }

    // The answer of the external brain (Dell) for the question this turn is waiting on.
    {
        bool have = false, run_local = false;
        uint32_t id = 0;
        std::string speak;
        {
            std::lock_guard<std::mutex> lock(_ext_mutex);
            if (_ext_has_result) {
                have = true;
                id = _ext_result_id;
                speak = std::move(_ext_result_speak);
                run_local = _ext_result_run_local;
                _ext_result_speak.clear();
                _ext_has_result = false;
            }
        }
        const uint32_t ext_now = esp_timer_get_time() / 1000;
#if OFFLINE_AGENT_EXT_CUE_MS > 0
        if (_ext_pending && !_ext_cue_played && _state == State::Processing &&
            ext_now - _ext_started_ms > OFFLINE_AGENT_EXT_CUE_MS) {
            _ext_cue_played = true;
            mclog::tagInfo(_tag, "The Dell is still thinking after {} ms - playing the wait sound", ext_now - _ext_started_ms);
            WaitCuePlay();  // own chime through the codec: the xiaozhi Application audio service does not run in this mode
        }
#endif
        if (have) {
            if (_state == State::Processing && _ext_pending && id == _ext_turn_id) {
                _ext_pending = false;
                mclog::tagInfo(_tag, "External brain answered turn {} after {} ms (run_local={}): {}", id,
                               ext_now - _ext_started_ms, run_local, speak);
                if (speak.empty() && _ext_question.empty()) {
                    // Audio-only turn and the tower heard no words either: like "nothing said".
                    mclog::tagInfo(_tag, "Nobody heard words in turn {} - back to idle", id);
                    setState(State::Idle);
                } else if (speak.empty()) {
                    processWithLocalLlm(_ext_question);
                } else {
                    if (run_local) _local_after_speech = _ext_question;
                    speakNow(speak);
                }
            } else {
                mclog::tagError(_tag, "Dropping a late external answer (turn {}, now turn {}, state {})", id,
                                _ext_turn_id, (int)_state);
            }
        } else if (_ext_pending && _state == State::Processing && ext_now - _ext_started_ms > OFFLINE_AGENT_EXT_TIMEOUT_MS) {
            // Outer safety net (the LLM stall watchdog is off while _ext_pending): the worker gives up within ~21 s
            // (Wi-Fi wait 5 s + a hung tower 2 x 8 s) and delivers its own message, so this should never fire.
            mclog::tagError(_tag, "External brain did not answer within {} ms", (int)OFFLINE_AGENT_EXT_TIMEOUT_MS);
            _ext_pending = false;
            speakNow("I cannot reach the server.");
        }
    }

    if (_melotts_relink_due_ms != 0) {
        uint32_t relink_now = esp_timer_get_time() / 1000;
        if (static_cast<int32_t>(relink_now - _melotts_relink_due_ms) >= 0) {
            sendLinkAction("link", _melotts_work_id, _llm_work_id);
            _melotts_relink_due_ms = 0;
        }
    }

    // LLM stall watchdog: if generation goes silent - no output at all for
    // kLlmStallTimeoutMs - before its finish:true arrives, the stream is dead
    // (e.g. the llm unit crashed or was restarted on Module LLM). Nothing else
    // would ever end such a turn. Normal gaps are tiny (first token ~1.7s with Int4, ~3.6s with p256, then
    // ~0.2s per token); even a runaway generation keeps streaming, so it never
    // trips this - it only catches a genuine stall.
    // Not while a tower turn is pending: it has its own net (OFFLINE_AGENT_EXT_TIMEOUT_MS, 25 s), and this 20 s watchdog
    // used to abandon it first, so the tower's failure message arrived "late" and Becky said nothing (2026-12-19).
    if ((_state == State::Processing || _state == State::Speaking) && !_llm_turn_finished && !_ext_pending) {
        constexpr uint32_t kLlmStallTimeoutMs = 20000;
        uint32_t stall_now = esp_timer_get_time() / 1000;
        if (stall_now - _last_llm_activity_ms > kLlmStallTimeoutMs) {
            handleLlmStall(stall_now - _last_llm_activity_ms);
        }
    }

    // FALLBACK mechanism now, not the sole one: the Option B native
    // helper (melotts_finish_helper.c, running separately on Module
    // LLM) polls the audio unit's real queue_status and injects a
    // genuine finish signal the moment playback is actually complete
    // (handled directly in handleLine()) - that fires first in
    // practice, and _finish_queued (checked in handleMelottsFinished())
    // prevents this estimate from firing again afterward. This estimate
    // still matters as a safety net for whenever the helper isn't
    // running (it's a separate process, not yet wired into boot).
    //
    // Deliberately re-fetching the timestamp here rather than reusing
    // "now" from the top of this function: handleLine() above (via
    // handleLlmDelta) can set _llm_finished_ms to a NEWER timestamp
    // than "now" within this SAME update() call, if generation finished
    // on this exact tick. Reusing the stale "now" would then produce a
    // NEGATIVE elapsed time - which, in unsigned arithmetic, wraps
    // around to a huge value instead (confirmed directly in an earlier
    // version of this logic: observed "elapsed" of 4294967290ms,
    // essentially UINT32_MAX).
    if (_state == State::Speaking && !_finish_queued && _estimated_speech_ms > 0) {
        uint32_t fresh_now = esp_timer_get_time() / 1000;
        // Step 2 of the melotts-chaining redesign: target time is
        // MAX(turn_started + estimate, llm_finished) - NOT simply
        // llm_finished + estimate (the original design, before
        // chaining). Since speech now starts almost immediately and
        // continues THROUGHOUT generation rather than after it, by the
        // time generation finishes speech may already be substantially
        // or entirely complete - confirmed directly via production
        // data: a 57.6s-to-generate response was previously followed by
        // a FURTHER 71.4s wait, even though speech had almost certainly
        // been running continuously for most/all of that 57.6s already.
        // The MAX still protects the other direction too - a response
        // that took unusually long to START generating won't get cut
        // off early, since we never transition before the full text
        // actually exists (_llm_finished_ms).
        // Counted from when the LLM FINISHED, not from turn start: measured from turn
        // start, any generation longer than the timer (a 100s answer vs 90s) made this fire
        // the instant generation ended, opening the follow-up window while Becky was still
        // speaking the last ~20s of her answer (speech lags generation) - confirmed in a
        // real log. This is only the fallback for when the helper isn't running.
        uint32_t target = _llm_finished_ms + _estimated_speech_ms;
        uint32_t elapsed = fresh_now - _llm_finished_ms;
        // kAcousticSettlingMs: brief buffer before re-arming vad/whisper,
        // giving any echo/reverb from Becky's own just-finished speech
        // time to physically decay first. Confirmed real via direct
        // evidence, not speculation: ASR captured "You can't resist
        // you.." immediately after a response containing "You can't
        // resist me, can you?", and separately "That, I had too many
        // problems.." right after a response ending in "It had too
        // many problems." - both clear echoes of her own prior speech,
        // not anything actually said. An earlier test found no cross-
        // talk DURING active speech, but never tested this specific
        // acoustic-tail-end window right as playback ends.
        if (fresh_now >= target + kAcousticSettlingMs) {
            mclog::tagInfo(_tag, "Fallback timer elapsed ({}ms after the LLM finished) - entering follow-up window", elapsed);
            handleMelottsFinished(true);
        }
    }

    // Follow-up window backstop - handleAsrResult() already handles the
    // normal retry-then-give-up path on each empty ASR result. This
    // covers the case where ASR/VAD stop producing ANY events at all
    // (not even empty ones) for some reason. Same stale-"now" pitfall
    // as above applies here too, since startFollowUpWindow() can be
    // called later in this same update() call (via
    // handleMelottsFinished(), reached through the check just above) -
    // re-fetch the timestamp rather than reuse "now".
    if (_state == State::FollowUp) {
        uint32_t fresh_now = esp_timer_get_time() / 1000;
        uint32_t elapsed = fresh_now - _followup_started_ms;
        if (followUpMayClose(elapsed)) {
            mclog::tagInfo(_tag, "Follow-up window timed out ({}ms) - no utterance detected, back to idle", elapsed);
            endFollowUpWindow();
            setState(State::Idle);
        }
    }

    updateTouch();
    updateThinking();
}

// A touch while she listens (green LED). While she speaks in her own voice or plays the radio the player handles it.
void OfflineAgentModule::updateTouch()
{
    if (_state == State::Listening || _state == State::FollowUp) {
        const bool screen = hal_bridge::get_touch_point().num > 0;
        const bool screen_touched = screen && !_screen_was_touched;
        _screen_was_touched = screen;
        if (_head_touched.exchange(false) || screen_touched) stopByTouch();
        return;
    }
    _screen_was_touched = true;
    if (!(_state == State::Speaking && _own_voice_active)) _head_touched = false;
}

// Ends the conversation: LED off, the wake word starts a new one. Also drops what was to follow the current text.
void OfflineAgentModule::stopByTouch()
{
    mclog::tagInfo(_tag, "Stopped by touch (state {}) - back to the wake word", (int)_state);
    _finish_queued = true;
    _local_after_speech.clear();
    RadioPlayerTakeArmed();
    endFollowUpWindow();  // vad/asr stay dormant until the next wake word
    setState(State::Idle);
}

// Derived from the state in every cycle, so whatever ends the wait (answer, error, touch) also ends the thinking face.
void OfflineAgentModule::updateThinking()
{
    const uint32_t now = esp_timer_get_time() / 1000;
    if (_state != State::Processing) {
        _processing_since_ms = 0;
    } else if (_processing_since_ms == 0) {
        _processing_since_ms = now;
    }

    Thinking want = Thinking::Off;
    if (_state == State::Processing) {
        if (now - _processing_since_ms > OFFLINE_AGENT_THINKING_FACE_MS) want = Thinking::On;
    } else if (_state == State::Speaking && _own_voice_active) {
        switch (SpeechPlayerPhase()) {
            case SpeechPhase::NotStarted: want = _thinking; break;  // no sound yet: leave the face as it is
            case SpeechPhase::Thinking: want = Thinking::On; break;
            case SpeechPhase::Quiet: want = Thinking::Quiet; break;
            case SpeechPhase::Answer: break;
            case SpeechPhase::Stopped: break;  // touched: face off at once, closing the stream may take seconds
        }
    }
    if (want == _thinking) return;
    const Thinking before = _thinking;
    _thinking = want;
    mclog::tagInfo(_tag, "Thinking face: {} -> {}", (int)before, (int)want);
    if (_thinking_cb) _thinking_cb(before, want);
}

void OfflineAgentModule::handleLine(const std::string& jsonLine)
{
    ArduinoJson::JsonDocument doc;
    if (ArduinoJson::deserializeJson(doc, jsonLine)) {
        mclog::tagError(_tag, "Failed to parse line: {}", jsonLine);
        return;
    }

    std::string work_id = doc["work_id"] | "";
    if (work_id == _kws_work_id) {
        handleKwsWake(doc["data"] | false);
    } else if (work_id == _vad_work_id) {
        handleVadState(doc["data"] | false);
    } else if (work_id == _asr_work_id) {
        auto data = doc["data"];
        handleAsrResult(data["delta"] | "", data["finish"] | false);
    } else if (work_id == _llm_work_id) {
        auto data = doc["data"];
        handleLlmDelta(data["delta"] | "", data["finish"] | false);
    } else if (work_id == _melotts_work_id) {
        // Real signal from the Option B native helper (melotts_finish_helper.c,
        // running on Module LLM), polling the actual queue_status RPC action
        // and injecting this message the moment playback is genuinely
        // complete - not a timing estimate. melotts itself still sends
        // nothing (enoutput:false unchanged), so this only ever arrives
        // from the helper.
        //
        // Guarded to only act while genuinely in Speaking: the helper
        // fires this on ANY busy->idle transition in the audio unit's
        // queue, which includes the wake-word chime's own playback
        // finishing, not just real speech. Ignoring it outside Speaking
        // means a chime-triggered firing is simply harmless noise here,
        // rather than needing the helper itself to distinguish chime
        // playback from real speech.
        if (_state == State::Speaking && !_finish_queued) {
            auto data = doc["data"];
            if (data["finish"] | false) {
                // Speech sent straight to melotts (Dell answers, ready-made texts) never involves the LLM, so the
                // helper treats a drained audio queue as the end. The same drain also happens when the wake-word
                // chime finishes, and that stale signal can land just after this speech started. Real speech cannot
                // be over before this floor (measured ~0.4 s + 0.06 s per character), so anything earlier is ignored.
                const uint32_t since_start = static_cast<uint32_t>(esp_timer_get_time() / 1000) - _turn_started_ms;
                const uint32_t floor_ms = 400 + static_cast<uint32_t>(_accumulated_llm_text.size()) * 40;
                if (_explicit_speech_turn && since_start < floor_ms) {
                    mclog::tagInfo(_tag, "Ignoring a playback-complete signal {}ms after the speech started (earliest real end {}ms): stale, e.g. the wake-word chime",
                                   since_start, floor_ms);
                } else {
                    mclog::tagInfo(_tag, "Real playback-complete signal received (Option B helper)");
                    _helper_signal_seen = true;
                    handleMelottsFinished(true);
                }
            }
        }
    }
    // Anything else (echoes of our own setup/exit requests handled
    // synchronously elsewhere) is ignored here.
}

void OfflineAgentModule::handleKwsWake(bool detected)
{
    if (!detected) return;
    if (_state != State::Idle) return;  // ignore wake events mid-conversation
    PowerReportStep(power_log::Step::WakeWord);
    mclog::tagInfo(_tag, "Wake word detected");
    _accumulated_asr_text.clear();
    setState(State::Listening);
}

void OfflineAgentModule::handleVadState(bool speechActive)
{
    _vad_active = speechActive;
    _vad_changed_ms = esp_timer_get_time() / 1000;
    MicRecorderVad(speechActive);
    // Temporary diagnostic: testing whether Module LLM's mic picks up
    // Becky's OWN speaker output as speech activity (a classic acoustic
    // self-hearing/echo issue) - if a long response's duration estimate
    // undercounts, she could still genuinely be talking when the
    // follow-up window opens, and her own voice leaking into the mic
    // could keep VAD continuously reporting "active" the whole window,
    // fully explaining why whisper produced zero results (not even an
    // empty one) during a recent 15-second follow-up window after a
    // very long (~370 character) response. Logged specifically during
    // Speaking/FollowUp, where this would actually matter.
    if (_state == State::Speaking || _state == State::FollowUp) {
        mclog::tagInfo(_tag, "VAD state (during {}): {}",
                        (_state == State::Speaking) ? "Speaking" : "FollowUp",
                        speechActive ? "ACTIVE" : "quiet");
    }
}

// Whisper is well known to hallucinate non-speech captions on silence
// or ambient noise - "[Music]", "[Applause]", "[Silence]" and similar,
// a documented characteristic of the model family (trained on large
// amounts of video/caption data), not something sense-voice-small-10s
// ever exhibited in our own testing. Confirmed directly: ASR produced
// "[Music]" during a follow-up window where VAD had just reported
// "quiet" and nothing was actually said or played.
//
// Also confirmed a second, equally common Whisper convention for the
// same kind of hallucination: parenthesized sound-effect descriptions
// like "(laughs)", "(applause)" - caught directly via "(cash
// register)" being sent through to the LLM as if it were real speech,
// since the original bracket-only check didn't catch it. Both
// conventions reliably wrap the ENTIRE result - real speech would
// never naturally transcribe that way - so checking both remains a
// safe, well-defined pattern without risking false positives on
// genuine short utterances.
static bool is_whisper_hallucination(const std::string& text)
{
    size_t start = text.find_first_not_of(" \t");
    if (start == std::string::npos) return false;
    size_t end = text.find_last_not_of(" \t.!?");
    if (end == std::string::npos || end < start) return false;
    bool bracketed = text[start] == '[' && text[end] == ']';
    bool parenthesized = text[start] == '(' && text[end] == ')';
    return bracketed || parenthesized;
}

// Lowercased alphanumeric words of a string (apostrophes dropped, everything else
// acts as a separator) - just enough normalisation to compare speech transcripts.
static std::vector<std::string> split_words(const std::string& s)
{
    std::vector<std::string> words;
    std::string cur;
    for (unsigned char c : s) {
        if (std::isalnum(c)) {
            cur.push_back(static_cast<char>(std::tolower(c)));
        } else if (c == '\'') {
            continue;
        } else if (!cur.empty()) {
            words.push_back(cur);
            cur.clear();
        }
    }
    if (!cur.empty()) words.push_back(cur);
    return words;
}

// True if an ASR transcript is (nearly) a straight quote of the END of Becky's own last
// answer, i.e. the microphone picked up her own speech. Confirmed real, twice: a
// follow-up window opened while her final sentence was still being spoken, and ASR
// returned it word for word ("And the carbon dioxide level is about 500 parts per
// million.") - and once with a single misheard word ("...the GIF status on your
// device..." for "GPS") - and it was then answered as if the user had said it.
// Compares runs of CONSECUTIVE shared words rather than just shared vocabulary, so a
// genuine question that merely reuses a few of her words is not dropped. A longer
// transcript (8+ words) may contain one misheard word inside the run.
static bool looks_like_echo(const std::string& asr_text, const std::string& last_response)
{
    const auto asr = split_words(asr_text);
    // Too short to judge - let short questions through. A 4-word question that sits inside her
    // last answer ("carbon dioxide level please") would otherwise match 3 of 4 words.
    if (asr.size() < 6) return false;
    auto resp = split_words(last_response);
    if (resp.size() > 60) resp.erase(resp.begin(), resp.end() - 60);  // echo = tail of her speech

    // exact = run of identical words ending at (i, j); fuzzy = same, allowing ONE substituted word
    size_t best_exact = 0, best_fuzzy = 0;
    std::vector<size_t> exact_prev(resp.size() + 1, 0), exact_cur(resp.size() + 1, 0);
    std::vector<size_t> fuzzy_prev(resp.size() + 1, 0), fuzzy_cur(resp.size() + 1, 0);
    for (size_t i = 1; i <= asr.size(); ++i) {
        for (size_t j = 1; j <= resp.size(); ++j) {
            if (asr[i - 1] == resp[j - 1]) {
                exact_cur[j] = exact_prev[j - 1] + 1;
                fuzzy_cur[j] = fuzzy_prev[j - 1] + 1;
            } else {
                exact_cur[j] = 0;
                fuzzy_cur[j] = exact_prev[j - 1] + 1;  // spend the one allowed mismatch here
            }
            best_exact = std::max(best_exact, exact_cur[j]);
            best_fuzzy = std::max(best_fuzzy, fuzzy_cur[j]);
        }
        std::swap(exact_prev, exact_cur);
        std::swap(fuzzy_prev, fuzzy_cur);
    }
    if (best_exact * 10 >= asr.size() * 7) return true;           // >= 70% straight quote
    return asr.size() >= 8 && best_fuzzy * 10 >= asr.size() * 8;  // >= 80% with one misheard word
}

// True once an answer has started repeating itself: its last 150 characters already appeared
// earlier in the same answer. Confirmed real: a derailed answer looped one paragraph for
// ~4.7 minutes (1000+ tokens) of speech before hitting the token limit. A healthy answer
// essentially never repeats 150 characters verbatim. Cheap enough to run on every delta.
static bool looks_like_runaway(const std::string& text)
{
    constexpr size_t kTail = 150;
    if (text.size() < 3 * kTail) return false;
    const size_t tail_start = text.size() - kTail;
    const size_t first = text.find(text.substr(tail_start));
    return first != std::string::npos && first < tail_start;
}

// Rough Qwen token count: words + digits (Qwen splits numbers digit by digit) + punctuation, plus a
// 15% margin. Calibrated against real counts read from the unit's journal: " What is my name?." is
// 5 tokens (estimate 7), a 290-character weather prompt is 78 (estimate 80), the old system prompt
// is 42 (estimate 52). Errs high on purpose: the firmware cannot call the unit's tokenizer.
static size_t estimate_tokens(const std::string& s)
{
    size_t words = 0, digits = 0, punct = 0, other = 0;
    bool in_word = false;
    for (unsigned char c : s) {
        if (c >= 0x80) {
            ++other;
            in_word = false;
        } else if (std::isalpha(c)) {
            if (!in_word) {
                ++words;
                in_word = true;
            }
        } else {
            in_word = false;
            if (std::isdigit(c)) {
                ++digits;
            } else if (std::ispunct(c)) {
                ++punct;
            }
        }
    }
    const size_t raw = words + digits + punct + other / 2;
    return (raw * 115 + 99) / 100;
}

// How many estimated tokens the user's words plus anything we attach may take. The whole prompt
// (system block + chat template + user text) must stay within the model's prefill window (kModelPrefillWindow):
// just past it the model derails from the very first token (Int4: 129+ of 128, p256: 257+ of 256; see
// kLlmModel). The limit below leaves 8 tokens of headroom under that cliff, on top of the estimator's margin.
static size_t prompt_user_token_budget()
{
    constexpr size_t kPromptTokenLimit = kModelPrefillWindow - 8;
    static const size_t fixed = estimate_tokens(kSystemPrompt) + 5 /* system header+footer */ +
                                8 /* user header + assistant header */;
    return kPromptTokenLimit > fixed ? kPromptTokenLimit - fixed : 8;
}

// Make base+extra fit the budget: first drop trailing sentences of the attachment (extra), then, if
// the user's own words are still too long, keep only their LAST words (the question usually ends
// an utterance).
static std::string fit_to_budget(std::string base, std::string extra, size_t budget)
{
    while (!extra.empty() && estimate_tokens(base + extra) > budget) {
        const size_t from = extra.size() > 3 ? extra.size() - 3 : 0;
        const size_t cut = extra.rfind(". ", from);
        extra = (cut == std::string::npos) ? std::string() : extra.substr(0, cut + 1);
    }
    if (estimate_tokens(base) > budget) {
        std::vector<std::string> words;
        std::string cur;
        for (char ch : base) {
            if (ch == ' ') {
                if (!cur.empty()) {
                    words.push_back(cur);
                    cur.clear();
                }
            } else {
                cur.push_back(ch);
            }
        }
        if (!cur.empty()) words.push_back(cur);
        std::string kept;
        for (size_t i = words.size(); i-- > 0;) {
            std::string cand = kept.empty() ? words[i] : words[i] + " " + kept;
            if (estimate_tokens(cand) > budget) break;
            kept = cand;
        }
        base = kept;
    }
    return base + extra;
}

void OfflineAgentModule::handleAsrResult(const std::string& text, bool finished)
{
    bool in_followup = (_state == State::FollowUp);
    if (_state != State::Listening && !in_followup) return;
    if (!finished) return;  // ASR resends the complete text on both the
                             // intermediate and final message - only
                             // act on the final one (seen directly in
                             // testing: two identical messages, only
                             // the second has finish=true).
    // Only in the follow-up window: that is where Becky's own speech can leak back in.
    bool is_echo = in_followup && looks_like_echo(text, _accumulated_llm_text);
    bool module_heard_nothing = text.empty() || is_whisper_hallucination(text);
    // Tower's ears (Phase 2 hearing): the module's English Whisper turns Portuguese into "[Music]" or "(crying)". If its
    // VAD heard real speech, the CoreS3's recording still goes to the tower, with no module text.
    bool audio_only = module_heard_nothing && !is_echo && DellBrainEarsEnabled() && MicRecorderHeardSpeech();
    bool nothing_said = (module_heard_nothing && !audio_only) || is_echo;
    if (nothing_said) {
        MicRecorderResetMarks(is_echo);  // the next utterance starts fresh (the recording itself goes on while listening)
        if (is_echo) {
            mclog::tagInfo(_tag, "Ignoring ASR result that repeats Becky's own last answer (echo): {}", text);
        } else if (is_whisper_hallucination(text)) {
            mclog::tagInfo(_tag, "Ignoring likely Whisper hallucination: {}", text);
        }
        // Nothing was said (yet) - ASR's own "nothing heard" timeout is
        // much shorter than a real conversational pause (confirmed via
        // testing: ~2 seconds), so on its own this doesn't mean "give
        // up" - only that ASR itself stopped listening early. While
        // still within the overall follow-up budget, re-arm it and
        // keep waiting; only truly give up (pause + Idle) once that
        // whole budget has elapsed.
        if (in_followup) {
            uint32_t elapsed = (esp_timer_get_time() / 1000) - _followup_started_ms;
            if (elapsed < kFollowUpWindowMs) {
                sendWorkAction(_vad_work_id);
                sendWorkAction(_asr_work_id);
                return;  // stay in FollowUp, keep listening
            }
            // Past the limit but the user is mid-sentence: no re-arm (it would cut the utterance),
            // just keep waiting - the transcript arrives by itself when they stop.
            if (!followUpMayClose(elapsed)) return;
            endFollowUpWindow();
        }
        setState(State::Idle);
        return;
    }
    const std::string question = audio_only ? std::string() : text;
    const int kept_ms = MicRecorderFinish();
    if (audio_only) {
        mclog::tagInfo(_tag, "Module heard \"{}\" but its VAD heard speech - sending {} ms of audio to the tower", text,
                       kept_ms);
    } else {
        mclog::tagInfo(_tag, "ASR result: {} ({} ms of audio kept for the tower)", text, kept_ms);
    }
    setState(State::Processing);
    // Anchor point for the Step 2 duration-estimate redesign (see
    // update()) - the turn begins here, not when generation finishes.
    _turn_started_ms = esp_timer_get_time() / 1000;
    // Fresh per-turn state: no output seen yet, nothing finished. Resetting
    // _estimated_speech_ms matters too - it used to keep the PREVIOUS turn's value,
    // arming the 90s fallback before this turn's generation had even finished.
    _last_llm_activity_ms = _turn_started_ms;
    _llm_turn_finished = false;
    _estimated_speech_ms = 0;
    _runaway_handled = false;
    // External brain first (the Dell server), if one is registered and takes this question.
    if (_external_brain_cb) {
        _ext_turn_id++;
        _ext_question = question;
        if (_external_brain_cb(_ext_turn_id, question)) {
            _ext_pending = true;
            _ext_cue_played = false;
            _ext_started_ms = esp_timer_get_time() / 1000;
            mclog::tagInfo(_tag, "Question handed to the external brain (turn {})", _ext_turn_id);
            return;
        }
        mclog::tagInfo(_tag, "External brain not used for this question - on-module LLM");
    }
    {
        int unused_rate = 0;
        MicRecorderTake(unused_rate);  // the tower is not used for this question: drop the kept recording
    }
    if (question.empty()) {  // audio only and the tower cannot take it: nothing for the module's LLM
        mclog::tagInfo(_tag, "No words for the on-module LLM - back to idle");
        setState(State::Idle);
        return;
    }
    processWithLocalLlm(question);
}

// The part of handleAsrResult() that talks to the on-module LLM. State is already Processing.
void OfflineAgentModule::processWithLocalLlm(const std::string& text)
{
    // Logged/captioned text stays the original spoken words - only
    // what actually goes to the LLM gets augmented, so the on-screen
    // caption and logs still reflect what was really said.
    std::string augmented = _prompt_augment_cb ? _prompt_augment_cb(text) : text;

    // PROMPT LENGTH GUARD - see prompt_user_token_budget(): a prompt over the model's prefill window
    // makes it derail from the first token. The callback keeps its attachments short, this is the
    // safety net: trim the attachment (last sentence first), then the oldest words.
    {
        // The callback may put a short sentence IN FRONT of the spoken words (the remembered name) and
        // sensor sentences after them: prefix + text + extra. The prefix is never trimmed here; the
        // attachment goes first, then the oldest words of the question itself.
        std::string prefix;
        std::string base = text;
        std::string extra;
        const size_t at = text.empty() ? std::string::npos : augmented.find(text);
        if (at != std::string::npos) {
            prefix = augmented.substr(0, at);
            extra = augmented.substr(at + text.size());
        } else {
            base = augmented;
        }
        const size_t budget = prompt_user_token_budget();
        const size_t wanted = estimate_tokens(prefix + base + extra);
        mclog::tagInfo(_tag, "Prompt size: about {} of {} user tokens", wanted, budget);
        if (wanted > budget) {
            const size_t prefix_tokens = estimate_tokens(prefix);
            const size_t body_budget = budget > prefix_tokens + 8 ? budget - prefix_tokens : 8;
            augmented = prefix + fit_to_budget(base, extra, body_budget);
            mclog::tagInfo(_tag, "Prompt too long for the model's {}-token window - trimmed to about {} tokens",
                           (int)kModelPrefillWindow, estimate_tokens(augmented));
        }
    }

    // Proactive context-window management: reset BEFORE we'd overflow
    // the model's real 128-token ceiling, rather than letting its own
    // automatic overflow-recovery handle it silently. Confirmed via
    // main_llm.cpp review: on overflow, SetKVCache() fails, the system
    // resets to just the system prompt, but the ALREADY-COMPUTED
    // tokens_diff (built against the old, longer context) gets applied
    // against the freshly-reset, shorter cache anyway - a real mismatch
    // that plausibly explains the bizarre, completely unrelated
    // math-problem response we saw once the ceiling was exceeded.
    // kResetThresholdChars (~100 tokens at a rough ~4 chars/token
    // estimate) leaves headroom below the real 128-token ceiling for
    // this turn's own question+answer to still fit.
    //
    // EXPERIMENT SWITCH: the 128-token ceiling this logic assumes comes from a docs
    // line ("128-length context window") that sits next to "maximum output 1024 tokens"
    // for the same model, and logs show ~1000-token responses completing with no
    // overflow - so 128 may be the prompt/prefill window, not total conversation
    // memory. Set to false to run WITHOUT proactive resets and watch the per-turn
    // "Conversation size estimate" log to find where (if anywhere) answers degrade.
    constexpr bool kProactiveResetEnabled = false;
    constexpr size_t kResetThresholdChars = 400;
    // _force_reset_next_turn: the previous answer was cut off as a runaway loop, so the model's
    // context holds that garbage - start this turn from a clean one regardless of the switch.
    if ((kProactiveResetEnabled && _conversation_char_estimate + augmented.size() >= kResetThresholdChars) ||
        _force_reset_next_turn) {
        _force_reset_next_turn = false;
        mclog::tagInfo(_tag, "Conversation approaching context limit ({} chars accumulated) - "
                             "resetting with a continuity hint", _conversation_char_estimate);
        // Brief, cheap continuity hint from the prior turn's own
        // response (truncated - injecting the WHOLE thing would defeat
        // the point of resetting at all), chosen over a silent reset
        // specifically for a voice assistant's sake: Becky should sound
        // like she's continuing the conversation, not restarting it.
        //
        // Skipped entirely if the prior response was abnormally long -
        // confirmed as a real, necessary guard via direct observation:
        // a response that ran the full ~261s to max_token_len (1023
        // tokens) turned out to be a rambling, unrelated, repetitive
        // hallucination (an off-topic CSS tutorial, in Chinese, with no
        // connection to the actual question asked). A healthy response
        // never comes close to that ceiling, so hitting it is itself a
        // warning sign. Without this guard, the hint would blindly
        // carry the hallucinated content forward into the next turn,
        // reinforcing it rather than giving the reset a genuine chance
        // to recover - confirmed directly: exactly this happened, with
        // Becky continuing to discuss CSS on the very next exchange.
        constexpr size_t kHintMaxChars = 80;
        constexpr size_t kRunawayResponseChars = 800;
        std::string prompt_prefix;
        if (!_accumulated_llm_text.empty() && _accumulated_llm_text.size() < kRunawayResponseChars) {
            std::string hint = _accumulated_llm_text.substr(0, kHintMaxChars);
            if (_accumulated_llm_text.size() > kHintMaxChars) hint += "...";
            prompt_prefix = "Earlier we were discussing: " + hint + ". ";  // plain text, no brackets
        } else {
            mclog::tagInfo(_tag, "Prior response abnormally long ({} chars) - likely a runaway "
                                 "generation, skipping continuity hint", _accumulated_llm_text.size());
        }
        // Strip sensor/GPS bracket augmentation specifically for this
        // post-reset turn - confirmed as the real, consistent pattern
        // across every runaway failure seen so far: each one coincided
        // with a bracketed sensor/GPS reading landing as the very first
        // thing the model saw right after a reset, while the one reset
        // WITHOUT a bracket (a plain "How are you?") came back
        // completely normal. The live reading is deferred to whatever
        // natural follow-up comes next, once the context is already
        // warmed up with a real exchange - a less complete first
        // answer traded for avoiding a repeat of the catastrophic
        // runaway failures (270+ second responses of unrelated code,
        // random digits, or repetitive loops).
        std::string post_reset_text = augmented;
        if (augmented != text && !_sensor_data_just_deferred) {
            // Don't defer twice in a row - confirmed as a real, new
            // problem: our reset threshold (400 chars) is close enough
            // to the post-reset baseline (~160) that a short exchange
            // plus the next sensor question can cross it again
            // immediately, meaning the real reading would never
            // actually get through if the user simply asks again -
            // effectively refusing the question forever rather than
            // just once.
            mclog::tagInfo(_tag, "Deferring sensor/GPS data past this reset - answering "
                                 "the plain question only this turn");
            post_reset_text = text;
            _sensor_data_just_deferred = true;
        } else {
            _sensor_data_just_deferred = false;
        }
        _pending_prompt_after_reset = prompt_prefix + post_reset_text;
        _accumulated_llm_text.clear();
        _reset_pending = true;
        // melotts is chained directly to the LLM's own output stream
        // (see setupMelotts()) - it would otherwise hear and SPEAK the
        // reset's own "Context has been reset." reply, an awkward,
        // out-of-character moment right before the natural,
        // hint-continued answer. Unlinking first (re-linked once the
        // reset confirmation arrives - see handleLlmDelta()) prevents
        // it from ever being heard at all.
        sendLinkAction("unlink", _melotts_work_id, _llm_work_id);
        sendLlmInference("reset");
        return;
    }

    _accumulated_llm_text.clear();
    _conversation_char_estimate += augmented.size();
    _sensor_data_just_deferred = false;
    sendLlmInference(augmented);
}

void OfflineAgentModule::handleLlmDelta(const std::string& textDelta, bool finished)
{
    // Speaking must be accepted here too: the state flips to Speaking on the FIRST
    // token (see below, so the mouth/caption start with the audio), and every later
    // delta - including the final finish:true one - still has to be processed.
    // The previous guard (Processing only) silently dropped all of them: the caption
    // froze on the first words, "LLM response" was never logged, the character
    // estimate never grew, and the 90s fallback watchdog was never armed - so a turn
    // only ended if the Module LLM helper's playback-complete signal happened to arrive.
    if (_state != State::Processing && _state != State::Speaking) return;
    if (_runaway_handled) return;  // this turn's answer was cut off; ignore whatever is still in flight
    _last_llm_activity_ms = esp_timer_get_time() / 1000;

    if (_reset_pending) {
        // Silently accumulate and discard the "Context has been
        // reset." confirmation - never spoken (melotts is unlinked -
        // see handleAsrResult()), never treated as a real answer. Once
        // it completes, re-link melotts, re-anchor timing for the REAL
        // turn about to start, and send the held, hint-augmented
        // prompt.
        if (!finished) return;
        _reset_pending = false;
        mclog::tagInfo(_tag, "Context reset confirmed - re-linking melotts and sending held prompt");
        sendLinkAction("link", _melotts_work_id, _llm_work_id);
        // Deliberate pause before sending the real prompt - testing
        // directly whether sending it too quickly races against the
        // model's own internal state (KV-cache/prefill) not yet being
        // fully settled by the time "Context has been reset." is sent
        // back to us. Confirmed as a real, consistent pattern via
        // direct observation across multiple fresh-boot tests: every
        // single runaway/garbled response seen so far (an unrelated
        // coding problem, a car-speed math problem, repeated hundreds
        // of digits) happened immediately after a reset, regardless of
        // the actual question's own content - strongly suggesting the
        // timing of the reset itself, not what's asked afterward, is
        // the real trigger.
        vTaskDelay(pdMS_TO_TICKS(300));
        _conversation_char_estimate = kSystemPrompt.size();
        _turn_started_ms = esp_timer_get_time() / 1000;
        std::string prompt = _pending_prompt_after_reset;
        _pending_prompt_after_reset.clear();
        sendLlmInference(prompt);
        return;
    }

    // Diagnostic: measure exactly when the LLM's FIRST token arrives,
    // relative to when this turn began (_turn_started_ms, set in
    // handleAsrResult() right before sending the prompt). Isolates how
    // much of the observed ~3s startup delay is the LLM's own
    // prefill/first-token cost specifically, versus ASR tail latency
    // (before the prompt was even sent) or melotts's own startup
    // (after this point) - not logged before, since we only ever
    // tracked the COMPLETE response's timing, never the first token.
    // Speaking state (mouth animation, LED) and the caption both now
    // start on the FIRST token, not the last - confirmed as a real,
    // noticeable UX gap otherwise: melotts is chained directly to the
    // LLM's own output (see setupMelotts()) and starts speaking almost
    // immediately, but the mouth/caption previously only appeared once
    // the ENTIRE response had finished generating (which, for a long
    // response, could be 30-90+ seconds AFTER audio had already been
    // playing) - Becky would be audibly talking with a static, closed
    // mouth and no caption for however long generation took.
    bool is_first_token = _accumulated_llm_text.empty() && !textDelta.empty();
    if (is_first_token) {
        uint32_t first_token_ms = (esp_timer_get_time() / 1000) - _turn_started_ms;
        mclog::tagInfo(_tag, "LLM first token received ({}ms after turn start)", first_token_ms);
        _finish_queued = false;  // reset before this turn's melotts finish signal arrives
        setState(State::Speaking);
    }

    const size_t prev_size = _accumulated_llm_text.size();
    _accumulated_llm_text += textDelta;

    // End-of-text marker. The unit only stops on <|im_end|> (its log says eos_id 151645), but the
    // model sometimes ends with Qwen's other terminator <|endoftext|> (151643) - and the unit then
    // keeps going, writing a brand-new unrelated "document". Seen in two derailed answers: one
    // ended its code explanation and went on with "A car is traveling at 18 mph...", another went
    // from a weather question into "Human Heart: Function and Structure" and ran 279 s. Cut the
    // answer right here. The search starts a little before the new text because the marker can
    // arrive split across two chunks.
    {
        constexpr size_t kMarkerLen = 13;  // strlen("<|endoftext|>")
        const size_t from = prev_size >= kMarkerLen - 1 ? prev_size - (kMarkerLen - 1) : 0;
        const size_t eot = _accumulated_llm_text.find("<|endoftext|>", from);
        if (eot != std::string::npos) {
            if (!finished) {
                handleLlmEndOfText(eot);
                return;
            }
            _accumulated_llm_text.resize(eot);  // the answer is ending anyway: just drop the marker
        }
    }

    // Caption updates progressively, live, on every delta - not just
    // once at the end with the complete text - so it visibly tracks
    // along with what's actually being spoken as it streams in.
    if (_speech_text_cb) {
        _speech_text_cb(_accumulated_llm_text);
    }

    if (!finished && looks_like_runaway(_accumulated_llm_text)) {
        handleLlmRunaway();
        return;
    }

    if (!finished) return;

    mclog::tagInfo(_tag, "LLM response: {}", _accumulated_llm_text);
    _conversation_char_estimate += _accumulated_llm_text.size();
    _llm_turn_finished = true;
    mclog::tagInfo(_tag, "Conversation size estimate: {} chars (~{} tokens at ~4 chars/token)",
                   _conversation_char_estimate, _conversation_char_estimate / 4);

    // Now a plain watchdog, not an estimate: the Option B helper
    // (melotts_finish_helper, running natively on Module LLM) provides
    // a REAL completion signal as the primary mechanism (see
    // handleLine()'s handling of _melotts_work_id messages). This
    // timer's only remaining job is recovering from the rare case
    // where the helper isn't running at all - without it, Becky would
    // get stuck in Speaking forever, since nothing else would ever
    // trigger the transition.
    //
    // A flat, generous duration is simpler and more honest than a
    // tuned estimate now that accuracy isn't this timer's job -
    // confirmed directly that trying to keep it "accurate enough to
    // compete" caused real problems: with both mechanisms running,
    // whichever fired first won (via _finish_queued), and a tuned
    // estimate occasionally won that race and cut off a genuine,
    // still-in-progress sentence (real echo: "...released between 1977
    // to 2019." followed by ASR picking up "Chiki. They were released
    // between 1977 to 2019.." - her own tail end). 90s comfortably
    // exceeds the longest response duration seen so far (~88s).
    constexpr uint32_t kWatchdogTimeoutMs = 90000;
    _llm_finished_ms = esp_timer_get_time() / 1000;
    _estimated_speech_ms = kWatchdogTimeoutMs;
}

void OfflineAgentModule::handleLlmStall(uint32_t silent_ms)
{
    mclog::tagError(_tag, "LLM stalled: no output for {}ms (state={}, {} chars received, reset_pending={}) - "
                          "abandoning this turn. Check llm-llm / llm-melotts on Module LLM.",
                    silent_ms, (int)_state, _accumulated_llm_text.size(), _reset_pending);
    if (_reset_pending) {
        // melotts is still unlinked from the LLM for the context reset - restore the
        // link, or every later turn would be silent.
        sendLinkAction("link", _melotts_work_id, _llm_work_id);
        _reset_pending = false;
        _pending_prompt_after_reset.clear();
    }
    _llm_turn_finished = true;
    _finish_queued = true;  // a late helper/watchdog signal must not act on this abandoned turn
    _ext_pending = false;
    _local_after_speech.clear();
    _conversation_char_estimate += _accumulated_llm_text.size();
    _sensor_data_just_deferred = false;
    setState(State::Idle);
}

void OfflineAgentModule::handleLlmEndOfText(size_t marker_pos)
{
    _runaway_handled = true;  // ignore the rest of this turn's stream
    uint32_t now = esp_timer_get_time() / 1000;
    _accumulated_llm_text.resize(marker_pos);  // keep only what came before the marker
    mclog::tagInfo(_tag, "End-of-text marker after {} chars: the model finished its answer but the unit "
                         "would have kept generating - stopping it",
                   marker_pos);
    mclog::tagInfo(_tag, "LLM response: {}", _accumulated_llm_text);
    if (_speech_text_cb) {
        _speech_text_cb(_accumulated_llm_text);  // caption shows the real answer only
    }
    sendPauseAction(_llm_work_id);  // Stop() on the generator (main_llm.cpp: task_pause)
    // Unlink melotts so the unrelated text that follows the marker is never spoken; re-linked
    // from update() a few seconds later.
    sendLinkAction("unlink", _melotts_work_id, _llm_work_id);
    _melotts_relink_due_ms = now + 3000;
    _llm_turn_finished = true;
    _conversation_char_estimate += _accumulated_llm_text.size();
    // The unit sends finish:true after a pause (seen in the helper log), so the helper reports
    // real completion; arm the fallback anyway, from now.
    _llm_finished_ms = now;
    _estimated_speech_ms = 90000;
}

void OfflineAgentModule::handleLlmRunaway()
{
    _runaway_handled = true;
    uint32_t now = esp_timer_get_time() / 1000;
    mclog::tagError(_tag, "Runaway answer: it is repeating itself after {} chars - stopping the LLM "
                          "and silencing speech",
                    _accumulated_llm_text.size());
    // "pause" calls Stop() on the generator (main_llm.cpp: task_pause). The unit has no resume
    // action, so it is expected to accept the next inference normally - UNVERIFIED on hardware.
    sendPauseAction(_llm_work_id);
    // Unlink melotts so no further looping text reaches TTS; audio already queued still plays.
    sendLinkAction("unlink", _melotts_work_id, _llm_work_id);
    _melotts_relink_due_ms = now + 3000;
    _llm_turn_finished = true;
    _conversation_char_estimate += _accumulated_llm_text.size();
    _accumulated_llm_text.clear();   // the next turn must not build a "hint" from garbage
    // Deliberately NO forced context reset here (an earlier version asked for one): the unit appears
    // to treat every turn independently (no overflow in a ~3,200-token session, no recall of a name
    // given one turn earlier), and in that mode "reset" is just another user message that the model
    // would answer - a wasted generation that delays the real next turn.
    // No finish:true is guaranteed to follow a stopped generation, so arm the fallback by hand:
    // follow-up opens once the already-queued speech has had time to play out (or sooner, if the
    // helper reports completion).
    _llm_finished_ms = now;
    _estimated_speech_ms = 25000;
}

void OfflineAgentModule::handleMelottsFinished(bool finished)
{
    if (_state != State::Speaking) return;
    if (!finished) return;

    // Guard against a duplicate finish signal - melotts, like asr,
    // appears to send its final "finished:true" message twice
    // (confirmed in earlier testing: "Speech playback complete"
    // appearing twice, 2ms apart, before this guard was added).
    if (_finish_queued) return;
    _finish_queued = true;

    if (!_local_after_speech.empty()) {
        // The announcement "using the internal module LLM now" is over: answer the question that was asked.
        std::string question = std::move(_local_after_speech);
        _local_after_speech.clear();
        mclog::tagInfo(_tag, "Announcement finished - answering the question with the on-module LLM: {}", question);
        startLocalTurn(question);
        return;
    }
    if (RadioPlayerTakeArmed()) {
        // The Dell asked for the radio and the announcement is over: play it on the CoreS3 speaker. The agent stays in
        // State::Speaking (wake words and recognition results are ignored there) until a touch ends the music.
        mclog::tagInfo(_tag, "Announcement finished - starting the radio (touch the screen or the head to stop)");
        _music_ended = false;
        if (RadioPlayerStart([this]() { _music_ended = true; })) {
            _music_active = true;
            if (_music_start_cb) _music_start_cb();
            return;
        }
        mclog::tagError(_tag, "Could not start the radio - back to listening");
    }
    mclog::tagInfo(_tag, "Speech playback complete (on Module LLM's own speaker) - entering follow-up window");
    setState(State::FollowUp);
    startFollowUpWindow();
}