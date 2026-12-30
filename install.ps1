param(
    [string]$InstallDir = "",
    [switch]$NoShortcuts,
    [switch]$Launch
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo = "yvesory/jcc-assistant"
$AppName = "JCC Assistant"
$LegacyAppName = "金铲铲助手"
$ExeName = "JCC Assistant.exe"
$FallbackUrl = "https://github.com/$Repo/releases/download/v1.1.0/jcc-assistant-v1.1.0-win64.zip"

if ([string]::IsNullOrWhiteSpace($InstallDir)) {
    $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\$AppName"
}

Write-Host "[1/4] 正在获取最新版本下载地址..." -ForegroundColor Cyan
$DownloadUrl = $FallbackUrl
$Tag = "v1.1.0"
try {
    $ApiUrl = "https://api.github.com/repos/$Repo/releases/latest"
    $Release = Invoke-RestMethod -Uri $ApiUrl -Headers @{ "User-Agent" = "jcc-assistant-installer" } -TimeoutSec 15
    if ($Release.tag_name) { $Tag = $Release.tag_name }
    $Asset = $Release.assets | Where-Object { $_.name -like "*-win64.zip" } | Select-Object -First 1
    if ($Asset -and $Asset.browser_download_url) {
        $DownloadUrl = $Asset.browser_download_url
    }
} catch {
    Write-Host "  API 查询失败，回退至默认直链: $FallbackUrl" -ForegroundColor Yellow
}
Write-Host "  版本: $Tag"
Write-Host "  地址: $DownloadUrl"

# 关闭正在运行的旧实例（含旧版中文名），避免文件被占用
Get-Process -Name $AppName, $LegacyAppName -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

$TempRoot = Join-Path $env:TEMP ("jcc-install-" + [Guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TempRoot "package.zip"
$ExtractDir = Join-Path $TempRoot "extract"
New-Item -ItemType Directory -Path $ExtractDir -Force | Out-Null

try {
    Write-Host "[2/4] 正在下载免安装压缩包（约 113 MB）..." -ForegroundColor Cyan
    $CurlExe = Get-Command "curl.exe" -ErrorAction SilentlyContinue
    if ($CurlExe) {
        & $CurlExe.Source -fL --retry 3 --connect-timeout 20 --max-time 300 -sS -o $ZipPath $DownloadUrl
        if ($LASTEXITCODE -ne 0) {
            throw "curl 下载失败（退出码 $LASTEXITCODE）"
        }
    } else {
        $WebClient = New-Object System.Net.WebClient
        $WebClient.Headers.Add("User-Agent", "jcc-assistant-installer")
        $WebClient.DownloadFile($DownloadUrl, $ZipPath)
    }

    Write-Host "[3/4] 正在解压并安装到: $InstallDir" -ForegroundColor Cyan
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $ExtractDir)

    $SourceDir = Join-Path $ExtractDir $AppName
    if (-not (Test-Path (Join-Path $SourceDir $ExeName))) {
        $Found = Get-ChildItem -Path $ExtractDir -Recurse -Filter $ExeName | Select-Object -First 1
        if (-not $Found) {
            throw "压缩包中未找到 $ExeName"
        }
        $SourceDir = $Found.DirectoryName
    }

    if (-not (Test-Path $InstallDir)) {
        New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
    }

    # 覆盖主程序与依赖目录，保留已有 cache/data/logs
    $TargetInternal = Join-Path $InstallDir "_internal"
    if (Test-Path $TargetInternal) {
        Remove-Item -Path $TargetInternal -Recurse -Force
    }
    Copy-Item -Path (Join-Path $SourceDir $ExeName) -Destination (Join-Path $InstallDir $ExeName) -Force
    Copy-Item -Path (Join-Path $SourceDir "_internal") -Destination $TargetInternal -Recurse -Force

    $TargetExe = Join-Path $InstallDir $ExeName
    if (-not (Test-Path $TargetExe)) {
        throw "安装失败，未找到: $TargetExe"
    }

    Write-Host "[4/4] 正在配置快捷方式..." -ForegroundColor Cyan
    $DesktopLnk = ""
    $StartMenuLnk = ""
    if (-not $NoShortcuts) {
        $Wsh = New-Object -ComObject WScript.Shell
        $DesktopDir = [Environment]::GetFolderPath("Desktop")
        $StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"

        $DesktopLnk = Join-Path $DesktopDir "$AppName.lnk"
        $Sc1 = $Wsh.CreateShortcut($DesktopLnk)
        $Sc1.TargetPath = $TargetExe
        $Sc1.WorkingDirectory = $InstallDir
        $Sc1.IconLocation = "$TargetExe,0"
        $Sc1.Description = "JCC Assistant by yvesory"
        $Sc1.Save()

        $StartMenuLnk = Join-Path $StartMenuDir "$AppName.lnk"
        $Sc2 = $Wsh.CreateShortcut($StartMenuLnk)
        $Sc2.TargetPath = $TargetExe
        $Sc2.WorkingDirectory = $InstallDir
        $Sc2.IconLocation = "$TargetExe,0"
        $Sc2.Description = "JCC Assistant by yvesory"
        $Sc2.Save()

        # 清理旧版中文名快捷方式，避免重复图标
        Remove-Item -Path (Join-Path $DesktopDir "$LegacyAppName.lnk") -Force -ErrorAction SilentlyContinue
        Remove-Item -Path (Join-Path $StartMenuDir "$LegacyAppName.lnk") -Force -ErrorAction SilentlyContinue
    }

    Write-Host ""
    Write-Host "安装完成！JCC Assistant $Tag by yvesory" -ForegroundColor Green
    Write-Host "项目主页: https://github.com/$Repo"
    Write-Host "INSTALLED_EXE=$TargetExe"
    if (-not $NoShortcuts) {
        Write-Host "DESKTOP_SHORTCUT=$DesktopLnk"
        Write-Host "STARTMENU_SHORTCUT=$StartMenuLnk"
    }

    if ($Launch) {
        Start-Process -FilePath $TargetExe -WorkingDirectory $InstallDir
    }
} finally {
    if (Test-Path $TempRoot) {
        Remove-Item -Path $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
