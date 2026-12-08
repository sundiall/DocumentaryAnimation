<#
.SYNOPSIS
    Persistent System Tray icon for EditorialBot (@Sundiall_edit_bot).
    Runs independently of any IDE and provides quick status, start/stop/restart, logs, and Control Center access.
#>
$ErrorActionPreference = "SilentlyContinue"

$RootDir = Split-Path -Parent $PSScriptRoot
$ManageScript = Join-Path $PSScriptRoot "manage_bot.ps1"
$LogOut = Join-Path $RootDir "bot_daemon.log"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

# Single-instance mutex so only one tray icon runs at a time
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\SundiallEditorialBotTrayMutex", [ref]$createdNew)
if (-not $createdNew) {
    exit 0
}

# Win32 DestroyIcon to prevent GDI handle leaks when updating tray icons
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public class TrayIconNative {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool DestroyIcon(IntPtr hIcon);
}
"@

function New-StatusIcon {
    param([bool]$IsOnline)
    $bmp = New-Object System.Drawing.Bitmap(32, 32)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.Clear([System.Drawing.Color]::Transparent)

    $bgColor = if ($IsOnline) { [System.Drawing.Color]::FromArgb(255, 16, 185, 129) } else { [System.Drawing.Color]::FromArgb(255, 220, 38, 38) }
    $brush = New-Object System.Drawing.SolidBrush($bgColor)
    $g.FillEllipse($brush, 2, 2, 28, 28)

    $pen = New-Object System.Drawing.Pen([System.Drawing.Color]::White, 2)
    $g.DrawEllipse($pen, 2, 2, 28, 28)

    $font = New-Object System.Drawing.Font("Segoe UI", 13, [System.Drawing.FontStyle]::Bold)
    $textBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::White)
    $sf = New-Object System.Drawing.StringFormat
    $sf.Alignment = [System.Drawing.StringAlignment]::Center
    $sf.LineAlignment = [System.Drawing.StringAlignment]::Center
    $g.DrawString("S", $font, $textBrush, (New-Object System.Drawing.RectangleF(0, 1, 32, 32)), $sf)

    $hIcon = $bmp.GetHicon()
    $icon = [System.Drawing.Icon]::FromHandle($hIcon)
    $cloned = [System.Drawing.Icon]$icon.Clone()

    [TrayIconNative]::DestroyIcon($hIcon) | Out-Null
    $font.Dispose()
    $textBrush.Dispose()
    $sf.Dispose()
    $pen.Dispose()
    $brush.Dispose()
    $g.Dispose()
    $bmp.Dispose()

    return $cloned
}

function Get-BotPid {
    $proc = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -like "*run_editorial_bot.py*" -and $_.Name -like "*python*"
    } | Select-Object -First 1
    if ($proc) { return $proc.ProcessId }
    return $null
}

function Is-ComfyOnline {
    $conn = Get-NetTCPConnection -LocalPort 8188 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    return ($null -ne $conn)
}

function Invoke-ManageAction {
    param([string]$Action)
    Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$ManageScript`" -Action $Action -NoNotification" -WindowStyle Hidden
}

$iconOnline = New-StatusIcon -IsOnline $true
$iconOffline = New-StatusIcon -IsOnline $false

$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip

$itemStatus = New-Object System.Windows.Forms.ToolStripMenuItem("EditorialBot: Verificando...")
$itemStatus.Enabled = $false

$itemComfy = New-Object System.Windows.Forms.ToolStripMenuItem("ComfyUI 8188: Verificando...")
$itemComfy.Enabled = $false

$itemStart = New-Object System.Windows.Forms.ToolStripMenuItem("Iniciar Bot")
$itemRestart = New-Object System.Windows.Forms.ToolStripMenuItem("Reiniciar Bot")
$itemStop = New-Object System.Windows.Forms.ToolStripMenuItem("Detener Bot")
$itemControl = New-Object System.Windows.Forms.ToolStripMenuItem("Abrir Control Center")
$itemLogs = New-Object System.Windows.Forms.ToolStripMenuItem("Ver Logs (bot_daemon.log)")
$itemExitTray = New-Object System.Windows.Forms.ToolStripMenuItem("Ocultar Icono (dejar bot activo)")
$itemStopAndExit = New-Object System.Windows.Forms.ToolStripMenuItem("Detener Bot y Salir")

$menu.Items.Add($itemStatus) | Out-Null
$menu.Items.Add($itemComfy) | Out-Null
$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$menu.Items.Add($itemStart) | Out-Null
$menu.Items.Add($itemRestart) | Out-Null
$menu.Items.Add($itemStop) | Out-Null
$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$menu.Items.Add($itemControl) | Out-Null
$menu.Items.Add($itemLogs) | Out-Null
$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$menu.Items.Add($itemExitTray) | Out-Null
$menu.Items.Add($itemStopAndExit) | Out-Null

$notify.ContextMenuStrip = $menu

$script:lastOnlineState = $null

$updateStatus = {
    $botPid = Get-BotPid
    $isOnline = ($null -ne $botPid)
    $comfyUp = Is-ComfyOnline

    if ($isOnline) {
        $itemStatus.Text = "EditorialBot: ONLINE (PID: $botPid)"
        $notify.Text = "EditorialBot (@Sundiall_edit_bot) - ONLINE"
        if ($script:lastOnlineState -ne $true) {
            $notify.Icon = $iconOnline
        }
    } else {
        $itemStatus.Text = "EditorialBot: OFFLINE"
        $notify.Text = "EditorialBot (@Sundiall_edit_bot) - OFFLINE"
        if ($script:lastOnlineState -ne $false) {
            $notify.Icon = $iconOffline
        }
    }
    $script:lastOnlineState = $isOnline

    $itemStart.Enabled = (-not $isOnline)
    $itemStop.Enabled = $isOnline
    $itemComfy.Text = if ($comfyUp) { "ComfyUI 8188: ONLINE" } else { "ComfyUI 8188: OFFLINE" }
}

& $updateStatus

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 5000
$timer.Add_Tick($updateStatus)
$timer.Start()

$itemStart.Add_Click({
    Invoke-ManageAction -Action "start"
})

$itemRestart.Add_Click({
    Invoke-ManageAction -Action "restart"
})

$itemStop.Add_Click({
    Invoke-ManageAction -Action "stop"
})

$itemControl.Add_Click({
    Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$ManageScript`" -Action menu"
})

$itemLogs.Add_Click({
    if (Test-Path $LogOut) {
        Start-Process -FilePath "notepad.exe" -ArgumentList "`"$LogOut`""
    }
})

$notify.Add_DoubleClick({
    Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$ManageScript`" -Action menu"
})

$cleanupAndExit = {
    $timer.Stop()
    $timer.Dispose()
    $notify.Visible = $false
    $notify.Dispose()
    $iconOnline.Dispose()
    $iconOffline.Dispose()
    $mutex.ReleaseMutex()
    $mutex.Dispose()
    [System.Windows.Forms.Application]::Exit()
}

$itemExitTray.Add_Click($cleanupAndExit)

$itemStopAndExit.Add_Click({
    $botPid = Get-BotPid
    if ($botPid) {
        & taskkill.exe /F /T /PID $botPid | Out-Null
    }
    & $cleanupAndExit
})

[System.Windows.Forms.Application]::Run()
