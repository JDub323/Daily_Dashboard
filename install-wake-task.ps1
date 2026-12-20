# Register (or remove) the task that wakes the laptop to send the pings.
#
#   powershell -ExecutionPolicy Bypass -File install-wake-task.ps1
#   powershell -ExecutionPolicy Bypass -File install-wake-task.ps1 -Remove
#
# Why this exists: the feel pings and meal nudges are sent by the laptop, and a
# sleeping laptop sends nothing. On 2026-11-17 the evening feel ping had gone
# out on 3 of the last 9 days; the log showed the laptop asleep from about 4pm
# to 9pm on the rest. This task wakes it every 15 minutes through the day the
# pings cover and pokes `POST /api/push/tick`, which sends whatever is due and
# nothing else -- a poke while nothing is due is a no-op.
#
# This laptop is Modern Standby (S0). Its "Allow wake timers" power setting was
# Enable on AC and Disable on battery until 2026-11-30, when he asked for it on
# battery too (`powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1`).
# This script does not change it. Even on AC, the 2026-11-30 audit found no
# ping had ever gone out during standby, which is why the task now runs
# wake.cmd, which logs each run.
#
# The tick is called rather than waited for: a laptop woken from standby goes
# back to sleep within seconds, well inside the scheduler's one-minute period.
# curl retries because WSL and the server need a moment to come back.
#
# `conhost --headless` because a console window every 15 minutes while you are
# at the laptop is not acceptable. Interactive, as you, like the boot task: no
# stored password, no SYSTEM.

[CmdletBinding()]
param([switch]$Remove)

$ErrorActionPreference = "Stop"

$TaskName = "Daily Dashboard wake"

if ($Remove) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "removed the '$TaskName' task."
    } else {
        Write-Host "no '$TaskName' task registered; nothing to remove."
    }
    return
}

# The poke is in wake.cmd beside this file, which also writes each run to
# wake.log (see its head for why).
$action = New-ScheduledTaskAction -Execute "conhost.exe" `
    -Argument "--headless cmd.exe /c wake.cmd" -WorkingDirectory $PSScriptRoot

# 8:30am to 10:30pm, every 15 minutes: the morning feel window opens at 9 and
# a late dinner nudge can still be going out at 10pm.
$trigger = New-ScheduledTaskTrigger -Daily -At "08:30"
$repeat = New-ScheduledTaskTrigger -Once -At "08:30" `
    -RepetitionInterval (New-TimeSpan -Minutes 15) `
    -RepetitionDuration (New-TimeSpan -Hours 14)
$trigger.Repetition = $repeat.Repetition

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

# -StartWhenAvailable since 2026-12-20. The 15-minute repeats hang off the
# daily 8:30 start: on a morning the laptop slept through 8:30 the start was
# missed and no repeat ran all day (wake.log went silent from 00:15 to 18:28
# on 12-20 while the laptop was in use), and on a late start the 14 hours ran
# from whenever it began (runs at 23:30-00:15 on 12-19). With this, a missed
# start fires as soon as the laptop is up, and the day's repeats follow it.
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -WakeToRun `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 2) `
    -MultipleInstances IgnoreNew
$settings.Hidden = $true

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Force `
    -Description "Wakes the laptop every 15 minutes, 8:30am-10:30pm, so the dashboard can send the feel pings and meal nudges that are due." | Out-Null

Write-Host "registered '$TaskName': every 15 min from 08:30 for 14 h; each run is logged to wake.log."
