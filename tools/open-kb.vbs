' 桌面快捷方式入口：隐藏窗口跑 launch-kb.ps1
Set sh = CreateObject("WScript.Shell")
sh.Run "powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""D:\work\workspace\kb-agent\tools\launch-kb.ps1""", 0, False
