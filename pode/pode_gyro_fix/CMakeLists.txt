cmake_minimum_required(VERSION 3.8)
project(pode_gyro_fix)

if(NOT CMAKE_CXX_STANDARD)
  set(CMAKE_CXX_STANDARD 17)
endif()
if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)

add_executable(gyro_fix src/gyro_fix.cpp)
target_include_directories(gyro_fix PRIVATE
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>)
target_link_libraries(gyro_fix PRIVATE rclcpp::rclcpp ${nav_msgs_TARGETS} ${sensor_msgs_TARGETS})

install(TARGETS gyro_fix DESTINATION lib/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  ament_add_gtest(test_gyro_rule test/test_gyro_rule.cpp)
  target_include_directories(test_gyro_rule PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/include)
endif()

ament_package()
