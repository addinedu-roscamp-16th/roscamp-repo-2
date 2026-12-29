-- 사용: docker compose -f design/logdb/compose.yaml exec -T db psql -U log_reader -d ifp_log -v ON_ERROR_STOP=1 [-v from=2026-12-04T10:00+09 -v to=2026-12-04T12:00+09] -f - < tools/logdb/queries/02_robot_state_changes.sql
-- 기본은 최근 1시간. 자세히는 README.md.
\if :{?from}
\else
  SELECT (now() - interval '1 hour')::text AS "from" \gset
\endif
\if :{?to}
\else
  SELECT now()::text AS "to" \gset
\endif

-- 로봇별 상태(data->>'state')가 바뀐 순서. 앞 줄과 같은 값은 뺀다.
-- 순서는 받은 시각(recv_ts): 로봇 시계(ts)와 관제 PC 시계가 어긋나도 받은 순서대로 본다.
SELECT recv_ts, ts, topic, prev_state, state
FROM (
  SELECT recv_ts, ts, topic, data->>'state' AS state,
         lag(data->>'state') OVER (PARTITION BY topic ORDER BY recv_ts) AS prev_state
  FROM topic_log
  WHERE (topic ~ '^/pode[0-9]+/state$' OR topic ~ '^/arm_[^/]+/state$')
    AND ts >= :'from'::timestamptz AND ts < :'to'::timestamptz
) t
WHERE state IS DISTINCT FROM prev_state
ORDER BY topic, recv_ts;
