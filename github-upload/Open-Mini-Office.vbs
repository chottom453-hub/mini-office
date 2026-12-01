Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

rootDir = fso.GetParentFolderName(WScript.ScriptFullName)
appScript = fso.BuildPath(rootDir, "office\app.py")

If Not fso.FileExists(appScript) Then
    MsgBox "Could not find Mini-Office app at:" & vbCrLf & appScript, vbCritical, "Mini-Office Launcher"
    WScript.Quit 1
End If

shell.CurrentDirectory = rootDir

On Error Resume Next
shell.Run "pyw.exe """ & appScript & """", 0, False
If Err.Number <> 0 Then
    Err.Clear
    shell.Run "pythonw.exe """ & appScript & """", 0, False
    If Err.Number <> 0 Then
        MsgBox "Failed to launch Mini-Office. Please verify Python 3 is installed (pyw.exe / pythonw.exe).", vbCritical, "Mini-Office Launcher"
        WScript.Quit 1
    End If
End If
