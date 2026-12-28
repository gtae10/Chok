# (UTF-8 BOM 저장)
# 예약 작업 "Chok Server"가 08:30·18:30에 실행한다: 이미지 갱신 -> 수집·분석 1회 -> DB 백업
# 출력은 logs\run-docker.out (UTF-8). 종료 코드 0 = 성공 - 작업 스케줄러의 LastTaskResult로 확인한다.
# Docker Desktop이 떠 있어야 한다 (Windows 로그인 시 자동 시작).
# 외부 명령(docker)의 stderr 진행 메시지를 오류로 보지 않게 Continue, 실패는 종료 코드로 판단
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$log = Join-Path $root 'logs\run-docker.out'
function Write-Log($msg) { "$(Get-Date -Format 's') $msg" | Out-File $log -Append -Encoding utf8 }

$code = 1
try {
    Write-Log '=== 시작 ==='
    # Docker 엔진이 꺼져 있으면 Docker Desktop을 켜고 최대 3분 기다린다 (재부팅 직후 대비)
    cmd /c "docker info >nul 2>&1"
    if ($LASTEXITCODE -ne 0) {
        Write-Log 'Docker 엔진 꺼짐 - Docker Desktop 시작'
        Start-Process "$env:ProgramFiles\Docker\Docker\Docker Desktop.exe"
        for ($i = 0; $i -lt 36; $i++) { Start-Sleep 5; cmd /c "docker info >nul 2>&1"; if ($LASTEXITCODE -eq 0) { break } }
    }
    # cmd로 붙인다 - PowerShell 5.1의 >> 는 UTF-16으로 써서 로그 인코딩이 섞인다
    cmd /c "docker compose --profile local-db up -d --build >> ""$log"" 2>&1"   # 코드가 바뀌었으면 다시 빌드, 웹도 새 이미지로
    if ($LASTEXITCODE -ne 0) {
        # 재부팅 뒤엔 빌드 캐시가 비어 PyPI·Maven 일시 끊김(429 등)으로 첫 빌드가 실패하곤 한다 - 1분 뒤 한 번만 다시
        Write-Log "compose up 실패 ($LASTEXITCODE) - 60초 뒤 다시 시도"
        Start-Sleep 60
        cmd /c "docker compose --profile local-db up -d --build >> ""$log"" 2>&1"
    }
    if ($LASTEXITCODE -ne 0) { throw "compose up 실패 ($LASTEXITCODE) - Docker Desktop이 떠 있는지 확인" }
    cmd /c "docker compose --profile local-db run --rm --no-deps app --run-once >> ""$log"" 2>&1"
    $code = $LASTEXITCODE
    Write-Log "수집·분석 종료 코드 $code"
    try { & (Join-Path $PSScriptRoot 'backup-db.ps1') | ForEach-Object { Write-Log $_ } }   # 수집이 실패해도 백업은 뜬다
    catch { Write-Log "백업 실패: $($_.Exception.Message)"; if ($code -eq 0) { $code = 2 } }
} catch {
    Write-Log "오류: $($_.Exception.Message)"
    $code = 1
}
Write-Log "=== 끝 (종료 코드 $code) ==="
exit $code
