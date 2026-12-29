# ---- 켜는 순서: action 서버가 보인 뒤에 lifecycle manager에 STARTUP을 보낸다(G12) ----
# bt_navigator는 activate할 때 행동 트리를 읽고, 트리의 ComputePathToPose 노드가 그 서버
# (compute_path_keep)를 wait_for_service_timeout(1초)만 기다린다. 서버가 아직 없으면
# "Error loading XML"로 activate가 실패하고 lifecycle manager가 bringup을 멈춘다. 그래서
# nav2.launch.py는 주행 쪽 manager를 autostart 없이 띄우고 StartAfterServer가 서버를 본 뒤 켠다.
# launch 프로세스의 ROS 노드(launch_ros, LoadComposableNodes와 같은 방식)를 써서 프로세스를
# 늘리지 않는다(Gazebo 세 대는 LOCALHOST DDS 참여자 한도 약 32에 가깝다).
import time

from launch.action import Action

WAIT_S = 1.0
LOG_EVERY_S = 5.0
POLL_S = 0.05


def start_after_server(node, server, manager, delay_s, logger, stopped=lambda: False) -> bool:
    """delay_s를 기다리고, server(절대 action 이름)가 보이면 manager(절대 이름)를 켠다.
    STARTUP 바로 앞에서 서버를 다시 보고(plan_keep은 respawn한다), manager의 답은 시간
    상한 없이 기다린다(5초마다 경고). STARTUP이 실패로 답하면 RESET을 보내고, RESET이 성공으로
    답해야 서버를 다시 기다려 다시 켠다. RESET도 실패하면 더 하지 않는다(주행 쪽은 꺼진 채).
    답 대신 예외가 오면(모름) RESET도 다시 STARTUP도 하지 않고 멈춘다.
    성공한 뒤에는 다시 보내지 않는다. node는 다른 곳에서 spin되고 있어야 한다(응답을 받으려고).
    켰으면 참, 멈추거나 포기하면 거짓."""
    from nav2_msgs.action import ComputePathToPose
    from nav2_msgs.srv import ManageLifecycleNodes
    from rclpy.action import ActionClient

    end = time.monotonic() + delay_s
    if delay_s > 0:
        logger.info(f"waiting {delay_s:.1f} s before starting {manager}")
    while time.monotonic() < end:
        if stopped():
            return False
        time.sleep(min(POLL_S, max(0.0, end - time.monotonic())))
    action = ActionClient(node, ComputePathToPose, server)
    client = node.create_client(ManageLifecycleNodes, f"{manager}/manage_nodes")

    def call(command, what):
        """manager의 답(참·거짓). 보내지 못하면 거짓. launch가 멈추거나 답 대신 예외(모름)면
        None이다: 그때는 더 보내지 않는다."""
        if stopped():
            return None
        try:
            future = client.call_async(ManageLifecycleNodes.Request(command=command))
        except Exception as error:  # noqa: BLE001  요청이 가지 않음: 실패 답과 같다
            logger.error(f"{manager} {what} could not be sent: {error!r}")
            return False
        begun = said = time.monotonic()
        while not future.done():
            if stopped():
                future.cancel()
                return None
            if time.monotonic() - said >= LOG_EVERY_S:
                said = time.monotonic()
                logger.warning(f"{manager} {what} has not answered after"
                               f" {said - begun:.0f} s, still waiting")
            time.sleep(POLL_S)
        if stopped():
            return None
        try:
            return bool(future.result().success)
        except Exception as error:  # noqa: BLE001  manager 쪽 상태를 모름: 다시 보내지 않는다
            logger.error(f"{manager} {what} gave no answer: {error!r}, state unknown,"
                         " navigation may stay off, restart the robot launch")
            return None

    try:
        started = said = time.monotonic()
        while not stopped():
            ready = (action.wait_for_server(timeout_sec=WAIT_S)
                     and client.wait_for_service(timeout_sec=WAIT_S)
                     and action.server_is_ready())  # STARTUP 바로 앞에서 다시 본다
            if not ready:
                if time.monotonic() - said >= LOG_EVERY_S:
                    said = time.monotonic()
                    logger.warning(f"{server} or {manager}/manage_nodes is not up after"
                                   f" {said - started:.0f} s, {manager} waits")
                continue
            logger.info(f"{server} is up after {time.monotonic() - started:.1f} s,"
                        f" starting {manager}")
            started_ok = call(ManageLifecycleNodes.Request.STARTUP, "startup")
            if started_ok is None:
                return False
            if started_ok:
                logger.info(f"{manager} startup succeeded")
                return True
            # 실패한 bringup은 노드를 반쯤 켠 채 둔다. RESET이 성공해야 다시 켠다
            logger.error(f"{manager} startup failed, resetting it")
            reset_ok = call(ManageLifecycleNodes.Request.RESET, "reset")
            if reset_ok is None:
                return False
            if not reset_ok:
                logger.error(f"{manager} reset failed too: navigation stays off,"
                             " restart the robot launch")
                return False
            logger.warning(f"{manager} reset, waiting for {server} to start it again")
        return False
    finally:
        node.destroy_client(client)
        action.destroy()


class StartAfterServer(Action):
    """launch action: 뒤에서 start_after_server를 돌린다. 이름과 지연은 고정 값으로 받는다
    (include 인자는 밖으로 새어 다음 로봇 값이 되기 때문에, 만들 때 이미 읽은 값을 준다)."""

    def __init__(self, *, server: str, manager: str, delay_s: float, name: str, **kwargs):
        super().__init__(**kwargs)
        self.server, self.manager, self.delay_s, self.name = server, manager, delay_s, name

    def execute(self, context):
        import launch.logging
        from launch_ros.ros_adapters import get_ros_node
        node = get_ros_node(context)
        logger = launch.logging.get_logger(self.name)
        context.add_completion_future(context.asyncio_loop.run_in_executor(
            None, start_after_server, node, self.server, self.manager, self.delay_s, logger,
            lambda: context.is_shutdown))
