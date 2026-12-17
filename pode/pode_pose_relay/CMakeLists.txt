cmake_minimum_required(VERSION 3.8)
project(pode_pose_relay)

if(NOT CMAKE_CXX_STANDARD)
  set(CMAKE_CXX_STANDARD 17)
endif()
if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_components REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(tf2_msgs REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "msg/PoseRelay.msg"
  DEPENDENCIES geometry_msgs)
rosidl_get_typesupport_target(typesupport ${PROJECT_NAME} rosidl_typesupport_cpp)

# 컴포넌트와 단독 실행 파일 pose_relay
add_library(pose_relay_node SHARED src/pose_relay_node.cpp)
target_include_directories(pose_relay_node PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>)
target_link_libraries(pose_relay_node PUBLIC
  rclcpp::rclcpp
  rclcpp_components::component
  ${nav_msgs_TARGETS} ${tf2_msgs_TARGETS} ${typesupport})
rclcpp_components_register_node(pose_relay_node
  PLUGIN "pode_pose_relay::PoseRelayNode"
  EXECUTABLE pose_relay)

install(TARGETS pose_relay_node
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  ament_add_gtest(test_pose_relay test/test_pose_relay.cpp TIMEOUT 60)
  target_link_libraries(test_pose_relay pose_relay_node)
endif()

ament_export_dependencies(rosidl_default_runtime)
ament_package()
