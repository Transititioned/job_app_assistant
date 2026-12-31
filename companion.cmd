@echo off
rem Runs JobFriend in the background for FormFriend. For other commands, add them: companion.cmd pair
if "%~1"=="" (call "%~dp0run.cmd" companion) else (call "%~dp0run.cmd" %*)
