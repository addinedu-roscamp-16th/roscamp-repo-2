-- 통신 기록 표 comm_log · 받는 서비스 계정 comm_ingest · 스키마 판 (CL-12). 여러 번 적용해도 같은 결과가 되게 쓴다.
-- 적용: 새 볼륨은 compose가 15번으로(log_db.sql 다음), 기존 볼륨은 tools/logdb/migrate.sh.
-- 비밀번호는 여기에 넣지 않는다. 로그인은 initdb/20_passwords.sh 또는 migrate.sh가 켠다.
CREATE EXTENSION IF NOT EXISTS timescaledb;

-- 계정은 클러스터 전체에 하나뿐이므로 없을 때만 만든다
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'comm_ingest') THEN
    CREATE ROLE comm_ingest NOLOGIN;
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS comm_log (
  ts timestamptz NOT NULL, v int NOT NULL,
  host text NOT NULL, node text NOT NULL, boot_id text NOT NULL,
  seq bigint NOT NULL CHECK (seq >= 1), up_s double precision,
  system_mode text NOT NULL CHECK (system_mode IN ('NORMAL','TEST','UNKNOWN')),
  kind text NOT NULL CHECK (kind IN ('srv','action')),
  side text NOT NULL CHECK (side IN ('client','server')),
  name text NOT NULL, target text NOT NULL DEFAULT '',
  ref text, attempt int CHECK (attempt >= 1),
  phase text NOT NULL, result text NOT NULL, reason varchar(200),
  ms double precision CHECK (ms >= 0), limit_ms int,
  sender text NOT NULL,  -- 기본값 없음. 받는 서비스가 확인된 토큰의 sub로 늘 채운다
  loaded_at timestamptz NOT NULL DEFAULT now());

ALTER TABLE comm_log OWNER TO log_owner;

SELECT create_hypertable('comm_log', by_range('ts', INTERVAL '1 day'), if_not_exists => TRUE);
CREATE UNIQUE INDEX IF NOT EXISTS comm_log_line_uq ON comm_log (boot_id, node, seq, ts);

-- 스키마 판: 1 = log_db.sql, 2 = 이 파일
CREATE TABLE IF NOT EXISTS log_schema_version (
  version    int         PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE log_schema_version OWNER TO log_owner;
INSERT INTO log_schema_version(version) VALUES (1), (2) ON CONFLICT DO NOTHING;

-- 권한: comm_ingest는 comm_log에 INSERT만. log_reader는 읽기만
DO $$
BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO comm_ingest', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO comm_ingest;
REVOKE ALL ON comm_log FROM PUBLIC;
GRANT INSERT ON comm_log TO comm_ingest;
GRANT SELECT ON comm_log TO log_reader;
