@echo off
rem Stop the panel editor, leaving any other Python alone.
rem
rem Matching on the command line rather than the image name matters: killing
rem every python.exe would take out an exported app, a build, or anything else
rem running at the time.
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ids = @(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*uvicorn*app.backend.main*' } | Select-Object -ExpandProperty ProcessId); if (-not $ids) { Write-Host 'The editor is not running.'; exit 0 }; $n = 0; foreach ($id in $ids) { try { Stop-Process -Id $id -Force -ErrorAction Stop; $n++ } catch { } }; Write-Host \"Stopped the editor ($n of $($ids.Count) processes; the rest had already exited).\"; exit 0"
