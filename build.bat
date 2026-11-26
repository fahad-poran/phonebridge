@echo off
setlocal
rem Builds %USERPROFILE%\Apps\PhoneBridge\PhoneBridge.exe (outside OneDrive) and puts
rem a PhoneBridge shortcut on the Desktop and Start menu.
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\PhoneBridge\venv"
set "OUT=%USERPROFILE%\Apps"

if not exist "%VENV%\Scripts\python.exe" (
  echo Creating build environment...
  python -m venv "%VENV%" || (echo Python 3.12+ is required: https://www.python.org/downloads/ & pause & exit /b 1)
)
"%VENV%\Scripts\python.exe" -m pip install -q -r requirements.txt pyinstaller || (pause & exit /b 1)

echo Making icon...
if not exist build mkdir build
"%VENV%\Scripts\python.exe" -c "from server import make_icon_image; make_icon_image(256).save('build/PhoneBridge.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])" || (pause & exit /b 1)

echo Building PhoneBridge.exe ...
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --name PhoneBridge ^
  --icon "%~dp0build\PhoneBridge.ico" --add-data "%~dp0web;web" ^
  --hidden-import pystray._win32 ^
  --distpath "%OUT%" --workpath "%TEMP%\PhoneBridge-build" --specpath "%TEMP%\PhoneBridge-build" ^
  app.py || (pause & exit /b 1)

echo Creating shortcuts...
powershell -NoProfile -Command ^
  "$s=New-Object -ComObject WScript.Shell; foreach($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))){ $l=$s.CreateShortcut((Join-Path $d 'PhoneBridge.lnk')); $l.TargetPath='%OUT%\PhoneBridge\PhoneBridge.exe'; $l.WorkingDirectory='%OUT%\PhoneBridge'; $l.IconLocation='%OUT%\PhoneBridge\PhoneBridge.exe,0'; $l.Save() }"

echo.
echo Done! Open PhoneBridge from the Desktop or Start menu.
pause
