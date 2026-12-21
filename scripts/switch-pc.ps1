# (UTF-8 BOM 저장) 수집 PC 넘기기 - 수집은 한 번에 한 PC에서만 (docs/DOCKER_DB.md "PC 바꾸기")
#   넘겨주는 PC: powershell -ExecutionPolicy Bypass -File scripts\switch-pc.ps1 give
#     -> 지금 DB를 backup\ 에 덤프하고 이 PC의 예약 작업을 끈다. OneDrive 업로드가 끝난 뒤 PC를 끈다.
#   넘겨받는 PC: powershell -ExecutionPolicy Bypass -File scripts\switch-pc.ps1 take
#     -> 도커 DB를 띄우고 backup\ 최신 덤프를 합친 뒤(이 PC에 없는 행만) 예약 작업을 켠다.
param([Parameter(Mandatory)][ValidateSet('give', 'take')][string]$Mode)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$task = 'Chok Server'

if ($Mode -eq 'give') {
    & (Join-Path $PSScriptRoot 'backup-db.ps1')
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) { Disable-ScheduledTask -TaskName $task | Out-Null; "예약 작업 끔: $task" }
    'OneDrive 아이콘에서 업로드가 끝난 것을 확인하고 PC를 끄세요.'
    exit 0
}

$ErrorActionPreference = 'Continue'   # docker stderr 진행 메시지를 오류로 보지 않게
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
