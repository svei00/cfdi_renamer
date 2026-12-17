' ====================================================================
' run_renamer.vbs - lanzador SIN ventana de consola para CFDI Renamer
'
' Abre la aplicacion con pythonw.exe (Python "sin consola") para que no
' aparezca una ventana negra de Command Prompt.
' Lo llama run_renamer.bat, pero tambien se puede abrir con doble clic.
'
' Antes de abrir comprueba que Python (con tkinter) este instalado; si
' falta, lo avisa en un cuadro de dialogo.
' Este archivo va SIN acentos a proposito: VBScript lee el archivo en
' ANSI y los acentos se verian mal.
' ====================================================================
Option Explicit

Dim shell, fso, carpeta, pythonw
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
carpeta = fso.GetParentFolderName(WScript.ScriptFullName)
shell.CurrentDirectory = carpeta

Const VENTANA_OCULTA = 0

' Devuelve "pythonw" o "pyw" y True si ese interprete tiene tkinter.
Function BuscarPythonConInterfaz()
    Dim candidato, codigo
    On Error Resume Next
    For Each candidato In Array("pythonw", "pyw")
        Err.Clear
        codigo = shell.Run(candidato & " -c ""import tkinter""", VENTANA_OCULTA, True)
        If Err.Number = 0 And codigo = 0 Then
            BuscarPythonConInterfaz = candidato
            Exit Function
        End If
    Next
    BuscarPythonConInterfaz = ""
End Function

pythonw = BuscarPythonConInterfaz()
If pythonw = "" Then
    MsgBox "No se encontro Python con tkinter en este equipo." & vbCrLf & vbCrLf & _
           "Instala Python desde https://www.python.org/downloads/ y marca la casilla " & _
           """Add python.exe to PATH"" y la opcion ""tcl/tk and IDLE"" durante la instalacion.", _
           vbExclamation, "CFDI PDF/XML Renamer"
    WScript.Quit 1
End If

' Lanzar la aplicacion y NO esperar: este script termina y no deja
' ninguna ventana de consola abierta.
shell.Run pythonw & " """ & carpeta & "\cfdi_renamer.py""", VENTANA_OCULTA, False
