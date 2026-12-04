# source 전용. 운반 2 + 청소 1 판의 설정 파일을 읽는다(없으면 환경 값만 쓴다)
#   CONF=<파일> 또는 ~/.config/iponic/transport_cleaner.conf. 틀은 run.conf.example
# 이미 환경에 준 값이 파일 값보다 앞선다
_tc_conf=${CONF:-$HOME/.config/iponic/transport_cleaner.conf}
if [ -n "${CONF:-}" ] && [ ! -e "$_tc_conf" ]; then
  echo "conf.sh: 설정 파일이 없다: $_tc_conf"; return 2
fi
if [ -f "$_tc_conf" ]; then
  _tc_keep=$(for _v in HOSTS CLEANER ROBOTS OUT NAV2FLEET_WS_SETUP CLEAN_MAX_LAPS; do
    [ -n "${!_v+x}" ] && printf '%s=%q\n' "$_v" "${!_v}"; done)
  # shellcheck disable=SC1090
  source "$_tc_conf" || { echo "conf.sh: 설정 파일을 못 읽음: $_tc_conf"; return 2; }
  eval "$_tc_keep"
  unset _tc_keep _v
fi
unset _tc_conf
