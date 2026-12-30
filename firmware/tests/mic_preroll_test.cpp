#include <cstdlib>
#include <iostream>
#include <vector>

#include "hal/board/mic_preroll.h"

namespace {

constexpr int kRate = 24000;
int failures = 0;

// Adds ms of noise-like sound with the given amplitude (a square wave: RMS = amplitude).
void add(std::vector<int16_t>& v, int ms, int amplitude)
{
    for (int i = 0; i < kRate / 1000 * ms; i++) v.push_back((int16_t)(i / 20 % 2 ? amplitude : -amplitude));
}

int start_ms(const std::vector<int16_t>& v, int vad_ms, int oldest_ms = 200)
{
    const int64_t ms = kRate / 1000;
    const int64_t usual = std::max<int64_t>((vad_ms - 700) * ms, 0);
    return (int)(mic_preroll::FindStart([&](int64_t i) { return v.at((size_t)i); }, kRate, oldest_ms * ms, usual,
                                        vad_ms * ms, (int64_t)v.size()) / ms);
}

void expect(const char* what, int got, int low, int high)
{
    if (got >= low && got <= high) return;
    std::cerr << "FAILED " << what << ": " << got << " ms, expected " << low << " to " << high << '\n';
    failures++;
}

}  // namespace

int main()
{
    {   // silence, then speech noticed in time: the usual 700 ms
        std::vector<int16_t> v;
        add(v, 3000, 80); add(v, 1500, 800); add(v, 900, 80);
        expect("usual question", start_ms(v, 3400), 2700, 2700);
    }
    {   // "Qual e a altura | do pico": noticed only after the pause
        std::vector<int16_t> v;
        add(v, 3000, 80); add(v, 800, 800); add(v, 200, 80); add(v, 900, 600); add(v, 900, 80);
        expect("late report", start_ms(v, 4400), 2680, 2720);
        expect("late report, usual start inside the pause", start_ms(v, 4650), 2680, 2720);
    }
    {   // an earlier sound, a second before the question, is not part of it
        std::vector<int16_t> v;
        add(v, 1500, 80); add(v, 500, 800); add(v, 1000, 80); add(v, 1500, 800); add(v, 900, 80);
        expect("earlier sound", start_ms(v, 3400), 2700, 2700);
    }
    {   // a click is not speech
        std::vector<int16_t> v;
        add(v, 2500, 80); add(v, 20, 3000); add(v, 480, 80); add(v, 1500, 800); add(v, 900, 80);
        expect("click", start_ms(v, 3400), 2700, 2700);
    }
    {   // never before the oldest usable sample (her own voice), never more than 3 s
        std::vector<int16_t> v;
        add(v, 6000, 800); add(v, 900, 80);
        expect("own voice", start_ms(v, 2000, 1000), 1000, 1000);
        expect("own voice after the usual start", start_ms(v, 2000, 1500), 1300, 1300);
        expect("limit", start_ms(v, 5000), 2000, 2000);
        expect("speech from the first moment", start_ms(v, 500), 0, 0);
    }
    if (failures == 0) std::cout << "all mic_preroll tests passed\n";
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
