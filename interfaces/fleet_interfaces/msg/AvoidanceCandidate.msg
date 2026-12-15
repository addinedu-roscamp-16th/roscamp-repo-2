# Repeated at about 5 Hz. detected=false clears the previous candidate.
string robot_id
bool detected
string OBSTACLE_OBJECT="object"
string OBSTACLE_PERSON="person"
string OBSTACLE_ROBOT="robot"
string OBSTACLE_UNKNOWN="unknown"
string obstacle_kind
geometry_msgs/Point obstacle_map
float32 body_gap_m
builtin_interfaces/Time stamp
