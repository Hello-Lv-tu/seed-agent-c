@echo off
setlocal
title Seed Agent C
if not defined SEED_PROJECT set "SEED_PROJECT=~/seed-agent-c"
wsl.exe -d Seed-Agent-C --cd "%SEED_PROJECT%" --exec /bin/bash -c "make -s seed && exec ./seed chat"
if not "%errorlevel%"=="0" (
    echo Seed Agent C could not start or was interrupted.
    pause
    exit /b 1
)
