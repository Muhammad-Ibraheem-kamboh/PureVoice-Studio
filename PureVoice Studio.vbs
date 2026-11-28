Set FSO = CreateObject("Scripting.FileSystemObject")
strDir = FSO.GetParentFolderName(WScript.ScriptFullName)
Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = strDir
WshShell.Run chr(34) & strDir & "\venv\Scripts\pythonw.exe" & chr(34) & " " & chr(34) & strDir & "\desktop_app.py" & chr(34), 0, False
Set WshShell = Nothing
Set FSO = Nothing
