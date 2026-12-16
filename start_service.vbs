Set WshShell = CreateObject("WScript.Shell")
WshShell.CurrentDirectory = "D:\Code\ftc-leaderboard"
WshShell.Run """C:\Users\User\AppData\Local\Programs\Python\Python311\pythonw.exe"" ""D:\Code\ftc-leaderboard\watchdog.py""", 0, False
