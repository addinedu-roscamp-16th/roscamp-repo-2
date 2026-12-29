-- 사용: docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 [-v from=2026-12-04T10:00+09 -v to=2026-12-04T12:00+09] -f - < tools/logdb/queries/01_topic_counts.sql
-- 기본은 최근 1시간. 자세히는 README.md.
\if :{?from}
\else
  SELECT (now() - interval '1 hour')::text AS "from" \gset
\endif
\if :{?to}
\else
  SELECT now()::text AS "to" \gset
\endif

-- 토픽별 행 수 · 처음 · 마지막 시각. 설정에 있는데 행이 없는 토픽은 0으로 표시한다.
-- 설정 토픽 목록은 같은 구간의 recorder_log START(detail->'names')에서 가져온다.
WITH cfg AS (
  SELECT DISTINCT jsonb_array_elements_text(detail->'names') AS topic
  FROM recorder_log
  WHERE kind = 'START' AND ts >= :'from'::timestamptz - interval '1 day' AND ts < :'to'::timestamptz
), got AS (
  SELECT topic, count(*) AS rows, min(ts) AS first_ts, max(ts) AS last_ts
  FROM topic_log
  WHERE ts >= :'from'::timestamptz AND ts < :'to'::timestamptz
  GROUP BY topic
)
SELECT coalesce(cfg.topic, got.topic) AS topic,
       coalesce(got.rows, 0) AS rows,
       got.first_ts, got.last_ts,
       CASE WHEN cfg.topic IS NULL THEN '(설정에 없음)' END AS note
FROM cfg FULL JOIN got USING (topic)
ORDER BY 1;
