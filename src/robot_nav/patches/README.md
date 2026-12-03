# explore_lite patches

`explore_lite` (frontier exploration for `launch/explore.launch.py`) isn't kept in this repo.
The robot Docker image (`Dockerfile` at the repo root) downloads it, applies these patches and
builds it into `/opt/explore_ws`:

- Upstream: https://github.com/robo-friends/m-explore-ros2
- Commit: `326cf8a0b487c34246bb8f3326afbcd69576dc60` (`M_EXPLORE_COMMIT` in the Dockerfile)

Both patches are needed to explore narrow aisles with a forward-facing camera (no 360° lidar):

- `explore_lite_path_distance.patch`: measures a frontier's distance along free floor (the
  frontier search's own breadth-first steps) instead of a straight line. Without it, a frontier on
  the other side of a shelf row looks close and the robot jumps between aisles. Goes with
  `potential_scale: 20` in `config/explore.yaml`.
- `explore_lite_blacklist_reached.patch`: drops a frontier once its goal succeeds. If the frontier is
  still there after the robot arrived and looked around, it can't be uncovered from anywhere
  reachable; without this, exploration loops on it forever.
- `explore_lite_return_home.patch`: with `return_to_init: true`, sends the go-home goal only after
  Nav2 has answered the "cancel all goals" that ends exploration. Upstream sends both at once, the
  cancel also cancels the go-home goal, and the robot stays where exploration ended. Also logs a
  warning if the trip home fails.

The simulator (`nav_sim/`) has its own copy in `nav_sim/patches/`. Keep the two identical.

After changing a patch or the commit, rebuild the image: `docker compose build robot`.
