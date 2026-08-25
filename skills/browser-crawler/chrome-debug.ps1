# 디버깅 포트로 크롬 띄우기 (윈도우)
#   powershell -ExecutionPolicy Bypass -File chrome-debug.ps1 [URL]
#
# 전용 프로필(%USERPROFILE%\ChromeDebug)을 씁니다.
# Chrome 136+ 는 평소 쓰던 기본 프로필로는 원격 디버깅을 거부하기 때문입니다.
# 이 창에서 네이버에 한 번만 로그인해 두면 다음부터 세션이 유지됩니다.

param([string]$Url = "")

$ErrorActionPreference = "Stop"
$Port    = if ($env:CRAWLER_PORT)    { $env:CRAWLER_PORT }    else { 9222 }
$UserDataDir = if ($env:CRAWLER_PROFILE) { $env:CRAWLER_PROFILE } else { Join-Path $env:USERPROFILE "ChromeDebug" }

function Test-Port {
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:$Port/json/version" -TimeoutSec 2 | Out-Null
        return $true
    } catch { return $false }
}

if (Test-Port) {
    Write-Host "이미 포트 $Port 로 열려 있습니다."
    exit 0
}

# 크롬은 설치 방식(내 계정 / 전체 사용자)에 따라 자리가 다르다. 없으면 엣지로도 된다.
$candidates = @(
    (Join-Path $env:LOCALAPPDATA        "Google\Chrome\Application\chrome.exe"),
    (Join-Path $env:ProgramFiles        "Google\Chrome\Application\chrome.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Google\Chrome\Application\chrome.exe"),
    (Join-Path ${env:ProgramFiles(x86)} "Microsoft\Edge\Application\msedge.exe"),
    (Join-Path $env:ProgramFiles        "Microsoft\Edge\Application\msedge.exe")
)
$chrome = $candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1

if (-not $chrome) {
    Write-Error "크롬을 찾지 못했습니다. 찾아본 곳:`n$($candidates -join "`n")"
    exit 1
}

New-Item -ItemType Directory -Force -Path $UserDataDir | Out-Null

$ChromeArgs = @(
    "--remote-debugging-port=$Port",
    "--user-data-dir=$UserDataDir",
    "--no-first-run",
    "--no-default-browser-check"
)
if ($Url) { $ChromeArgs += $Url }

Start-Process -FilePath $chrome -ArgumentList $ChromeArgs | Out-Null

for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    if (Test-Port) {
        Write-Host "크롬이 디버깅 포트 $Port 로 열렸습니다."
        Write-Host "  브라우저: $chrome"
        Write-Host "  프로필  : $UserDataDir"
        Write-Host ""
        Write-Host "이 창에서 네이버에 로그인해 두세요. 카페 수집에 필요합니다."
        exit 0
    }
}

Write-Error "크롬은 실행했지만 포트 $Port 가 열리지 않았습니다."
exit 1
