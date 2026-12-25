cmake_minimum_required(VERSION 3.8)
project(pode_tray_filter)

if(NOT CMAKE_CXX_STANDARD)
  set(CMAKE_CXX_STANDARD 17)
endif()
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_components REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(tf2 REQUIRED)
find_package(tf2_msgs REQUIRED)

# 컴포넌트와 단독 실행 파일 tray_filter
add_library(tray_filter_node SHARED src/tray_filter.cpp)
target_include_directories(tray_filter_node PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>)
target_link_libraries(tray_filter_node PUBLIC
  rclcpp::rclcpp rclcpp_components::component tf2::tf2
  ${sensor_msgs_TARGETS} ${tf2_msgs_TARGETS})
rclcpp_components_register_node(tray_filter_node
  PLUGIN "pode_tray_filter::TrayFilterNode"
  EXECUTABLE tray_filter)

install(TARGETS tray_filter_node
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  ament_add_gtest(test_tray test/test_tray.cpp)
  target_include_directories(test_tray PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/include)
endif()

ament_package()
