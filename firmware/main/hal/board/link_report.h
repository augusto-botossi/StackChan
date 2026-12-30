/*
 * Why did the sound stop? (2026-12-29: gaps of 10 and 20 s in two answers, with a good signal.) Sent to the tower as the
 * header X-Becky-Link with each question, for its log only:
 *   up=5400     seconds since the robot started
 *   drops=2     times the Wi-Fi connection was lost since then; the next four only after a loss:
 *   reason=200  why, the last time (wifi_err_reason_t, 200 = no more beacons from the router)
 *   tries=5     failed attempts to connect again
 *   down=12400  ms until it was connected again (or so far)
 *   ago=35      seconds since that loss
 *   stall=9700  the last spoken answer: longest wait for data, ms
 *   at=1000       it began this long after the stream was opened, ms
 *   off=9100      ms of it without a Wi-Fi connection (0 = connected all the time, but nothing arrived)
 *   busy=40       longest time the download code did not read, ms (large = the code was stuck, not the network)
 *   ping=17       echo requests sent to the router while data was missing (one each 0.5 s after the first second), and
 *   pong=0        the answers: none = the radio path is dead, most = it works and only the download is stuck
 *   nomem=3       requests for internal RAM that failed during that answer, in the whole firmware
 *   low=14        lowest free internal RAM during that answer, KB
 *   ps=0          Wi-Fi power saving when that longest wait began: 0 = off, 1 = on; and
 *   sw=9200       how long before it the setting had been switched the last time, ms
 *   kick=2600     she left the network and joined it again, because the router did not answer: this long after the data stopped
 *   ip=900          and had an address again after this many ms (left out: not in time)
 *   got=1300        and the first new data after this many ms (left out: none came)
 *   why=5         no reconnect although data was missing for 2.5 s: the reason, ReconnectRule::Why in link_log.h
 *   res=1         times the rest of the answer was fetched over a new connection
 *   conn=85     how long the last question took to get a connection to the tower, ms (the radio can be dead there as well)
 *   ram=41      free internal RAM now, KB
 *   block=20    its largest free block, KB
 *   psram=2100  the largest free block of the external RAM, KB (the recording and the sound buffer need big ones)
 */
#pragma once

#include <string>

void LinkReportStart();  // once, when the Wi-Fi has been started; safe to call again

// The player's reader: the stream was opened / data arrived (or the end) / the answer is over (lowest free RAM in KB).
// LinkReportReading / LinkReportReturned: right before and right after each read.
// Data: ago_ms = how long ago the last byte came (a read that ran into its time limit returns late).
// Ended: nothing more is expected, the rest is only played.
void LinkReportStreamOpened(bool can_resume);
void LinkReportData(int ago_ms = 0);
void LinkReportStreamEnded();
void LinkReportResumed();                 // the stream goes on over a new connection
void LinkReportReading();
void LinkReportReturned();
void LinkReportAnswerDone(int lowest_ram_kb);

// The player, several times a second: asks the router for an echo if no data has come for a second, and has the robot join the
// network again if the router stays silent (ReconnectRule in link_log.h). Never waits.
void LinkReportProbe();

bool LinkIsDown();                        // no connection to the router, or no address yet
void LinkReportQuestionConnected(int ms); // the last question: how long until it had a connection to the tower

std::string LinkReport();
