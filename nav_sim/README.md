# nav_sim

Nav2 simulation for the data center robot: **A\*** (NavFn) plans a path and **Regulated Pure Pursuit** follows it, on a map extracted from an RTAB-Map database. Runs in Docker and shows RViz in your browser.

## Run

Start Docker Desktop, then:

```bash
cd nav_sim
DB=370J_7th.db docker compose up --build   # or DB=rtabmap.db
```

The database must be in `../maps/`. Open <http://localhost:6080/vnc.html?autoconnect=1&resize=remote>, click **2D Goal Pose** in the RViz toolbar, then click and drag on the map to set a goal and heading.

The robot starts at the most open spot on the map. To choose the start yourself, set `START_X` and `START_Y` in metres. If port 6080 is taken, set `PORT` and use that port in the URL.

## Exploration

```bash
EXPLORE=1 DB=370J_7th.db docker compose up --build
```

Frontier exploration with [explore_lite](https://github.com/robo-friends/m-explore-ros2) (built into the image at a pinned commit). The robot starts with only a small patch of the map known and a fake depth camera uncovers the rest as it looks around. explore_lite finds the frontiers (known free floor next to unknown space), drives to the best one with the same A* + Pure Pursuit setup, and repeats until none are left; then it drives back to the start. Frontiers show as markers in RViz.

The full map from the database is the ground truth on `/map_truth`; `/map` is what the camera has seen. The camera's field of view (87°), range (3.5 m) and update rate are constants at the top of `scripts/sim_robot.py`; explore_lite's settings are in `config/explore.yaml`. Parts of the map the database never saw are treated as walls, so the edge of the recorded area doesn't count as a frontier.

What makes it work with an 87° camera in narrow aisles (explore_lite was built for open rooms and a 360° lidar):

- **Look around at each frontier.** Nav2 uses `behavior_trees/explore_navigate_to_pose.xml` in this mode, which turns the robot a full circle after each goal; reaching a frontier doesn't mean the camera has seen past it.
- **Distance along the floor** (`patches/explore_lite_path_distance.patch`). explore_lite measures straight-line distance, so a frontier on the other side of a shelf row looked close and the robot jumped between aisles halfway through. With `potential_scale: 20` in `config/explore.yaml`, distance outweighs frontier size and it finishes the aisle it's in.
- **Drop a frontier once reached** (`patches/explore_lite_blacklist_reached.patch`). Some frontiers can't be uncovered from anywhere reachable (notches in a shelf edge); without this the goal "succeeds" in place and exploration loops forever.
- **Go home after the cancel** (`patches/explore_lite_return_home.patch`). explore_lite cancels its last goal and sends the go-home goal at the same moment; the cancel also hit the go-home goal and the robot stayed where exploration ended. Now the go-home goal is sent once the cancel is answered.
- **`lookahead_dist: 0.3`** in `config/nav2_params.yaml`: at 0.6 Pure Pursuit cut corners into the walls of the ~0.8 m aisles.

On the 370J map a run takes about 6 minutes and sees ~90% of the recorded floor; what's left is noise along shelf edges. The patches are applied to the pinned explore_lite source in the Dockerfile.

## The map

The first run on a database writes `../maps/<name>.pgm` and `.yaml` next to it. The map is rebuilt only if it is missing or older than the database; the database itself is never changed.

`scripts/extract_map.py` uses RTAB-Map's optimized poses, but not its 2D grid, which turns shelves, ceilings and tilted floor into walls. Instead, each node's stored 3D cells are measured against that node's own fitted floor plane:

| Height above floor | Result |
|---|---|
| Up to 0.03 m | Free |
| 0.03 to 0.40 m | Occupied |
| Above 0.40 m | Ignored |

A 0.25 m lane around the robot's recorded path is then cleared: it physically drove there, so anything marked as a wall in that lane is depth noise.

The thresholds are constants at the top of the script. Delete the map files after changing them so the map gets rebuilt.

## Tuning

Planner, controller and costmap settings are in `config/nav2_params.yaml`:

- **Speed and lookahead:** `desired_linear_vel`, `lookahead_dist`
- **Robot size and wall padding:** `robot_radius`, `inflation_radius`
- **A\*:** `use_astar`, and `allow_unknown` (off, so paths stay on observed floor)

After changing them, run `docker compose up --build` again.

## What this does not simulate

There are no sensors and no localization: the robot knows its exact position and sees only the static map. It won't react to obstacles missing from the map, and the arm isn't modelled, only a 0.18 m radius circle. The real robot needs a depth obstacle layer in the costmaps and a localization source.

## Files

```
Dockerfile, docker-compose.yml
entrypoint.sh            database -> map -> browser desktop -> launch
config/nav2_params.yaml  A* + Regulated Pure Pursuit
config/explore.yaml      frontier exploration (explore_lite)
behavior_trees/          explore mode: navigate, then turn a full circle
patches/                 changes to explore_lite (driving distance, drop reached frontiers, go home)
config/nav2.rviz         RViz layout
launch/sim.launch.py     sim robot, map server, Nav2, RViz
scripts/extract_map.py   database -> floor-relative map
scripts/sim_robot.py     simulated differential-drive robot (+ fake camera in explore mode)
scripts/test_sim_robot.py  tests for the fake camera: python3 -m pytest scripts/test_sim_robot.py
```
