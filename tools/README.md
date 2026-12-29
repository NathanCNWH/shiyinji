# 可选的文字模型转发

当日记服务无法直达文字模型时，可以单独运行受限转发器。能直接访问模型的部署可跳过此目录。

只接受一个配置好的 Tailscale 对端。接口为 `GET /health` 和 `POST /v1/chat/completions`。后者仅允许配置的模型及日记需要的消息格式。转发器不处理录音文件。

在 Windows 运行时，用项目根目录下的虚拟环境安装主项目依赖。`Start-DiaryRelay.ps1` 从 Git 忽略的 `private/qwen-relay/` 中读取三个本地文件。

| 文件 | 用途 |
|---|---|
| `settings.json` | 对象字段为 bind、port、peer、origin 和 model。分别指定监听的 Tailscale IPv4、端口、唯一允许的对端 IPv4、上游兼容接口地址和模型 ID。 |
| `upstream.dpapi` | 上游服务凭据，使用实际运行账户的 Windows 数据保护功能保存。 |
| `relay.dpapi` | 供日记访问转发器的独立随机令牌，至少 32 个字符。 |

使用同一 Windows 账户在本地通过 `Read-Host -AsSecureString` 和 `ConvertFrom-SecureString` 分别生成两个受保护的值，切勿复用。上游应使用 HTTPS。服务端配置文字模型时使用转发地址、相同模型 ID 和专用的转发令牌。不要在命令行、工单或截图中粘贴实际凭据，也不要公开转发端口。
