# explore_lite (vendored, patched)

Frontier exploration for `src/robot_nav/launch/explore.launch.py`.

- Upstream: https://github.com/robo-friends/m-explore-ros2
- Commit: `326cf8a0b487c34246bb8f3326afbcd69576dc60`
- Included: `explore/` (package `explore_lite`), `explore_lite_msgs/`, `LICENSE` (BSD).
  `map_merge` is left out (unused).
- The source here already has the two patches in `patches/` applied.

Build in the robot container:

```bash
colcon build --packages-select explore_lite_msgs explore_lite
```

## Patches

Both were needed to explore narrow aisles with a forward-facing camera (no 360° lidar);

- `explore_lite_path_distance.patch`: measure a frontier's distance along free floor
  (the frontier search's own breadth-first steps) instead of a straight line. Without it,
  a frontier on the other side of a shelf row looks close and the robot jumps between
  aisles. Goes with `potential_scale: 20` in `src/robot_nav/config/explore.yaml`.
- `explore_lite_blacklist_reached.patch`: drop a frontier once its goal succeeds. If it is
  still there after the robot arrived and looked around, it can't be uncovered from
  anywhere reachable; without this, exploration loops on it forever.

## Re-vendoring

```bash
git clone https://github.com/robo-friends/m-explore-ros2 /tmp/m-explore-ros2
git -C /tmp/m-explore-ros2 checkout <commit>
git -C /tmp/m-explore-ros2 apply "$PWD"/src/m-explore-ros2/patches/*.patch
rm -rf src/m-explore-ros2/explore src/m-explore-ros2/explore_lite_msgs
cp -R /tmp/m-explore-ros2/explore /tmp/m-explore-ros2/explore_lite_msgs /tmp/m-explore-ros2/LICENSE src/m-explore-ros2/
```

Then update the commit above (and `M_EXPLORE_COMMIT` in `nav_sim/Dockerfile`).
