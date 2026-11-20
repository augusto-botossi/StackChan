# Becky server (Dell brain)

Scripts that run on the Dell OptiPlex (Ubuntu, Ollama) and on the work laptop. The StackChan firmware talks to `becky_server.py` on port 8090.

- `becky_server.py` - HTTP server (`/ask`, `/ask_text`, `/health`); grounded prompt, guard against invented facts
- `becky_tasks.py` - answers from code: calendar, next meeting, date, time, news, status
- `fetch_news.py` - writes `~/becky/news.txt` (BBC headlines); run hourly by cron on the Dell
- `update_calendar.ps1`, `push_calendar.ps1` - work laptop: Outlook (COM) -> `calendar.txt` -> scp to the Dell
- `becky-server.service`, `install_becky_service.sh` - systemd service
- `test_becky_server.py`, `test_becky_tasks.py` - offline tests
- `prompt_v2.txt`, `prompt_v3.txt`, `gguf_inspect.py` - prompt variants and a model inspection helper

Deploy: copy the changed `.py` files to `~/becky/` on the Dell, then `sudo systemctl restart becky-server` and wait about a minute for the model to load.
