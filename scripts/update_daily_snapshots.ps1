# 一键更新日频快照，明确使用 Conda base 的 Python。
$ErrorActionPreference = 'Stop'
$pythonPath = 'C:\Users\Jesse\AppData\Local\anaconda3\python.exe'
& $pythonPath (Join-Path $PSScriptRoot 'update_daily_snapshots.py') @args
exit $LASTEXITCODE
