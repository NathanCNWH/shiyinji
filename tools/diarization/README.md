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

## 接入日记

1. 该示例本身没有身份验证，请只监听回环地址。通过语音服务已有的 HTTPS 网关，在相同来源限制和语音凭据校验下，仅将 `POST /v1/audio/diarization` 转发到该回环服务的同一路径。不要把原始推理端口映射到公网。
2. 更新[电脑转发器](../README.md)，保留原有转写接口及鉴权。分段调用要求标准单声道 16 kHz、16 位 PCM WAV，最长 18 秒。一个实例串行推理，繁忙时返回 429。
3. 在日记服务配置 `DIARY_VOICE_CONFIG` 和 `DIARY_SPEAKER_TURNS=1`，重启日记服务。离线转写不向此接口发送音频。已配置语音转发时，只有候选窗口会额外请求分段，失败则保留原稿。
