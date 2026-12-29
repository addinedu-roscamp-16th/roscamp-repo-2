-- 사용: docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 [-v from=2026-12-04T10:00+09 -v to=2026-12-04T12:00+09] -f - < tools/logdb/queries/04_recorder_log.sql
-- 기본은 최근 1시간. 자세히는 README.md.
\if :{?from}
\else
  SELECT (now() - interval '1 hour')::text AS "from" \gset
\endif
\if :{?to}
\else
  SELECT now()::text AS "to" \gset
\endif

-- 기록 노드 자신의 기록: START · GAP · DROP · BAD_ROW · STOP
SELECT ts, run_id, kind, since, until, dropped, detail
FROM recorder_log
WHERE ts >= :'from'::timestamptz AND ts < :'to'::timestamptz
ORDER BY ts;
