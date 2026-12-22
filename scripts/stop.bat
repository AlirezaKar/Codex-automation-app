@echo off
schtasks /End /TN CodexWorkflowManager
if errorlevel 1 echo For a foreground instance, press Ctrl+C in its console.
