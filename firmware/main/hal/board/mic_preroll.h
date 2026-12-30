/*
 * Where a kept question should begin (mic_recorder.cc). No ESP-IDF here, so that it can be tested on the tower.
 *
 * The Module LLM's VAD reports speech only after 0.25 s of uninterrupted speech. Usually that is within the fixed 0.7 s,
 * but "Qual e a altura | do Pico da Neblina?" was noticed only after the short pause, and the first words were lost
 * (2026-12-29, twice). So from the usual starting point this looks further back for as long as there was sound with only
 * short gaps. With silence before the question nothing changes.
 */
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace mic_preroll {

constexpr int kFrameMs    = 20;
constexpr int kMaxPreMs   = 3000;  // never go back further than this before the VAD's report
constexpr int kMaxGapMs   = 600;   // a longer silence ends the search: what lies before it is not this question
constexpr int kMarginMs   = 300;   // kept before the first sound found
constexpr int kMinSoundMs = 60;    // shorter sounds (clicks) do not count
constexpr float kOverNoise = 2.2f; // sound = this many times the quietest level around the question ...
constexpr float kMinLevel  = 120.0f;  // ... and at least this RMS

// sample(i) gives sample i. usual = the usual first sample, active = where the VAD reported speech, end = one past the
// last sample to keep, oldest = the first sample that may be used. Returns the first sample to keep, never after usual.
template <typename SampleAt>
int64_t FindStart(SampleAt sample, int rate, int64_t oldest, int64_t usual, int64_t active, int64_t end)
{
    const int64_t frame = (int64_t)rate * kFrameMs / 1000;
    const int64_t low   = std::max(oldest, active - (int64_t)rate * kMaxPreMs / 1000);
    if (frame <= 0 || usual - low < frame || end <= usual) return usual;

    auto level = [&](int64_t from) {
        double sum = 0;
        for (int64_t i = from; i < from + frame; i++) {
            const double s = sample(i);
            sum += s * s;
        }
        return (float)std::sqrt(sum / (double)frame);
    };
    // Frames before the usual start, nearest first, and the noise level from everything around the question.
    std::vector<float> before;
    for (int64_t p = usual - frame; p >= low; p -= frame) before.push_back(level(p));
    std::vector<float> all = before;
    for (int64_t p = usual; p + frame <= end; p += frame) all.push_back(level(p));
    std::nth_element(all.begin(), all.begin() + all.size() / 10, all.end());
    const float threshold = std::max(kMinLevel, all[all.size() / 10] * kOverNoise);

    int64_t start = usual;
    int run = 0, gap = 0;
    for (size_t i = 0; i < before.size(); i++) {
        if (before[i] >= threshold) {
            run++;
            if (run * kFrameMs >= kMinSoundMs) {
                start = usual - (int64_t)(i + 1) * frame;
                gap   = 0;
                continue;
            }
        } else {
            run = 0;
        }
        gap++;
        if (gap * kFrameMs > kMaxGapMs) break;
    }
    if (start == usual) return usual;
    return std::max(low, start - (int64_t)rate * kMarginMs / 1000);
}

}  // namespace mic_preroll
