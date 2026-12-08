<#
.SYNOPSIS
    EditorialBot Control Center & Daemon Manager (start, stop, restart, status, menu).
#>
param(
    [Parameter(Position = 0)]
    [ValidateSet("start", "stop", "restart", "status", "menu", "tray")]
    [string]$Action = "menu",
    [switch]$Visible,
    [switch]$NoNotification
)

$RootDir = Split-Path -Parent $PSScriptRoot
$PythonExe = "python"
$BotScript = Join-Path $RootDir "shared\scripts\run_editorial_bot.py"
$TrayScript = Join-Path $PSScriptRoot "bot_tray.ps1"
$LogOut = Join-Path $RootDir "bot_daemon.log"
$LogErr = Join-Path $RootDir "bot_daemon_err.log"

function Get-TrayProcesses {
    Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -like "*bot_tray.ps1*" -and $_.Name -like "*powershell*"
    }
}

function Start-TrayIcon {
    $existingTray = @(Get-TrayProcesses)
    if ($existingTray.Count -eq 0 -and (Test-Path $TrayScript)) {
        Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$TrayScript`"" -WindowStyle Hidden
    }
}

function Get-BotProcesses {
    Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -like "*run_editorial_bot.py*" -and $_.Name -like "*python*"
    }
}

function Get-ComfyUIProcess {
    $conn = Get-NetTCPConnection -LocalPort 8188 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($conn) {
        return Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
    }
    return $null
}

function Send-TrayNotification {
    param([string]$Title, [string]$Message)
    if ($NoNotification) { return }
    try {
        Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
        $notify = New-Object System.Windows.Forms.NotifyIcon
        $notify.Icon = [System.Drawing.SystemIcons]::Information
        $notify.BalloonTipIcon = [System.Windows.Forms.ToolTipIcon]::Info
        $notify.BalloonTipTitle = $Title
        $notify.BalloonTipText = $Message
        $notify.Visible = $true
        $notify.ShowBalloonTip(3000)
        Start-Sleep -Milliseconds 300
        $notify.Dispose()
    } catch {
        # Ignore notification errors in headless/restricted sessions
    }
}

function Show-BotStatus {
    $bots = @(Get-BotProcesses)
    $comfy = Get-ComfyUIProcess

    Write-Host ""
    Write-Host "  ==========================================" -ForegroundColor Cyan
    Write-Host "        EditorialBot Control Center" -ForegroundColor Cyan
    Write-Host "  ==========================================" -ForegroundColor Cyan

    if ($bots.Count -gt 0) {
        foreach ($b in $bots) {
            $proc = Get-Process -Id $b.ProcessId -ErrorAction SilentlyContinue
            $ram = if ($proc) { "{0:N1} MB" -f ($proc.WorkingSet64 / 1MB) } else { "N/A" }
            Write-Host "  Telegram Bot : ONLINE  (PID: $($b.ProcessId), RAM: $ram)" -ForegroundColor Green
        }
    } else {
        Write-Host "  Telegram Bot : OFFLINE" -ForegroundColor DarkGray
    }

    if ($comfy) {
        $comfyRam = "{0:N1} MB" -f ($comfy.WorkingSet64 / 1MB)
        Write-Host "  ComfyUI 8188 : ONLINE  (PID: $($comfy.Id), RAM: $comfyRam)" -ForegroundColor Green
    } else {
        Write-Host "  ComfyUI 8188 : OFFLINE (auto-starts on demand)" -ForegroundColor Yellow
    }
    Write-Host "  ==========================================" -ForegroundColor Cyan
    Write-Host ""
}

function Start-Bot {
    param([bool]$ShowWindow = $false)
    Start-TrayIcon
    $existing = @(Get-BotProcesses)
    if ($existing.Count -gt 0) {
        Write-Host "[!] EditorialBot is already running (PID: $($existing[0].ProcessId))." -ForegroundColor Yellow
        return
    }

    if ($ShowWindow) {
        Write-Host "[+] Starting EditorialBot in visible debug window..." -ForegroundColor Green
        Start-Process -FilePath $PythonExe -ArgumentList "`"$BotScript`"" -WorkingDirectory $RootDir
    } else {
        Write-Host "[+] Starting EditorialBot silently in background..." -ForegroundColor Green
        Start-Process -FilePath $PythonExe -ArgumentList "`"$BotScript`"" -WorkingDirectory $RootDir -WindowStyle Hidden -RedirectStandardOutput $LogOut -RedirectStandardError $LogErr
    }

    Start-Sleep -Seconds 2
    $started = @(Get-BotProcesses)
    if ($started.Count -gt 0) {
        $pidVal = $started[0].ProcessId
        Write-Host "[OK] EditorialBot is ONLINE (PID: $pidVal)." -ForegroundColor Green
        Send-TrayNotification -Title "EditorialBot" -Message "Bot iniciado en segundo plano (PID: $pidVal)."
    } else {
        Write-Host "[ERR] Failed to start EditorialBot. Check $LogErr" -ForegroundColor Red
    }
}

function Stop-Bot {
    $processes = @(Get-BotProcesses)
    if ($processes.Count -eq 0) {
        Write-Host "[!] EditorialBot is not currently running." -ForegroundColor Yellow
        return
    }
    foreach ($p in $processes) {
        Write-Host "[+] Stopping EditorialBot process tree (PID: $($p.ProcessId))..." -ForegroundColor Cyan
        & taskkill.exe /F /T /PID $p.ProcessId | Out-Null
    }
    Start-Sleep -Milliseconds 500
    Write-Host "[OK] EditorialBot stopped." -ForegroundColor Green
    Send-TrayNotification -Title "EditorialBot" -Message "Bot detenido."
}

switch ($Action) {
    "start" {
        Start-Bot -ShowWindow:$Visible
    }
    "stop" {
        Stop-Bot
    }
    "restart" {
        Stop-Bot
        Start-Sleep -Seconds 1
        Start-Bot -ShowWindow:$Visible
    }
    "status" {
        Show-BotStatus
    }
    "tray" {
        Start-TrayIcon
    }
    "menu" {
        $Host.UI.RawUI.WindowTitle = "EditorialBot Control Center"
        while ($true) {
            Clear-Host
            Show-BotStatus
            Write-Host "  [1] Start EditorialBot (Silent Background)"
            Write-Host "  [2] Stop EditorialBot"
            Write-Host "  [3] Restart EditorialBot"
            Write-Host "  [4] Refresh Status"
            Write-Host "  [5] Start in Visible Debug Window"
            Write-Host "  [6] View Recent Logs (last 20 lines)"
            Write-Host "  [0] Exit"
            Write-Host ""
            $choice = Read-Host "  Select option"
            switch ($choice) {
                "1" { Start-Bot -ShowWindow:$false; Start-Sleep -Seconds 1 }
                "2" { Stop-Bot; Start-Sleep -Seconds 1 }
                "3" { Stop-Bot; Start-Sleep -Seconds 1; Start-Bot -ShowWindow:$false; Start-Sleep -Seconds 1 }
                "4" { }
                "5" { Start-Bot -ShowWindow:$true; Start-Sleep -Seconds 1 }
                "6" {
                    Write-Host ""
                    if (Test-Path $LogOut) {
                        Write-Host "--- STDOUT ($LogOut) ---" -ForegroundColor Cyan
                        Get-Content $LogOut -Tail 15
                    }
                    if (Test-Path $LogErr) {
                        Write-Host "--- STDERR ($LogErr) ---" -ForegroundColor Yellow
                        Get-Content $LogErr -Tail 15
                    }
                    Write-Host ""
                    Read-Host "Press Enter to continue"
                }
                "0" { return }
                default { Write-Host "Invalid option." -ForegroundColor Red; Start-Sleep -Seconds 1 }
            }
        }
    }
}
