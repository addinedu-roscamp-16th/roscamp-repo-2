# DB 접속 안내 (시험 DB)

시험용 PostgreSQL에 접속하는 방법입니다. PostgreSQL이나 리눅스 파일 권한을 처음 다루는 사람도 순서대로 따라 할 수 있게 썼습니다.
각 명령 아래에 나와야 할 결과를 함께 적었습니다. 결과가 다르면 7절(문제 해결)을 봅니다. 날짜 · 크기 · 줄 수는 달라도 되고, 오류가 없으면 됩니다.

차례: 1 무엇이 바뀌었나 · 2 용어 · 3 `.pgpass` · 4 계정 준비 · 5 비밀번호 보기와 변경 · 6 DBeaver · 7 문제 해결

처음 준비만 하려면 4절부터 따라 하면 됩니다.

`<비밀번호>`처럼 꺾쇠로 쓴 것은 자리 표시입니다. 실제 비밀번호는 이 문서에 쓰지 않습니다.

## 1. 무엇이 바뀌었나

- 비밀번호가 저장소에서 빠졌습니다. 이제 각자 PC에서 만듭니다.
- DB는 그 PC 안에서만 접속됩니다. 다른 PC에서는 바로 붙지 않습니다(6절).
- 프로그램은 비밀번호 대신 서비스 이름(`service=ifp_test`)으로 접속합니다.

## 2. 용어와 파일 세 개

- **서비스 파일** `~/.pg_service.conf`: 접속 주소에 이름을 붙여 둔 파일입니다. `service=ifp_test`라고 쓰면 이 파일에서 주소를 찾아옵니다. (`~`는 내 홈 폴더입니다.)
- **`.pgpass`** `~/.pgpass`: 비밀번호를 적어 두는 파일입니다. 이 PC의 내 계정만 읽을 수 있어야 합니다. 이름이 `.`으로 시작해서 `ls`에는 안 보입니다(`ls -a ~`로 봅니다).
- **비밀번호 파일** `design/db/secrets/postgres_password`: DB 컨테이너가 처음 켜질 때 읽어 DB 비밀번호로 삼습니다.
- **컨테이너**: Docker 안에서 도는 DB 프로그램입니다. `docker compose`(v2)를 쓰면 이름이 `db-pg-1`입니다. 다르면 `docker ps`에서 이름을 찾습니다.
- **DSN**: 접속 문자열입니다. 환경 변수 `IPONIC_DB_DSN`(브리지와 `setup_db`용), `IFP_PG_DSN`(pytest용), `IPONIC_DB_DSN_TEST`(시험 모드 DB, 시험 모드를 쓸 때만)에 `service=...`를 넣습니다. **환경 변수**는 터미널이 프로그램에 넘겨 주는 이름표 달린 값입니다.
- **가상환경** `~/venv/iponic`: 이 프로젝트의 파이썬 패키지(`psycopg` 등)를 모아 둔 곳입니다. 켠 터미널은 프롬프트 맨 앞에 `(iponic)`이 보입니다.
- **볼륨**: Docker가 컨테이너 밖 디스크에 따로 잡아 두는 저장 공간입니다. 주문 DB 데이터는 볼륨 `ifp_orderdb_data`에 있어서 컨테이너를 내리거나 PC를 다시 켜도 남습니다(7회차부터. 6회차까지는 메모리(tmpfs)라 내리면 사라졌습니다).
- **권한(600, 644, 700)**: 누가 파일을 읽고 쓸 수 있는지 정하는 숫자입니다. 600은 나만 읽고 쓰기, 644는 나는 읽고 쓰기 + 같은 PC의 다른 계정은 읽기만, 700은 폴더를 나만 열기입니다. 비밀번호 파일은 컨테이너가 읽어야 해서 644이고, 그 폴더가 700이라 다른 계정은 폴더 안에 들어오지 못합니다. 둘 다 정상 값이니 바꾸지 않습니다.

세 파일의 관계입니다.

```
프로그램 (service=ifp_test)
   │  "주소가 뭐지?"
   ▼
서비스 파일 ~/.pg_service.conf   → 주소: 127.0.0.1, 포트 55432, DB ifp_test, 사용자 postgres
   │  "비밀번호가 뭐지?"
   ▼
.pgpass ~/.pgpass                → 비밀번호
   │
   ▼
DB (컨테이너 db-pg-1)            ← 처음 켜질 때 비밀번호 파일을 읽어 같은 비밀번호로 시작
```

비밀번호 파일과 `.pgpass`의 비밀번호는 같은 값이어야 합니다. `setup_db_secrets.sh`가 같은 값을 두 곳에 써 줍니다.

## 3. `.pgpass` 설명

한 줄이 접속 하나입니다. 칸은 콜론(`:`)으로 나눕니다.

```
호스트:포트:DB:사용자:비밀번호
```

우리 줄은 이렇게 생겼습니다.

```
127.0.0.1:55432:*:postgres:<비밀번호>
```

| 칸 | 값 | 뜻 |
|---|---|---|
| 호스트 | `127.0.0.1` | 이 PC |
| 포트 | `55432` | 시험 DB가 열어 둔 포트 |
| DB | `*` | 어떤 DB 이름이든 (`ifp_test`, `postgres` 모두) |
| 사용자 | `postgres` | DB 계정 |
| 비밀번호 | `<비밀번호>` | 비밀번호 파일과 같은 값 |

주의할 점입니다.

- **권한이 `-rw-------`(600)보다 넓으면 접속 프로그램(libpq, PostgreSQL에 접속하는 공통 라이브러리)이 `.pgpass`를 쓰지 않습니다.** 터미널에는 `WARNING: password file "..." has group or world access; permissions should be u=rw (0600) or less`가 나오고, 이어서 비밀번호를 묻거나 `fe_sendauth: no password supplied` 오류가 납니다. 프로그램이 경고를 숨기면 오류만 보일 수 있으니, 비밀번호 오류가 나면 먼저 권한을 봅니다.

  ```bash
  ls -l ~/.pgpass
  ```

  ```
  -rw------- 1 <내계정> <내계정> 60 12월  1 16:50 /home/<내계정>/.pgpass
  ```

  맨 앞이 `-rw-------`이면 맞습니다(날짜 · 크기는 달라도 됨). 다르면 `chmod 600 ~/.pgpass`로 고칩니다.
- **호스트 표기가 서비스 파일과 같아야 합니다.** 서비스 파일이 `127.0.0.1`이므로 `.pgpass`도 `127.0.0.1`로 씁니다. `localhost`로 쓰면 글자가 달라 줄을 찾지 못합니다. (DBeaver는 `.pgpass`를 읽지 않고 비밀번호를 직접 받으므로 이 제약과 무관합니다. 그래도 같은 `127.0.0.1`을 씁니다.)
- **`.pgpass`에 줄이 생겼는지 볼 때는 `cat`을 쓰지 않습니다.** 비밀번호가 화면에 나옵니다. 앞 네 칸만 보여 주는 아래 명령을 씁니다.

  ```bash
  cut -d: -f1-4 ~/.pgpass
  ```

  ```
  127.0.0.1:55432:*:postgres
  ```

## 4. 계정 준비 (처음 한 번, PC마다)

5회차 DB 계정은 `postgres` 하나입니다. 개인 계정과 서비스 계정은 G 2단계(#13)에서 생기며, 생기면 이 문서에 더합니다.

비밀번호는 PC마다 따로 만듭니다. 다른 사람에게 보내지 않고, 채팅이나 커밋에 붙이지 않습니다.

**0) 준비물을 확인합니다.** 설치 방법은 이 문서 밖입니다. 없으면 팀에 묻습니다.

```bash
docker ps
openssl version
ls ~/venv/iponic/bin/activate
```

- `docker ps`: 오류 없이 표(머리글만 있어도 됨)가 나오면 됩니다. `permission denied`와 `docker.sock`이 보이면 내 계정이 docker를 쓸 권한이 없는 것이니 팀에 묻습니다.
- `openssl version`: 버전이 나오면 됩니다. 비밀번호 만들 때 씁니다.
- `ls ~/venv/iponic/bin/activate`: 경로가 그대로 나오면 됩니다. 없으면 `docs/개발_규칙.md`의 "주문 처리(브리지) 개발 환경" 절대로 가상환경을 먼저 만듭니다.

**1) 저장소 폴더로 이동합니다.** 저장소를 받는 방법과 `IPONIC_REPO` 변수는 `docs/개발_규칙.md`의 "작업 공간" 절에 있습니다. 이후 명령은 모두 이 폴더에서 칩니다.

```bash
cd "$IPONIC_REPO"
pwd
ls tools/db/setup_db_secrets.sh
```

`pwd` 끝이 `roscamp-repo-2`이고 `ls`가 파일 이름을 그대로 보여 주면 맞습니다. `IPONIC_REPO`가 없으면 `cd ~/gg_ws/src/roscamp-repo-2`처럼 내가 받은 경로로 갑니다.

**2) 비밀번호와 접속 설정을 만듭니다.**

```bash
bash tools/db/setup_db_secrets.sh
```

처음 돌리면 이렇게 나옵니다.

```
만듦: /home/<내계정>/<저장소 경로>/design/db/secrets/postgres_password
더함: /home/<내계정>/.pgpass
더함: /home/<내계정>/.pg_service.conf [ifp_test]
더함: /home/<내계정>/.pg_service.conf [ifp_mode_test]
더함: /home/<내계정>/.pg_service.conf [ifp_test_admin]

다음에 할 일:
  docker compose -f /home/<내계정>/<저장소 경로>/design/db/compose.yaml up -d --force-recreate
  export IPONIC_DB_DSN=service=ifp_test IFP_PG_DSN=service=ifp_test_admin
  (시험 모드를 쓸 때) export IPONIC_DB_DSN_TEST=service=ifp_mode_test
```

"다음에 할 일" 두 줄은 아래 3, 4단계에서 하므로 지금 치지 않아도 됩니다. 3단계 명령은 같은 명령을 짧은 경로로 쓴 것입니다.

이미 있는 파일은 덮지 않고 `건너뜀: ...`이라고 알려 줍니다(정상입니다). 여러 번 돌려도 안전하지만, 비밀번호 파일이 있으면 그 값을 그대로 씁니다. 같은 PC에 저장소 복사본이 둘이면(worktree · 새로 받은 clone · `git clean -fdx` 뒤) 비밀번호 파일만 없고 `~/.pgpass`에 줄이 있을 수 있습니다. 이때는 새 비밀번호를 만들지 않고 `~/.pgpass`의 값으로 파일을 만듭니다(`만듦: ... 가져옴`). 둘 다 있는데 값이 다르면 값을 보여 주지 않고 오류로 멈춥니다. 비밀번호를 바꾸는 방법은 5절입니다.

**3) DB를 켭니다.**

```bash
docker compose -f design/db/compose.yaml up -d --force-recreate
docker ps
```

`docker compose` 출력은 버전에 따라 줄 수와 문구가 조금 다릅니다. 이런 모양이고 오류가 없으면 됩니다.

```
 Container db-pg-1  Started
```

`docker ps`에서 `db-pg-1`이 `Up ...`으로 보이면 성공입니다.

**4) 환경 변수 두 줄을 `~/.bashrc`에 넣습니다.** 프로그램이 어느 서비스로 접속할지 알려 주는 값입니다. (`~/.bashrc`는 터미널을 열 때마다 읽는 설정 파일입니다.) 이미 넣었는지 먼저 봅니다. 아무것도 안 나오면 넣으면 됩니다.

```bash
grep IPONIC_DB_DSN ~/.bashrc
```

```bash
echo 'export IPONIC_DB_DSN=service=ifp_test IFP_PG_DSN=service=ifp_test_admin' >> ~/.bashrc
source ~/.bashrc
echo $IPONIC_DB_DSN
```

```
service=ifp_test
```

이미 열어 둔 다른 터미널에는 적용되지 않으니 닫고 새로 엽니다. 실수로 두 번 넣어도 해는 없고, `~/.bashrc` 끝의 같은 줄 하나를 지우면 됩니다.

**5) 접속을 확인합니다.** 가상환경을 켠 터미널에서 합니다.

```bash
source ~/venv/iponic/bin/activate
python -c "import psycopg; print(psycopg.connect('service=ifp_test_admin').execute('select 1').fetchone()[0])"
```

```
1
```

프롬프트 맨 앞에 `(iponic)`이 보이면 가상환경이 켜진 것입니다. `1`이 나오면 서비스 파일, `.pgpass`, DB가 모두 맞는 것입니다. 이 단계는 DB 이름 `postgres`로 확인한 것이고, 시험 DB `ifp_test`는 다음 단계에서 만들어 확인합니다. 오류가 나오면 7절을 봅니다. DB를 막 켰다면 몇 초 뒤에 다시 칩니다.

**6) 시험 DB(`ifp_test`)를 만듭니다.** 처음에는 DB 안에 `ifp_test`가 없습니다. 이 명령도 가상환경을 켠 터미널에서 칩니다. 괄호 안에서 폴더를 옮기므로 끝난 뒤에도 저장소 폴더에 그대로 있습니다.

```bash
(cd pc/service_bridge && python -m service_bridge.tools.setup_db)
```

```
setup_db: ifp_test 준비됨, 계정 1, 상품 {'mentos': 1, 'choco_bar': 2, 'mygummy': 3, 'choco_ball': 4, 'bungeo_cake': 5}
```

이 도구는 이름이 `_test`로 끝나는 DB만 지우고 다시 만듭니다. 운영 DB를 실수로 지우지 않도록 막아 둔 것입니다.

**시험 모드 DB(`ifp_mode_test`, 7회차부터).** 운영 DB `ifp_test`와 따로, 관리자 화면에서 시험 모드로 바꿀 때 쓰는 DB입니다. 서비스 이름 `[ifp_mode_test]`는 2단계 스크립트가 넣습니다(이미 돌린 PC는 다시 돌리면 그 줄만 더함). DB는 `setup_db`로 만들지 않고 시험 전마다 운영 DB를 복제해 만듭니다(`clone_test_db`, 관리 계정 `postgres`로 돎). 순서는 [시험 모드 실행 안내](../../docs/시험_모드_실행_안내.md) 2절입니다.

## 5. 비밀번호 보기 · 변경

**보기.** DBeaver에 넣을 때 씁니다.

```bash
cat design/db/secrets/postgres_password
```

출력은 영문자와 숫자 32자이고, 줄바꿈이 없어 바로 뒤에 프롬프트가 붙어 나옵니다. 프롬프트까지 복사하지 않도록 32자만 드래그합니다. 화면 공유 · 녹화 중에는 치지 않고, 채팅에 붙이지 않습니다.

**변경.** 비밀번호가 새어 나갔거나 바꿔야 할 때만 합니다. 데이터는 지우지 않습니다.

DB는 볼륨이 비어 처음 만들 때만 비밀번호 파일을 읽습니다. 그 뒤로는 파일을 바꿔도 DB 비밀번호가 바뀌지 않으므로, 새 파일을 만든 다음 DB 안에서 `ALTER ROLE`로 같은 값을 넣습니다. 이 PC 안(컨테이너 안)에서는 비밀번호 없이 들어갈 수 있어서 옛 비밀번호가 없어도 됩니다.

1. DB가 떠 있는지 봅니다. `db-pg-1`이 `Up ...`이면 됩니다(아니면 `docker compose -f design/db/compose.yaml up -d`).

   ```bash
   docker ps
   ```
2. 비밀번호 파일을 지우고, `~/.pgpass`에서 `127.0.0.1:55432:`로 시작하는 줄만 지웁니다. 먼저 `~/.pgpass` 복사본을 만들어 두면 안전합니다(끝나면 지웁니다). 편집기로 그 줄 하나만 지워도 됩니다.

   ```bash
   cp -p ~/.pgpass ~/.pgpass.bak
   rm design/db/secrets/postgres_password
   sed -i '/^127\.0\.0\.1:55432:/d' ~/.pgpass
   grep -c '^127\.0\.0\.1:55432:' ~/.pgpass
   ls -l ~/.pgpass
   ```

   `grep -c`가 `0`을 내면 지워진 것이고, `ls -l`은 맨 앞이 `-rw-------`이면 됩니다. (`grep -c`는 줄 개수만 보여 주므로 비밀번호가 나오지 않습니다.)
3. 스크립트를 다시 돌립니다. 새 비밀번호가 만들어져 두 곳에 쓰입니다.

   ```bash
   bash tools/db/setup_db_secrets.sh
   ```

   ```
   만듦: /home/<내계정>/<저장소 경로>/design/db/secrets/postgres_password
   더함: /home/<내계정>/.pgpass
   건너뜀: /home/<내계정>/.pg_service.conf 에 [ifp_test] 이미 있음
   건너뜀: /home/<내계정>/.pg_service.conf 에 [ifp_mode_test] 이미 있음
   건너뜀: /home/<내계정>/.pg_service.conf 에 [ifp_test_admin] 이미 있음
   ```

   뒤에 "다음에 할 일" 두 줄이 이어서 나오는데, 이 절에서는 치지 않습니다. 처음 두 줄(`만듦` · `더함`)이 모두 있어야 합니다. `건너뜀: ... ~/.pgpass ...`가 보이면 2단계의 `sed`를 빠뜨린 것입니다. 2단계를 하고 비밀번호 파일도 지운 뒤 다시 돌립니다. 서비스 파일의 `건너뜀`은 정상입니다.
4. 새 비밀번호를 DB에 넣습니다. 명령 줄에 비밀번호가 보이지 않게 파일 내용을 입력으로 넘깁니다.

   ```bash
   printf "ALTER ROLE postgres PASSWORD '%s';\n" "$(cat design/db/secrets/postgres_password)" \
     | docker exec -i db-pg-1 psql -U postgres -q -v ON_ERROR_STOP=1
   ```

   아무것도 나오지 않으면 된 것입니다.
5. 4절 5단계의 `select 1` 명령이 `1`을 내는지 봅니다. `password authentication failed`가 나오면 4단계를 빠뜨린 것입니다.
6. 정리하고, DBeaver에 저장해 둔 비밀번호를 새 값으로 바꿉니다(연결 편집 → Password). 옛 비밀번호가 남아 있으면 DBeaver에서 `password authentication failed`가 납니다. 브리지처럼 이미 붙어 있던 프로그램은 다시 켤 때 새 비밀번호를 씁니다.

   ```bash
   rm ~/.pgpass.bak
   ```

중간에 멈췄다면 `~/.pgpass.bak`부터 지웁니다(옛 비밀번호가 들어 있습니다).

데이터까지 모두 비우고 새로 시작하려면 `docker compose -f design/db/compose.yaml down -v`로 볼륨을 지운 뒤 `up -d`와 `setup_db`를 합니다. 이때는 비밀번호 파일의 값으로 새로 시작하므로 4단계가 필요 없습니다.

## 6. DBeaver 연결

DBeaver는 DB를 화면으로 보는 프로그램입니다. 아래 화면 이름은 DBeaver 버전마다 조금 다를 수 있습니다.

### DB가 있는 그 PC에서

새 연결 PostgreSQL: Host `127.0.0.1`, Port `55432`, Database · Username `postgres`, Password는 비밀번호 파일 내용(주문 표는 Database를 `ifp_test`로).

### 다른 PC에서

DB 포트가 `127.0.0.1`에만 열려 있어서 다른 PC에서는 바로 붙지 않습니다. DBeaver의 SSH 터널을 씁니다. SSH는 다른 컴퓨터에 안전하게 로그인하는 방법이고, SSH 터널은 DB PC에 SSH로 먼저 들어간 뒤 그 PC 안에서 DB로 접속하는 방식입니다.

1. **DB PC 준비는 DB PC 주인이 합니다.** DB PC에서 SSH 서버가 켜져 있는지 확인합니다.

   ```bash
   systemctl is-active ssh
   ```

   ```
   active
   ```

   `active`가 아니면 켭니다.

   ```bash
   sudo systemctl enable --now ssh
   ```

   다른 PC에서는 아래로 확인합니다. `<IP>`는 2번에서 알아낸 DB PC의 주소입니다.

   ```bash
   nc -vz <IP> 22
   ```

   ```
   Connection to <IP> 22 port [tcp/ssh] succeeded!
   ```

   `succeeded`가 나오면 SSH가 열려 있습니다. `nc`가 없으면 `ssh <계정>@<IP>`로 대신 확인합니다.
2. **DB PC의 IP와 계정을 알아냅니다.** DB PC에서 칩니다.

   ```bash
   hostname -I
   whoami
   ```

   `hostname -I`는 주소를 여러 개 보여 줍니다. 보통 맨 앞의 `192.168.`이나 `10.`으로 시작하는 주소를 씁니다. `172.17.`로 시작하는 주소(Docker 내부)는 쓰지 않습니다. 모르겠으면 DB PC 주인에게 묻습니다. `whoami`가 보여 주는 이름이 SSH 계정입니다.
3. **SSH가 되는지 먼저 봅니다.** 다른 PC의 터미널에서 칩니다.

   ```bash
   ssh <계정>@<IP>
   ```

   처음에는 접속 지문을 믿겠냐고 묻습니다. DB PC 주인과 확인한 뒤 `yes`를 입력합니다. 비밀번호를 묻고 들어가지면 SSH는 맞는 것이고, `exit`로 나옵니다.
4. **DBeaver에서 새 PostgreSQL 연결을 만들고 두 탭을 채웁니다.** 비밀번호가 둘입니다. 섞지 않습니다.

   | 어디 | 칸 | 넣을 값 |
   |---|---|---|
   | Main 탭 | Host / Port | `127.0.0.1` / `55432` (DB PC 쪽에서 본 주소) |
   | Main 탭 | Database / Username | `postgres` / `postgres` |
   | Main 탭 | Password | **DB 비밀번호**: DB PC의 비밀번호 파일 내용(5절 "보기") |
   | SSH 탭 (연결 창 위쪽, Main 옆) | Use SSH Tunnel | 체크 |
   | SSH 탭 | Host / Port | DB PC의 IP / `22` |
   | SSH 탭 | User Name | DB PC에서 `whoami`로 나온 이름 |
   | SSH 탭 | 인증 | 비밀번호를 고르고, **그 리눅스 계정의 로그인 비밀번호**를 넣습니다(DB 비밀번호와 다름). 키 인증은 이 문서에서 다루지 않습니다. |
5. **Test Connection**을 누릅니다. 처음에 드라이버를 내려받으라고 하면 허용합니다. Connected가 나오면 됩니다. 실패하면 7절의 DBeaver 행을 봅니다.

저장한 비밀번호는 DBeaver 설정 폴더에 남습니다. 공용 PC에서는 "Save password"(버전에 따라 이름이 다를 수 있음)를 끄고, SSH 탭의 비밀번호 저장도 끕니다.

## 7. 문제 해결

화면에 나온 글자와 가장 비슷한 행을 찾습니다.

| 증상(화면에 나오는 글자) | 원인 | 고치는 법 |
|---|---|---|
| `fe_sendauth: no password supplied`, `WARNING: password file ... has group or world access`, 또는 (psql · DBeaver에서) 비밀번호를 물음 | `.pgpass`가 쓰이지 않습니다. 권한이 넓거나, 줄이 없거나, 호스트 표기가 다릅니다. | `ls -l ~/.pgpass`가 `-rw-------`인지, `cut -d: -f1-4 ~/.pgpass`가 `127.0.0.1:55432:*:postgres`인지 봅니다(3절). |
| `password authentication failed for user "postgres"` | `.pgpass`의 비밀번호와 DB가 아는 비밀번호가 다릅니다. 비밀번호 파일을 새로 만들고 5절 4단계(`ALTER ROLE`)를 하지 않은 경우(저장소를 새로 받거나 `git clean -fdx` 뒤 포함)나, 5절 2단계의 `sed`를 빠뜨린 경우입니다. | 5절을 합니다(데이터는 지워지지 않습니다). DBeaver에서만 나면 DBeaver에 저장한 비밀번호부터 새 값으로 바꿉니다. |
| `비밀번호가 서로 다릅니다` (`setup_db_secrets.sh`) | 비밀번호 파일과 `~/.pgpass`의 `127.0.0.1:55432` 줄 값이 다릅니다. 보통 한쪽만 바꾼 경우입니다. | 어느 쪽이 DB가 쓰는 값인지 정한 뒤 5절대로 둘을 같게 맞춥니다. 값은 화면에 나오지 않습니다. |
| `definition of service "ifp_test" not found` | `~/.pg_service.conf`에 `[ifp_test]`가 없습니다. | `bash tools/db/setup_db_secrets.sh`를 다시 돌립니다. |
| `IPONIC_DB_DSN이 없습니다` (브리지 · `setup_db`) | 환경 변수가 없습니다. | 4절 4단계의 `export` 줄을 넣고 새 터미널을 엽니다. |
| `IFP_PG_DSN이 없습니다` (pytest) | 환경 변수가 없습니다. | 같은 줄에 `IFP_PG_DSN=service=ifp_test_admin`이 있는지 봅니다. |
| `No module named 'psycopg'` | 가상환경이 꺼져 있습니다. | `source ~/venv/iponic/bin/activate`. 그래도 안 되면 `docs/개발_규칙.md`대로 설치합니다. |
| `permission denied`와 `docker.sock` | 내 계정이 docker를 쓸 권한이 없습니다. | 팀에 묻습니다(4절 0단계). |
| `bind source path does not exist: .../secrets/postgres_password` (`docker compose up`) | 비밀번호 파일이 없습니다. | 4절 2단계(`bash tools/db/setup_db_secrets.sh`)를 먼저 합니다. |
| `Connection refused` (`127.0.0.1`, 포트 55432) | DB가 꺼져 있거나 막 켠 직후입니다. | `docker ps -a`로 `db-pg-1`이 `Up`인지 봅니다. 몇 초 뒤 다시 칩니다. |
| `the database system is starting up` | DB가 막 켜지는 중입니다. | 몇 초 뒤 다시 칩니다. |
| 컨테이너가 `Exited`로 바로 꺼짐 | 비밀번호 파일을 컨테이너가 못 읽거나 비어 있습니다. | `docker logs db-pg-1`에서 `Permission denied` 같은 줄을 찾습니다. `ls -l design/db/secrets/postgres_password`가 `-rw-r--r--`(644)인지 봅니다. 아니면 `bash tools/db/setup_db_secrets.sh`가 권한을 다시 맞춥니다. 폴더 `secrets`의 700은 정상이니 바꾸지 않습니다. |
| DBeaver 다른 PC: `Connection timed out` | DB PC의 IP가 틀렸거나 방화벽 · 같은 망이 아닙니다. | 6절 2 · 3단계의 `nc`와 `ssh`로 SSH부터 확인합니다. |
| DBeaver 다른 PC: `Connection refused`(SSH 쪽) | DB PC의 SSH 서버가 꺼져 있습니다. | DB PC 주인에게 `systemctl is-active ssh`를 부탁합니다. |
| DBeaver 다른 PC: `Auth fail` | SSH 계정 이름 또는 그 계정의 로그인 비밀번호가 틀립니다. | 6절 4단계 표의 SSH 탭을 다시 봅니다. DB 비밀번호가 아닙니다. |
| DBeaver 다른 PC: SSH는 되는데 DB에서 `Connection refused` | Main 탭 Host가 `127.0.0.1`이 아니거나 SSH 탭의 터널이 꺼져 있습니다. | Main 탭 Host를 `127.0.0.1`로, Use SSH Tunnel을 체크로 둡니다. |

## 검토 의견 확인

검토 날짜는 모두 2026-12-01입니다. 검토자 두 명이 문서와 스크립트 · 코드만 보고 따로 읽었습니다.

| 검토자 관점 | 의견 요약 | 처리 |
|---|---|---|
| 초급자 | 4절 1단계에 저장소 위치 · 이동 명령 · 확인이 없음 | 반영: `cd "$IPONIC_REPO"`, `pwd`, `ls` 확인과 개발 규칙 링크 |
| 초급자 | Docker · openssl · 가상환경 준비물이 없음 | 반영: 4절 0단계(확인 명령 3개), 7절에 docker.sock 행. 설치 방법은 문서 밖 |
| 초급자 | 2단계 출력의 "다음에 할 일"과 3 · 4단계 관계, 재실행 시 값 유지 | 반영: 한 줄 안내 추가 |
| 초급자 | 3단계 성공 확인과 secrets 파일 없음 오류가 없음 | 반영: `docker ps` 추가, 7절에 bind 오류 행(임시 compose로 직접 재현) |
| 초급자 · 정확성 | `.bashrc` 중복 · 확인 · 새 터미널 | 반영: `grep` 사전 확인, `echo` 확인, 두 번 넣어도 무해 |
| 초급자 · 정확성 | 5단계 가상환경 확인, 오류 예, `ifp_test`는 아직 미확인 | 반영: `(iponic)` 확인, 7절 행, `postgres` DB로 확인한 것임을 명시 |
| 초급자 | `cd`와 `cd ../..` 실수 | 반영: 서브셸 한 줄로 통일(4절 6단계 · 5절 5단계) |
| 초급자 | 변경 절의 데이터 소실 경고가 약함 | 반영: 경고 상자, 복구되는 범위(계정 1, 상품 5), 멈출 조건 |
| 초급자 | `sed -i`가 위험하고 확인이 없음 | 반영: 복사본, `grep -c`, `ls -l`, 편집기 대안 |
| 초급자 · 정확성 | 변경 단계마다 성공 확인과 대기 기준이 없음 | 반영: `docker ps`, `select 1` 재시도로 기다림, `건너뜀` 해석, 마지막 확인 |
| 초급자 | `건너뜀`이 실패로 보임 | 반영: 정상이라고 설명 |
| 초급자 · 정확성 | `cat` 비밀번호 출력 주의(32자, 프롬프트 붙음, 화면 공유) | 반영 |
| 초급자 | 같은 PC DBeaver에서 Database · 성공 기준 | 반영: `ifp_test` 안내와 Connected 기준. "이전과 같은 방식" 문장은 삭제 |
| 초급자 · 정확성 | 다른 PC: IP 고르기, `hostname -I`, 지문 확인, 방화벽 | 반영: IP 고르는 법, `nc`/`ssh` 확인, `yes` 안내, 7절 timed out 행 |
| 초급자 | 다른 PC: 비밀번호 두 종류와 계정 | 반영: 표로 정리, 키 인증은 범위 밖이라고 적음 |
| 초급자 | 다른 PC: DB PC 앞에서만 SSH 확인 가능, 날짜 문장 | 반영: DB PC 주인이 한다고 명시, 원격 `nc` 확인, 날짜 삭제 |
| 초급자 | DBeaver SSH 탭 위치, 실패 문구 | 반영: 표에 위치, 7절에 DBeaver 행 3개. 버전별 화면 차이는 사용자 확인 필요 |
| 초급자 | `.pgpass`에 `localhost`가 DBeaver에도 적용되는지 | 반영: 3절 한 줄 |
| 초급자 · 정확성 | 7절 문구가 실제와 다르거나 빠짐 | 반영: 3열 표로 재구성, `fe_sendauth`와 WARNING 문구는 임시 `PGPASSFILE`로 재현, 빠진 행 추가 |
| 초급자 | 용어(libpq, tmpfs, DSN, SSH, 가상환경, 환경 변수, 644의 까닭) | 반영: 2절과 본문에 풀이 |
| 초급자 | `.pgpass`가 `ls`에 안 보임 | 반영: 2절 |
| 초급자 | `cat ~/.pgpass`로 비밀번호가 화면에 나올 위험 | 반영: `cut -d: -f1-4` 확인법 |
| 정확성 | "말없이 무시 · 오류 없음"은 사실이 아님(WARNING 출력, `fe_sendauth`) | 반영: 임시 `PGPASSFILE`(644)로 직접 확인하고 3절 · 7절 수정 |
| 정확성 | 5절 "6단계에서 다시 만듭니다" 단계 번호 틀림 | 반영: 경고 상자가 5단계를 가리킴 |
| 정확성 | `--force-recreate`가 필요하다는 설명이 이 순서에서는 틀림 | 반영: `down`으로 지웠으므로 새 비밀번호로 시작, `--force-recreate`는 안전장치로 설명 |
| 정확성 | `.pgpass` 옛 줄이 남으면 스크립트가 건너뜀 | 반영: 5절 3단계에 해석 추가 |
| 정확성 | "컨테이너가 바로 꺼짐" 점검 항목이 원인과 어긋남 | 반영: 행을 둘로 나눔, 폴더 700은 정상이라고 명시 |
| 정확성 | 출력의 버전 · 로케일 의존, 컨테이너 이름이 프로젝트 이름에 의존 | 반영: "달라도 됨" 문구, 이름 확인법 |
| 정확성 | 7절에서 5절로 안내할 때 데이터 삭제 경고 | 반영: 표에 "시험 데이터가 지워집니다" |
| 초급자 | 범위 밖 A: 팀원마다 SSH 계정 · 키 등록 (G 2단계와 함께) | 반영 안 함 — 범위 밖, PR에서 사용자 확인 |
| 초급자 | 범위 밖 B: SSH 키 만들기 · 등록 절 | 반영 안 함 — 범위 밖, PR에서 사용자 확인 |
| 초급자 · 정확성 | 범위 밖: 개발 PC 준비(Docker 설치 · docker 그룹 · 가상환경) 별도 문서 | 반영 안 함 — 범위 밖, PR에서 사용자 확인 (이 문서는 확인 명령까지만) |
| 초급자 | 범위 밖 D: DBeaver 화면 캡처 | 반영 안 함 — 범위 밖, 유지 부담 |
| 초급자 | 범위 밖 E: 비밀번호 변경 스크립트 | 반영 안 함 — 범위 밖, PR에서 사용자 확인 |
| 정확성 | 범위 밖 B · C: `pg_isready`, 포트 충돌 증상 | 반영 안 함 — 범위 밖, PR에서 사용자 확인 |
