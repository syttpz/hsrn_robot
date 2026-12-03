#!/bin/bash
set -e

source /opt/ros/humble/setup.bash
[ -f /opt/explore_ws/install/setup.bash ] && source /opt/explore_ws/install/setup.bash

if [ -f "${ROS_WS}/install/setup.bash" ]; then
    source "${ROS_WS}/install/setup.bash"
fi

exec "$@"
