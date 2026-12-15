# Repeated at about 5 Hz; DONE and FAILED remain until STOP is acknowledged.
string robot_id
string session_id
string STATE_IDLE="IDLE"
string STATE_READY="READY"
string STATE_AVOIDING="AVOIDING"
string STATE_DONE="DONE"
string STATE_FAILED="FAILED"
string state
string reason
geometry_msgs/Pose2D pose_map
geometry_msgs/Point obstacle_map
bool stopped
builtin_interfaces/Time stamp
