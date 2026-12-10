@echo off
setlocal

cd /d "%~dp0"

if not exist "logging_execution\system\scheduler" mkdir "logging_execution\system\scheduler"

echo.>> "logging_execution\system\scheduler\rivex_cron.log"
echo ================================================>> "logging_execution\system\scheduler\rivex_cron.log"
echo [%date% %time%] Iniciando o Rivex...>> "logging_execution\system\scheduler\rivex_cron.log"

".venv\Scripts\python.exe" "main.py" --pipeline all >> "logging_execution\system\scheduler\rivex_cron.log" 2>&1
set "ETL_CODE=%ERRORLEVEL%"

set "EXIT_CODE=0"
if not "%ETL_CODE%"=="0" set "EXIT_CODE=%ETL_CODE%"

echo [%date% %time%] Execucao finalizada. ETL=%ETL_CODE% Codigo=%EXIT_CODE%>> "logging_execution\system\scheduler\rivex_cron.log"

exit /b %EXIT_CODE%
