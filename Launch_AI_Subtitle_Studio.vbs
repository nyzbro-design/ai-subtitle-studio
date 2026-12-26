Set WshShell = CreateObject("WScript.Shell")
Set FSO = CreateObject("Scripting.FileSystemObject")
BaseDir = FSO.GetParentFolderName(WScript.ScriptFullName)
PythonW = BaseDir & "\.venv\Scripts\pythonw.exe"
If FSO.FileExists(PythonW) Then
    WshShell.CurrentDirectory = BaseDir
    WshShell.Run """" & PythonW & """ """ & BaseDir & "\run_app.py""", 0, False
Else
    WshShell.CurrentDirectory = BaseDir
    WshShell.Run "cmd /c """ & BaseDir & "\Install_Windows11_App.bat""", 1, False
End If
