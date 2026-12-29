cmake_minimum_required(VERSION 3.8)
project(pode_delay_comp)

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

# 예측기(ROS 없음)
add_library(pode_delay_predictor STATIC src/delay_predictor.cpp)
set_target_properties(pode_delay_predictor PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_include_directories(pode_delay_predictor PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>)

# controller 플러그인
add_library(pode_delay_comp_plugin SHARED src/delay_comp_shim.cpp)
target_include_directories(pode_delay_comp_plugin PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>
  ${nav2_core_INCLUDE_DIRS})
target_link_libraries(pode_delay_comp_plugin PUBLIC
  pode_delay_predictor
  rclcpp::rclcpp
  rclcpp_lifecycle::rclcpp_lifecycle
  pluginlib::pluginlib
  nav2_util::nav2_util_core
  nav2_costmap_2d::nav2_costmap_2d_core
  ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS})

pluginlib_export_plugin_description_file(nav2_core delay_comp_plugin.xml)

install(TARGETS pode_delay_comp_plugin
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)
install(DIRECTORY include/ DESTINATION include/${PROJECT_NAME})
install(FILES delay_comp_plugin.xml DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  find_package(tf2_ros REQUIRED)
  ament_add_gtest(test_delay_predictor test/test_delay_predictor.cpp)
  target_link_libraries(test_delay_predictor pode_delay_predictor)
  # RotationShim · TimingShim · MPPI는 pluginlib로 이름으로 불러온다(링크하지 않음)
  ament_add_gtest(test_delay_comp_shim test/test_delay_comp_shim.cpp TIMEOUT 120)
  target_link_libraries(test_delay_comp_shim pode_delay_comp_plugin tf2_ros::tf2_ros)
endif()

ament_package()
