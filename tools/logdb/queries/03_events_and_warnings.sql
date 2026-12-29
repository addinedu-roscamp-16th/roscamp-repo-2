-- 사용: docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 [-v from=2026-12-04T10:00+09 -v to=2026-12-04T12:00+09] -f - < tools/logdb/queries/03_events_and_warnings.sql
-- 기본은 최근 1시간. 자세히는 README.md.
\if :{?from}
\else
  SELECT (now() - interval '1 hour')::text AS "from" \gset
\endif
\if :{?to}
\else
  SELECT now()::text AS "to" \gset
\endif

-- /central/events 전부와 /rosout(level, name, msg). 기록 노드가 /rosout은 WARN 이상만 저장한다.
-- level은 사건 쪽과 같은 모양으로: /rosout 숫자 10/20/30/40/50 → DEBUG/INFO/WARN/ERROR/FATAL.
-- 순서는 받은 시각(recv_ts): 로봇 · 관제 PC 시계가 어긋나도 받은 순서대로 본다.
SELECT recv_ts, ts, topic,
       CASE WHEN topic = '/rosout' THEN
         CASE data->>'level'
           WHEN '10' THEN 'DEBUG' WHEN '20' THEN 'INFO' WHEN '30' THEN 'WARN'
           WHEN '40' THEN 'ERROR' WHEN '50' THEN 'FATAL' ELSE data->>'level' END
         ELSE data->>'level' END AS level,
       data->>'name' AS name, data->>'msg' AS msg,
       CASE WHEN topic = '/central/events' THEN data::text END AS event_data
FROM topic_log
WHERE topic IN ('/central/events', '/rosout')
  AND ts >= :'from'::timestamptz AND ts < :'to'::timestamptz
ORDER BY recv_ts;
