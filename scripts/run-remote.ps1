# (UTF-8 BOM 저장) 노트북용: 이 PC(g-tae-10)의 도커 DB에 Tailscale로 붙어 수집·분석 1회 (docs/REMOTE_DB.md)
# 종료 코드 0 성공, 3 = 다른 PC가 수집 중이라 건너뜀. 백업은 DB가 있는 PC의 예약 실행이 뜬다.
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
docker compose --env-file .env --env-file remote-db.env run --rm --build app --run-once
exit $LASTEXITCODE
