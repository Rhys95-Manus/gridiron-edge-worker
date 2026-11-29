# phase5-c0 (C0 diagnosis, decision rows 2026-11-23): 2019 and 2020 with the S2021 window, in
# chunks of 70 games, one process at a time; stop on the first failure. NOT RUN until Rhys OKs
# the run plan. Closes no apps (Rhys 2026-11-23). Before each chunk: no python process running,
# available RAM >= $minAvailMB (waits up to $waitMax minutes, then stops), and no collector pull
# due within $chunkGuardMin minutes (waits until that pull's COLLECT end line).
# Holds ES_CONTINUOUS|ES_SYSTEM_REQUIRED for this process only (no settings change).
param(
    [int]$minAvailMB = 6000,
    [int]$waitMax = 30,
    [int]$chunkGuardMin = 35,
    # pilot (Rhys 2026-11-27): e.g. -only '2019:0' runs just that chunk
    [string[]]$only = @(),
    # wait for the COLLECT end of the pull that starts at this time before the first chunk
    [string]$afterPull = ''
)
$ErrorActionPreference = 'Continue'
Add-Type -Namespace W -Name P -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
[void][W.P]::SetThreadExecutionState([uint32]2147483649)  # 0x80000001
$out = $PSScriptRoot
Set-Location C:\gridiron-edge-worker
$prog = Join-Path $out 'progress.txt'
function Log($m) { "[$((Get-Date).ToString('s'))] $m" | Tee-Object -FilePath $prog -Append }

function Next-Pull {
    # Next start of the scheduled task "Collect" (daily and weekly triggers), local time.
    $now = Get-Date; $best = $null
    foreach ($t in (Get-ScheduledTask -TaskName Collect).Triggers) {
        $tod = ([datetime]$t.StartBoundary).TimeOfDay
        for ($d = 0; $d -le 7; $d++) {
            $c = $now.Date.AddDays($d) + $tod
            if ($c -le $now) { continue }
            if ($t.CimClass.CimClassName -eq 'MSFT_TaskWeeklyTrigger') {
                if (-not ($t.DaysOfWeek -band (1 -shl [int]$c.DayOfWeek))) { continue }
            }
            if ($null -eq $best -or $c -lt $best) { $best = $c }
            break
        }
    }
    return $best
}

$chunks = @()
foreach ($s in 2019, 2020) { foreach ($c in 0, 1, 2, 3) {
    if ($only.Count -eq 0 -or $only -contains "${s}:$c") { $chunks += ,@($s, $c) } } }
Log "chunks: $(($chunks | ForEach-Object { "$($_[0]):$($_[1])" }) -join ' ')"
if ($afterPull) {
    $ap = [datetime]$afterPull
    Log "waiting for the COLLECT end of the $ap pull"
    while ($true) {
        if ((Get-Date) -ge $ap) {
            $ends = Select-String -Path logs\collect.log -Pattern '^(\S+) COLLECT end' | ForEach-Object { [datetimeoffset]$_.Matches[0].Groups[1].Value }
            if ($ends | Where-Object { $_ -ge [datetimeoffset]$ap }) { Log "collector pull ended"; break }
            if ((Get-Date) -gt $ap.AddMinutes(90)) { Log "STOP: no COLLECT end 90 min after $ap"; exit 5 }
        }
        Start-Sleep -Seconds 60
    }
}
foreach ($sc in $chunks) {
    $s, $c = $sc[0], $sc[1]
    # collector guard: a pull due before this chunk would finish -> wait for its end line
    $np = Next-Pull
    if ($np -and ($np - (Get-Date)).TotalMinutes -lt $chunkGuardMin) {
        $after = [datetimeoffset]$np
        Log "collector pull due $np; waiting for its COLLECT end"
        while ($true) {
            $ends = Select-String -Path logs\collect.log -Pattern '^(\S+) COLLECT end' | ForEach-Object { [datetimeoffset]$_.Matches[0].Groups[1].Value }
            if ($ends | Where-Object { $_ -ge $after }) { Log "collector pull ended"; break }
            if ((Get-Date) -gt $np.AddMinutes(90)) { Log "STOP: no COLLECT end 90 min after $np"; exit 5 }
            Start-Sleep -Seconds 60
        }
    }
    # RAM and process guard (no apps are closed)
    $t0 = Get-Date
    while ($true) {
        $avail = [int64](Get-Counter '\Memory\Available MBytes').CounterSamples[0].CookedValue
        $py = @(Get-Process python* -ErrorAction SilentlyContinue).Count
        if ($py -eq 0 -and $avail -ge $minAvailMB) { break }
        if (((Get-Date) - $t0).TotalMinutes -ge $waitMax) {
            Log "STOP before $s chunk $c`: available_MB=$avail python_processes=$py after $waitMax min"; exit 4
        }
        Start-Sleep -Seconds 60
    }
    $tag = "{0}_c{1:D2}" -f $s, $c
    $log = Join-Path $out "chunk_$tag.log"
    $ts = Get-Date
    Log "start $s chunk $c (available_MB=$avail)"
    $p = Start-Process -FilePath uv -ArgumentList @('run','ge','sim-season','--season',"$s",'--model-version','phase5-c0','--diagnosis-window','S2021','--chunk',"$c",'--chunk-size','70') `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err" -NoNewWindow -PassThru
    $null = $p.Handle  # cache the handle so ExitCode is readable after exit
    $peak = 0; $minAvail = [int64]::MaxValue
    while (-not $p.HasExited) {
        $mb = [int64](((Get-Process python* -ErrorAction SilentlyContinue | Measure-Object PrivateMemorySize64 -Sum).Sum) / 1MB)
        $av = [int64](Get-Counter '\Memory\Available MBytes').CounterSamples[0].CookedValue
        if ($mb -gt $peak) { $peak = $mb }
        if ($av -lt $minAvail) { $minAvail = $av }
        "$((Get-Date).ToString('s')) python_private_MB=$mb available_MB=$av" | Add-Content (Join-Path $out "ram_$tag.txt")
        Start-Sleep -Seconds 30
    }
    $p.WaitForExit()
    $code = $p.ExitCode
    $min = [math]::Round(((Get-Date) - $ts).TotalMinutes, 1)
    Log "end $s chunk $c exit=$code minutes=$min peak_python_MB=$peak min_available_MB=$minAvail"
    if ($code -ne 0) { Log "STOPPED after $s chunk $c"; exit $code }
}
Log "ALL $($chunks.Count) SELECTED CHUNKS DONE"
