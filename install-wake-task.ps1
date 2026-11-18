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
# **It only wakes the laptop on mains power.** This laptop is Modern Standby
# (S0), and its "Allow wake timers" power setting is Enable on AC and Disable on
# battery. That setting is yours to change (Power Options > Change advanced
# power settings > Sleep > Allow wake timers > On battery), not this script's.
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

$curl = "curl.exe -sf -o NUL -m 30 --retry 6 --retry-delay 5 --retry-all-errors " +
        "-X POST http://localhost:8502/api/push/tick"
$action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless $curl"

# 8:30am to 10:30pm, every 15 minutes: the morning feel window opens at 9 and
# a late dinner nudge can still be going out at 10pm.
$trigger = New-ScheduledTaskTrigger -Daily -At "08:30"
$repeat = New-ScheduledTaskTrigger -Once -At "08:30" `
    -RepetitionInterval (New-TimeSpan -Minutes 15) `
    -RepetitionDuration (New-TimeSpan -Hours 14)
$trigger.Repetition = $repeat.Repetition

$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive -RunLevel Limited

$settings = New-ScheduledTaskSettingsSet `
    -WakeToRun `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 2) `
    -MultipleInstances IgnoreNew
$settings.Hidden = $true

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Force `
    -Description "Wakes the laptop every 15 minutes, 8:30am-10:30pm, so the dashboard can send the feel pings and meal nudges that are due." | Out-Null

Write-Host "registered '$TaskName': every 15 min from 08:30 for 14 h, wakes the laptop (on AC)."
