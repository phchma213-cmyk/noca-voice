' Opens the voice agent with no terminal window.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
root = fso.GetParentFolderName(WScript.ScriptFullName)
py = root & "\.venv\Scripts\pythonw.exe"
If fso.FileExists(py) Then
  sh.CurrentDirectory = root
  sh.Run """" & py & """ """ & root & "\app.py""", 0, False
Else
  MsgBox "Run setup.ps1 first.", 48, "Voice Agent"
End If
