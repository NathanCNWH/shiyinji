# 可选的私网转发器

默认安装会在日记服务器上离线初转。能直接访问文字服务时也无需转发。只有希望由另一台电脑代理文字请求或代发语音窗口时，才需要以下步骤。

## 文字转发

1. 在运行转发器的 Windows 电脑上准备本仓库及主项目的 `.venv`，安装根目录 `requirements.txt`。确保日记服务器和转发器能通过 Tailscale 互访。
2. 在仓库根目录创建受保护的 `private/qwen-relay/`，只给运行账户读取权限。将以下字段保存在该目录的 `settings.json` 中。

| 字段 | 设置 |
|---|---|
| `bind` | 转发器的 Tailscale IPv4，属于 `100.64.0.0/10` |
| `peer` | 唯一允许调用的日记服务器 IPv4，以转发器实际看到的来源地址为准 |
| `port` | 整数端口，启用语音转发时使用 `18778` |
| `origin` | 上游聊天接口的基础地址，建议使用 HTTPS。转发器会追加 `/chat/completions` |
| `model` | 与日记文字设置一致的模型 ID |
| `asr_origin` | 仅语音转发需要，未使用时省略此字段 |

3. 在同一 Windows 账户下使用 `Read-Host -AsSecureString` 和 `ConvertFrom-SecureString` 分别保存上游文字服务凭据 `upstream.dpapi` 与供日记调用的独立随机令牌 `relay.dpapi`。后者应至少 32 个字符。例如在该目录中运行下列命令，按提示分别输入两项值。

```powershell
Read-Host '文字上游密钥' -AsSecureString | ConvertFrom-SecureString | Set-Content -Encoding ascii upstream.dpapi
Read-Host '文字转发令牌' -AsSecureString | ConvertFrom-SecureString | Set-Content -Encoding ascii relay.dpapi
```

4. 从仓库根目录运行 `pwsh -File ./tools/Start-DiaryRelay.ps1`。日记服务的主用文字地址填 `http://<转发器的 Tailscale IPv4>:18778/v1`，令牌使用 `relay.dpapi` 对应的原始值，按实际监听端口调整。

转发器只接受指定的对端。`GET /health` 用于检查转发进程。`POST /v1/chat/completions` 限制模型、请求格式和访问令牌。请勿将转发端口映射到公网。

## 可选语音转发

语音模式是在上述转发器上增加一个独立入口。它需要自备兼容的语音服务器。启用前请确认录音涉及人员的授权范围，以及语音服务的保存和日志策略。

### 转发器一侧

- 在 `settings.json` 中补充 `asr_origin`，格式为 `https://<语音服务器 IPv4>:<端口>/v1`，使用证书覆盖的 IPv4 地址和明确端口。将对应的受信任 CA 证书保存为 `asr-ca.pem`。不要放入私钥。
- 参照上面的交互式命令，再创建 `asr-upstream.dpapi` 和 `asr-access.dpapi`。前者保存上游语音服务密钥。后者保存日记访问语音转发的专用随机令牌，使用 43 至 128 个英文字母、数字、下划线或连字符，与文字转发令牌分开。重启转发器。
- 上游须支持 `POST /v1/audio/transcriptions` 和 Bearer 鉴权，接受 multipart 字段 `file`、`language=zh` 和 `model=stt-qwen3-asr-600m-int8`，返回带字符串 `text` 的 JSON 对象。单次语音为不超过 18 秒的 16 kHz、16 位、单声道 PCM WAV。

### 日记服务器一侧

在受保护的私有目录保存一个 JSON 文件。`host` 填转发器的 Tailscale IPv4，`port` 填整数 `18778`，`token` 填 `asr-access.dpapi` 对应的原始值。将环境变量 `DIARY_VOICE_CONFIG` 指向此文件的绝对路径。容器部署时，先将文件以只读方式挂载到日记容器，再设置容器内路径。不要把文件放进镜像或网页静态目录。

重启日记服务后，`/api/health` 的 `voice_route` 应为 `relay`。转发器的 `/v1/audio/health` 只检查转发入口与鉴权，最终请用一小段合成语音核对实际转写。并发窗口数通过 `DIARY_ASR_CONCURRENCY` 设置，默认 20，范围 1 至 20，建议按语音服务容量调整。配置损坏或转发不可达时会保留任务，不会切换到其他模型。模型超时、格式错误或上传重试仍失败时，请查看录音错误提示并手动重试。

要恢复离线方式，请先安装[本地模型](../docs/local-asr.md)，移除 `DIARY_VOICE_CONFIG` 后重启日记服务。请勿把配置文件、令牌、录音和上游凭据放入仓库、命令行、截图或日志。

## 可选说话人分段接口

开启分句前，请先部署支持 `POST /v1/audio/diarization` 的语音上游。与转写接口共用已校验的 HTTPS 地址和语音鉴权。请求体为原始 `audio/wav`，标准 44 字节文件头，16 kHz 单声道 16 位 PCM，最长 18 秒。响应中的时间戳以输入音频起点为零，单位毫秒。示例使用虚构的两个讲话人编号。

```json
{"duration_ms":2000,"segments":[
  {"start_ms":100,"end_ms":920,"speaker":0,"overlap":false},
  {"start_ms":980,"end_ms":1900,"speaker":1,"overlap":false}
]}
```

不要将匿名编号当作跨请求的身份。转发器只转发通过格式和边界校验的结果，不保存录音和返回内容。

## 0.15.1 分段升级

电脑转发器仅接受日记服务提供的固定参数，按字节核对唯一的 `X-Diarization-Config` 请求头和上游成功响应的同名回显。精确请求格式见[模型接口](diarization/README.md#分段请求)。缺少该头、重复发送或数值不一致时不会执行分段。升级时请同步更新推理服务、转发器和日记服务，原文字聊天与语音转写协议保持不变。
