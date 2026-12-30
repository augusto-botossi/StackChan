/*
 * What the Wi-Fi connection did, for the tower's log (link_report.h). No ESP-IDF here, so that it can be tested on the
 * tower. All times in ms since the start; not thread-safe, the caller locks.
 */
#pragma once

#include <algorithm>
#include <cstdint>

class LinkLog {
public:
    int drops  = 0;       // times the connection was lost
    int reason = 0;       // why it was lost the last time (wifi_err_reason_t of the first event)
    int tries  = 0;       // failed attempts to connect again after that

    // A disconnect event. Failed attempts to connect again report one each as well.
    void disconnected(int64_t now, int why)
    {
        if (_down_since >= 0) {
            tries++;
            return;
        }
        drops++;
        reason      = why;
        tries       = 0;
        _down_since = now;
    }

    // Connected again, with an address.
    void connected(int64_t now)
    {
        if (_down_since < 0) return;
        _last_down  = now - _down_since;
        _total     += _last_down;
        _last_drop  = _down_since;
        _down_since = -1;
    }

    bool down() const { return _down_since >= 0; }
    // Time without a connection since the start, for the difference between two moments.
    int64_t total_down(int64_t now) const { return _total + (down() ? now - _down_since : 0); }
    // The last loss: how long it lasted (so far), and how long ago it began.
    int64_t last_down(int64_t now) const { return down() ? now - _down_since : _last_down; }
    int64_t since_drop(int64_t now) const { return now - (down() ? _down_since : _last_drop); }

private:
    int64_t _down_since = -1;
    int64_t _last_down  = 0;
    int64_t _last_drop  = 0;
    int64_t _total      = 0;
};

// The longest wait for data within one spoken answer, and how much of it was without a Wi-Fi connection.
class StallLog {
public:
    int64_t longest = 0;  // ms
    int64_t at      = 0;  // when it began, ms after the stream opened
    int64_t off     = 0;  // ms of it without a connection

    int64_t waiting(int64_t now) const { return now - _last_data; }

    void start(int64_t now, int64_t total_down)
    {
        *this      = StallLog();
        _opened    = now;
        _last_data = now;
        _last_down = total_down;
    }

    // Data arrived, or the answer ended while still waiting for data.
    void data(int64_t now, int64_t total_down)
    {
        if (now - _last_data > longest) {
            longest = now - _last_data;
            at      = _last_data - _opened;
            off     = total_down - _last_down;
        }
        _last_data = std::max(now, _last_data);
        _last_down = total_down;
    }

private:
    int64_t _opened    = 0;
    int64_t _last_data = 0;
    int64_t _last_down = 0;
};

// The robot is connected to the router, but nothing comes through (2026-12-29: 9.5 s, every time). When is it right to leave
// the network and join it again? Only then, and rarely: a wrong reconnect costs a few seconds of silence itself.
class ReconnectRule {
public:
    static constexpr int64_t kAfterMs    = 2500;    // no data for this long, and
    static constexpr int kPings          = 3;       // this many echo requests since the data stopped, none answered
    static constexpr int64_t kApartMs    = 30000;   // at least this long after the one before
    static constexpr int kUseless        = 3;       // reconnects in a row that brought no data back: no more until a restart

    // Numbers for the log (link_report.h, "why"): the reason why she did not reconnect.
    enum Why { Go = 0, NoResume = 1, TooSoon = 2, Update = 3, Down = 4, Answered = 5, NeverAnswered = 6, Once = 7,
               Useless = 8, NotYet = 9 };

    void answer_begins()
    {
        _this_answer      = false;
        _waiting_for_data = false;    // the last reconnect brought nothing back in its answer: it stays counted
        _pings = _answers = 0;
    }

    // Data from the tower: the count of pings starts again.
    void data()
    {
        _pings = _answers = 0;
        if (_waiting_for_data) {
            _waiting_for_data = false;
            _useless          = 0;
        }
    }
    void ping() { _pings++; }
    void pong()
    {
        _answers++;
        _ever = true;
    }

    // can_resume: the tower can send the rest of this answer over a new connection (else it would be lost).
    Why check(int64_t now, int64_t waiting_ms, bool can_resume, bool update_running, bool down) const
    {
        if (waiting_ms < kAfterMs || _pings < kPings) return NotYet;
        if (_this_answer) return Once;
        if (update_running) return Update;
        if (down) return Down;            // the Wi-Fi manager is connecting already
        if (_answers) return Answered;    // the radio works: the tower or the network behind the router is the problem
        if (!_ever) return NeverAnswered; // this router may not answer echo requests at all
        if (!can_resume) return NoResume;
        if (_last >= 0 && now - _last < kApartMs) return TooSoon;
        if (_useless >= kUseless) return Useless;
        return Go;
    }

    void reconnected(int64_t now)
    {
        _last             = now;
        _this_answer      = true;
        _waiting_for_data = true;
        _useless++;                       // until data arrives
    }

private:
    int _pings             = 0;
    int _answers           = 0;
    bool _ever             = false;
    bool _this_answer      = false;
    bool _waiting_for_data = false;
    int _useless           = 0;
    int64_t _last          = -1;
};
