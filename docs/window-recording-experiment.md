# 隐藏网页窗口录制实验

本实验不是正式录制模式，不改动现有音视频流录制，也不接入自动启动。入口脚本：`scripts/probe_window_recording.cjs`。

```sh
# 仅本地生成视频＋模拟弹幕，绝不访问平台
./node_modules/.bin/electron scripts/probe_window_recording.cjs --fixture-only

# 用户明确要求时，尝试小婷的公开直播页
./node_modules/.bin/electron scripts/probe_window_recording.cjs --room=https://live.douyin.com/44037151175
```

## 技术路径

采用 Electron offscreen paint 获取浏览器合成画面，经 image2pipe 交给 FFmpeg 编码 H.264。不是桌面截图，不申请系统录屏、麦克风或摄像头权限。网页视频与 DOM 弹幕位于同一浏览器合成帧中。

实验窗口始终 `show:false`，macOS 激活策略 `prohibited`，禁弹出新窗口/下载/权限请求，WebContents 原生静音。使用新建临时用户目录和非持久匿名 session，不读取或复制用户登录 Cookie。不自动点击登录、验证码或验证挑战。

先以本地合成的实际 MP4 视频在 HTML video 中播放，加上明确标注的模拟弹幕，验证视频解码和网页图层可以一起捕获；再尝试公开首页与指定直播间。真实页面若需验证/登录、显示离线、没有明确目标主播身份或无可播放视频，就不生成伪称成功的目标录像。

## 2026-12-01 实测

- 本地 HTML video 隐藏播放成功：640×360 视频，readyState=4、currentTime 约 5.25s、paused=false。
- 输出样片为 1280×720 H.264、18 帧、3.6s、约 375KiB，含可见视频图像和模拟弹幕。42 次 paint、18 个不同捕获帧，窗口显示事件为 0、始终静音。
- 尝试小婷账号当前保存直播间；运行中的巡检显示 offline。两次独立匿名页面尝试分别在房间页和公开首页加载时出现 `ERR_FAILED (-2)`，未进入真实场次采集，原因未确认，不能断定是登录或平台风控。
- 未创建新的真实弹幕监听、未开始声音播放、未停止/重启现有录制、未替换应用。

输出在本次 `output/window-probe-*` 下，包含样片、截图和报告。仅 `fixture-window.mp4` 是模拟演示；不得称为小婷的真实录像。临时匿名 Chromium 配置目录路径记录在报告中，不是用户正式应用数据。

## 尚未完成

本版本只验证画面采集，明确 `-an`，没有音轨。网页真实弹幕、礼物效果、静音时的网页音频采集、视频裁剪、音画同步、长时编码、息屏及多主播性能均未验证。采样目标 5fps，实际输出时长按已编码帧计算，启动/背压导致的掉帧没有时间戳补偿；不能用于正式场次的准确时间轴。

真实直播的后续测试必须在主播开播且网页可正常加载时单独进行。不能以模拟样片或其他主播的推荐视频代替目标场次。正式集成前需要解决真实网页访问和持续采集，并补齐音频与时间轴。

参考：Electron 官方 [Offscreen Rendering](https://www.electronjs.org/docs/latest/tutorial/offscreen-rendering/) 与 [webContents paint](https://www.electronjs.org/docs/latest/api/web-contents/)。
