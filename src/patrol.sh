#!/usr/bin/env bash
# Loop the robot through a few waypoints on a saved map until Ctrl-C (demo day patrol).
#
#   src/patrol.sh            # A -> B -> C -> D -> A -> ... until Ctrl-C
#   src/patrol.sh --dock     # same, but drive to the dock after Ctrl-C
#   src/patrol.sh --where    # print the robot's current map pose, to fill in WAYPOINTS
#
# Needs Nav2 already running on the same map, e.g.
#   ros2 launch src/robot_nav/launch/robot.launch.py \
#       map:=/root/ros2_ws/maps/<room>.yaml database:=/root/ros2_ws/maps/<room>.db
#
# To get waypoints: drive the robot (DualSense) to each spot, run --where, copy x y yaw.
# Someone ready at the Create 3 button.
set -o pipefail

# x  y  yaw(deg)  in the map frame: a ~1.3 m x 1 m loop in the open area of maps/203
# (each point >= 0.57 m from the nearest obstacle). Other rooms: replace with --where.
WAYPOINTS=(
  "-2.5  1.6     0"
  "-1.2  1.5  -100"
  "-1.4  0.5   180"
  "-2.7  0.6    80"
)

export ROS_DOMAIN_ID=0
source /opt/ros/humble/setup.bash
[ -f /root/ros2_ws/install/setup.bash ] && source /root/ros2_ws/install/setup.bash

DOCK=0
case "${1:-}" in
  --dock) DOCK=1 ;;
  --where)
    echo "[patrol] current pose (map -> base_link):"
    timeout 4 ros2 run tf2_ros tf2_echo map base_link 2>/dev/null \
      | grep -m2 -E "Translation|RPY \(degree\)"
    echo "[patrol] use x, y from Translation and the last number of RPY (degree) as yaw"
    exit 0 ;;
  -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  "") ;;
  *) echo "[patrol] unknown argument: $1 (use --dock, --where or --help)"; exit 2 ;;
esac

STOP=0
trap 'STOP=1' INT TERM

goal() {
  local x=$1 y=$2 yaw=$3 qz qw
  read -r qz qw < <(awk -v d="$yaw" 'BEGIN { r = d * 3.14159265 / 360; printf "%.4f %.4f\n", sin(r), cos(r) }')
  ros2 action send_goal /navigate_to_pose nav2_msgs/action/NavigateToPose "{
    pose: {
      header: {frame_id: 'map'},
      pose: {
        position: {x: $x, y: $y, z: 0.0},
        orientation: {x: 0.0, y: 0.0, z: $qz, w: $qw}
      }
    }
  }"
}

LAP=1
echo "[patrol] ${#WAYPOINTS[@]} waypoints, looping. Ctrl-C to stop."
while [ "$STOP" = 0 ]; do
  for i in "${!WAYPOINTS[@]}"; do
    [ "$STOP" = 1 ] && break
    read -r x y yaw <<< "${WAYPOINTS[$i]}"
    echo "[patrol] lap $LAP, waypoint $((i + 1))/${#WAYPOINTS[@]}: x=$x y=$y yaw=$yaw"
    if ! goal "$x" "$y" "$yaw" | grep -E --line-buffered "Goal (accepted|rejected)|Goal finished|status"; then
      [ "$STOP" = 1 ] || { echo "[patrol] WARN: goal failed, trying the next one"; sleep 1; }
    fi
  done
  LAP=$((LAP + 1))
done

echo
echo "[patrol] stopped (Ctrl-C cancels the current Nav2 goal)."
if [ "$DOCK" = 1 ]; then
  trap - INT TERM
  echo "[patrol] docking..."
  ros2 action send_goal /dock irobot_create_msgs/action/Dock "{}"
fi
