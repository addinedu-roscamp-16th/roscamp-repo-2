import uuid

import rclpy
from rclpy.node import Node
from rclpy.action import ActionClient

from fleet_interfaces.action import SwapBasket
from fleet_interfaces.srv import SetMode


def wait_future(node, future, timeout=None):

    rclpy.spin_until_future_complete(
        node, future, timeout_sec=timeout
    )

    if not future.done():
        raise RuntimeError("Response timeout")

    return future.result()


def main():

    rclpy.init()

    node = Node("phony_swap_basket_client")
    goal_handle = None

    try:

        mode_client = node.create_client(
            SetMode,
            "/arm_ship/set_mode"
        )

        action_client = ActionClient(
            node,
            SwapBasket,
            "/arm_ship/swap_basket"
        )

        print("[WAIT] Waiting for Phony node", flush=True)

        if not mode_client.wait_for_service(timeout_sec=20.0):
            raise RuntimeError("SetMode service unavailable")

        if not action_client.wait_for_server(timeout_sec=20.0):
            raise RuntimeError("SwapBasket action unavailable")

        # TEST 모드 자동 설정
        request = SetMode.Request()
        request.request_id = "mode-" + uuid.uuid4().hex[:8]
        request.mode = "TEST"

        response = wait_future(
            node,
            mode_client.call_async(request),
            10.0
        )

        if response is None or not response.accepted:
            raise RuntimeError(f"SetMode failed: {response}")

        print("[MODE] TEST accepted", flush=True)

        # 출고 + 입고 연속 실행
        goal = SwapBasket.Goal()

        goal.order_id = "swap-" + uuid.uuid4().hex[:8]
        goal.robot_id = "pode1"
        goal.station_id = "OUTBOUND"

        goal.take_full = True
        goal.put_empty = True

        def feedback(msg):
            print(
                f"[PHASE] {msg.feedback.phase}",
                flush=True
            )

        print("[START] TAKE_FULL -> PUT_EMPTY", flush=True)

        goal_handle = wait_future(
            node,
            action_client.send_goal_async(
                goal,
                feedback_callback=feedback
            )
        )

        if goal_handle is None or not goal_handle.accepted:
            raise RuntimeError("Goal rejected")

        response = wait_future(
            node,
            goal_handle.get_result_async()
        )

        result = response.result

        print("\n========== RESULT ==========", flush=True)
        print("success:", result.success)
        print("took_full:", result.took_full)
        print("put_empty_done:", result.put_empty_done)
        print("reason:", result.reason)
        print("============================", flush=True)

        return 0 if result.success else 1

    except KeyboardInterrupt:

        print("[CANCEL] User interrupted", flush=True)

        if goal_handle is not None and rclpy.ok():
            try:
                wait_future(
                    node,
                    goal_handle.cancel_goal_async(),
                    3.0
                )
            except Exception as exc:
                print("[CANCEL ERROR]", exc, flush=True)

        return 130

    except Exception as exc:

        print("[ERROR]", exc, flush=True)
        return 1

    finally:

        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
