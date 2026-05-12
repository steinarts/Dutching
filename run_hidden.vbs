Set oShell = CreateObject("WScript.Shell")
oShell.Run "powershell.exe -NonInteractive -ExecutionPolicy Bypass -File C:\projects\repos\dutching\sync_nt_live.ps1", 0, False
