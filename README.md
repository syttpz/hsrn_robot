# 树莓派 + XVF3800 移动式 3D 声源定位

这套程序把同一个固定声源在不同停靠点的四麦波形与视觉里程计位姿结合，输出带颜色和相关性分数的 PLY 三维网格。每个点代表一个可能的声源位置。当前版本使用归一化互相关和近场传播时延模型。定位脚本只用 Python 标准库。ROS 2 脚本用于把已有的视觉里程计输出写成 TUM 轨迹。

## 1. 先跑通合成示例

在树莓派或电脑终端进入解压后的 `soundmap` 目录。需要 Python 3.9 或更新版本。

```sh
python3 soundmap.py demo demo_data
python3 soundmap.py solve demo_data/poses.csv demo_data/geometry.json demo_data/heat.ply \
  --bounds 0 2.4 0 2 0 2 --step 0.1
```

已知声源是 `(1.4, 1.0, 1.2)` 米。本次验证峰值是 `(1.3, 0.9, 1.3)` 米。用 CloudCompare 或其他 PLY 查看器打开 `demo_data/heat.ply`，按 RGB 查看，偏红表示相对高分。网格间距描述采样密度，实测精度需要用已知位置的音箱验证。

## 2. 接线并确认六通道 USB 音频

把 XVF3800 用支持数据的 USB 线接到树莓派。相机也接到树莓派，两者固定在同一个支架上。按板卡准确型号查看 Seeed 的 USB 固件和升级流程，选择 16 kHz 六通道配置。

- [Seeed XVF3800 USB 4-Mic 文档](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/)
- [六通道路由说明](https://github.com/respeaker/ReSpeaker_XVF3800_USB_4MIC_ARRAY/tree/master/python_control)

```sh
sudo apt install alsa-utils
arecord -l
arecord -D hw:2,0 --dump-hw-params -t wav -f S16_LE -r 16000 -c 6 -d 1 /dev/null
```

将 `hw:2,0` 换成列表中的实际卡号和设备号。若最后一条命令报采样率、声道数或格式不支持，先核对固件和设备号。程序要求 16 kHz、六通道、16 位 PCM。确认四路原始通道，并通过靠近每个麦克风分别发声、比较各路波形，核对通道与物理麦克风的位置对应。

## 3. 启动视觉里程计并记录轨迹

在现有的双目、RGB-D 或其他能给出米制位姿的视觉里程计中启动跟踪。相机型号决定驱动和里程计的启动命令。对 OAK 相机可参考其 VIO / SLAM 示例。保持同一次视觉里程计会话和坐标原点，采集期间如果跟踪重置，应重采受影响的数据。[Luxonis VIO / SLAM 文档](https://docs.luxonis.com/overview/toplevel-features/vio_and_slam)

如果使用 ROS 2，在已加载 ROS 环境的终端查看实际话题并启动记录。将示例话题 `/vo/odom` 换成发布 `nav_msgs/msg/Odometry` 的实际话题。

```sh
ros2 topic list -t
ros2 topic echo /vo/odom --once
python3 log_odom.py /vo/odom trajectory.txt
```

记录器写出 `timestamp tx ty tz qx qy qz qw`。首行注释给出父、子坐标系。如果子坐标系是 `base_link` 或 IMU，下一步将麦克风坐标写在该子坐标系下。如果你已有用米表示的 TUM 轨迹，可以直接使用。四元数应表示从子坐标系旋转到世界坐标系。

## 4. 填写阵列几何

```sh
cp demo_data/geometry.json geometry.json
```

编辑 `geometry.json` 中的两组值。

- `microphones_camera_m` 是四只麦克风孔中心在位姿子坐标系中的 XYZ，单位为米。把安装偏移和朝向都算进去。合成示例的几何尺寸仅用于模拟，实测时换成板卡尺寸和支架测量值。
- `raw_channels_zero_based` 与上面四行坐标逐行对应。若你的 WAV 第 3–6 路依次是对应的四只麦克风，则填 `[2, 3, 4, 5]`。相机光学坐标通常是 X 向右、Y 向下、Z 向前。以你的位姿话题实际使用的轴方向为准。

## 5. 到不同位置停稳录制

固定音箱，连续播放宽带噪声。让支架沿弧线或横向移动，在 4–6 个分散的位置停稳。至少加入一组不同高度或不同俯仰角的观测。每一站保持静止，等待跟踪稳定，再录 3 秒。下面两条命令录音结束后立刻读取轨迹的最新时间戳，执行完之前保持支架静止。确认轨迹文件持续更新，最新行确实来自当前这一站。

```sh
python3 soundmap.py record hw:2,0 stop01.wav --seconds 3
pose_time=$(tail -n 1 trajectory.txt | cut -d ' ' -f 1)
python3 soundmap.py add-pose poses.csv stop01.wav trajectory.txt "$pose_time"
```

每站换一个 WAV 文件名（如 `stop02.wav`）。如果离线处理已有轨迹，第三条命令最后一个参数可以直接填你从轨迹中确认的、属于该停靠点静止时段的时间戳。也可以手工填写 `poses.csv`，列顺序为 `wav,tx,ty,tz,qx,qy,qz,qw`，相对 WAV 路径以 CSV 所在目录为基准。

## 6. 生成三维地图并检查误差

```sh
python3 soundmap.py solve poses.csv geometry.json room_sound.ply \
  --bounds -2 4 -2 4 -1 3 --step 0.15
```

按视觉里程计世界坐标修改 `--bounds`，顺序是 X 最小值、X 最大值、Y 最小值、Y 最大值、Z 最小值、Z 最大值。这里的 XYZ 轴继承自里程计，先确认哪根轴竖直。输出中的 `xyz_m` 是最高分位置。`peak_on_boundary` 为 true 时，检查搜索范围和位姿轴方向。用同一坐标系量出音箱位置，与峰值比较水平与高度误差。若峰值散开或有多个热点，依次复查原始通道顺序、阵列外参、视觉跟踪与距离尺度，再增加不同位置的观测。用较粗网格确认热点后，可以缩小范围并用较细网格复算。
