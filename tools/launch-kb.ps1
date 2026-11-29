# 启动 kb-agent 的网页版：没起就起一个，然后开浏览器
$ErrorActionPreference = 'SilentlyContinue'
$root = 'D:\work\workspace\kb-agent'
$kb = Join-Path $root '.venv\Scripts\kb.exe'
$url = 'http://127.0.0.1:8000'

function Test-Port([string]$target, [int]$port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($target, $port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(400, $false)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch { return $false } finally { $client.Close() }
}

if (-not (Test-Port '127.0.0.1' 8000)) {
    # 空闲多久自动退出（秒）：1800 = 30 分钟；设 0 就一直挂着
    if (-not $env:KB_WEB_IDLE_SEC) { $env:KB_WEB_IDLE_SEC = '1800' }
    Start-Process -FilePath $kb -ArgumentList @('serve', '--port', '8000') -WorkingDirectory $root -WindowStyle Hidden
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 300
        if (Test-Port '127.0.0.1' 8000) { break }
    }
}
Start-Process $url
