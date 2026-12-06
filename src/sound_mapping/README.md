# 声音建图

ROS 2 Humble 声音采集包。使用 ReSpeaker ESP32-S3 桥接的 16 kHz、32 位双声道输入，以及 robot_nav / RTAB-Map 提供的 map → base_link 位姿。每 0.1 秒记录一组录音 RMS（dBFS）和位置。坐标与音频通过系统时间近似对齐。

## 启动顺序

1. 在机器人容器中确认 maps/203.yaml 与 maps/203.db 来自同一次建图，启动 `ros2 launch src/robot_nav/launch/robot.launch.py`。
2. 用 `ros2 run tf2_ros tf2_echo map base_link` 确认定位。手动移动前确认定位可靠。
3. 确认容器可访问 `/dev/snd`，已安装 `alsa-utils`，用 `arecord -l` 核对实际设备。将麦克风 USB 线接到 XIAO ESP32-S3 桥接口。

在已有 ROS 环境中运行：

```bash
colcon build --packages-select sound_mapping
source install/setup.bash
ros2 run sound_mapping sound_mapper --check-audio
ros2 run sound_mapping sound_mapper
```

节点先预览，每两秒显示 X、Y 和音频状态，并发布 `/sound_mapping/pose`。预览不写录音文件。确认同时有位姿与音频后开始录制，结束时调用同一服务。

```bash
ros2 service call /sound_mapping/record std_srvs/srv/SetBool '{data: true}'
ros2 service call /sound_mapping/record std_srvs/srv/SetBool '{data: false}'
```

数据默认写到 `/root/ros2_ws/maps/sound/` 下的时间戳目录，包含 `audio.wav` 和 `samples.csv`。可以用 `-p output_dir:=路径` 改目录。

## 方位与 PLY

把 Seeed 官方桥接工具的 `host` 目录及其 Python 依赖放在运行节点的环境。节点启动时用 `--ros-args -p bridge_tool:=/路径/bridge_host.py` 启用板载方位读取。校准麦克风相对 base_link 的零度和旋转方向后，设置 `bearing_calibrated:=true`、`bearing_offset_deg` 和 `bearing_sign`（1 或 -1），才能输出地图方向箭头。未校准时，CSV 仍可保留有效板载方位角。

```bash
rtabmap-export --cloud --ascii --opt 2 --output room 对应的地图数据库.db
ros2 run sound_mapping sound_mapper --export-ply samples.csv room-with-sound.ply room.ply
```

底图必须与采集使用同一个 RTAB-Map 地图坐标系。省略最后一个参数可单独导出声音点。蓝色对应较弱的录音电平，红色对应较强，色阶为 −50 至 −10 dBFS。
