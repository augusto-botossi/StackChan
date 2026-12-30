# Becky server (Dell brain)

Scripts that run on the Dell OptiPlex (Ubuntu) and on the work laptop. The StackChan firmware talks to `becky_server.py` on port 8090.

- `becky_server.py` - HTTP server (`/ask`, `/ask_text`, `/health`); grounded prompt, guard against invented facts
- `becky_tasks.py` - answers from code: calendar, next meeting, date, time, news, status
- `fetch_news.py` - writes `~/becky/news.txt` (BBC headlines); run hourly by cron on the Dell
- `update_calendar.ps1`, `push_calendar.ps1` - work laptop: Outlook (COM) -> `calendar.txt` -> scp to the Dell
- `becky-server.service`, `install_becky_service.sh` - systemd service
- `becky_think.py` - thinking on hard questions only: the rule, "Let me think about that", the check for endless repetition, facts about StackChan
- `becky_weather.py` - the weather forecast, from Open-Meteo.com, with every number taken from the forecast data and never from the model (`--weather FILE`, see below)
- `becky_asr.py`, `becky-asr.service` - hearing: Parakeet, with tinyasr as the first backup (`--tinyasr FOLDER`; its files are not in this repository)
- `becky_tts.py`, `becky-tts.service`, `becky-tts.service.d/*.conf`, `canora_setup.sh` - Portuguese voice: Isabella (Kokoro "bf_isabella", the English voice), with Canora's rules for numbers, dates and sounds, so Canora stays installed. Without `isabella.conf` it is Canora "beatriz", without `canora.conf` too it is Kitsune "emilia". `canora_setup.sh` is written for a `becky_tts.py` that does not have Canora yet
- `becky-llm.service` - the model server: PolyStrata with Gemma 4 26B
- `install-2026-12-28/` - the scripts that installed PolyStrata, thinking and Canora on the tower, with the ways back, and the later updates (`update3.sh` to `update18.sh`, 2026-12-28 to 30: follow-up questions, longer conversations, quicker resends on a weak Wi-Fi, whole Portuguese dates, Isabella for Portuguese, the weather forecast and the fixes from its voice trials, the robot's reports about recordings, Wi-Fi and power, the rest of an answer after a Wi-Fi loss, and answers that are never cut inside a sentence). A record: they expect the tower's own folders and checksums. `check.sh` works at any time
- `test_becky_*.py` - offline tests: `python3 -m unittest test_becky_server` (and so on)
- `prompt_v2.txt`, `prompt_v3.txt`, `gguf_inspect.py` - prompt variants and a model inspection helper

Deploy: copy the changed `.py` files to `~/becky/` on the Dell, then `sudo systemctl restart becky-server` and wait about a minute for the model to load.

Conversations: `--talk-minutes 10` keeps the conversation in memory until 10 minutes of silence or "new topic" / "novo assunto" (`becky_talk.py`). Follow-up questions such as "What year was that?" are written out in full first (`becky_follow.py`).

Weather: `--weather ~/becky/weather.json` turns the forecast on. Set the home position on the server with `python3 becky_weather.py --set LATITUDE LONGITUDE`; it is rounded to 0.1 degree before it is written, and the file stays out of this repository. Open-Meteo gets that rounded position, or the name of a place if you ask about one, and nothing else. The service is free for private use; the data are from Open-Meteo.com (CC BY 4.0). Without the option nothing is asked on the internet.

Thinking needs these options on the `ExecStart` line of `becky-server.service`: `--backend openai --ollama http://127.0.0.1:8082 --think off --think-hard on`. There is no time limit; `--think-hard 512` limits the thinking tokens, `--think-timeout SECONDS` sets a time, and `--think-repeat-check off` turns the repetition check off. Your own place goes into `--home-place Town,Country`. After changing the Portuguese voice, restart `becky-tts` first and then `becky-server`, which makes "Deixa eu pensar." when it starts.
