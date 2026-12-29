# ---- 비상정지 신호 (/safety/estop, estop 노드 → 로봇 · fleet · 브리지, LATCHED) ----
# 로봇은 켜진 뒤 active=false를 받기 전에는 비상정지 중과 똑같이 다룬다(값 모름 = 정지).
# 같은 값을 다시 받으면(estop 노드가 다시 켜져 저장한 값을 다시 냄) 아무것도 바꾸지 않는다.

# ---- source에 넣는 값 ----
string SOURCE_ADMIN="ADMIN"      # 관리자 화면 [비상정지] · [비상정지 해제]
string SOURCE_TABLET="TABLET"    # 현장 태블릿 (화면은 다음 회차)
string SOURCE_BOOT="BOOT"        # estop 노드가 저장한 값을 읽지 못해(없음 · 깨짐) 정지로 시작함

# ---- 지금 값 ----
bool active                      # true = 비상정지 중
string source                    # 마지막으로 값을 바꾼 쪽 (위 SOURCE_*)
builtin_interfaces/Time stamp    # 값이 마지막으로 바뀐 시각. 다시 켜져 다시 낼 때도 저장한 같은 값. 해제 요청(EStopRelease)이 이 값으로 정지를 가리킴
                                 # 값이 바뀔 때마다 앞 stamp보다 큼(시계가 같거나 뒤로 가면 앞 값 + 1 ns). 그래서 정지마다 stamp가 다름
                                 # 단, 저장한 값을 읽지 못한 BOOT 시작은 앞 값을 모르므로 지금 시각
