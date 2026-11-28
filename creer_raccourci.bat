@echo off
cd /d "%~dp0"
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Luminescent.lnk'); $s.TargetPath='pyw.exe'; $s.Arguments='\"%~dp0luminescent.py\"'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0assets\luminescent.ico'; $s.Save()"
echo Raccourci Luminescent cree sur le Bureau.
pause
