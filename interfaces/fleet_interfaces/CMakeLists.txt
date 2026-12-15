cmake_minimum_required(VERSION 3.8)
project(fleet_interfaces)
find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(builtin_interfaces REQUIRED)
rosidl_generate_interfaces(${PROJECT_NAME}
      "msg/AvoidanceCandidate.msg"
      "msg/AvoidanceState.msg"
      "msg/RobotState.msg"
      "msg/RobotStatus.msg"
      "msg/RobotStatusArray.msg"
      "msg/OrderItem.msg"
      "msg/Order.msg"
      "msg/OrderBoard.msg"
      "msg/Assignment.msg"
      "msg/AssignmentArray.msg"
      "msg/ZoneState.msg"
      "msg/ZoneStateArray.msg"
      "msg/FleetEvent.msg"
      "msg/Segment.msg"
      "msg/ArmState.msg"
      "msg/ItemArray.msg"
      "msg/OpenTrip.msg"
      "msg/SystemMode.msg"
      "msg/CloseState.msg"
      "msg/CentralState.msg"
      "msg/MovePlan.msg"
      "action/MoveTo.action"
      "action/Dock.action"
      "action/FillBasket.action"
      "action/SwapBasket.action"
      "action/StandBox.action"
      "action/Retreat.action"
      "srv/SetAvoidance.srv"
      "srv/SetDriveSource.srv"
      "srv/ReportOrder.srv"
      "srv/ConfirmClear.srv"
      "srv/Reinstate.srv"
      "srv/CheckClear.srv"
      "srv/SetRunMode.srv"
      "srv/SubmitTrip.srv"
      "srv/SubmitOrder.srv"
      "srv/CancelOrder.srv"
      "srv/SetAssignHold.srv"
      "srv/GetCloseState.srv"
      "srv/Hello.srv"
      "srv/ListOpenTrips.srv"
      "srv/ReportTrip.srv"
      "srv/ReportCommand.srv"
      "srv/ReportEvent.srv"
      "srv/CheckStock.srv"
      "srv/TripCommand.srv"
      "srv/RobotCommand.srv"
      "srv/SetLock.srv"
      "srv/ForceInput.srv"
      "srv/SetPause.srv"
      "srv/SetMode.srv"
      DEPENDENCIES geometry_msgs nav_msgs builtin_interfaces)
install(FILES contract.yaml DESTINATION share/${PROJECT_NAME})
ament_export_dependencies(rosidl_default_runtime)
ament_package()
