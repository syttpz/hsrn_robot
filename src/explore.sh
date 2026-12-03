#!/usr/bin/env bash
# One-command frontier exploration on the real robot.
#
#   src/explore.sh                  # explore, save the map when done, keep running
#   src/explore.sh cam_x:=0.12      # extra arguments go to explore.launch.py
#
# 1. makes a new folder maps/explore_<date-time>/
# 2. starts src/robot_nav/launch/explore.launch.py (camera, RTAB-Map, Nav2, explore_lite)
# 3. when explore_lite reports exploration_complete, saves my_map.yaml/.pgm into the folder
# 4. keeps running (robot drives back to the start) until you press Ctrl-C
# 5. Ctrl-C: saves the map first if it wasn't saved yet, then stops everything and gives
#    RTAB-Map time to finish writing rtabmap.db
#
# Do not run src/startmapping.sh at the same time. Someone ready at the Create 3 button.
set -o pipefail

case "${1:-}" in
  -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAUNCH_FILE="$HERE/robot_nav/launch/explore.launch.py"
MAP_DIR="/root/ros2_ws/maps"   # ./maps on the host

export ROS_DOMAIN_ID=0
source /opt/ros/humble/setup.bash
[ -f /opt/explore_ws/install/setup.bash ] && source /opt/explore_ws/install/setup.bash
[ -f /root/ros2_ws/install/setup.bash ] && source /root/ros2_ws/install/setup.bash

if ! ros2 pkg prefix explore_lite >/dev/null 2>&1; then
  echo "[explore] explore_lite is not installed. Rebuild the robot image on the host:"
  echo "[explore]     docker compose build robot && docker compose up -d robot"
  exit 1
fi

RUN_DIR="$MAP_DIR/explore_$(date +%Y%m%d_%H%M%S)"
DB="$RUN_DIR/rtabmap.db"
MAP_OUT="$RUN_DIR/my_map"
DONE_FLAG="$(mktemp)"; rm -f "$DONE_FLAG"   # appears when exploration is complete
mkdir -p "$RUN_DIR"

LAUNCH_PID=""; WATCH_PID=""; SAVED=0; STOPPING=0

save_map() {
  [ "$SAVED" = 1 ] && return
  echo "[explore] saving 2D map from /map -> $MAP_OUT.yaml/.pgm ..."
  if timeout 20 ros2 run nav2_map_server map_saver_cli -t /map -f "$MAP_OUT" \
       --ros-args -p save_map_timeout:=8.0 </dev/null; then
    SAVED=1
    echo "[explore] map saved. To navigate on it later:"
    echo "    ros2 launch src/robot_nav/launch/robot.launch.py map:=$MAP_OUT.yaml database:=$DB"
  else
    echo "[explore] WARN: map save failed or timed out"
  fi
}

shutdown() {
  [ "$STOPPING" = 1 ] && return; STOPPING=1
  trap '' INT TERM    # absorb repeated Ctrl-C so saving can't be interrupted
  echo
  echo "==================================================================="
  echo "[explore] STOPPING: saving map + database. Do NOT press Ctrl-C again."
  echo "==================================================================="

  if [ -n "$LAUNCH_PID" ] && kill -0 "$LAUNCH_PID" 2>/dev/null; then
    save_map
    echo "[explore] stopping launch (RTAB-Map is writing rtabmap.db, up to ~25 s)..."
    kill -INT -"$LAUNCH_PID" 2>/dev/null
    for _ in $(seq 1 25); do kill -0 "$LAUNCH_PID" 2>/dev/null || break; sleep 1; done
    kill -KILL -"$LAUNCH_PID" 2>/dev/null
  fi
  [ -n "$WATCH_PID" ] && kill -KILL -"$WATCH_PID" 2>/dev/null
  rm -f "$DONE_FLAG"

  echo "[explore] done. Folder: $RUN_DIR (host: ./maps/$(basename "$RUN_DIR"))"
  [ -f "$DB" ] || echo "[explore] WARN: $DB not found"
  exit 0
}
trap shutdown INT TERM

echo "[explore] map folder: $RUN_DIR"
echo "[explore] starting explore.launch.py ..."
setsid ros2 launch "$LAUNCH_FILE" database:="$DB" "$@" &
LAUNCH_PID=$!

# explore_lite publishes exploration_complete on /explore/status when no frontiers are left.
setsid bash -c '
  ros2 topic echo /explore/status explore_lite_msgs/msg/ExploreStatus \
      --qos-durability transient_local --qos-reliability reliable 2>/dev/null \
    | grep -m1 -q exploration_complete && touch "$0"' "$DONE_FLAG" &
WATCH_PID=$!

echo "[explore] exploring... (Ctrl-C at any time stops and saves what is mapped so far)"
while kill -0 "$LAUNCH_PID" 2>/dev/null; do
  if [ "$SAVED" = 0 ] && [ -f "$DONE_FLAG" ]; then
    echo
    echo "[explore] exploration complete."
    save_map
    echo "[explore] robot is driving back to the start. Press Ctrl-C when you're done."
  fi
  sleep 1
done

echo "[explore] launch exited on its own."
shutdown
