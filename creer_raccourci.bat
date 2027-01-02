@echo off
cd /d "%~dp0"
powershell -NoProfile -Command "$d='%~dp0'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Orbit.lnk'); $s.TargetPath=(Get-Command pyw.exe).Source; $s.Arguments=[char]34+$d+'luminescent.py'+[char]34; $s.WorkingDirectory=$d; $s.IconLocation=$d+'assets\orbit.ico'; $s.Save()"
echo Raccourci Orbit cree sur le Bureau.
pause
