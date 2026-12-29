-- 사용: docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 [-v from=2026-12-04T10:00+09 -v to=2026-12-04T12:00+09] -f - < tools/logdb/queries/06_disk.sql
-- 기본은 최근 1시간. 자세히는 README.md.
\if :{?from}
\else
  SELECT (now() - interval '1 hour')::text AS "from" \gset
\endif
\if :{?to}
\else
  SELECT now()::text AS "to" \gset
\endif

-- 디스크 사용량 (구간과 무관. from · to는 쓰지 않는다)
SELECT pg_size_pretty(hypertable_size('topic_log')) AS topic_log_size,
       hypertable_size('topic_log') AS topic_log_bytes,
       pg_size_pretty(pg_database_size('ifp_log')) AS database_size,
       pg_database_size('ifp_log') AS database_bytes;
