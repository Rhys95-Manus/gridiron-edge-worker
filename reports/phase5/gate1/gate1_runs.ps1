# phase5-gate1: four season runs, one at a time; stop on the first failure.
# Holds ES_CONTINUOUS|ES_SYSTEM_REQUIRED for this process only (no settings change).
$ErrorActionPreference = 'Continue'
Add-Type -Namespace W -Name P -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint f);'
[void][W.P]::SetThreadExecutionState([uint32]2147483649)  # 0x80000001
$out = Join-Path $PSScriptRoot 'gate1'
New-Item -ItemType Directory -Force $out | Out-Null
Set-Location C:\gridiron-edge-worker
$prog = Join-Path $out 'progress.txt'
# Wait for the 21:00 local collector pull (02:00Z) to end, so no run overlaps a pull
# (Rhys 2026-11-22 "Quit, start after 21:00"). Fallback: start at 03:30Z if no end line.
$after = [datetimeoffset]'2026-11-23T02:00:00+00:00'
$latest = [datetimeoffset]'2026-11-23T03:30:00+00:00'
"[$((Get-Date).ToString('s'))] waiting for a COLLECT end after $after" | Add-Content $prog
while ($true) {
    $ends = Select-String -Path logs\collect.log -Pattern '^(\S+) COLLECT end' | ForEach-Object { [datetimeoffset]$_.Matches[0].Groups[1].Value }
    if ($ends | Where-Object { $_ -ge $after }) { "[$((Get-Date).ToString('s'))] collector pull ended; starting" | Add-Content $prog; break }
    if ([datetimeoffset]::UtcNow -ge $latest) { "[$((Get-Date).ToString('s'))] no COLLECT end by $latest; starting anyway" | Add-Content $prog; break }
    Start-Sleep -Seconds 60
}
# Quit the apps Rhys approved quitting, in case they reopened, then check memory.
Stop-Process -Name chrome, Loom, ChatGPT, copilotapp, Zoom -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 10
$avail = [int64](Get-Counter '\Memory\Available MBytes').CounterSamples[0].CookedValue
$py = @(Get-Process python* -ErrorAction SilentlyContinue).Count
"[$((Get-Date).ToString('s'))] before runs: available_MB=$avail python_processes=$py" | Add-Content $prog
if ($py -gt 0) { "ABORT: python already running" | Add-Content $prog; exit 3 }
if ($avail -lt 6000) { "ABORT: available RAM $avail MB < 6000" | Add-Content $prog; exit 4 }
foreach ($s in 2021, 2022, 2023, 2024) {
    $log = Join-Path $out "season_$s.log"
    $t0 = Get-Date
    "[$($t0.ToString('s'))] start $s" | Tee-Object -FilePath (Join-Path $out 'progress.txt') -Append
    $p = Start-Process -FilePath uv -ArgumentList @('run','ge','sim-season','--season',"$s",'--model-version','phase5-gate1') `
        -RedirectStandardOutput $log -RedirectStandardError "$log.err" -NoNewWindow -PassThru
    $null = $p.Handle  # cache the handle so ExitCode is readable after exit
    $peak = 0; $minAvail = [int64]::MaxValue
    while (-not $p.HasExited) {
        $mb = [int64](((Get-Process python* -ErrorAction SilentlyContinue | Measure-Object PrivateMemorySize64 -Sum).Sum) / 1MB)
        $av = [int64](Get-Counter '\Memory\Available MBytes').CounterSamples[0].CookedValue
        if ($mb -gt $peak) { $peak = $mb }
        if ($av -lt $minAvail) { $minAvail = $av }
        "$((Get-Date).ToString('s')) python_private_MB=$mb available_MB=$av" | Add-Content (Join-Path $out "ram_$s.txt")
        Start-Sleep -Seconds 30
    }
    $p.WaitForExit()
    $code = $p.ExitCode
    $min = [math]::Round(((Get-Date) - $t0).TotalMinutes, 1)
    "[$((Get-Date).ToString('s'))] end $s exit=$code minutes=$min peak_python_MB=$peak min_available_MB=$minAvail" | Tee-Object -FilePath (Join-Path $out 'progress.txt') -Append
    if ($code -ne 0) { "STOPPED after $s"; exit $code }
}
"ALL FOUR DONE"
