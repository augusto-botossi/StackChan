# Copies calendar.txt (written each morning by the Claude scheduled task) to the Dell.
# Needs key-based SSH to the Dell (no password prompt). Log: push_calendar.log next to this script.
$src  = Join-Path $PSScriptRoot "calendar.txt"
$dest = "bottos@192.168.50.100:becky/calendar.txt"
$log  = Join-Path $PSScriptRoot "push_calendar.log"
$ts   = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
if ((Get-Item $src).LastWriteTime.Date -ne (Get-Date).Date) {
    "$ts SKIPPED: calendar.txt is not from today (Claude task has not run yet)" | Add-Content $log
    exit 1
}
scp -o BatchMode=yes -o ConnectTimeout=10 $src $dest 2>&1 | Add-Content $log
"$ts scp exit code $LASTEXITCODE" | Add-Content $log
exit $LASTEXITCODE
