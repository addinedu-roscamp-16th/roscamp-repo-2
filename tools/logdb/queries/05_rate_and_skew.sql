-- 사용: docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 [-v from=2026-12-04T10:00+09 -v to=2026-12-04T12:00+09] -f - < tools/logdb/queries/05_rate_and_skew.sql
-- 기본은 최근 1시간. 자세히는 README.md.
\if :{?from}
\else
  SELECT (now() - interval '1 hour')::text AS "from" \gset
\endif
\if :{?to}
\else
  SELECT now()::text AS "to" \gset
\endif

-- (1) 토픽별 초당 행 수(C-3): 행 수 / (마지막 - 처음) 초
SELECT topic, count(*) AS rows,
       round((count(*) / greatest(extract(epoch FROM max(ts) - min(ts)), 1))::numeric, 2) AS rows_per_s
FROM topic_log
WHERE ts >= :'from'::timestamptz AND ts < :'to'::timestamptz
GROUP BY topic ORDER BY rows_per_s DESC;

-- (2) ts_source별 recv_ts - ts (C-4 참고). recv는 ts = recv_ts라 0이다.
SELECT ts_source, count(*) AS rows,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM recv_ts - ts)) AS median_s,
       max(extract(epoch FROM recv_ts - ts)) AS max_s
FROM topic_log
WHERE ts >= :'from'::timestamptz AND ts < :'to'::timestamptz
GROUP BY ts_source ORDER BY ts_source;
