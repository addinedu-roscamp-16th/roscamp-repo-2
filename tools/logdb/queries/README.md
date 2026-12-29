# 로그 DB 질의 모음

금요일 시험 뒤 기록을 보는 질의입니다. 읽기 계정(`log_reader`)으로만 돌립니다. 기본 구간은 **최근 1시간**입니다.

| 파일 | 보는 것 |
|---|---|
| `01_topic_counts.sql` | 토픽별 행 수 · 처음 · 마지막 시각. 설정에 있는데 행이 없는 토픽은 0 (START의 토픽 목록과 비교) |
| `02_robot_state_changes.sql` | 로봇별 `state`가 바뀐 순서 (`/pode*/state` · `/arm_*/state`, 받은 시각 `recv_ts` 순) |
| `03_events_and_warnings.sql` | `/central/events` 전부 + `/rosout`(level을 WARN · ERROR 등 이름으로, name · msg), `recv_ts` 순 |
| `04_recorder_log.sql` | 기록 노드 자신의 기록: START · GAP · DROP · BAD_ROW · STOP |
| `05_rate_and_skew.sql` | 토픽별 초당 행 수(C-3), `ts_source`별 `recv_ts - ts` 중앙값 · 최대(C-4) |
| `06_disk.sql` | `topic_log`와 DB 전체 크기 (구간 무관) |

## 돌리는 법 (호스트에 psql이 없어도 됨)

저장소 루트에서:

```bash
docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 \
  -f - < tools/logdb/queries/01_topic_counts.sql

# 구간을 정할 때 (시각은 시간대를 붙여 적음)
docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 \
  -v from='2026-12-04 10:00+09' -v to='2026-12-04 12:00+09' -f - < tools/logdb/queries/02_robot_state_changes.sql
```

호스트에 psql이 있으면 같은 파일을 `psql service=ifp_log_reader -v ON_ERROR_STOP=1 -v from=... -v to=... -f tools/logdb/queries/01_topic_counts.sql`로 돌려도 됩니다.

`from` · `to`를 주지 않으면 파일 앞머리의 `\if :{?from}`가 최근 1시간으로 채웁니다. `06`은 구간을 쓰지 않습니다.

## 참고

- `ts`는 메시지 시각(`ts_source` = `header` · `stamp`) 또는 받은 시각(`recv`)입니다. 가짜 실행처럼 sim 시계를 쓰면 `recv`가 됩니다.
- `/rosout`은 기록 노드가 WARN(30) 이상만 저장하므로 `03`에는 그것만 나옵니다.
- `01`의 설정 토픽 목록은 조회 구간 하루 전부터의 START를 봅니다. START가 그보다 오래됐으면 목록이 비어 행이 있는 토픽만 나옵니다.
