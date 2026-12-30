#include "hal.h"
#include "board/hal_bridge.h"
#include <assets/lang_config.h>
#include <stackchan/stackchan.h>
#include <stackchan/modifiers/dance.h>
#include <mooncake_log.h>
#include <fmt/format.h>
#include <algorithm>
#include <cctype>
#include <cmath>
#include <ctime>
#include <string>
#include <vector>
#include <apps/common/common.h>
#include <assets/assets.h>
#include <settings.h>
#include "board/place_lookup.h"
#include "board/dell_brain.h"
#include "board/radio_player.h"
#include "board/power_report.h"

static const std::string_view _tag = "HAL-OfflineAgent";

// ---- name memory ----
// The model has no memory between turns, so the firmware keeps the user's name and attaches
// "My name is <name>." (about 6 estimated tokens) in front of a question ABOUT the name ("what is my
// name", "who am I"...), not of every question: attached to all of them it made her greet the user
// ("Hello Augusto!") in nearly every answer. The name is
// saved in flash (NVS namespace "becky", key "user_name") so it survives a reboot; it is forgotten
// on "forget my name".
// Wording and position were measured (probe_name_memory.py --wordings, 8 trials each) on "What is my
// name?": "My name is X." before the question answered it 8 of 8 times; "The user is X." after the
// question (the first version) only 2 of 8 - the rest were greetings ("Hello, Augusto! How can I
// assist you today?"); "The user's name is X." scored 0 of 8 either way. Written as the user's own
// words the model answers "Your name is X.". The module trims sensor sentences before it touches
// this prefix (see handleAsrResult()).
static std::string g_user_name;
static bool g_user_name_loaded = false;

static constexpr const char* kNameNvsNamespace = "becky";
static constexpr const char* kNameNvsKey = "user_name";

static void load_user_name_once()
{
    if (g_user_name_loaded) return;
    g_user_name_loaded = true;
    Settings settings(kNameNvsNamespace, false);  // read-only: no namespace yet simply gives ""
    g_user_name = settings.GetString(kNameNvsKey, "");
    if (!g_user_name.empty()) {
        mclog::tagInfo(_tag, "Restored the user's name from flash: {}", g_user_name);
    }
}

// An empty name is stored as "" rather than erased: Settings::EraseKey() does not mark the handle
// dirty, so the erase would never be committed.
static void save_user_name(const std::string& name)
{
    Settings settings(kNameNvsNamespace, true);
    settings.SetString(kNameNvsKey, name);
}

// Looks for "my name is X" / "call me X" and returns X as a single capitalised word, or "".
// Deliberately NOT "I am X" / "I'm X": that matches "I'm hungry" and would store "Hungry".
static std::string extract_spoken_name(const std::string& text)
{
    std::string lower = text;
    std::transform(lower.begin(), lower.end(), lower.begin(), ::tolower);
    static const char* const kMarkers[] = {"my name is ", "my name's ", "call me "};
    for (const char* marker : kMarkers) {
        size_t at = lower.find(marker);
        if (at == std::string::npos) continue;
        size_t i = at + std::string(marker).size();
        std::string word;
        while (i < text.size() && std::isalpha(static_cast<unsigned char>(text[i]))) {
            word.push_back(text[i++]);
        }
        if (word.size() < 2 || word.size() > 20) continue;
        // A name with an accent or other non-ASCII letter would be cut short ("Zoë" -> "Zo"): skip it.
        if (i < text.size() && static_cast<unsigned char>(text[i]) >= 0x80) continue;
        std::string w = word;
        std::transform(w.begin(), w.end(), w.begin(), ::tolower);
        // Words that follow the marker without being a name ("call me back", "my name is not ...").
        static const char* const kNotNames[] = {"a",   "an",   "the",  "not",   "back", "later", "when",
                                                "if",  "again", "now", "please", "maybe", "also"};
        bool rejected = false;
        for (const char* bad : kNotNames) {
            if (w == bad) rejected = true;
        }
        if (rejected) continue;
        word[0] = static_cast<char>(std::toupper(static_cast<unsigned char>(word[0])));
        for (size_t k = 1; k < word.size(); ++k) {
            word[k] = static_cast<char>(std::tolower(static_cast<unsigned char>(word[k])));
        }
        return word;
    }
    return "";
}

void Hal::registerOfflineAgentCallbacks(OfflineAgentModule* agent)
{
    agent->onStateChange([](OfflineAgentModule::State oldState, OfflineAgentModule::State newState) {
        using State = OfflineAgentModule::State;
        if (newState == State::Listening || newState == State::FollowUp) {
            hal_bridge::set_display_status(Lang::Strings::LISTENING);
        } else if (newState == State::Processing) {
            // Blue (matches SPEAKING's color) but deliberately NOT via
            // SetStatus(SPEAKING) - that also starts mouth movement,
            // which shouldn't animate yet since no audio is playing
            // during Processing. Direct LED-only call instead.
            GetHAL().setRgbColor(0, 0, 0, 50);
            GetHAL().refreshRgb();
        } else if (newState == State::Speaking) {
            hal_bridge::set_display_status(Lang::Strings::SPEAKING);
        } else if (newState == State::Idle) {
            if (oldState == State::Speaking) {
                hal_bridge::set_display_status(Lang::Strings::LISTENING);  // stopped while talking: closes the mouth
            }
            GetHAL().setRgbColor(0, 0, 0, 0);
            GetHAL().refreshRgb();
            hal_bridge::restore_idle_motion();
            hal_bridge::clear_chat_messages();
        }
        // set_display_status() above ends in StackChanAvatarDisplay::SetStatus(), which sets the
        // "xiaozhi idle" flag to false for every status except STANDBY - and the avatar update task
        // (_stackchan_update_task in hal.cpp) waits an extra 100 ms per cycle while that flag is false.
        // Becky never reports STANDBY, so after the first wake word the idle movement ran at ~8 updates
        // per second instead of ~50 and looked choppy next to the AI Assistant. The offline app has no
        // network/audio load on this CPU that the throttle was meant to protect, so keep it off.
        hal_bridge::set_xiaozhi_idle(true);
    });

    agent->onSpeechText([](const std::string& text) {
        hal_bridge::set_chat_message("assistant", text.c_str());
    });

    GetHAL().onHeadPetGesture.connect([agent](HeadPetGesture gesture) {
        if (gesture == HeadPetGesture::Press) agent->notifyHeadTouch();
    });

    // Thinking: eyes and head look up, question marks above her head (stackchan/modifiers/thinking.h).
    static int s_thinking_modifier_id = -1;
    agent->onThinking([agent](OfflineAgentModule::Thinking before, OfflineAgentModule::Thinking now) {
        using Thinking = OfflineAgentModule::Thinking;
        const bool speaking = agent->getState() == OfflineAgentModule::State::Speaking;
        if (now == Thinking::Quiet) {
            hal_bridge::set_display_status(Lang::Strings::LISTENING);  // only to close the mouth, as for the radio
            hal_bridge::set_xiaozhi_idle(true);                        // see onStateChange above
            GetHAL().setRgbColor(0, 0, 0, 50);                         // blue, as in Processing
            GetHAL().refreshRgb();
        } else if (before == Thinking::Quiet && speaking && SpeechPlayerPhase() != SpeechPhase::Stopped) {
            hal_bridge::set_display_status(Lang::Strings::SPEAKING);  // the mouth moves again
            hal_bridge::set_xiaozhi_idle(true);
            hal_bridge::clear_chat_messages();  // the caption still says "Let me think about that."
        }

        LvglLockGuard lock;
        auto& sc = GetStackChan();
        if (now != Thinking::Off && s_thinking_modifier_id < 0) {
            s_thinking_modifier_id = sc.addModifier(std::make_unique<stackchan::ThinkingModifier>());
        } else if (now == Thinking::Off && s_thinking_modifier_id >= 0) {
            if (auto* m = static_cast<stackchan::ThinkingModifier*>(sc.getModifier(s_thinking_modifier_id))) {
                m->restore(sc);
            }
            sc.removeModifier(s_thinking_modifier_id);
            s_thinking_modifier_id = -1;
        }
    });

    // Radio: while the music plays the agent stays in "Speaking". Replace the plain talking mouth by a singing
    // animation (head sway, happy eyes, rhythmic mouth), and end it when the music stops.
    static int s_singing_modifier_id = -1;
    static stackchan::avatar::Emotion s_prev_emotion = stackchan::avatar::Emotion::Neutral;
    agent->onMusicStart([]() {
        // LISTENING removes the speaking modifier and keeps the idle motion off; its green LED is replaced below.
        hal_bridge::set_display_status(Lang::Strings::LISTENING);
        // set_display_status() turns on the slow avatar updates (see onStateChange above): the head would hardly sway.
        hal_bridge::set_xiaozhi_idle(true);
        GetHAL().setRgbColor(0, 40, 0, 50);  // purple, like the dance app
        GetHAL().refreshRgb();
        LvglLockGuard lock;
        auto& sc = GetStackChan();
        if (sc.hasAvatar()) {
            s_prev_emotion = sc.avatar().getEmotion();
            sc.avatar().setEmotion(stackchan::avatar::Emotion::Happy);  // the avatar's real happy eyes
        }
        if (s_singing_modifier_id >= 0) sc.removeModifier(s_singing_modifier_id);
        s_singing_modifier_id =
            sc.addModifier(std::make_unique<stackchan::DanceModifier>(stackchan::DanceModifier::Singing, true));
    });
    agent->onMusicStop([]() {
        {
            LvglLockGuard lock;
            if (s_singing_modifier_id >= 0) {
                GetStackChan().removeModifier(s_singing_modifier_id);
                s_singing_modifier_id = -1;
            }
            if (GetStackChan().hasAvatar()) GetStackChan().avatar().setEmotion(s_prev_emotion);
        }
        // STANDBY: mouth closed, calm idle motion again; then the agent goes Idle.
        hal_bridge::set_display_status(Lang::Strings::STANDBY);
    });

    agent->onBeforeLlmInference([](const std::string& asr_text) -> std::string {
        std::string lower = asr_text;
        std::transform(lower.begin(), lower.end(), lower.begin(), ::tolower);

        std::string augmented = asr_text;

        // ---- name memory (see extract_spoken_name) ----
        std::string name_prefix;  // goes in FRONT of the question, see the comment above g_user_name
        load_user_name_once();
        if (lower.find("forget my name") != std::string::npos) {
            if (!g_user_name.empty()) {
                g_user_name.clear();
                save_user_name(g_user_name);
                mclog::tagInfo(_tag, "Forgot the user's name");
            }
        } else {
            std::string spoken = extract_spoken_name(asr_text);
            if (!spoken.empty() && spoken != g_user_name) {
                g_user_name = spoken;
                save_user_name(g_user_name);  // only when it changed: spares the flash
                mclog::tagInfo(_tag, "Remembering the user's name: {}", g_user_name);
            }
        }
        // Not when the user is introducing themselves right now: the question already says it.
        const bool introducing = !extract_spoken_name(asr_text).empty();
        // And only when the question is about the name itself (see the comment above g_user_name).
        bool asks_name = false;
        for (const char* phrase : {"my name", "who am i", "who i am", "know me", "remember me", "call me",
                                   "what am i called"}) {
            if (lower.find(phrase) != std::string::npos) {
                asks_name = true;
                break;
            }
        }
        if (!g_user_name.empty() && !introducing && asks_name) {
            // The ASR text normally starts with a space already: add one only if it does not, so the
            // prompt keeps the single-space shape the probe measured.
            name_prefix = "My name is " + g_user_name + ".";
            if (asr_text.empty() || asr_text[0] != ' ') name_prefix += " ";
        }

        // PROMPT LENGTH IS THE CRITICAL CONSTRAINT. The model's prefill window is 128 tokens, system
        // prompt included, and a longer prompt makes it derail from the very first token (measured:
        // 40 of 40 derailments at 131-133 tokens, 0 of 10 at 127). Qwen also spends one token per
        // digit, so a reading is expensive. Therefore: attach ONLY what was asked about, in short
        // plain sentences (no square brackets, no units glued to numbers). The module trims anything
        // that still does not fit.
        auto contains_any = [&lower](std::initializer_list<const char*> words) {
            for (const char* w : words) {
                if (lower.find(w) != std::string::npos) return true;
            }
            return false;
        };

        // ---- position (latitude/longitude; altitude and speed only if asked) ----
        // "position"/"coordinates" were once missing here and the model invented an address;
        // a bare "where" matched unrelated speech ("...in space where Saturn formed").
        bool wants_location = contains_any({"where am", "where are", "where is", "location", "gps", "position",
                                            "coordinate", "latitude", "longitude", "altitude", "elevation",
                                            "how high", "located"});
        // "Are we near <town>?": the speech recognizer garbles town names ("Fritgris's door"), so the
        // question words around the name have to trigger the reading, or the model guesses (2026-10-09 test).
        // "what/which town" and friends are asked when the user does not know the place at all.
        wants_location = wants_location ||
                         contains_any({"are we near", "are we close", "are we in ", "are we at ", "what town",
                                       "which town", "what city", "which city", "what country", "which country"});
        // "height" counts too ("how high we are" was once heard as "tell me or height"), except when it is
        // about Becky herself.
        bool wants_altitude = contains_any({"altitude", "how high", "elevation", "above sea", "sea level", "height"}) &&
                              !contains_any({"your height", "how tall"});
        wants_location = wants_location || wants_altitude;
        bool wants_speed = contains_any({"speed", "how fast", "moving"});
        // Only these bring the numbers; "where are we?" gets the town name alone (when places.bin is loaded).
        bool wants_coords = contains_any({"coordinate", "latitude", "longitude", "gps"});

        // ---- environment (only the readings that were asked for) ----
        bool wants_weather = contains_any({"weather", "conditions"});
        // "is it too hot?" used to get no reading at all and the model answered without data.
        bool wants_temp = wants_weather || contains_any({"temperature", "how hot", "how cold", "how warm", "too hot",
                                                          "too cold", "is it hot", "is it cold", "is it warm"});
        bool wants_humidity = wants_weather || contains_any({"humidity", "humid"});
        bool wants_pressure = wants_weather || contains_any({"pressure"});
        bool wants_air = contains_any({"air quality", "how is the air", "carbon dioxide", "co2", "breathe"});
        bool wants_environment = wants_temp || wants_humidity || wants_pressure || wants_air;

        if (wants_location && GetHAL().getGps()) {
            auto fix = GetHAL().getGps()->getLastFix();
            if (fix.valid) {
                // Offline town lookup (places.bin, loaded from the SD card at boot). If the card or file
                // was missing, Loaded() is false and Becky falls back to the coordinates.
                bool have_town = false;
                PlaceResult place;
                if (PlaceLookup::Loaded() && PlaceLookup::Nearest(fix.latitude, fix.longitude, place)) {
                    have_town = true;
                }
                // With a town, the coordinates are only attached when the user asked for them ("what are our
                // coordinates?"): the town sounds more natural and saves about 35 tokens.
                const bool give_coords = wants_coords || !have_town;

                if (give_coords) {
                    // Spelled-out words: the dense "latitude 51.585000, longitude 7.062000, altitude
                    // 201.4m" form was ignored by the model even though it was attached. 4 decimals
                    // (~11 m) is plenty for speech.
                    const double abs_lat   = std::fabs(fix.latitude);
                    const double abs_lon   = std::fabs(fix.longitude);
                    const char* lat_suffix = fix.latitude >= 0 ? "north" : "south";
                    const char* lon_suffix = fix.longitude >= 0 ? "east" : "west";
                    augmented += fmt::format(
                        " Current position: latitude is {:.4f} degrees {}, longitude is {:.4f} degrees {}.",
                        abs_lat, lat_suffix, abs_lon, lon_suffix);
                }
                if (have_town) {
                    if (place.distance_km <= 30.0f) {
                        augmented += fmt::format(" We are near {}, {}.", place.name, place.country);
                    } else {
                        augmented += fmt::format(" The nearest town is {}, {}.", place.name, place.country);
                    }
                }
                if (wants_speed) {
                    augmented += fmt::format(" Our speed is {:.1f} kilometers per hour.", fix.speedKmh);
                }
                if (wants_altitude) {
                    // A separate sentence that says what "height" means here: "how high we are" was once
                    // answered as if it were about Becky's own height.
                    augmented += fmt::format(" Our altitude, our height above sea level, is {:.0f} meters.",
                                             fix.altitudeM);
                }
                // Probe_location_wording: without an instruction the model skipped the coordinates in 5 of 25
                // answers; with it, 0 of 25. Not for altitude or speed questions (they answer themselves).
                if (wants_coords) {
                    augmented += have_town ? " Tell the user only the town and these coordinates. Do not add other details."
                                           : " Tell the user these coordinates.";
                } else if (!wants_altitude && !wants_speed) {
                    // probe_location_wording (25 answers): "Tell the user the town." alone let the model add
                    // wrong facts in 6 (Recklinghausen "in Brandenburg, close to Berlin"; with the real region
                    // given, 10 of 25); "only the town and country. Do not add other details." gave 0 of 25.
                    augmented += have_town ? " Tell the user only the town and country. Do not add other details."
                                           : " Tell the user these coordinates.";
                }
            } else {
                augmented += " No GPS fix is currently available.";
            }
        }

        if (wants_environment && GetHAL().getEnvSensor()) {
            auto r = GetHAL().getEnvSensor()->getLastReading();
            if (r.ok) {
                std::vector<std::string> parts;
                if (wants_temp) {
                    parts.push_back(fmt::format("temperature is {:.1f} degrees Celsius", r.temperatureC));
                }
                if (wants_humidity) {
                    parts.push_back(fmt::format("humidity is {:.0f} percent", r.humidityPct));
                }
                if (wants_pressure) {
                    parts.push_back(fmt::format("pressure is {:.0f} hectopascals", r.pressureHpa));
                }
                if (wants_air) {
                    // "where lower is better": the IAQ scale is not self-explanatory, and this lets
                    // the model give a verdict itself instead of us hardcoding thresholds.
                    parts.push_back(fmt::format("air quality index is {:.0f} out of 500 where lower is better", r.iaq));
                    parts.push_back(fmt::format("carbon dioxide level is about {:.0f} parts per million",
                                                r.co2EquivalentPpm));
                }
                std::string joined;
                for (const auto& part : parts) {
                    if (!joined.empty()) joined += ", ";
                    joined += part;
                }
                augmented += " Current conditions: " + joined + ".";
            } else {
                augmented += " No environment sensor reading is currently available.";
            }
        }

        // ---- date and time (the module has no clock: it invented "Thursday, 15th of February") ----
        // Only when asked, in one short plain sentence. Uses the system clock, which the RTC sets at boot (time zone
        // from NVS). Skipped while the clock is clearly not set (year before 2024).
        if (contains_any({"what time", "the time", "time is it", "what day", "which day", "day is it", "today",
                          "tomorrow", "yesterday", "date", "what month", "what year", "o'clock", "oclock"})) {
            time_t now_t = time(nullptr);
            struct tm lt = {};
            localtime_r(&now_t, &lt);
            if (lt.tm_year + 1900 >= 2024) {
                // Same shape as the sensor sentences ("Current conditions: ..." works): a bare statement after the
                // question ("Today is Wednesday...") made the model answer "Great! I'm glad to help" instead.
                // Day without a leading zero: "November 8", not "November 08".
                char wk[40];
                strftime(wk, sizeof(wk), "%A, %B", &lt);
                char buf[200];
                snprintf(buf, sizeof(buf),
                         " Current date and time: %s %d, %d, %02d:%02d. Tell the user only the day, date or time they asked for.",
                         wk, lt.tm_mday, lt.tm_year + 1900, lt.tm_hour, lt.tm_min);
                augmented += buf;
            }
        }

        return name_prefix + augmented;
    });

#if DELL_BRAIN_ASSISTANT
    // The Dell answers every question EXCEPT the ones about the user's name: the name lives in this firmware (flash),
    // the server knows nothing about it, so those stay with the on-module LLM and its name prefix.
    agent->onExternalBrain([](uint32_t turn_id, const std::string& question) -> bool {
        std::string lower = question;
        std::transform(lower.begin(), lower.end(), lower.begin(), ::tolower);
        for (const char* phrase : {"my name", "who am i", "who i am", "know me", "remember me", "call me",
                                   "what am i called", "forget my name"}) {
            if (lower.find(phrase) != std::string::npos) return false;
        }
        return DellBrainSubmit(turn_id, question);
    });
#endif
}

void Hal::constructAndStartOfflineAgent()
{
    offline_agent_ = std::make_unique<OfflineAgentModule>(UART_NUM_0, 115200, 17, 18);
    registerOfflineAgentCallbacks(offline_agent_.get());
    if (!offline_agent_->start()) {
        mclog::tagError(_tag, "OfflineAgentModule failed to start");
    }
}

bool Hal::speakViaOfflineAgent(const std::string& text)
{
    return offline_agent_ ? offline_agent_->requestSpeak(text) : false;
}

void Hal::deliverBrainResult(uint32_t turn_id, const std::string& speak_text, bool then_run_local)
{
    if (offline_agent_) offline_agent_->deliverExternalResult(turn_id, speak_text, then_run_local);
}

void Hal::startOfflineAgent()
{
    PowerReportStep(power_log::Step::BeckyStart);
    mclog::tagInfo(_tag, "start offline agent");

    auto& motion = GetStackChan().motion();
    motion.setAutoAngleSyncEnabled(true);
    motion.setAutoTorqueReleaseEnabled(true);

    tools::on_reminder_triggered().clear();
    tools::on_reminder_triggered().connect([](int id, std::string_view msg) {
        mclog::tagInfo(_tag, "reminder triggered: id: {}, msg: {}", id, msg);
        {
            LvglLockGuard lock;
            auto& avatar = GetStackChan().avatar();
            avatar.addDecorator(std::make_unique<view::ReminderView>(lv_screen_active(), msg));
        }
        hal_bridge::app_play_sound(OGG_NEW_NOTIFICATION);
    });

    xTaskCreatePinnedToCore(_stackchan_update_task, "stackchan", 4096, NULL, 3, NULL, 1);

    hal_bridge::ensure_avatar_created();
    hal_bridge::set_xiaozhi_idle(true);

    constructAndStartOfflineAgent();  // the actual call, this time

    xTaskCreate([](void*) {
        while (1) {
            vTaskDelay(pdMS_TO_TICKS(20));
            GetHAL().updateOfflineAgent();
        }
    }, "offline_agent_poll", 8192, NULL, 3, NULL);

    DellBrainStart();  // stage 3: the Dell worker task (priority 1); the stage 1/2 boot test only if enabled
}