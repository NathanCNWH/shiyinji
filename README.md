# 拾音记 · Shiyinji

**网页与服务端 0.17.1 · Android 0.3.10（版本码 14）**

用一台闲置安卓手机和一台家里的电脑或 NAS，留住值得再听一遍的对话。

手机检测到声音后保存片段，断网时先把录音留在本机。服务器降噪、离线转写，再按时间整理成日记。你可以搜索一句话，回听当时的录音，也可以从每日高光跳回整段对话。

**按天重跑录音**　打开「记录」选择日期，网页点「重跑当天录音」，安卓点右上角「⋮ → 重跑当天录音」。确认后重新核对分句和讲话人，不重新转文字。可以关闭页面，回来查看进度或重试失败的片段。

**0.15.1 · 多人待确认**　两轮均检测到多人但文字无法安全分开时，保留原句和完整回听，不自动标为一个家庭成员。启用分段服务的部署需同步更新日记后端、转发器和[模型接口](tools/diarization/README.md#分段请求)。

0.15.1 支持在已配置语音转发的部署中启用[新录音自动分句](docs/local-asr.md#自动分句和讲话人匹配)。快速接话时，能可靠对应到不同声音的句子会分开显示和回听。默认离线部署保持原有行为。

[快速开始](#快速开始) · [模型安装](docs/local-asr.md) · [安卓构建](android/BUILD.md) · [使用手册](docs/usage.md) · [数据库与 NAS](docs/storage.md)

## 先看效果

网页和安卓都把「高光」放在第一位，「记录」放在第二位。图中使用合成演示内容，具体操作见[使用手册](docs/usage.md)。

**网页端 · 每日高光**　展开卡片查看原话，拖动波形回听，也可直接跳回对应的对话记录。

![拾音记网页端的每日高光，展示每日高光列表、波形与当天目录](docs/screenshots/web-highlights.png)

**移动端 · 四个常用页面**　以下为第三版交互样稿截图。仓库中的安卓客户端使用原生 Java 实现。

| 高光 | 记录 | 录音 | 设置 |
|:---:|:---:|:---:|:---:|
| <img src="docs/screenshots/android-highlights.png" alt="当天高光列表与连续播放" width="205"> | <img src="docs/screenshots/android-records.png" alt="按时间连续查看每句话和讲话人，点正文回听" width="205"> | <img src="docs/screenshots/android-recording.png" alt="常驻收音、音量和上传状态" width="205"> | <img src="docs/screenshots/android-settings.png" alt="服务器、成员、整理频率和存储设置" width="205"> |

### 从一句话回到当时

下面三张均为运行中的网页截图。点击图片可查看大图。

| 录音与文字 | 单句校对 | 家庭成员 |
|:---:|:---:|:---:|
| [![逐句时间轴与回听](docs/screenshots/web-records.png)](docs/screenshots/web-records.png) | [![核对起止时间、编辑文字、按需重新转写](docs/screenshots/web-sentence.png)](docs/screenshots/web-sentence.png) | [![管理家庭成员与已确认的声音样本](docs/screenshots/web-family.png)](docs/screenshots/web-family.png) |

- **高光**　先看一句话介绍，点卡片空白展开原对话。拖动波形定位，跳回对应记录，或单独从高光列表移除。原录音和已收藏的高光仍保留。
- **记录**　按当天的发言时间连续阅读，每批取 100 句，滚动时提前读取前后相邻批次的文字。可按关键词或讲话人筛选。点原话试听，点铅笔校对，点文件标签处理整段。预取不会下载音频。
- **录音**　安卓在设备上检测人声，断网后继续保留待传录音，收到上传回执再清理手机副本。服务器用 FFmpeg 降噪，默认在本机 CPU 上运行 Qwen3-ASR 0.6B INT8。
- **定时暂停**　手动启动常驻收音后，安卓默认每天按手机本地时间从 23:00 暂停到次日 07:00。可在录音页关闭或设置多个[暂停时段](docs/usage.md#安卓定时暂停)。
- **初稿过滤**　新转写会跳过整句只有模型控制标记或指定英文语气词的结果。默认保留旧记录，管理员可选择[一次性清理历史异常初稿](docs/storage.md#可选的一次性历史清理)。此操作不可撤销。
- **家庭成员**　单句指定成员与登记声纹样本分开操作。可给成员设置角色，使用 CAM++ 按天或跨日期核对历史自动归属。
- **隐藏和回收站**　单句隐藏后可恢复。整段移入回收站，满 30 天自动清理该段录音文件。旧版升级前请先阅读[保留规则与升级说明](docs/storage.md#从旧版升级)。

## 数据会去哪里

| 操作 | 处理位置 | 发送内容 |
|---|---|---|
| 录音、补传 | 手机 → 已配对的私有服务器 | 录音片段和设备状态 |
| 降噪、默认离线转写、讲话人匹配 | 私有服务器 | 由本地模型处理 |
| 私网转写，可选 | 日记服务器 → 专用转发器 → 你设置的语音服务 | 降噪后的语音窗口，最长 18 秒 |
| 每日高光，可选 | 你配置的文字模型 | 逐句文字、时间、句子编号、人物代号和已设置的家庭角色 |
| 千问 3.1 复转，可选 | 阿里云百炼 | 手动确认的音频，或明确开启[自动精转](docs/usage.md#高光自动精转)后保留的高光片段 |

录音和登记声音样本前，请先征得相关人员同意。即使替换了已知称呼，转写正文仍可能包含个人信息。只做离线初转时，请勿设置语音转发、外部文字模型或百炼密钥。应用仅适合受信任的内网或私人 VPN，避免将服务直接暴露到公网。

## 快速开始

### 1. 准备本地模型

按 [模型安装说明](docs/local-asr.md) 放置 Qwen3-ASR 和 CAM++ 权重。仓库不包含模型、录音、数据库、签名文件或真实服务凭据。可以先启动网页，未就绪的本地转写任务会等待处理。

### 2. 启动服务

**Docker Compose**　从仓库根目录运行。示例默认绑定本机回环地址，数据保存在 `deploy/data`。

```bash
git clone https://github.com/NathanCNWH/shiyinji.git
cd shiyinji
docker compose -f deploy/docker-compose.yml up -d --build
```

在浏览器打开 [本机日记](http://127.0.0.1:18776/)。首次启动后，从 `deploy/data/access-key.txt` 读取访问码。不要把访问码发到聊天、截图或问题反馈中。

**直接运行 Python**　使用 Python 3.12，确保 `ffmpeg` 和 `ffprobe` 已加入 PATH。在仓库根目录执行以下命令。

```bash
python -m venv .venv
# Linux 或 macOS
source .venv/bin/activate
# Windows PowerShell 可改用 .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 18776 --no-access-log
```

直接运行时默认数据目录是 `data/`。语音转写、讲话人处理和高光整理分别调度。请保持一个服务进程、一个 Uvicorn worker，以免重复消费任务。

### 3. 连接安卓手机

1. 按 [安卓构建说明](android/BUILD.md) 用自己的签名构建 APK。后续升级请保留同一份签名。使用 Compose 时将签名包放在 `deploy/updates/family-voice-diary.apk`，应用可在设置里检查更新。
2. 使用 Docker 时，将 `DIARY_BIND` 设成服务器的私网 IPv4 后重新运行 Compose。直接运行时将 `--host` 调整为对应私网地址。端口保持 `18776`。手机和服务器需要可以互相访问。
3. 用该私网地址打开网页，在「手机录音」中生成配对码。把地址和配对码一起粘贴进 App。允许手机查看日记后，就可以从 App 直接查阅服务器上的内容。
4. 到「录音」页手动开始常驻收音，按提示授予麦克风与通知权限。先用一段获准的测试对话检查锁屏、补传和回听。

### 4. 按需配置

网页设置可以分别配置云端语音和文字服务。也可由服务端提供环境变量。具体用法见 [使用手册](docs/usage.md)。

| 配置项 | 用途 |
|---|---|
| `DATA_DIR` | 数据库与私有配置所在目录 |
| `DIARY_LOCAL_ASR_ROOT` | 离线模型和推理环境根目录 |
| `DIARY_VOICE_CONFIG` | 可选的[语音转发配置文件](tools/README.md)，默认不设置 |
| `DIARY_ASR_CONCURRENCY` | 仅转发模式使用，同时发送 1 至 20 个语音窗口 |
| `DASHSCOPE_API_KEY` | 可选的百炼北京区语音复转 |
| `DIARY_AUTO_HIGHLIGHT_ASR` | 默认 0。设为 1 后，定时或手动整理会自动提交当日符合条件的高光音频，按量计费 |
| `DIARY_BACKFILL_HIGHLIGHTS` | 默认 0。配合自动精转设为 1，首次启动时一次性补跑历史高光 |
| `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY` | 主用文字模型 |
| `LLM_FALLBACK_*` | 备用文字模型 |
| `DIARY_APK` | 可供客户端下载的最新签名包 |

默认使用 SQLite。录音可存到 NAS 挂载目录，数据库也可独立迁移至 PostgreSQL 或 MySQL。手机只能提交待确认方案，切换须由管理员在服务端完成。详见 [存储管理](docs/storage.md)。

## 开发与测试

| 目录 | 内容 |
|---|---|
| `android/` | 原生 Android 客户端、签名构建脚本和离线测试 |
| `app/` | FastAPI 服务、音频处理、转写、成员匹配与持久化 |
| `app/static/` | 直接由服务端提供的网页 |
| `deploy/` | Docker Compose 示例 |
| `tools/` | 可选的私网文字和语音转发器 |
| `tests/` | 服务端和网页回归测试 |

```bash
python -m pip install pytest
python -m pytest -q
node --test tests/diary_ui.cjs
```

Android 端的离线测试与真机检查见 [android/BUILD.md](android/BUILD.md)。提交改动时请使用合成或已获授权的测试样本，避免上传真实家庭音频、访问日志、声纹、密钥或签名材料。

## 致谢

部分百炼文件转写逻辑改编自 [AllDayRec](https://github.com/suyiiyii/alldayrec)，保留了[第三方许可声明](THIRD_PARTY_NOTICES.md)。离线语音处理使用 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 和 [FFmpeg](https://ffmpeg.org/)。使用模型前，请查看对应权重的许可和使用条件。

安卓人声检测使用 [android-vad 和 WebRTC VAD](android/vendor/webrtc-vad/README.md)。四种 ABI 的原生库和对应许可随安卓构建一起打包。
