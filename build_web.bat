@echo off
REM ==========================================================================
REM  Bisleri Ops Hub - build the web app ONCE (PRODUCTION, 10 Dec 2026)
REM  Run after every "git pull" that changes gate-entry-app. It turns the app
REM  into plain files in gate-entry-app\dist; Nginx serves those files, so no
REM  Expo / Node window has to stay running.
REM
REM  The previous build is kept as gate-entry-app\dist_previous: to go back,
REM  rename dist to dist_bad and dist_previous to dist (no restart needed).
REM
REM  The API address is fixed INTO the build. Change API_URL below only if the
REM  public address changes, then run this file again.
REM ==========================================================================
setlocal EnableExtensions

REM ---- settings ------------------------------------------------------------
set "API_URL=https://opshub.bisleri.com:19000/api"
REM -------------------------------------------------------------------------

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "FRONTEND=%ROOT%\gate-entry-app"

if not exist "%FRONTEND%\package.json" (
  echo gate-entry-app\package.json not found - run this file from the project folder.
  pause & exit /b 1
)
where node >nul 2>nul || (echo Node.js is not on PATH.& pause & exit /b 1)

pushd "%FRONTEND%"

if not exist node_modules (
  echo [1/3] Installing packages ^(first time only, takes a few minutes^) ...
  call npm install --legacy-peer-deps || (popd & echo FAILED - see the messages above& pause & exit /b 1)
) else (
  echo [1/3] Packages already installed ^(run "npm install --legacy-peer-deps" yourself after package.json changes^).
)

echo [2/3] Building the web app for %API_URL% ...
REM A value set here wins over any .env file, so the build always points at API_URL.
REM --clear is REQUIRED: without it Expo can reuse its cache and ship an OLD address (e.g. the Development one).
set "EXPO_PUBLIC_API_URL=%API_URL%"
if exist dist_new rmdir /s /q dist_new
call npx expo export --platform web --clear --output-dir dist_new
if errorlevel 1 (
  popd
  echo.
  echo BUILD FAILED - the running site was not touched. See the messages above.
  pause & exit /b 1
)
if not exist dist_new\index.html (
  popd
  echo.
  echo BUILD FAILED - dist_new\index.html is missing. The running site was not touched.
  pause & exit /b 1
)

REM Make sure the right address really went into the files
findstr /s /m /c:"%API_URL%" "dist_new\_expo\static\js\web\*.js" >nul
if errorlevel 1 (
  popd
  echo.
  echo BUILD CHECK FAILED - %API_URL% was not found in the built files. The running site was not touched.
  pause & exit /b 1
)

echo [3/3] Switching to the new build ...
if exist dist_previous rmdir /s /q dist_previous
if exist dist ren dist dist_previous
ren dist_new dist
popd

echo.
echo Done. gate-entry-app\dist is live ^(Nginx serves it straight away^); the old build is in dist_previous.
echo Backend: start_prod.bat
endlocal
