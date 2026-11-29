@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Если Glass Widgets запущен - закрой его (значок в трее - Выход).

for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[Console]::OutputEncoding=[Text.Encoding]::UTF8; [Environment]::GetFolderPath('Desktop')"`) do set "DESK=%%D"
if not defined DESK set "DESK=%USERPROFILE%\Desktop"
set "TMPB=%TEMP%\GlassWidgets_build"

rem --- 1. Зависимости и PyInstaller
python -c "import PySide6, psutil, winrt.windows.media.control, pycaw" >nul 2>&1
if not errorlevel 1 goto have_deps
python -m pip install -r requirements.txt
if errorlevel 1 goto fail
:have_deps
python -m pip install pyinstaller
if errorlevel 1 goto fail

rem --- 2. exe (во временную папку)
python -m PyInstaller --noconfirm --clean --noconsole --onefile --collect-submodules winrt --collect-all pycaw --collect-all comtypes --name GlassWidgets --icon "%~dp0assets\icon.ico" --distpath "%TMPB%\dist" --workpath "%TMPB%\work" --specpath "%TMPB%" "%~dp0glass_widgets.py"
if errorlevel 1 goto fail
if not exist "%TMPB%\dist\GlassWidgets.exe" goto fail

rem --- 3. Inno Setup (если нет - ставим через winget)
call :find_iscc
if defined ISCC goto have_iscc
echo Устанавливаю Inno Setup...
winget install --id JRSoftware.InnoSetup -e --silent --accept-package-agreements --accept-source-agreements
call :find_iscc
if not defined ISCC (
    echo Не удалось найти Inno Setup. Скачай и установи: https://jrsoftware.org/isdl.php  и запусти этот файл снова.
    goto fail
)
:have_iscc

rem --- 4. Установщик сразу на рабочий стол
"%ISCC%" /Qp "/DSourceExe=%TMPB%\dist\GlassWidgets.exe" "/O%DESK%" installer.iss
if errorlevel 1 goto fail

rmdir /s /q "%TMPB%" >nul 2>&1
rmdir /s /q "__pycache__" >nul 2>&1
echo.
echo Готово: %DESK%\GlassWidgets_Setup.exe
pause
exit /b 0

:find_iscc
set "ISCC="
for %%P in ("%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe" "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe") do if exist %%P set "ISCC=%%~P"
exit /b 0

:fail
echo.
echo ОШИБКА: сборка не удалась, см. сообщения выше.
pause
exit /b 1
