cmake_minimum_required(VERSION 3.8)
project(pode_rpp_center)

if(NOT CMAKE_CXX_STANDARD)
  set(CMAKE_CXX_STANDARD 17)
endif()
if(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  add_compile_options(-Wall -Wextra -Wpedantic)
endif()

find_package(ament_cmake REQUIRED)
find_package(rclcpp REQUIRED)
find_package(rclcpp_lifecycle REQUIRED)
find_package(pluginlib REQUIRED)
find_package(nav2_core REQUIRED)
find_package(nav2_util REQUIRED)
find_package(nav2_costmap_2d REQUIRED)
find_package(geometry_msgs REQUIRED)
find_package(nav_msgs REQUIRED)
find_package(sensor_msgs REQUIRED)
find_package(tf2_ros REQUIRED)

# 통로 가운데 선 계산(ROS 없음)
add_library(pode_corridor STATIC src/corridor.cpp)
set_target_properties(pode_corridor PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_include_directories(pode_corridor PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>)

# controller 플러그인
add_library(pode_rpp_center_plugin SHARED src/center_shim.cpp)
target_include_directories(pode_rpp_center_plugin PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>
  ${nav2_core_INCLUDE_DIRS})
target_link_libraries(pode_rpp_center_plugin PUBLIC
  pode_corridor
  rclcpp::rclcpp
  rclcpp_lifecycle::rclcpp_lifecycle
  pluginlib::pluginlib
  nav2_util::nav2_util_core
  nav2_costmap_2d::nav2_costmap_2d_core
  tf2_ros::tf2_ros
  ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS} ${sensor_msgs_TARGETS})

pluginlib_export_plugin_description_file(nav2_core rpp_center_plugin.xml)

install(TARGETS pode_rpp_center_plugin
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)
install(DIRECTORY include/ DESTINATION include/${PROJECT_NAME})
install(FILES rpp_center_plugin.xml DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  ament_add_gtest(test_corridor test/test_corridor.cpp)
  target_link_libraries(test_corridor pode_corridor)
  # RPP는 pluginlib로 이름으로 불러온다(링크하지 않음)
  ament_add_gtest(test_center_shim test/test_center_shim.cpp TIMEOUT 180)
  target_link_libraries(test_center_shim pode_rpp_center_plugin)
  # 실물 bag의 라이다를 같은 계산에 넣어 보는 도구(글자 줄 입력)
  add_executable(corridor_replay test/corridor_replay.cpp)
  target_link_libraries(corridor_replay pode_corridor)
endif()

ament_package()
