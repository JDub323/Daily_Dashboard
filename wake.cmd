@echo off
rem What the "Daily Dashboard wake" task runs. See install-wake-task.ps1.
rem
rem It pokes POST /api/push/tick and writes one line to wake.log before and
rem after. On 2026-11-30 an audit found no ping had ever gone out while the
rem laptop was asleep, and Windows keeps no history of this task's runs. So
rem nothing could say whether the task never ran in standby or ran and found
rem the server frozen. A "start" line with no "done" line after it means the
rem 2-minute limit killed it. A "done 000" line means it ran and nothing answered.
rem
rem Both lines go out unconditionally. If a log write fails, the poke still
rem happens.
setlocal
set "LOG=%~dp0wake.log"
set "CODE=%TEMP%\dashboard-wake.code"
>>"%LOG%" echo %date% %time% start
curl.exe -s -o NUL -w "%%{http_code} %%{time_total}s" -m 30 --retry 6 --retry-delay 5 --retry-all-errors -X POST http://localhost:8502/api/push/tick >"%CODE%" 2>nul
set "RESULT=no-result"
set /p RESULT=<"%CODE%"
>>"%LOG%" echo %date% %time% done %RESULT%
