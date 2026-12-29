# 拾音记 · Shiyinji

用一台闲置安卓手机和一台家里的电脑或 NAS，留住值得再听一遍的对话。

手机检测到声音后保存片段，断网时先把录音留在本机。服务器降噪、离线转写，再按时间整理成日记。你可以搜索一句话，回听当时的录音，也可以从每日高光跳回整段对话。

[快速开始](#快速开始) · [模型安装](docs/local-asr.md) · [安卓构建](android/BUILD.md) · [使用手册](docs/usage.md) · [数据库与 NAS](docs/storage.md)

## 先看效果

**网页端 · 每日高光**　从当天的对话中选出几个瞬间，保留入选理由、逐句原文和音频。图中内容来自隔离环境的合成对话。

![拾音记网页端的每日高光，包含入选理由、原话、收藏和音频回听](docs/screenshots/web-highlights.png)

**移动端 · 四个常用页面**　以下是 Android V4 交互原型截图，展示页面布局和操作流程。仓库中的安卓客户端使用原生 Java 实现。

| 高光 | 记录 | 录音 | 设置 |
|:---:|:---:|:---:|:---:|
| <img src="docs/screenshots/android-highlights.png" alt="当天高光列表与连续播放" width="205"> | <img src="docs/screenshots/android-records.png" alt="展开会话，查看讲话人、时间和单句播放" width="205"> | <img src="docs/screenshots/android-recording.png" alt="常驻收音、音量和上传状态" width="205"> | <img src="docs/screenshots/android-settings.png" alt="服务器、成员、整理频率和存储设置" width="205"> |

### 从一句话回到当时

下面三张均为运行中的网页截图。点击图片可查看大图。

| 录音与文字 | 单句校对 | 家庭成员 |
|:---:|:---:|:---:|
| [![逐句时间轴与回听](docs/screenshots/web-records.png)](docs/screenshots/web-records.png) | [![核对起止时间、编辑文字、按需重新转写](docs/screenshots/web-sentence.png)](docs/screenshots/web-sentence.png) | [![管理家庭成员与已确认的声音样本](docs/screenshots/web-family.png)](docs/screenshots/web-family.png) |

- **常驻收音**　保留声音出现前约 5 秒和结束后约 8 秒。连续说话时约 3 分钟切一段，上传有回执才清理手机副本。
- **离线初稿**　用 FFmpeg 降噪，Qwen3-ASR 0.6B INT8 在服务器 CPU 上转写。点击播放键只听当前句，点文字可直接校对。
- **讲话人匹配**　用 CAM++ 关联同一场对话中的讲话人。经本人同意登记样本后，可在新录音中跨天匹配。拿不准的语句可人工更正。
- **按需整理**　每天定点或按 1、3、6、12 小时间隔筛选高光。文字模型选择原句范围，程序按真实时间戳提取片段。
- **可撤销的移除**　单句和整段分别处理。恢复一个片段时，先前单独移除的句子仍然隐藏。音频和既有高光会保留。

## 数据会去哪里

| 操作 | 处理位置 | 发送内容 |
|---|---|---|
| 录音、补传 | 手机 → 已配对的私有服务器 | 录音片段和设备状态 |
| 降噪、初次转写、讲话人匹配 | 私有服务器 | 无需外部语音服务 |
| 每日高光，可选 | 你配置的文字模型 | 逐句文字、时间和经过处理的讲话人标签 |
| 千问 3.1 复转，可选 | 阿里云百炼 | 手动确认的单句、片段或高光音频 |

录音和登记声音样本前，请先征得相关人员同意。即使替换了已知称呼，转写正文仍可能包含个人信息。若只希望在本地处理，可以留空外部模型配置。应用仅适合受信任的内网或私人 VPN，避免将服务直接暴露到公网。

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

直接运行时默认数据目录是 `data/`。服务使用单个后台工作队列，请保持单进程、单 worker。

### 3. 连接安卓手机

1. 按 [安卓构建说明](android/BUILD.md) 用自己的签名构建 APK。后续升级请保留同一份签名。
2. 使用 Docker 时，将 `DIARY_BIND` 设成服务器的私网 IPv4 后重新运行 Compose。直接运行时将 `--host` 调整为对应私网地址。端口保持 `18776`。手机和服务器需要可以互相访问。
3. 用该私网地址打开网页，在「手机录音」中生成配对码。把地址和配对码一起粘贴进 App。允许手机查看日记后，就可以从 App 直接查阅服务器上的内容。
4. 到「录音」页手动开始常驻收音，按提示授予麦克风与通知权限。先用一段获准的测试对话检查锁屏、补传和回听。

### 4. 按需配置

网页设置可以分别配置云端语音和文字服务。也可由服务端提供环境变量。具体用法见 [使用手册](docs/usage.md)。

| 配置项 | 用途 |
|---|---|
| `DATA_DIR` | 数据库与私有配置所在目录 |
| `DIARY_LOCAL_ASR_ROOT` | 离线模型和推理环境根目录 |
| `DASHSCOPE_API_KEY` | 可选的百炼语音复转 |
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
| `tools/` | 可选的私网文字模型转发器 |
| `tests/` | 服务端和网页回归测试 |

```bash
python -m pip install pytest
python -m pytest -q
node --test tests/diary_ui.cjs
```

Android 端的离线测试与真机检查见 [android/BUILD.md](android/BUILD.md)。提交改动时请使用合成或已获授权的测试样本，避免上传真实家庭音频、访问日志、声纹、密钥或签名材料。

## 致谢

部分百炼文件转写逻辑改编自 [AllDayRec](https://github.com/suyiiyii/alldayrec)，保留了[第三方许可声明](THIRD_PARTY_NOTICES.md)。离线语音处理使用 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) 和 [FFmpeg](https://ffmpeg.org/)。使用模型前，请查看对应权重的许可和使用条件。
