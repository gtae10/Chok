# 운영: 도커 MySQL + 로컬 백업

2026-12-14부터 운영 DB는 **도커 MySQL(`chok-mysql`, 볼륨 `chok-mysql-data`)** 이다.
로컬 MySQL80 서비스와 Aiven(클라우드)은 쓰지 않는다. Aiven은 2026-12-14에 삭제했다.

## 자동 실행

작업 스케줄러 `Chok Server`가 08:30·18:30에 `scripts\run-once-docker.ps1`를 실행한다.

1. `docker compose --profile local-db up -d --build`: MySQL과 웹 화면(8080)을 띄우고 이미지를 갱신한다.
2. `docker compose ... run --rm --no-deps app --run-once`: 수집·분석을 한 번 돌리고 끝난다.
3. `scripts\backup-db.ps1`: 덤프를 `backup\chok-YYYYMMDD-HHmm.sql.gz`로 저장하고 최근 7개만 남긴다.

로그는 `logs\run-docker.out`(스크립트), `logs\chok.log`(앱)에 남는다.
종료 코드는 0이면 성공, 1이면 수집·분석 실패, 2면 백업 실패다.
최신 덤프는 비공개 저장소 `gtae10/docker-backup`의 `backup` 브랜치에도 올라간다(저장소 옆 폴더 `..\docker-backup`가 있을 때). 이 브랜치는 항상 커밋 하나, 최신 덤프 하나만 둔다. OneDrive는 쓰지 않는다.

설정은 `src/main/resources/application.properties`를 컨테이너에 읽기 전용으로 붙여 쓴다(API 키, `ddl-auto=update`).
KRX·DART 키는 `.env`에서 넘긴다.
PC에서 직접 돌리는 파이썬 스크립트(`evaluate_tags.py` 등)는 도커 MySQL의 포트 3307로 붙는다. 환경변수는 `DB_PORT=3307`, `DB_PASSWORD=<MYSQL_ROOT_PASSWORD>`로 준다.
로컬 MySQL80 서비스는 2026-12-14에 멈추고 시작 유형을 수동으로 바꿨다. 지우지는 않았다.

## KRX 차단 대비

`python-collector/krx_guard.py`가 KRX 요청을 모두 감싼다. 결정 기록은 PROJECT_PLAN D35에 있다.

- 차단 페이지를 보면 `python-collector/data/krx_blocked_until.txt`에 24시간 뒤 시각을 적는다. 그때까지 시세, 공매도, 기관 수급 수집은 요청 없이 건너뛴다. 이때 실행은 실패(종료 코드 1)로 남는다.
- 차단이 일찍 풀렸으면 그 파일을 지우면 다음 실행부터 다시 받는다.
- 확인용 실행에서는 `CHOK_KRX_OFFLINE=1`을 줘서 KRX 요청을 보내지 않는다. pykrx는 import만 해도 로그인한다.

## 규칙

1. **켜져 있는 PC가 수집한다(2026-12-29~).** 두 PC 모두 예약 작업을 켜 둔다. `run-once-docker.ps1`이 실행 때마다 이렇게 한다.
   - docker-backup `backup` 브랜치에서 다른 PC의 최신 덤프를 받아 합친다(없는 행만 넣는다).
   - 그 덤프가 2시간 안에 올라왔으면 다른 PC가 이번 회차를 이미 돌린 것이니 건너뛴다.
   - 끝나면 자기 덤프를 올린다. 덤프 이름 끝의 PC 이름(`-<컴퓨터명>.sql.gz`)으로 누구 덤프인지 가린다.
   - 태그 기록(`tag_snapshots`)은 분석을 돌린 날만 쌓이고 소급해서 채우지 않으므로, 어느 PC든 켜져 있으면 된다.
2. **`.env`와 `backup\`은 이 공개 저장소에 올리지 않는다.** 덤프는 비공개 저장소 `docker-backup`로만 간다.

## PC 바꾸기 (데스크톱 <-> 노트북)

지금은 위 규칙 1로 자동으로 맞춰진다. 아래 `switch-pc.ps1`은 한쪽 예약 작업을 끄고 넘길 때만 쓴다.

DB는 PC마다 따로 있다. 수집하는 PC를 넘길 때 `docker-backup`의 `backup` 브랜치로 덤프를 옮긴다. 두 PC 모두 이 저장소 옆에 `docker-backup`를 clone 해 둔다(`gh repo clone gtae10/docker-backup`).

1. **넘겨주는 PC**: `powershell -ExecutionPolicy Bypass -File scripts\switch-pc.ps1 give`
   - 지금 DB를 덤프해 `docker-backup` `backup` 브랜치(`chok/` 폴더)에 올리고, 이 PC의 예약 작업을 끈다.
   - "docker-backup backup 브랜치에 올림"이 출력된 것을 확인한 뒤 PC를 끈다.
2. **넘겨받는 PC**: `powershell -ExecutionPolicy Bypass -File scripts\switch-pc.ps1 take`
   - `backup` 브랜치의 덤프를 `backup\`에 받고, 도커 DB를 띄워 그 덤프를 합친다. 이 PC에 없는 행만 넣고, 있는 행은 그대로 둔다.
   - 합친 결과를 새 덤프로 남기고 예약 작업(08:30·18:30)을 켠다. 작업이 없으면 새로 만드는데, 이때는 관리자 PowerShell에서 실행해야 한다.
   - 볼륨이 비어 있으면 처음 뜰 때 `backup\`의 덤프를 모두 불러오므로 몇 분 걸린다.
3. 돌아올 때도 같은 순서를 반대로 밟는다.

필요한 것: Docker Desktop, 이 저장소와 `docker-backup`, `application.properties`·`.env`. 키가 들어 있는 두 파일은 어디에도 올리지 않는다. 새 PC에서는 `.example`을 복사해 키를 직접 채운다.
합치기만 따로 돌리려면 `scripts\merge-backup.ps1 [덤프 경로]`를 쓴다. 경로를 생략하면 최신 파일을 쓴다.

## 백업에서 되살리기

볼륨을 비우고 다시 띄우면 `backup\`의 최신 덤프로 채워진다.

```powershell
docker compose --profile local-db down -v   # 볼륨 삭제: 지금 DB가 사라진다. 먼저 백업이 있는지 확인
docker compose --profile local-db up -d
```

## 이전 기록

- 2026-10-02: Aiven 무료 MySQL에 앱을 직접 붙여 봤다. 왕복 지연(약 140ms) 때문에 시세 수집이 120초 제한을 넘겼다. 그래서 PC 간 덤프를 옮기는 중간다리로만 썼다.
- 2026-12-14: Aiven 무료 서비스는 쓰지 않으면 자동으로 꺼지고 백업이 보장되지 않아서 삭제했다. 로컬 MySQL 덤프를 도커 DB로 옮겼고, 5개 주요 테이블의 행 수가 일치하는 것을 확인했다(`price_history` 253,638 / `news_sentiment` 27,109 / `tag_snapshots` 2,533 / `signal_snapshots` 6,246 / `recommendations` 5,383).
