-- 로봇 로그 DB 스키마(LG-nn). 여러 번 적용해도 같은 결과가 되게 쓴다.
-- 비밀번호는 여기에 넣지 않는다. 로그인은 initdb/20_passwords.sh가 켠다.
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- 계정: log_owner(표 주인) · log_writer(INSERT만) · log_reader(SELECT만)
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['log_owner', 'log_writer', 'log_reader'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN', r);
    END IF;
  END LOOP;
END $$;

CREATE TABLE IF NOT EXISTS topic_log (
  ts          timestamptz NOT NULL,
  ts_source   text        NOT NULL CHECK (ts_source IN ('header', 'stamp', 'recv')),
  recv_ts     timestamptz NOT NULL,
  topic       text        NOT NULL,
  key         text,
  type        text        NOT NULL,
  system_mode text        NOT NULL CHECK (system_mode IN ('NORMAL', 'TEST', 'UNKNOWN')),
  run_id      uuid        NOT NULL,
  data        jsonb       NOT NULL
);

CREATE TABLE IF NOT EXISTS recorder_log (
  ts      timestamptz NOT NULL DEFAULT now(),
  run_id  uuid        NOT NULL,
  kind    text        NOT NULL CHECK (kind IN ('START', 'STOP', 'GAP', 'DROP', 'BAD_ROW')),
  since   timestamptz,
  until   timestamptz,
  dropped integer     NOT NULL DEFAULT 0,
  detail  jsonb
);

ALTER TABLE topic_log    OWNER TO log_owner;
ALTER TABLE recorder_log OWNER TO log_owner;

SELECT create_hypertable('topic_log', by_range('ts', INTERVAL '1 day'), if_not_exists => TRUE);

CREATE INDEX IF NOT EXISTS topic_log_topic_ts_idx ON topic_log (topic, ts DESC);
CREATE INDEX IF NOT EXISTS recorder_log_ts_idx    ON recorder_log (ts);

-- 권한: 아무나 접속하지 못하게 하고 필요한 만큼만 준다
DO $$
BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO log_writer, log_reader', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO log_writer, log_reader;
GRANT INSERT ON topic_log, recorder_log TO log_writer;
GRANT SELECT ON topic_log, recorder_log TO log_reader;
