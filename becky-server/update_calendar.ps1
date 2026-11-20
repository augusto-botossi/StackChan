# Reads today + tomorrow from classic Outlook (local, no cloud, no API) and sends calendar.txt to the Dell.
# Keeps only start time + short title. No attendees, locations, notes or links are read or written.
$ErrorActionPreference = "Stop"
$dest = "bottos@192.168.50.100:becky/calendar.txt"
$out  = Join-Path $PSScriptRoot "calendar.txt"
$log  = Join-Path $PSScriptRoot "update_calendar.log"
function Log($m) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $m" | Add-Content $log }

# Not on the home network (e.g. at the office)? Leave the Dell's file alone and stop quietly.
$tcp = New-Object Net.Sockets.TcpClient
try { $reach = $tcp.ConnectAsync("192.168.50.100", 22).Wait(2000) } catch { $reach = $false }
$tcp.Close()
if (-not $reach) { Log "SKIPPED: Dell not reachable (not on the home network)"; exit 0 }

function Short-Title([string]$t) {
    $t = $t -replace '^\s*((re|fwd?|fw):\s*)+', ''
    $parts = @($t -split '\s+-\s+')
    if ($parts.Count -gt 1 -and $parts[0] -cmatch '^[A-Z0-9]{2,6}$') { $t = $parts[1] } else { $t = $parts[0] }   # "SMC - Supplier ..." -> "Supplier ..."
    $t = ($t -split '\s*\(|:\s|,|\s+that\s')[0]       # cut at "(", ": ", "," or " that "
    $t = $t -replace '[/]', ' '                            # FRD/LMS -> FRD LMS
    $t = $t -replace '[^\p{L}\p{N} .''&-]', ' '           # speech-safe characters
    $w = @($t -split '\s+' | Where-Object { $_ })
    $w = @($w | Select-Object -First 6)
    $stop = 'to','of','and','the','a','an','for','with','in','on','by','or'
    while ($w.Count -gt 1 -and $stop -contains $w[-1].ToLower()) { $w = @($w | Select-Object -First ($w.Count - 1)) }
    ($w -join ' ').TrimEnd('.', ' ', '-')
}

try {
    $ol  = New-Object -ComObject Outlook.Application
    $cal = $ol.GetNamespace("MAPI").GetDefaultFolder(9)      # olFolderCalendar
    $items = $cal.Items
    $items.IncludeRecurrences = $true
    $items.Sort("[Start]")
    $inv   = [Globalization.CultureInfo]::InvariantCulture
    $start = (Get-Date).Date
    $end   = $start.AddDays(2)
    $flt   = "[Start] >= '" + $start.ToString("MM/dd/yyyy HH:mm", $inv) + "' AND [Start] < '" + $end.ToString("MM/dd/yyyy HH:mm", $inv) + "'"
    $lines = @()
    foreach ($i in $items.Restrict($flt)) {
        if ($i.AllDayEvent) { continue }
        if ($i.ResponseStatus -eq 4) { continue }            # declined
        if ($i.BusyStatus -eq 0) { continue }                 # free (out of office is kept)
        $title = Short-Title $i.Subject
        if (-not $title) { continue }
        $lines += ("{0} {1}" -f $i.Start.ToString("yyyy-MM-dd HH:mm", $inv), $title)
    }
    $lines = $lines | Sort-Object
    $all = @("# Generated from Outlook on $($start.ToString('yyyy-MM-dd')). Titles and times only. Do not edit by hand.") + $lines
    [IO.File]::WriteAllLines($out, $all, (New-Object Text.UTF8Encoding($false)))
    Log "wrote $($lines.Count) events"
} catch { Log "OUTLOOK ERROR: $_"; exit 1 }

scp -o BatchMode=yes -o ConnectTimeout=10 $out $dest 2>&1 | Add-Content $log
Log "scp exit code $LASTEXITCODE"
exit $LASTEXITCODE
