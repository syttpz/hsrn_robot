# Nav2 (A* + Regulated Pure Pursuit) with a simulated robot on an RTAB-Map database.
FROM ros:humble-ros-base

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        ros-humble-navigation2 \
        ros-humble-nav2-bringup \
        ros-humble-rtabmap-ros \
        ros-humble-rviz2 \
        tigervnc-standalone-server \
        novnc \
        python3-websockify \
        openbox \
        libgl1-mesa-dri \
        fonts-dejavu-core \
        python3-numpy \
        python3-yaml \
    && rm -rf /var/lib/apt/lists/*

ENV LIBGL_ALWAYS_SOFTWARE=1 \
    ROS_DOMAIN_ID=42

# Frontier exploration (explore_lite) from m-explore-ros2, pinned. Only the two packages
# it needs are built; map_merge is skipped.
ARG M_EXPLORE_COMMIT=326cf8a0b487c34246bb8f3326afbcd69576dc60
RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        python3-colcon-common-extensions \
        python3-rosdep \
    && git clone https://github.com/robo-friends/m-explore-ros2 /opt/explore_ws/src/m-explore-ros2 \
    && git -C /opt/explore_ws/src/m-explore-ros2 checkout "$M_EXPLORE_COMMIT" \
    && (rosdep init || true) && rosdep update --rosdistro humble \
    && rosdep install --from-paths /opt/explore_ws/src/m-explore-ros2/explore \
        /opt/explore_ws/src/m-explore-ros2/explore_lite_msgs -y --ignore-src --rosdistro humble \
    && rm -rf /var/lib/apt/lists/*

# Local patches to explore_lite (see patches/), then build.
COPY patches /opt/explore_ws/patches
RUN git -C /opt/explore_ws/src/m-explore-ros2 apply /opt/explore_ws/patches/*.patch \
    && cd /opt/explore_ws && . /opt/ros/humble/setup.sh \
    && colcon build --packages-select explore_lite_msgs explore_lite \
        --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
    && rm -rf /opt/explore_ws/build /opt/explore_ws/log

COPY . /opt/nav_sim
RUN chmod +x /opt/nav_sim/entrypoint.sh \
    && echo 'source /opt/ros/humble/setup.bash' >> /root/.bashrc \
    && echo 'source /opt/explore_ws/install/setup.bash' >> /root/.bashrc

WORKDIR /maps
CMD ["/opt/nav_sim/entrypoint.sh"]
