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

    # 켜져 있는 PC가 수집한다 (데스크톱·노트북 공통). docker-backup backup 브랜치의 다른 PC 덤프를 먼저 합치고,
    # 그 덤프가 2시간 안에 올라왔으면 이번 회차는 그 PC가 이미 돌았으니 건너뛴다.
    # ponytail: 두 PC가 같은 시각에 켜져 있으면 둘 다 돌 수 있다 - 기록은 자연 키로 합쳐져 중복되지 않는다
    $skip = $false
    $priv = Join-Path (Split-Path -Parent $root) 'docker-backup'
    if (Test-Path (Join-Path $priv '.git')) {
        cmd /c "git -C ""$priv"" fetch -q origin backup 2>nul"
        $remote = git -C $priv ls-tree --name-only origin/backup chok/ | Select-Object -First 1
        $me = "-$($env:COMPUTERNAME.ToLower()).sql.gz"
        if ($remote -and -not $remote.EndsWith($me)) {
            $file = Join-Path $root ('backup\' + (Split-Path -Leaf $remote))
            if (-not (Test-Path $file)) {
                $tarFile = Join-Path $env:TEMP 'chok-sync.tar'
                cmd /c "git -C ""$priv"" archive -o ""$tarFile"" origin/backup chok && ""$env:SystemRoot\System32\tar.exe"" -xf ""$tarFile"" --strip-components=1 -C ""$root\backup"""
                if ($LASTEXITCODE -ne 0) { throw "다른 PC 덤프를 받지 못함 - 합치지 않고 수집하면 기록이 갈라진다" }
                & (Join-Path $PSScriptRoot 'merge-backup.ps1') $file | ForEach-Object { Write-Log $_ }
            }
            # 수집 시각은 덤프 이름(chok-yyyyMMdd-HHmm-pc)에서 읽는다 - backup 커밋은 세 프로젝트가 같이 써서
            # 다른 프로젝트 백업이 올라가도 커밋 시각이 바뀐다. 이름을 못 읽으면 건너뛰지 않는다
            $age = 99
            if ($remote -match 'chok-(\d{8}-\d{4})') { $age = ((Get-Date) - [datetime]::ParseExact($Matches[1], 'yyyyMMdd-HHmm', $null)).TotalHours }
            if ($age -lt 2) { $skip = $true; Write-Log "다른 PC가 $([math]::Round($age, 1))시간 전에 수집함 ($remote) - 이번 회차 건너뜀" }
        }
    } else { Write-Log "경고: $priv 없음 - 다른 PC 기록을 합치지 않고 수집" }
    if ($skip) { Write-Log '=== 끝 (종료 코드 0, 건너뜀) ==='; exit 0 }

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
