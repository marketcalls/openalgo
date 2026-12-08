@echo off
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "& '%~dp0pwsh-file.ps1'" -File "%~dp0pwsh-file.ps1" %*
