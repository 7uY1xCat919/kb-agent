# 关掉 kb-agent 网页版（停掉占用 8000 端口的那个进程）
$conn = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($conn) {
    Stop-Process -Id $conn.OwningProcess -Force
    "已停止：PID $($conn.OwningProcess)"
} else {
    "8000 端口上没有服务在跑"
}
