# 可选的匿名说话人分段服务

日记使用私网语音转发时，可在模型主机上运行这个独立的 CPU 推理接口。模型服务只接收单个 WAV，返回相对毫秒时间、临时讲话人编号和重叠标志。它没有日记数据库或家庭成员信息，不保存音频、声纹或推理结果。

## 运行

用 Python 3.12 创建独立虚拟环境。在项目目录外的模型目录准备两个文件，模型权重不随本仓库分发，下载前请查阅各模型的发布条款。

| 目标文件 | 下载来源 |
| --- | --- |
| `segmentation.onnx` | [sherpa-onnx 的 Pyannote Segmentation 3.0 包](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/models.html)中的 `model.onnx` |
| `campplus.onnx` | [sherpa-onnx 声纹模型](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models)中的 `3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx` |

在本目录执行以下命令，将 `MODEL_ROOT` 改为模型文件所在的绝对路径。

```bash
python -m pip install fastapi==0.170.1 uvicorn==0.58.0 numpy==2.6.0 sherpa-onnx==2.0.4 sherpa-onnx-core==2.0.4
MODEL_ROOT=/opt/models python -m uvicorn inference:app --host 127.0.0.1 --port 18083 --workers 1 --no-access-log --no-proxy-headers
```

另开终端执行 `python check_model.py` 验证接口。测试仅使用内存生成的 PCM 波形，不评估说话人识别准确率。

## 分段请求

`POST /v1/audio/diarization` 的请求体是单声道、16 kHz、16 位 PCM 的标准 WAV，最长 18 秒。请求必须携带且只携带一个配置头。日记端发出的固定值如下。

```http
Content-Type: audio/wav
X-Diarization-Config: {"window_shift_ratio":0.18,"threshold":0.35,"min_duration_on":0.14,"min_duration_off":0.12,"num_clusters":-1}
```

配置为不含空格的 ASCII JSON 对象，最长 512 字节。五个字段均必填。缺少配置的旧请求、重复头或字段、额外字段、非有限数、类型或范围错误均返回 422。成功响应原样回显配置头，JSON 主体包含 `duration_ms` 与 `segments`。每段含 `start_ms`、`end_ms`、`speaker` 和 `overlap`，编号只在本次请求内有效。

| 字段 | 允许值 | 用途 |
| --- | --- | --- |
| `window_shift_ratio` | 0.05 至 1 | 10 秒模型窗的滑动比例。0.18 对应 1.8 秒，单窗输入无需滑动。 |
| `threshold` | 0.05 至 1 | 自动估计人数时的聚类距离阈值 |
| `min_duration_on` | 0 至 2 秒 | 丢弃短于该值的语音区间 |
| `min_duration_off` | 0 至 2 秒 | 合并同一说话人相隔短于该值的区间 |
| `num_clusters` | 整数 -1 或 1 至 8 | -1 自动估计，正数指定人数并忽略聚类阈值 |

启动时加载模型检查权重。在单个推理槽内，五个数值相同的连续请求复用同一实例。切换配置时重新构造引擎以应用新的步长和时长。模型路径、计算设备和线程数由服务固定。服务不会复用上次音频或分段结果。

## 接入日记

1. 该示例本身没有身份验证，请只监听回环地址。通过语音服务已有的 HTTPS 网关，在相同来源限制和语音凭据校验下，仅将 `POST /v1/audio/diarization` 转发到该回环服务的同一路径。不要把原始推理端口映射到公网。
2. 同步更新[电脑转发器](../README.md)和日记端，确保配置头与回显都能通过网关，保留原有转写接口及鉴权。一个实例串行推理，繁忙时返回 429。
3. 在日记服务配置 `DIARY_VOICE_CONFIG` 和 `DIARY_SPEAKER_TURNS=1`，重启日记服务。离线转写不向此接口发送音频。已配置语音转发时，只有候选窗口会额外请求分段，失败则保留原稿。
