Set oShell = CreateObject("WScript.Shell")
oShell.Run "C:\projects\repos\dutching\venv\Scripts\python.exe C:\projects\repos\dutching\dashboard\app.py --db C:\projects\repos\dutching\dutching.db --port 5001", 0, False
