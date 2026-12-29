#!/usr/bin/env bash
# ROS 공식 린트(ament_lint)를 PR 전에 내 PC에서 돌린다. CI는 돌리지 않는다. (docs/CI_안내.md 4-3)
#
#   bash tools/lint_ros.sh            # package.xml · CMakeLists.txt 검사 + C++ 결과 요약
#   bash tools/lint_ros.sh --cpp      # C++ 지적을 줄마다 모두 보여 줌
#
# 판정
#   ament_xmllint (package.xml), ament_lint_cmake (CMakeLists.txt): 걸리면 종료 코드 1
#     (인터넷이 안 돼 스키마를 못 받으면 XML 문법만 보고, 그것이 맞으면 통과로 둠)
#   ament_cpplint, ament_uncrustify (C++): 지금 남은 지적이 있어 수만 보여 줌(종료 코드에 넣지 않음)
# 파이썬은 ament_flake8 · ament_pep257 대신 ruff를 쓴다(규칙이 겹치고 기본 설정이 우리와 달라 결과가 넘침).
set -u
cd "$(git rev-parse --show-toplevel)" || exit 1

if ! command -v ament_xmllint >/dev/null 2>&1; then
  if [ -f /opt/ros/jazzy/setup.bash ]; then
    set +u  # ROS 설정 스크립트는 정의 안 된 변수를 읽는다
    # shellcheck disable=SC1091
    source /opt/ros/jazzy/setup.bash
    set -u
  else
    echo "lint_ros: ROS 2 Jazzy가 없습니다(/opt/ros/jazzy). ROS가 깔린 PC에서 돌리세요." >&2
    exit 2
  fi
fi

SHOW_CPP=0
[ "${1:-}" = "--cpp" ] && SHOW_CPP=1
DIRS=(arm pc pode sim interfaces bringup)
LOG=$(mktemp -d)
trap 'rm -rf "$LOG"' EXIT
fail=0

mapfile -t XMLS < <(find "${DIRS[@]}" -name package.xml -not -path '*/build/*' | sort)
mapfile -t CMAKE_PKGS < <(find "${DIRS[@]}" -name CMakeLists.txt -not -path '*/build/*' -printf '%h\n' | sort -u)
mapfile -t CPP_PKGS < <(find "${DIRS[@]}" \( -name '*.cpp' -o -name '*.hpp' -o -name '*.h' \) -not -path '*/build/*' \
  | cut -d/ -f1-2 | sort -u)

echo "== package.xml (${#XMLS[@]}개): ament_xmllint"
if ament_xmllint "${XMLS[@]}" >"$LOG/xml" 2>&1; then
  echo "   통과"
elif grep -qE 'failed to load external entity|Failed to locate the main schema' "$LOG/xml"; then
  # 인터넷이 안 되면 package.xml이 가리키는 스키마(XSD)를 못 받아 "invalid"가 된다. 파일 잘못과 구분한다
  echo "   스키마(XSD)를 내려받지 못했습니다(인터넷 연결 확인). 스키마 없이 XML 문법만 다시 봅니다"
  i=0
  for f in "${XMLS[@]}"; do
    i=$((i + 1)); mkdir -p "$LOG/noschema/$i"
    sed '/<?xml-model/d' "$f" >"$LOG/noschema/$i/package.xml"
  done
  if ament_xmllint "$LOG"/noschema/*/package.xml >"$LOG/xml2" 2>&1; then
    echo "   XML 문법은 통과(스키마 검사는 못 함. 인터넷이 될 때 다시 돌리세요)"
  else
    # 임시 경로를 원래 파일 이름으로 바꿔 보여 준다
    i=0; cp "$LOG/xml2" "$LOG/xml3"
    for f in "${XMLS[@]}"; do
      i=$((i + 1))
      sed -i -E "s#[^ ':]*noschema/$i/package\.xml#$f#g" "$LOG/xml3"
    done
    grep -vE '^$' "$LOG/xml3"; fail=1
  fi
else
  cat "$LOG/xml"; fail=1
fi

echo "== CMakeLists.txt (${#CMAKE_PKGS[@]}개 패키지): ament_lint_cmake"
if ament_lint_cmake "${CMAKE_PKGS[@]}" >"$LOG/cmake" 2>&1; then echo "   통과"; else cat "$LOG/cmake"; fail=1; fi

if [ "${#CPP_PKGS[@]}" -gt 0 ]; then
  echo "== C++ (${CPP_PKGS[*]}): ament_cpplint · ament_uncrustify (참고, 종료 코드에 넣지 않음)"
  ament_cpplint "${CPP_PKGS[@]}" >"$LOG/cpplint" 2>&1
  ament_uncrustify "${CPP_PKGS[@]}" >"$LOG/uncrustify" 2>&1
  # 도구가 없거나 돌지 못하면 출력이 비거나 "Done/No code style" 같은 정상 줄이 없다
  if ! grep -qE 'Done processing|Total errors found' "$LOG/cpplint"; then
    echo "   cpplint: 실행하지 못했습니다(--cpp로 출력 확인)"
  else
    echo "   cpplint: $(grep -E '^Total errors found' "$LOG/cpplint" || echo '지적 없음')"
  fi
  if ! grep -qE 'code style divergence' "$LOG/uncrustify"; then
    echo "   uncrustify: 실행하지 못했습니다(--cpp로 출력 확인)"
  else
    echo "   uncrustify: $(grep -E 'files? with code style divergence' "$LOG/uncrustify" || echo '서식 차이 없음')"
  fi
  if [ "$SHOW_CPP" = 1 ]; then
    cat "$LOG/cpplint" "$LOG/uncrustify"
  else
    echo "   줄마다 보려면: bash tools/lint_ros.sh --cpp"
  fi
fi

if [ "$fail" = 0 ]; then echo "lint_ros: 통과"; else echo "lint_ros: 고칠 것이 있습니다"; fi
exit "$fail"
