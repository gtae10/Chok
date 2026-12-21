# 노트북에서 데스크톱 DB 쓰기 (Tailscale)

DB는 데스크톱(g-tae-10)의 도커 MySQL 하나다. 노트북은 Tailscale로 여기에 붙어 화면을 보거나 수집을 돌린다.

## 구조

- 데스크톱의 3307·8080은 `127.0.0.1`에만 열린다. 이 PC는 공인 IP라서 `0.0.0.0`이면 인터넷에 노출된다.
- `tailscale serve --bg --tcp 3307 tcp://127.0.0.1:3307`가 tailnet 안에서만 3307을 열어 준다. 설정은 재부팅 뒤에도 남는다.
  - 확인: `tailscale serve status`
  - 끄기: `tailscale serve --tcp=3307 off`
- 계정은 `chok_remote`(chok DB 전용)다. 접속 정보는 `remote-db.env`에 있다. 이 파일은 git에서 빠지고 OneDrive로만 동기화된다.
- 수집은 DB 잠금(`GET_LOCK('chok-run-once')`)으로 한 번에 한 곳만 돈다. 다른 곳이 이미 돌고 있으면 종료 코드 3으로 건너뛴다.

## 노트북에서

1. Tailscale에 같은 계정으로 로그인한다. 확인: `tailscale ping g-tae-10`
2. 노트북의 예약 작업 "Chok Server"를 끈다. 켜 두면 노트북 로컬 DB에 따로 기록돼서 데이터가 갈라진다.
3. 수집·분석 1회: `powershell -File scripts\run-remote.ps1`
4. 화면만 볼 때: `docker compose --env-file .env --env-file remote-db.env up -d --build app` 실행 후 http://localhost:8080
   - `--profile local-db`를 붙이지 않는다. 붙이면 노트북 로컬 MySQL이 같이 뜬다.

데스크톱이 꺼져 있으면 노트북에서도 접속할 수 없다.
