# DB 비밀번호 관리 기술 조사

- 버전: v0.2 · 작성일: 2026-11-28 · 수정: 2026-12-01
- 상태: 조사 문서입니다. Q-25는 2026-12-01에 결정됐고, 이 문서와 다른 점은 [설계 검토 사항](설계_검토_사항.md) Q-25 결정을 따릅니다. 이 문서의 "이번에 할 것"은 Q-25 1단계(로드맵 #1), 역할 분리는 2단계(로드맵 #13), "운영 DB를 만들 때"는 6회차 이후입니다.
- 목적: [설계 검토 사항](설계_검토_사항.md) Q-25(DB 계정 · 권한 · 비밀번호)의 근거. 백엔드가 DB 비밀번호를 어떻게 다루는지 사례를 모으고, 예전 방식(환경 변수 · `.env`)이 유효한지 판단한다.
- 원래 제목: DB 비밀번호를 소스 코드에서 `.pgpass`로 옮기기

예전에 쓰던 방식, 즉 비밀번호를 환경 변수나 `.env` 파일에 적어 두고 읽는 방식은 **틀린 방식은 아니지만 "최소 허용선"**입니다. 설정을 코드와 분리하라는 12-Factor 원칙은 지금도 통용되지만, OWASP·Docker·PostgreSQL·systemd 문서는 모두 비밀번호를 환경 변수로 넘기는 것을 **"다른 방법이 없을 때만 쓰는 차선책"**으로 봅니다. 그런데 이 프로젝트는 지금 그 허용선에도 못 미칩니다. 최고 권한 계정(superuser) `postgres`의 비밀번호 `ifp_test`가 **공개 GitHub 저장소의 `core/db.py`와 `design/db/compose.yaml`에 그대로 적혀 있고**, DB 포트 `55432`는 호스트 주소 없이 열려 있어 **같은 네트워크의 누구나 접속을 시도할 수 있습니다.** 그래서 이번에 할 일은 `.env`를 다시 들이는 것이 아니라, 같은 수고로 한 단계 나은 곳으로 바로 가는 것입니다. 포트를 `127.0.0.1`에만 열고, 코드의 기본 비밀번호를 지우고, 앱은 PostgreSQL 클라이언트 라이브러리(libpq)가 기본으로 읽는 **`.pgpass` + `pg_service.conf`**에서 비밀번호를 가져오게 하고, DB 컨테이너는 **compose secrets + `POSTGRES_PASSWORD_FILE`**로 바꾸면 됩니다. 이 조합은 코드 수정이 몇 줄이고, 역할(role)이 여러 개로 늘어나도 파일에 줄만 추가하면 됩니다. Vault·OpenBao 같은 전용 도구는 PC 한 대짜리 프로젝트에는 지키는 것보다 관리할 것이 더 많아서 지금은 권하지 않습니다.

## 비밀번호는 대부분 git·로그·열린 포트로 샌다

먼저 비밀번호가 실제로 어디로 새는지부터 보면, 어떤 방식이 무엇을 막는지 판단하기 쉬워집니다.

가장 큰 사고는 거의 언제나 **파일이 엉뚱한 곳에 올라간 경우**입니다. 2024년 Unit 42는 웹에 그대로 노출된 `.env` 파일에서 클라우드 키를 긁어 간 공격을 보고했는데, **최소 11만 개 도메인**이 대상이었고 원인은 클라우드 취약점이 아니라 피해자 쪽 설정 실수였습니다([Unit 42](https://unit42.paloaltonetworks.com/large-scale-cloud-extortion-operation/)). GitGuardian의 2026년 보고서에 따르면 2025년 한 해 공개 GitHub 커밋에서 새로 나온 하드코딩 비밀값이 **2,865만 개(전년 대비 +34%)**였고, 2022년에 유효했던 자격증명의 **64% 이상이 2026년 1월에도 여전히 유효**했습니다([GitGuardian](https://blog.gitguardian.com/the-state-of-secrets-sprawl-2026/)). 유출된 뒤에도 비밀번호를 바꾸지 않는다는 뜻입니다. 이 프로젝트의 `ifp_test`도 이미 공개 저장소 이력에 들어가 있으므로, **"이미 공개된 비밀번호"로 취급하고 운영 DB에서는 절대 다시 쓰지 않아야 합니다.**

환경 변수 자체가 새는 길도 있습니다. 리눅스에서 프로세스의 환경 변수는 `/proc/<PID>/environ`으로 읽을 수 있고, 같은 사용자 계정이거나 root면 접근이 허용됩니다([proc_pid_environ(5)](https://man7.org/linux/man-pages/man5/proc_pid_environ.5.html)). PostgreSQL 16 문서는 이 때문에 `PGPASSWORD` 환경 변수를 "보안상 권하지 않는다"며 비밀번호 파일을 쓰라고 합니다([PostgreSQL 16 libpq 환경 변수](https://www.postgresql.org/docs/16/libpq-envars.html)). 컨테이너에 준 환경 변수는 `docker inspect`로 평문 그대로 보입니다([docker-library/mysql #88](https://www.github.com/docker-library/mysql/issues/88)). systemd 문서도 "환경 변수는 비밀 전달에 적합하지 않다"고 못 박는데, 유닛에 설정한 환경 변수는 권한 없는 클라이언트에게도 D-Bus로 보이고 자식 프로세스로 계속 전파되기 때문입니다([systemd.exec(5)](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html)). 환경 변수는 자식 프로세스에 그대로 물려지므로, DB가 필요 없는 다른 ROS 2 노드나 외부 프로그램도 비밀번호를 갖게 됩니다.

세 번째 길은 **로그와 에러 리포트**입니다. OWASP는 환경 변수가 "로그나 시스템 덤프에 포함될 수 있다"고 경고하고([OWASP Secrets Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)), Sentry Python SDK 3.x는 예외가 나면 스택 프레임의 지역 변수 값을 기본으로 보내며 이름이 `password`인 변수도 가리지 않습니다([Sentry Python](https://docs.sentry.io/platforms/python/data-management/sensitive-data/)). DSN(접속 문자열, `postgresql://사용자:비밀번호@호스트:포트/DB` 형태)에 비밀번호가 들어 있으면, 접속 실패 메시지나 설정값 출력 한 줄로 그대로 새어 나갑니다. 지금 `IPONIC_DB_DSN`이 바로 이 형태입니다.

마지막은 **열린 포트**입니다. Docker 문서는 호스트 주소 없이 포트를 공개하면 "모든 호스트 주소에 공개된다"며 "기본적으로 안전하지 않다"고 쓰고, `127.0.0.1`을 지정하면 그 PC에서만 접속할 수 있다고 설명합니다([Docker 포트 공개](https://docs.docker.com/engine/network/port-publishing/)). 지금 compose의 `"55432:5432"`는 공개 저장소에 적힌 superuser 비밀번호와 합쳐져, 같은 학교·실습실 네트워크의 누구든 테스트 DB를 마음대로 다룰 수 있는 상태입니다. 데이터는 tmpfs(메모리에만 두고 재시작하면 사라지는 저장 공간)에 있는 테스트용이라 피해는 작지만, 운영 DB를 같은 설정으로 만들면 그대로 사고가 됩니다.

반대로 **어떤 방식으로도 못 막는 것**도 분명히 해 둬야 합니다. root 권한을 가진 사람, 그리고 앱과 같은 리눅스 계정으로 도는 프로세스는 파일이든 환경 변수든 메모리든 결국 읽을 수 있습니다. `docker` 그룹에 속한 사용자는 사실상 root와 같아서 `docker exec`로 컨테이너 안의 비밀 파일도 볼 수 있습니다. 그래서 제어 PC를 팀원 여럿이 한 계정으로 같이 쓴다면, 환경 변수와 파일 방식의 차이는 작고 실제 위험은 git 커밋·로그·화면 공유·백업 복사 쪽에 몰려 있습니다.

## `.env`는 조건을 갖추면 쓸 수 있지만, 이 프로젝트에선 더 나은 길이 같은 값이다

OWASP 치트시트는 환경 변수 주입을 "다른 방법이 불가능하지 않다면 권하지 않는다"고 결론짓고, 하드코딩이나 Docker `ENV`·`ARG`로 이미지에 넣는 것은 금지합니다([OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)). OWASP의 검증 기준 ASVS 5.0은 환경 변수를 직접 금지하지는 않지만, **비밀값을 소스 코드나 빌드 산출물에 넣지 말고(13.3.1), 기본 자격증명을 쓰지 말며(13.2.3), 백엔드 계정은 최소 권한이어야 한다(13.2.2)**고 요구합니다([OWASP ASVS 5.0 V13](https://raw.githubusercontent.com/OWASP/ASVS/master/5.0/en/0x22-V13-Configuration.md)). Docker도 `.env`를 개발·테스트·운영별 설정 파일로 쓰는 것은 정상으로 보되, 민감한 값만은 Secrets로 빼라고 합니다([Docker 환경 변수 best practices](https://docs.docker.com/compose/how-tos/environment-variables/best-practices/)).

이를 종합하면, `.env`는 **git에 올리지 않고(`.gitignore`), 파일 권한을 600(소유자만 읽기·쓰기)으로 두고, 기본값이나 예시 비밀번호를 쓰지 않고, 로그에 찍지 않고, DB 포트를 외부에 열지 않는다**는 조건을 모두 지킬 때 PC 한 대짜리 소규모 프로젝트에서 받아들일 만한 수준입니다. 다만 "학습용 단일 호스트라면 `.env`로 충분하다"고 명시한 공식 문서는 찾지 못했고, 위 조건 목록은 여러 문서를 합쳐 내린 판단입니다.

그런데 이 프로젝트에는 `.env`가 특히 불편한 사정이 있습니다. 앱이 `ros2 run`으로 뜨기 때문에 현재 작업 디렉터리가 일정하지 않은데, python-dotenv는 스크립트 위치에서 상위 디렉터리로 올라가며 `.env`를 찾고, pydantic-settings는 현재 디렉터리만 봅니다([python-dotenv](https://pypi.org/project/python-dotenv/), [pydantic-settings](https://pydantic.dev/docs/validation/latest/concepts/pydantic_settings/)). 파일을 못 찾거나 엉뚱한 파일을 읽기 쉽습니다. 또 두 라이브러리 모두 이미 설정된 환경 변수를 `.env`보다 우선하므로, 셸에 옛 값이 남아 있으면 `.env`를 고쳐도 반영되지 않습니다. 반면 앱은 이미 psycopg 3를 쓰고 있고, psycopg 3는 libpq 위에서 동작하므로 **libpq가 스스로 읽는 `~/.pgpass`를 쓰면 라이브러리를 새로 들이지 않아도 됩니다.** 준비 수고는 `.env`와 비슷하고, 환경 변수 노출과 DSN 로그 노출이 함께 사라집니다.

## 방식 비교: 무엇을 막고 무엇을 못 막는가

아래 표는 위 근거를 이 프로젝트 기준으로 정리한 것입니다. 마지막 열의 적합도는 PC 한 대, 소규모 팀, `ros2 run`으로 뜨는 Python 프로세스 하나라는 조건에서 판단했습니다.

| 방식 | 막는 것 | 못 막는 것 | 준비 수고 | 이 프로젝트 적합도 |
|---|---|---|---|---|
| 소스 코드에 하드코딩 (현재 `DEFAULT_DSN`) | 없음 | 저장소를 보는 모든 사람(공개 저장소라 전 세계) | 없음 | 즉시 없애야 함 |
| 환경 변수 / `.env` | 소스 코드·git 노출(`.gitignore` 시) | `/proc/<PID>/environ`, `docker inspect`, 자식 프로세스 상속, 로그·에러 리포트, 셸 히스토리 | 최소 | 허용선. 아래 방식이 같은 수고로 더 나음 |
| compose secrets + `POSTGRES_PASSWORD_FILE` | DB 컨테이너의 `docker inspect`·컨테이너 환경 변수 노출, compose 파일 커밋 시 노출 | 호스트 디스크의 평문 파일, docker 그룹 사용자, 비밀번호 교체(최초 초기화 때만 반영) | 낮음 | **DB 컨테이너 쪽 권장** |
| libpq `.pgpass` + `pg_service.conf` | 소스·DSN·로그·환경 변수 노출(환경에는 경로나 서비스 이름만 남음) | 같은 계정의 프로세스, root, 백업·디스크 복사 | 낮음 | **앱 쪽 권장.** 코드 수정 최소, `ros2 run` 그대로 |
| 권한 좁힌 비밀 파일을 직접 읽기 (`*_FILE` 경로) | 위와 같음 | 위와 같음 | 낮음(읽는 코드 필요) | 가능하지만 `.pgpass`가 같은 일을 표준으로 해 줌 |
| systemd credentials (`LoadCredentialEncrypted=`) | 위에 더해 디스크 평문(암호화), D-Bus 노출, 다른 서비스·사용자 접근 | root, 같은 서비스 안의 프로세스와 자식 | 중간(유닛 파일, 서비스 계정, ROS 환경 설정) | 앱을 systemd 서비스로 운영할 때 |
| SOPS + age (저장소에 암호화해 커밋) | 저장소가 공개돼도 내용 보호, 팀원 간 공유 | 복호화된 파일이 놓인 PC의 위험, 탈퇴자가 이미 본 평문 | 낮음~중간 | 개발자·PC가 늘어 공유가 필요할 때 |
| Vault / OpenBao (동적 자격증명) | 오래 사는 고정 비밀번호 자체, 접근 감사 기록, 자동 만료 | 같은 PC에 있어야 하는 Vault 토큰("처음 비밀" 문제), Vault 자체의 운영·패치 | 높음 | 지금은 과함(학습 목적이면 가능) |
| `peer` 인증 (비밀번호 없이 리눅스 계정으로 인증) | 비밀번호가 아예 없음 | 같은 리눅스 계정의 모든 프로세스 | 높음(DB가 컨테이너라 소켓 공유·계정 매핑 필요) | 지금은 비추천 |

표의 근거는 다음과 같습니다. compose secrets는 호스트 파일 하나를 컨테이너의 `/run/secrets/<이름>`에 연결(bind-mount)할 뿐이고, 공식 postgres 이미지는 `_FILE`이 붙은 변수로 그 파일을 읽습니다([Docker Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/), [postgres 이미지 문서](https://github.com/docker-library/docs/blob/master/postgres/content.md)). 이 변수들은 **데이터 디렉터리가 비어 있을 때, 즉 DB를 처음 만들 때만 효과가 있어서** 나중에 파일을 바꿔도 비밀번호는 바뀌지 않습니다([Docker Hub postgres](https://hub.docker.com/_/postgres)). `.pgpass`는 `호스트:포트:DB:사용자:비밀번호` 형식이고, 처음 일치한 줄이 쓰이며, **권한이 600보다 느슨하면 경고 없이 무시됩니다**([PostgreSQL 16 .pgpass](https://www.postgresql.org/docs/16/libpq-pgpass.html)). `pg_service.conf`는 접속 정보 묶음에 이름을 붙이는 INI 파일이라 코드에는 `service=이름`만 남습니다([PostgreSQL 16 서비스 파일](https://www.postgresql.org/docs/16/libpq-pgservice.html)). systemd credentials는 서비스가 시작될 때 비밀을 그 서비스 사용자만 읽을 수 있는 읽기 전용 메모리 디렉터리에 넣어 주고, "환경 변수와 달리 프로세스 트리로 전파되지 않습니다"([systemd.io Credentials](https://systemd.io/CREDENTIALS/)). `systemd-creds encrypt`를 쓰면 디스크에는 TPM2(보안 칩) 또는 호스트 키로 암호화된 파일만 남는데, TPM2가 없으면 호스트 키만 쓰게 되어 root가 풀 수 있습니다([systemd-creds(1)](https://www.freedesktop.org/software/systemd/man/latest/systemd-creds.html)). 이 기능은 systemd 247부터 들어왔으므로 제어 PC의 Ubuntu 24.04(systemd 255)에서 쓸 수 있습니다([systemd.exec(5)](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html), [Ubuntu noble systemd](https://packages.ubuntu.com/noble/systemd)).

전용 도구 쪽을 보면, Vault의 PostgreSQL 엔진은 앱이 요청할 때마다 유효기간이 있는 DB 사용자를 새로 만들어 주므로 고정 비밀번호 자체를 없앨 수 있습니다([Vault PostgreSQL 엔진](https://developer.hashicorp.com/vault/docs/secrets/databases/postgresql)). 하지만 Vault는 2023년 오픈소스가 아닌 BSL 라이선스로 바뀌었고([InfoQ](https://www.infoq.com/news/2023/08/hashicorp-adopts-bsl)), 커뮤니티 포크인 OpenBao도 2026년에 PostgreSQL 엔진의 SQL 인젝션 버그를 고친 적이 있을 만큼 도구 자체가 패치 대상입니다([OpenBao 2.5.0 릴리스 노트](https://openbao.org/docs/release-notes/2-5-0/), [OSV GO-2026-5192](https://api.osv.dev/v1/vulns/GO-2026-5192)). PC 한 대에서는 앱 설정을 읽을 수 있는 공격자가 대개 Vault 토큰도 읽을 수 있으므로, 얻는 것은 비밀 유지가 아니라 짧은 수명과 감사 기록 정도입니다. Doppler·Infisical 같은 SaaS는 설치는 쉽지만 프로세스가 시작될 때 인터넷이 필요해 오프라인으로 돌 수 있는 로봇 셀에는 맞지 않습니다. SOPS는 YAML·ENV 등의 파일을 팀원 각자의 age 공개키로 암호화해 커밋하게 해 주고, `sops updatekeys`로 팀원을 추가·제거할 수 있습니다([SOPS age 문서](https://getsops.io/docs/usage/identities/age/)). 비슷한 도구인 git-crypt는 접근 권한을 회수할 방법이 없습니다([git-crypt README](https://github.com/AGWA/git-crypt)).

**PostgreSQL 인증 방식은 비밀번호를 어디에 둘지와는 다른 문제**라서 표와 따로 봐야 합니다. 비밀번호로 로그인한다면 `scram-sha-256`을 쓰면 되고, 공식 postgres 이미지는 PG 14부터 이것이 기본입니다([Docker Hub postgres](https://hub.docker.com/_/postgres)). `md5`는 해시값만 훔쳐도 로그인할 수 있어 폐기 예정이고([PostgreSQL CREATE ROLE](https://www.postgresql.org/docs/current/sql-createrole.html)), `trust`(비밀번호 없이 누구나)는 이미지 문서도 "권하지 않는다"고 합니다. `peer`는 접속한 프로세스의 리눅스 사용자 이름으로 인증하므로 비밀번호가 아예 필요 없고, Unix 소켓 접속에서만 쓸 수 있습니다([PostgreSQL 16 pg_hba.conf](https://www.postgresql.org/docs/16/auth-pg-hba-conf.html)). Mastodon은 공식 설치 문서에서 비밀번호 없는 DB 사용자를 만들고 같은 이름의 리눅스 사용자로 접속하게 하는데([Mastodon 설치 문서](https://docs.joinmastodon.org/admin/install/)), 이는 DB가 컨테이너 밖에 직접 설치된 경우의 이야기입니다. 이 프로젝트처럼 DB가 컨테이너 안에 있으면 소켓 디렉터리를 공유하고 리눅스 계정과 DB 역할을 맞춰야 해서 번거롭고, 모든 ROS 프로세스가 한 계정으로 돌면 역할을 구분하지도 못합니다.

## 이 프로젝트 권장안: 세 단계로 나눠 올린다

### 이번에 할 것: 테스트 DB 단계에서 비밀번호를 소스 밖으로 뺀다

첫째, compose의 포트를 `"127.0.0.1:55432:5432"`로 바꿔 제어 PC 안에서만 접속되게 합니다. 고칠 줄은 하나인데, 지금 가장 실제적인 위험을 없애는 변경입니다. 둘째, DB 컨테이너는 compose secrets로 바꿉니다. 테스트 DB는 tmpfs라 매번 새로 초기화되므로 비밀번호 파일을 바꾸면 바로 반영됩니다.

```yaml
# design/db/compose.yaml
services:
  db:
    image: postgres:16
    environment:
      POSTGRES_PASSWORD_FILE: /run/secrets/postgres_password
    secrets: [postgres_password]
    ports: ["127.0.0.1:55432:5432"]
secrets:
  postgres_password:
    file: ./secrets/postgres_password   # .gitignore 대상, chmod 600
```

셋째, 앱은 `.pgpass`와 `pg_service.conf`로 접속하게 합니다. 제어 PC와 개발자 PC마다 홈 디렉터리에 두 파일을 만들면, `ros2 run`이 사용자 셸 환경을 물려받으므로 추가 설정 없이 적용됩니다. `IPONIC_DB_DSN`이라는 변수 이름은 그대로 두고 값만 `service=ifp_test`처럼 비밀번호 없는 문자열로 바꾸면 되므로 코드 구조를 거의 건드리지 않습니다. psycopg 3의 `connect()`는 libpq 접속 문자열을 그대로 받습니다([psycopg 3 Connection API](https://www.psycopg.org/psycopg3/docs/api/connections.html)).

```ini
# ~/.pg_service.conf
[ifp_test]
host=127.0.0.1
port=55432
dbname=ifp_test
user=postgres
```
```
# ~/.pgpass   (chmod 600 필수, 아니면 libpq가 조용히 무시)
127.0.0.1:55432:ifp_test:postgres:<새 비밀번호>
```

`.pgpass`의 호스트 칸은 접속할 때 쓰는 표기와 맞춰야 하므로, 서비스 파일과 `.pgpass` 모두 `127.0.0.1`처럼 같은 표기를 쓰는 편이 안전합니다. 비밀번호에 `:`나 `\`가 들어가면 이스케이프해야 하니 생성할 때 빼는 것이 간단합니다. 저장소에는 비밀번호 칸을 비운 `pg_service.conf.example`과 `.pgpass.example`, 그리고 `chmod 600`까지 해 주는 설치 스크립트만 둡니다.

넷째, 커밋 단계에서 막는 장치를 겁니다. 공개 저장소에는 GitHub push protection이 기본으로 켜져 있지만, 정해진 형식이 없는 DB 비밀번호는 패턴 탐지로 잡기 어렵다는 점이 2026년 10월 GitHub가 AI 분류기를 따로 추가한 배경이었습니다([GitHub changelog 2026-10-28](https://github.blog/changelog/2026-10-28-push-protection-beyond-predefined-secret-patterns)). 그래서 로컬에서 gitleaks를 pre-commit 훅으로 돌리고, `gitleaks git`으로 지금까지의 이력도 한 번 훑어봅니다([gitleaks](https://github.com/gitleaks/gitleaks)). OWASP는 비밀값이 이미 커밋됐다면 이력에서 지우는 것보다 **먼저 폐기하고 교체하라**고 합니다([OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)). `ifp_test`는 tmpfs 테스트 DB라 새 비밀번호로 바꾸는 것만으로 충분하고, 이력을 다시 쓸 필요는 없습니다(2026-12-01: Q-25 결정 6이 대신함. 이력에서 지울지는 gitleaks 결과를 보고 정함).

### 운영 DB를 만들 때: 역할별 비밀번호와 영구 볼륨에 맞춘 절차

운영 DB와 TimescaleDB 로그 DB는 영구 볼륨을 쓰므로, `POSTGRES_PASSWORD_FILE`은 **처음 만들 때 한 번만** 적용됩니다. 그 뒤 비밀번호를 바꾸려면 `ALTER ROLE ... PASSWORD`로 DB 안에서 바꾸고, 비밀 파일과 `.pgpass`를 함께 고친 뒤 앱을 재시작해야 합니다. 이 세 단계를 묶은 스크립트를 처음부터 만들어 두면, 팀원이 나가거나 유출이 의심될 때 바로 쓸 수 있습니다. 비밀번호는 `openssl rand -base64 24` 같은 명령으로 무작위로 만들고, 테스트 비밀번호나 다른 DB의 비밀번호를 재사용하지 않습니다. 운영 DB와 로그 DB는 컨테이너도 포트도 다르므로 비밀 파일을 각각 두고, `pg_service.conf`에도 섹션을 따로 둡니다.

역할 분리는 팀에서 따로 논의 중이므로 여기서 정하지 않지만, 어떻게 나누든 비밀번호 관리 방식은 똑같이 늘어납니다. 역할마다 `.pgpass`에 한 줄, `pg_service.conf`에 한 섹션을 추가하고, 코드는 연결 풀(psycopg_pool)마다 `service=ifp_order`, `service=ifp_close`처럼 이름만 고르면 됩니다. `superuser`인 `postgres`는 비상용으로만 남기고 앱은 쓰지 않게 합니다. 역할을 만들 때는 비밀번호를 SQL 문에 평문으로 넣으면 클라이언트 히스토리나 서버 로그에 남을 수 있으므로, psql의 `\password`나 `createuser -P`처럼 암호화해서 보내는 방법을 씁니다([PostgreSQL CREATE ROLE](https://www.postgresql.org/docs/current/sql-createrole.html)). 초기화 스크립트(`/docker-entrypoint-initdb.d`)로 역할을 자동으로 만들고 싶다면, SQL 파일에 비밀번호를 적지 말고 `.sh` 스크립트가 `/run/secrets/*` 파일을 읽어 넣게 합니다. 개발자는 `postgres`를 나눠 쓰지 말고 각자 개발용 역할과 자기 `.pgpass`를 갖습니다.

여기서 한 가지 한계를 알고 가야 합니다. **한 프로세스, 한 리눅스 계정이 여러 역할의 비밀번호를 갖고 있으면, 파일 권한으로는 역할끼리 서로 격리되지 않습니다.** 역할 분리의 효과는 비밀번호를 서로 숨기는 데 있지 않고, 버그나 SQL 인젝션이 생겼을 때 그 연결이 할 수 있는 일을 줄이는 데 있습니다. 나중에 주문 접수와 마감을 다른 프로세스로 나눈다면, 그때 프로세스마다 다른 리눅스 계정이나 systemd 유닛을 주고 각자 자기 비밀번호만 갖게 해야 진짜로 격리됩니다.

운영할 때 `service_bridge`를 systemd 서비스로 돌린다면, 전용 서비스 계정(예: `ifp`)을 만들고 `LoadCredentialEncrypted=`로 비밀번호를 넘기는 것이 OS 기본 기능 중에서 가장 안전합니다. 다만 개발 중 터미널에서 `ros2 run`을 직접 하면 `$CREDENTIALS_DIRECTORY`가 없으므로, 코드는 "credentials가 있으면 그것, 없으면 `.pgpass`" 순서로 읽는 2단 구조가 현실적입니다. 서비스 계정을 팀원 로그인 계정과 분리하는 것이 핵심인데, 그래야 파일 권한이 실제로 의미를 갖습니다. systemd 유닛에서도 비밀번호를 `Environment=`로 넣지 말고 경로(`PGSERVICEFILE`, `PGPASSFILE`)만 넣습니다. ROS 파라미터(`--ros-args -p db_password:=...`)로 비밀번호를 넘기면 `ps` 명령줄과 `ros2 param get`으로 보이므로 그 경로도 쓰지 않습니다.

### 나중에: 사람과 PC가 늘어날 때만

개발자 여러 명이 같은 운영 비밀번호를 주고받아야 하거나 배포할 PC가 늘어나면, SOPS + age로 암호화한 파일을 저장소에 두고 배포할 때 풀어서 `.pgpass`나 비밀 파일로 쓰는 방식이 가장 가볍습니다. 공개 저장소라도 내용은 보호됩니다. 팀원이 나가면 `updatekeys`로 접근을 끊고, 그 사람이 이미 평문을 봤을 수 있으므로 DB 비밀번호도 함께 교체합니다. 그 전까지는 평문을 제어 PC에만 두고 팀 비밀번호 관리자로 공유하는 것으로 충분합니다. Vault·OpenBao는 "동적 자격증명을 배워 보자"는 학습 목표가 생겼을 때 검토할 만하고, `peer` 인증은 DB를 컨테이너 밖으로 옮기거나 프로세스마다 리눅스 계정을 나눌 때 다시 볼 선택지입니다.

## 지금 코드에서 고칠 점

`core/db.py`의 `DEFAULT_DSN = "postgresql://postgres:ifp_test@localhost:55432/ifp_test"`는 ASVS가 금지하는 "소스 코드 속 기본 자격증명"에 정확히 해당하므로 가장 먼저 지웁니다([OWASP ASVS 5.0 V13](https://raw.githubusercontent.com/OWASP/ASVS/master/5.0/en/0x22-V13-Configuration.md)). `IPONIC_DB_DSN`이 없으면 조용히 superuser로 붙는 대신, 설정 방법을 안내하는 메시지와 함께 바로 실패(fail fast)하게 합니다. 기본값이 꼭 필요하다면 비밀번호가 없는 `service=ifp_test` 같은 서비스 이름 정도는 둬도 됩니다. 그건 비밀이 아니기 때문입니다.

DSN 문자열은 로그·예외 메시지·설정 출력에 절대 찍지 않습니다. `.pgpass`로 옮기면 DSN에 비밀번호가 없어지므로 이 위험이 구조적으로 줄어들지만, 그 전까지는 접속 실패를 처리하는 코드에서 DSN을 출력하는 곳이 있는지 확인해야 합니다. 나중에 Sentry 같은 에러 리포터를 붙인다면 지역 변수 전송 설정도 확인합니다. `.env`를 다시 쓰게 되더라도 `load_dotenv()`는 값을 `os.environ`에 넣어 모든 자식 프로세스에 물려주므로, 그때는 `os.environ`을 건드리지 않는 `dotenv_values()`가 낫습니다([python-dotenv](https://pypi.org/project/python-dotenv/)).

compose 파일의 `POSTGRES_PASSWORD: ifp_test`는 위 권장안처럼 `POSTGRES_PASSWORD_FILE`로 바꿉니다. 당장 secrets로 가기 어렵다면, 최소한 `${POSTGRES_PASSWORD:?required}`처럼 compose 변수 치환으로 바꿔 빈 값이면 시작하지 않게 합니다. 이 문법은 compose의 일반 동작이며 이번 조사에서 문서로 따로 확인하지는 않았습니다. `ports`는 `127.0.0.1`을 붙이고, `secrets/` 디렉터리와 `.env`는 `.gitignore`에 넣습니다.

## 확인하지 못한 것

다음 사항은 1차 출처로 확인하지 못했으므로 실제 환경에서 직접 확인해야 합니다. Swarm 없이 쓰는 compose에서 secret의 `uid`·`gid`·`mode` 설정이 무시되고 호스트 파일 권한이 그대로 적용된다는 점은 제3자 블로그와 포럼에만 근거가 있습니다([OneUptime](https://oneuptime.com/blog/post/2026-01-25-docker-compose-secrets/markdown), [moby#40046](https://www.github.com/moby/moby/issues/40046)). root 소유 600 파일을 postgres 컨테이너가 읽을 수 있는지도 확인하지 못했으니, 적용한 뒤 `docker compose exec db ls -l /run/secrets`로 봐야 합니다. systemd가 `$CREDENTIALS_DIRECTORY`에 만드는 파일의 정확한 권한이 libpq `.pgpass`의 600 검사를 통과하는지, `ros2 launch`로 띄운 자식 노드에 `CREDENTIALS_DIRECTORY` 변수가 그대로 물려지는지도 문서에서 찾지 못했습니다. `pg_service.conf`에 `password`를 적을 수 있는지와 그 파일에도 권한 검사가 있는지는 PG 16 문서에 없으므로, 비밀번호는 `.pgpass`에만 두는 것을 전제로 했습니다.

Docker가 iptables 규칙을 직접 넣어 ufw 방화벽 설정을 우회한다는 이야기는 널리 알려져 있지만 이번에 출처로 확인하지 못했습니다. 그래서 "방화벽이 있으니 괜찮다"고 보지 말고 포트 바인딩을 `127.0.0.1`로 고치는 쪽을 권했습니다. 또 이 프로젝트에 대해 모르는 사실도 있습니다. 팀원들이 제어 PC에 한 리눅스 계정으로 같이 로그인하는지, 몇 명이 `docker` 그룹에 속해 있는지, 공개 저장소 이력에 `ifp_test` 말고 다른 비밀값이 있는지가 그렇습니다. 앞의 둘은 파일 권한이 실제로 무엇을 막는지를 좌우하고, 마지막 것은 `gitleaks git` 한 번으로 확인할 수 있습니다. pydantic `SecretStr`의 출력 가림 동작, 비밀번호 변경 SQL이 `log_statement` 설정에 따라 서버 로그에 남는지, GitGuardian 보고서의 "비밀값 하나가 평균 8곳에 흩어져 있다"는 수치도 이번 범위에서 원문으로 확인하지 못해 본문 근거로 쓰지 않았습니다.

## 결론

이 조사에서 드러난 핵심은 "`.env`냐 아니냐"가 이 프로젝트의 진짜 질문이 아니었다는 점입니다. 실제 위험은 비밀번호를 담는 그릇보다 **공개 저장소에 박힌 superuser 비밀번호, 모든 네트워크에 열린 포트, 앱이 superuser로 붙는 구조**라는 세 가지가 겹친 데 있었고, 이 셋은 각각 몇 줄 수정으로 풀립니다. 그릇을 고를 때는 이미 쓰고 있는 libpq가 `.pgpass`와 `pg_service.conf`를 기본으로 지원한다는 점이 결정적입니다. 새 도구를 들이지 않고도 `.env`보다 한 단계 나은 곳에 도달하고, 역할이 늘어나도 같은 틀에 줄만 추가하면 됩니다.

앞으로 판단 기준은 "더 강한 도구가 있느냐"가 아니라 "그 도구가 막아 주는 경로가 이 PC에서 실제로 열려 있느냐"가 되어야 합니다. PC 한 대에서는 root와 같은 계정의 프로세스를 어떤 방식도 막지 못하므로, 다음 단계에서 보안 효과가 가장 큰 일은 Vault 도입이 아니라 서비스 계정을 팀원 계정과 분리하는 것입니다. 그 분리가 되어야 파일 권한과 systemd credentials가 비로소 의미를 갖고, 지금 논의 중인 역할 분리도 프로세스 단위의 격리로 이어질 수 있습니다.

## 변경 이력

| 날짜 | 버전 | 내용 |
|---|---|---|
| 2026-12-01 | v0.2 | `docs/db-roles-security` 작업 폴더에서 옮겨 커밋. 머리에 상태(Q-25 결정을 따름)와 단계 이름 대응을 적음, 이력 정리 문장에 Q-25 결정 6 표시 |
| 2026-11-28 | v0.1 | 처음 작성 (Q-25 근거) |
