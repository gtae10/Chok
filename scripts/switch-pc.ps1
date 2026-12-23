# (UTF-8 BOM 저장) 수집 PC 넘기기 - 수집은 한 번에 한 PC에서만 (docs/DOCKER_DB.md "PC 바꾸기")
#   넘겨주는 PC: powershell -ExecutionPolicy Bypass -File scripts\switch-pc.ps1 give
#     -> 지금 DB를 backup\ 에 덤프해 docker-backup backup 브랜치에 올리고, 이 PC의 예약 작업을 끈다.
#   넘겨받는 PC: powershell -ExecutionPolicy Bypass -File scripts\switch-pc.ps1 take
#     -> docker-backup backup 브랜치의 덤프를 받아 도커 DB에 합친 뒤(이 PC에 없는 행만) 예약 작업을 켠다.
#   두 PC 모두 저장소 옆 폴더에 ..\docker-backup 를 clone 해 둔다 (gh repo clone gtae10/docker-backup).
param([Parameter(Mandatory)][ValidateSet('give', 'take')][string]$Mode)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$task = 'Chok Server'

if ($Mode -eq 'give') {
    & (Join-Path $PSScriptRoot 'backup-db.ps1')
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Disable-ScheduledTask -TaskName $task | Out-Null; "예약 작업 끔: $task" }
    '위에 "docker-backup backup 브랜치에 올림"이 보이면 PC를 끄세요. 경고가 보이면 backup\ 최신 덤프를 다른 방법으로 옮겨야 합니다.'
    exit 0
}

$ErrorActionPreference = 'Continue'   # docker stderr 진행 메시지를 오류로 보지 않게
$priv = Join-Path (Split-Path -Parent $root) 'docker-backup'
if (Test-Path (Join-Path $priv '.git')) {
    New-Item -ItemType Directory -Force (Join-Path $root 'backup') | Out-Null
    # 파이프를 쓰면 archive가 실패해도 tar의 0이 남는다 - 파일로 받아 단계마다 실패를 잡는다
    $tarFile = Join-Path $env:TEMP 'chok-backup.tar'
    cmd /c "git -C ""$priv"" fetch -q origin backup && git -C ""$priv"" archive -o ""$tarFile"" origin/backup chok && ""$env:SystemRoot\System32\tar.exe"" -xf ""$tarFile"" --strip-components=1 -C ""$root\backup"""
    if ($LASTEXITCODE -ne 0) { throw "docker-backup backup 브랜치에서 덤프를 받지 못함" }
} else { "경고: $priv 없음 - backup\ 에 이미 있는 덤프로 합친다" }
cmd /c "docker compose --profile local-db up -d --build"
if ($LASTEXITCODE -ne 0) { throw "compose up 실패 - Docker Desktop이 떠 있는지 확인" }
& (Join-Path $PSScriptRoot 'merge-backup.ps1')
& (Join-Path $PSScriptRoot 'backup-db.ps1')   # 합친 결과를 최신 덤프로
if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
    Enable-ScheduledTask -TaskName $task | Out-Null
} else {
    # 로그인 안 해도 돈다(S4U). 만들기는 관리자 PowerShell에서만 된다
    $a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File scripts\run-once-docker.ps1' -WorkingDirectory $root
    $t = @((New-ScheduledTaskTrigger -Daily -At '08:30'), (New-ScheduledTaskTrigger -Daily -At '18:30'))
    $p = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Limited
    $s = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 3)
    Register-ScheduledTask -TaskName $task -Action $a -Trigger $t -Principal $p -Settings $s -ErrorAction Stop | Out-Null
}
"예약 작업 켬: $task (08:30·18:30). 이제 이 PC가 수집한다."
