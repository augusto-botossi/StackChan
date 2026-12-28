/*
 * Inaudible markers inside /speech/stream: they tell the player where in the audio Becky starts and stops thinking.
 *
 * On a hard question the Dell sends one stream: "Let me think about that." ... quiet ... the answer. A marker is 14
 * samples (16-bit, at most 9 of 32767, so nobody hears them; firmware without this file just plays them): the 12
 * numbers of kSpeechMarkerPrefix, the kind, and the kind again with a minus sign. Being part of the audio they take
 * effect when that point is played, not when it is received. Streams without markers play as before.
 */
#pragma once

#include <cstdint>

enum class SpeechPhase : uint8_t {
    NotStarted = 0,  // no audio played yet (never sent)
    Thinking   = 1,  // she says that she needs to think: thinking face, the mouth still moves
    Quiet      = 2,  // she has said it and works on the answer: thinking face, mouth closed
    Answer     = 3,  // the answer starts: normal face. Also the phase of every stream without markers.
    Stopped    = 4,  // the user touched the head or the screen (never sent)
};

// The first number occurs only once, so after a mismatch a new marker can only begin at the current sample.
inline constexpr int16_t kSpeechMarkerPrefix[12] = {3, -1, 4, -1, 5, -9, 2, -6, 5, -3, 5, -8};

class SpeechMarkerFinder {
public:
    // Give it every sample in order; true when a marker is complete (then phase holds its kind).
    bool feed(int16_t sample, SpeechPhase& phase)
    {
        if (_pos < 12) {
            if (sample == kSpeechMarkerPrefix[_pos]) {
                _pos++;
            } else {
                restart(sample);
            }
            return false;
        }
        if (_pos == 12) {
            if (sample >= 1 && sample <= 3) {
                _kind = sample;
                _pos++;
            } else {
                restart(sample);
            }
            return false;
        }
        const bool ok = sample == -_kind;
        restart(sample);
        // 3 is also a kind: "3, -1" here is the beginning of a marker that follows one cut off after the prefix.
        if (!ok && _kind == kSpeechMarkerPrefix[0] && sample == kSpeechMarkerPrefix[1]) _pos = 2;
        if (ok) phase = static_cast<SpeechPhase>(_kind);
        return ok;
    }

private:
    void restart(int16_t sample)
    {
        _pos = sample == kSpeechMarkerPrefix[0] ? 1 : 0;
    }

    int _pos      = 0;
    int16_t _kind = 0;
};
