cmake_minimum_required(VERSION 3.8)
project(pode_cmd_watchdog)

if(NOT CMAKE_CXX_STANDARD)
  set(CMAKE_CXX_STANDARD 17)
endif()
if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(geometry_msgs REQUIRED)

add_executable(cmd_watchdog src/cmd_watchdog.cpp)
target_include_directories(cmd_watchdog PRIVATE
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>)
target_link_libraries(cmd_watchdog PRIVATE rclcpp::rclcpp ${geometry_msgs_TARGETS})

install(TARGETS cmd_watchdog DESTINATION lib/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  find_package(ament_cmake_pytest REQUIRED)
  ament_add_gtest(test_watchdog_rule test/test_watchdog_rule.cpp)
  target_include_directories(test_watchdog_rule PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/include)
  # 파이썬 판과 동작 비교(실제 ROS 통신, 도메인 72 고정)
  ament_add_pytest_test(test_behavior test/test_behavior.py TIMEOUT 120
    ENV CMD_WATCHDOG_EXE=$<TARGET_FILE:cmd_watchdog>
        CMD_WATCHDOG_PY=${CMAKE_CURRENT_SOURCE_DIR}/../../tools/real_pode/cmd_watchdog.py)
endif()

ament_package()
