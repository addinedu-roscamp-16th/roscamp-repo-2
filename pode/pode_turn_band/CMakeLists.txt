cmake_minimum_required(VERSION 3.8)
project(pode_turn_band)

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

# controller 플러그인
add_library(pode_turn_band_plugin SHARED src/turn_band_shim.cpp)
target_include_directories(pode_turn_band_plugin PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include/${PROJECT_NAME}>
  ${nav2_core_INCLUDE_DIRS})
target_link_libraries(pode_turn_band_plugin PUBLIC
  rclcpp::rclcpp
  rclcpp_lifecycle::rclcpp_lifecycle
  pluginlib::pluginlib
  nav2_util::nav2_util_core
  nav2_costmap_2d::nav2_costmap_2d_core
  ${geometry_msgs_TARGETS} ${nav_msgs_TARGETS})

pluginlib_export_plugin_description_file(nav2_core turn_band_plugin.xml)

install(TARGETS pode_turn_band_plugin
  ARCHIVE DESTINATION lib
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin)
install(DIRECTORY include/ DESTINATION include/${PROJECT_NAME})
install(FILES turn_band_plugin.xml DESTINATION share/${PROJECT_NAME})

if(BUILD_TESTING)
  find_package(ament_cmake_gtest REQUIRED)
  find_package(tf2_ros REQUIRED)
  ament_add_gtest(test_turn_band_shim test/test_turn_band_shim.cpp TIMEOUT 120)
  target_link_libraries(test_turn_band_shim pode_turn_band_plugin tf2_ros::tf2_ros)
endif()

ament_package()
