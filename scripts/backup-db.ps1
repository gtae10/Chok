# (UTF-8 BOM 저장 - Windows PowerShell 5.1이 한글을 깨뜨리지 않게)
# Chok DB 전체 덤프 (도커 MySQL chok-mysql) -> backup\chok-YYYYMMDD-HHmm.sql.gz, 최근 7개만 남김
# - 저장소 옆 폴더 ..\Chok-private(비공개 저장소)이 있으면 최신 덤프를 그 저장소 backup 브랜치에 올린다
# - docker compose --profile local-db 가 빈 볼륨으로 처음 뜰 때 backup\ 의 *.sql.gz 를 이름순으로 불러온다
#   (덤프마다 DROP TABLE을 포함하므로 마지막 = 최신 덤프가 남는다)
# 덤프·압축은 컨테이너 안에서 하고 파일만 꺼낸다 - 비밀번호가 이 PC 명령줄·출력에 나오지 않고,
# PowerShell 파이프가 바이너리를 깨뜨리지 않는다.
$ErrorActionPreference = 'Continue'   # docker stderr를 오류로 보지 않게, 실패는 종료 코드로 판단(throw)
$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root 'backup'
New-Item -ItemType Directory -Force $dir | Out-Null
$name = 'chok-' + (Get-Date -Format 'yyyyMMdd-HHmm') + '.sql.gz'

docker exec chok-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --no-tablespaces --set-gtid-purged=OFF --default-character-set=utf8mb4 --routines --triggers chok 2>/tmp/dump.err | gzip > /tmp/chok.sql.gz && test -s /tmp/chok.sql.gz && ! grep -qi error /tmp/dump.err'
if ($LASTEXITCODE -ne 0) { throw "mysqldump 실패 ($LASTEXITCODE) - docker exec chok-mysql cat /tmp/dump.err 로 확인" }
docker cp chok-mysql:/tmp/chok.sql.gz (Join-Path $dir $name) | Out-Null
if ($LASTEXITCODE -ne 0) { throw "덤프 파일 복사 실패" }
$size = (Get-Item (Join-Path $dir $name)).Length
if ($size -lt 1MB) { throw "덤프가 너무 작음 ($size 바이트) - 확인 필요: $name" }

Get-ChildItem $dir -Filter 'chok-*.sql.gz' | Sort-Object Name -Descending | Select-Object -Skip 7 | Remove-Item
"백업 완료: $name ($([math]::Round($size / 1MB, 1)) MB)"

# 다른 PC·GitHub에도 남긴다. backup 브랜치는 항상 커밋 하나(최신 덤프 하나)로 강제 push -
# 하루 2번 9MB씩 기록에 쌓이면 저장소가 금방 GB 단위가 된다. 실패해도 로컬 백업은 끝났으니 경고만 남긴다.
$priv = Join-Path (Split-Path -Parent $root) 'Chok-private'
if (-not (Test-Path (Join-Path $priv '.git'))) { "경고: $priv 없음 - 덤프를 GitHub에 올리지 않음"; return }
$env:GIT_INDEX_FILE = Join-Path $env:TEMP 'chok-backup.index'   # 저장소의 작업 상태는 건드리지 않는다
Remove-Item $env:GIT_INDEX_FILE -ErrorAction SilentlyContinue
$blob = git -C $priv hash-object -w (Join-Path $dir $name)
git -C $priv update-index --add --cacheinfo "100644,$blob,$name"
$commit = git -C $priv commit-tree (git -C $priv write-tree) -m "dump $name"
Remove-Item Env:GIT_INDEX_FILE
# 빈 값이면 push가 "origin :refs/heads/backup" = 원격 백업 브랜치 삭제가 된다
if ($commit -notmatch '^[0-9a-f]{40}$') { "경고: 백업 커밋 생성 실패 - push 안 함 (원격 backup 브랜치는 그대로)"; return }
# cmd로 붙인다 - PowerShell 5.1에서 git stderr를 2>&1 하면 오류 레코드로 바뀐다
cmd /c "git -C ""$priv"" push -q --force origin $($commit):refs/heads/backup 2>&1"
if ($LASTEXITCODE -eq 0) { "Chok-private backup 브랜치에 올림: $name" } else { "경고: Chok-private push 실패 ($LASTEXITCODE) - 다음 실행에서 다시 올린다" }
# 올리고 남은 로컬 덤프 객체 정리 - push가 남긴 reflog가 붙잡고 있어 먼저 비운다 (안 하면 하루 18MB씩 쌓임)
git -C $priv reflog expire --expire-unreachable=now --all
git -C $priv prune --expire=now
