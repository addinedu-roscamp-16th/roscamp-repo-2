# ---- 브리지 실행: 웹(uvicorn, 메인 스레드)과 BridgeNode(실행기, 뒷 스레드)를 한 프로세스로 (설계 6.1) ----
import logging
import os
import signal
import threading

import rclpy
import uvicorn
from fastapi import FastAPI
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.signals import SignalHandlerOptions

from service_bridge.core.db import DbHolder, dsns_from_env, same_database
from service_bridge.core.estop import EStopState
from service_bridge.core.mode_switch import ModeSwitcher, SwitchPorts
from service_bridge.core.run_mode import RunModeView
from service_bridge.logging_setup import setup_logging
from service_bridge.ros.bridge_node import BridgeNode
from service_bridge.web.app import create_app

DEFAULT_WEB_HOST = "0.0.0.0"
DEFAULT_WEB_PORT = 8000
EXECUTOR_JOIN_SEC = 3.0


# ---- 노드와 앱 묶기 (시험도 이 함수를 쓴다) ----
def build(db: DbHolder, **node_kwargs) -> tuple[BridgeNode, FastAPI]:
    """노드를 먼저 만든다: 켤 때 모드는 노드 매개변수(-p mode:=)에서만 읽고, 노드가 그 모드로
    db.start를 부르기 때문. 노드의 로봇 · central 콜백은 앱이 생긴 뒤에야 불리도록(실행기를
    돌리기 전) 앱을 나중에 가리킨다."""
    holder: dict[str, FastAPI] = {}

    def on_robots(robots: list[dict]) -> None:
        app = holder.get("app")
        if app is not None:
            app.state.robots.put(list(robots))

    def on_central(view: str) -> None:
        # 관리자 work_state.central (바뀌면 앱이 work_state를 다시 보냄)
        app = holder.get("app")
        if app is not None:
            app.state.central.put(view)

    def on_run_mode(run_mode: str, applied: bool) -> None:
        # 브리지가 DB에서 읽은 작업 모드와 central 반영 여부 (바뀌면 앱이 work_state · 고객 안내를 보냄)
        app = holder.get("app")
        if app is not None:
            app.state.run_mode.put(RunModeView(run_mode, applied))

    # 전환 포트는 빈 채로 먼저 만들고, 노드 · 앱 · 전환기가 생긴 뒤 칸을 채운다(순환 끊기, Ruling F5)
    ports = SwitchPorts()
    # 비상정지 값 칸은 하나: 노드가 쓰고(구독) 웹이 읽는다(ES-04)
    estop = EStopState()
    node = BridgeNode(db, on_robots=on_robots, on_central=on_central,
                      on_run_mode=on_run_mode, estop_state=estop, **node_kwargs)
    # 모드 전환 절차(TM-03): ②는 노드가 central을, ④는 웹이 리스너 · 화면을 맡는다.
    # 전환 · 취소 API(웹)가 쓰므로 앱보다 먼저 만들고, 포트 칸은 앱이 생긴 뒤 채운다
    sw = ModeSwitcher(db, ports)
    # 웹도 쥐개를 받는다: 요청마다 지금 묶음 · 모드를 한 번 읽는다(TM-04)
    app = create_app(db, node.wake_dispatch,
                     wake_commands=node.wake_commands, wake_run_mode=node.wake_run_mode,
                     switcher=sw, estop=estop, estop_url=node.estop_url)
    holder["app"] = app
    web = app.state.web_switch
    ports.pause_applied = node.pause_applied
    ports.wake_run_mode = node.wake_run_mode
    ports.stop_listener = web.stop_listener
    ports.start_listener = web.start_listener
    ports.reset_screens = web.reset_screens
    ports.publish_mode = node.publish_mode
    ports.arm_central = node.arm_central
    ports.central_resynced = node.central_resynced
    ports.forget_backoff = node.forget_backoff
    node.attach_switcher(sw)
    return node, app


def _web_address() -> tuple[str, int]:
    return (os.environ.get("IPONIC_WEB_HOST", DEFAULT_WEB_HOST),
            int(os.environ.get("IPONIC_WEB_PORT", str(DEFAULT_WEB_PORT))))


# ---- SIGTERM ----
class _Terminated(Exception):
    pass


def _on_sigterm(_sig, _frame) -> None:
    # uvicorn은 run()이 끝날 때 받은 신호를 원래 처리기로 다시 낸다. 기본 SIGTERM 처리기면
    # 그 자리에서 프로세스가 죽어 아래 끄기 순서를 건너뛰므로, 예외로 바꿔 finally로 보낸다
    raise _Terminated()


# ---- 켤 때 두 DB 검사 (설계 3-2, 사용자 결정 12-16) ----
def _check_two_dbs(dsns: dict[str, str]) -> None:
    """두 DSN이 같은 DB면 켜지 않는다. 시험 DB에 붙지 못하면 경고만 하고 켠다
    (전환을 시작할 때 다시 본다)."""
    if "TEST" not in dsns:
        return
    try:
        same = same_database(dsns["NORMAL"], dsns["TEST"])
    except Exception as e:
        logging.getLogger("service_bridge").warning(
            f"시험 DB에 붙지 못함 — 전환을 시작할 때 다시 확인: {e!r}")
        return
    if same:
        raise SystemExit("두 DB 연결이 같은 DB를 가리켜 켜지 않음: IPONIC_DB_DSN과 "
                         "IPONIC_DB_DSN_TEST에 서로 다른 DB를 주세요")


def _spin(executor: MultiThreadedExecutor) -> None:
    try:
        executor.spin()
    except ExternalShutdownException:
        pass


def main(args=None):
    setup_logging()
    # rclpy보다 먼저: 켜지 않을 때는 아무것도 만들지 않는다
    dsns = dsns_from_env()
    _check_two_dbs(dsns)
    # 묶음은 노드가 켤 때 모드로 연다(db.start). 풀은 기다리지 않고 열리고 첫 연결 확인은 노드 타이머
    db = DbHolder(dsns)
    # 신호(SIGINT · SIGTERM)는 메인 스레드의 uvicorn이 받는다
    rclpy.init(args=args, signal_handler_options=SignalHandlerOptions.NO)
    signal.signal(signal.SIGTERM, _on_sigterm)
    node = None
    thread = None
    # 스레드 수는 풀 크기(4)와 같게: 콜백마다 연결 하나를 쓰므로 더 많으면 풀 대기만 는다
    executor = MultiThreadedExecutor(num_threads=4)
    try:
        node, app = build(db)
        executor.add_node(node)
        thread = threading.Thread(target=_spin, args=(executor,), name="ros_executor",
                                  daemon=True)
        thread.start()
        host, port = _web_address()
        # 끝나면 돌아온다: 앱 lifespan이 WS를 닫고 LISTEN을 멈춘 뒤
        uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_config=None, access_log=False)).run()
    except (KeyboardInterrupt, _Terminated):
        # SIGINT는 KeyboardInterrupt, SIGTERM은 _Terminated로 (uvicorn이 다시 낸 신호)
        pass
    finally:
        # 끌 때(1단계 순서): 서버 먼저 없앰 → 실행기 멈춤 → 노드 → 지금 묶음(브리지 풀, 웹 풀).
        # 새 요청을 먼저 막아, 처리 중인 콜백이 닫힌 풀을 만나지 않게 한다
        if node is not None:
            node.close_servers()
        executor.shutdown(timeout_sec=2.0)
        if thread is not None:
            thread.join(timeout=EXECUTOR_JOIN_SEC)
        if node is not None:
            node.destroy_node()
        try:
            snap = db.current()
        except RuntimeError:  # 노드가 모드를 읽기 전에 멈춤: 연 묶음이 없다
            snap = None
        if snap is not None:
            snap.bundle.close()
        rclpy.try_shutdown()
        # 끝까지 왔는지 기록(시험 · 손 확인에서 끄기 순서가 다 돌았는지 봄)
        rclpy.logging.get_logger("service_bridge").info("브리지 끝")


if __name__ == "__main__":
    main()
