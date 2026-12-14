# (UTF-8 BOM 저장 - Windows PowerShell 5.1이 한글을 깨뜨리지 않게)
# 다른 PC가 대신 수집한 덤프(backup\*.sql.gz)를 이 PC 도커 DB(chok)에 합친다.
#   powershell -ExecutionPolicy Bypass -File scripts\merge-backup.ps1 [덤프 경로]   (생략하면 backup\ 의 최신 파일)
# 덤프를 임시 DB chok_merge에 풀고, 테이블마다 "같은 날짜·종목 기록이 이 PC에 없는 행"만 넣는다.
# 이 PC에 이미 있는 행은 건드리지 않는다(이 PC 기록 우선). id는 새로 매긴다. 여러 번 돌려도 중복되지 않는다.
param([string]$Dump)
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
if (-not $Dump) {
    $Dump = (Get-ChildItem (Join-Path $root 'backup') -Filter 'chok-*.sql.gz' | Sort-Object Name -Descending | Select-Object -First 1).FullName
}
if (-not $Dump -or -not (Test-Path $Dump)) { throw "덤프 파일이 없음: $Dump" }

# 테이블 -> 같은 기록을 가리는 열 (자연 키)
$keys = [ordered]@{
    stocks                = 'ticker'
    market_indicators     = 'trade_date'
    price_history         = 'ticker,trade_date'
    short_balance         = 'ticker,trade_date'
    technical_scores      = 'ticker,calc_date'
    signal_snapshots      = 'trade_date,ticker,signal_name'
    tag_snapshots         = 'snap_date,ticker,tag'
    recommendations       = 'ticker,rec_date'
    news_sentiment        = 'ticker,news_date,headline'
    performance_snapshots = 'snapshot_date,ticker'
    stock_reports         = 'ticker'
    feedback_logs         = 'conversation_id,created_at'
}

function Invoke-Sql([string]$sql) {
    # 비밀번호는 컨테이너 안 환경변수로만 쓴다
    $sql | docker exec -i chok-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N --default-character-set=utf8mb4 2>/tmp/merge.err; r=$?; grep -v Using /tmp/merge.err >&2; exit $r'
    if ($LASTEXITCODE -ne 0) { throw "SQL 실패: $($sql.Substring(0, [math]::Min(120, $sql.Length)))" }
}

docker cp $Dump chok-mysql:/tmp/merge.sql.gz | Out-Null
if ($LASTEXITCODE -ne 0) { throw "덤프 복사 실패" }
Invoke-Sql 'DROP DATABASE IF EXISTS chok_merge; CREATE DATABASE chok_merge CHARACTER SET utf8mb4;'
docker exec chok-mysql sh -c 'gunzip -c /tmp/merge.sql.gz | mysql -uroot -p"$MYSQL_ROOT_PASSWORD" --default-character-set=utf8mb4 chok_merge 2>/tmp/load.err; r=$?; grep -v Using /tmp/load.err >&2; exit $r'
if ($LASTEXITCODE -ne 0) { Invoke-Sql 'DROP DATABASE IF EXISTS chok_merge;'; throw "덤프 풀기 실패" }
"덤프 풀기 완료: $(Split-Path -Leaf $Dump)"

try {
    foreach ($t in $keys.Keys) {
        # 양쪽에 다 있는 열만, 자동 id는 빼고
        $cols = Invoke-Sql "SELECT GROUP_CONCAT(c.COLUMN_NAME ORDER BY c.ORDINAL_POSITION) FROM information_schema.COLUMNS c JOIN information_schema.COLUMNS m ON m.TABLE_SCHEMA='chok_merge' AND m.TABLE_NAME=c.TABLE_NAME AND m.COLUMN_NAME=c.COLUMN_NAME WHERE c.TABLE_SCHEMA='chok' AND c.TABLE_NAME='$t' AND c.EXTRA NOT LIKE '%auto_increment%';"
        $cols = "$cols".Trim()
        if (-not $cols -or $cols -eq 'NULL') { "건너뜀: $t (덤프에 없음)"; continue }
        $sel = ($cols -split ',' | ForEach-Object { "m.$_" }) -join ','
        $match = ($keys[$t] -split ',' | ForEach-Object { "c.$_ = m.$_" }) -join ' AND '
        $n = Invoke-Sql "INSERT IGNORE INTO chok.$t ($cols) SELECT $sel FROM chok_merge.$t m WHERE NOT EXISTS (SELECT 1 FROM chok.$t c WHERE $match); SELECT ROW_COUNT();"
        "$t : $("$n".Trim())행 추가"
    }
} finally {
    Invoke-Sql 'DROP DATABASE IF EXISTS chok_merge;'
    docker exec chok-mysql rm -f /tmp/merge.sql.gz | Out-Null
}
"합치기 완료"
