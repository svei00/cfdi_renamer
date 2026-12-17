@echo off
rem Lanzador de CFDI PDF/XML Renamer SIN ventana de consola.
rem Todo el trabajo lo hace run_renamer.vbs, que usa pythonw.exe.
rem "start" suelta el script y este .bat se cierra al instante.
start "" wscript.exe //nologo "%~dp0run_renamer.vbs"
exit /b 0
