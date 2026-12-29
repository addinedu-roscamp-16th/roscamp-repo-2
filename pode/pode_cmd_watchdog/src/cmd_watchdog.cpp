// 움직이는 명령이 새로 오지 않으면 속도 0을 보낸다.
//   cmd_watchdog /pode1/cmd_vel
#include <chrono>
#include <cstdio>
#include <memory>
#include <string>
#include <vector>

#include "geometry_msgs/msg/twist.hpp"
#include "pode_cmd_watchdog/watchdog_rule.hpp"
#include "rclcpp/rclcpp.hpp"

namespace
{

class Watchdog : public rclcpp::Node
{
public:
  explicit Watchdog(const std::string & topic)
  // rosout과 파라미터 서비스는 끈다(경고는 stderr로 나간다)
  : Node("cmd_watchdog", rclcpp::NodeOptions().enable_rosout(false).start_parameter_services(false))
  {
    pub_ = create_publisher<geometry_msgs::msg::Twist>(topic, 10);
    sub_ = create_subscription<geometry_msgs::msg::Twist>(
      topic, 10, [this](geometry_msgs::msg::Twist::ConstSharedPtr msg) {
        rule_.onCommand(msg->linear.x, msg->angular.z, pode_cmd_watchdog::Clock::now());
      });
    timer_ = create_wall_timer(std::chrono::milliseconds(50), [this]() {
        if (rule_.overdue(pode_cmd_watchdog::Clock::now())) {
          pub_->publish(geometry_msgs::msg::Twist());
          RCLCPP_WARN(get_logger(), "command not renewed: zero velocity sent");
        }
      });
    RCLCPP_INFO(get_logger(), "watching %s", topic.c_str());
  }

private:
  pode_cmd_watchdog::WatchdogRule rule_;
  rclcpp::Publisher<geometry_msgs::msg::Twist>::SharedPtr pub_;
  rclcpp::Subscription<geometry_msgs::msg::Twist>::SharedPtr sub_;
  rclcpp::TimerBase::SharedPtr timer_;
};

}  // namespace

int main(int argc, char ** argv)
{
  const std::vector<std::string> args = rclcpp::init_and_remove_ros_arguments(argc, argv);
  if (args.size() < 2 || args[1].empty() || args[1][0] != '/') {
    std::printf("움직이는 명령이 새로 오지 않으면 속도 0을 보낸다.\n\n    cmd_watchdog /pode1/cmd_vel\n");
    rclcpp::shutdown();
    return 2;
  }
  rclcpp::executors::SingleThreadedExecutor executor;
  auto node = std::make_shared<Watchdog>(args[1]);
  executor.add_node(node);
  executor.spin();
  rclcpp::shutdown();
  return 0;
}
