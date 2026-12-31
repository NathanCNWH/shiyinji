# 默认离线转写与讲话人匹配

未设置 `DIARY_VOICE_CONFIG` 时，初转使用 Qwen3-ASR 0.6B 的 CPU INT8 版本。主服务负责定位真实语音区间，独立 Python 子进程负责转写。初转过程中不调用外部服务。模型缺失、进程错误或超时会报告失败，恢复后可以手动重试。使用已配置的外部文字服务整理高光、手动调用云端复转属于另外两条流程。

## 本机目录

默认模型根目录是项目内的 "private/local-asr"。也可在主服务启动前设置 "DIARY_LOCAL_ASR_ROOT"，值为包含 qwen 子目录的本机绝对路径。模型文件和独立解释器不包含在源码内。

~~~text
private/local-asr/
  speakers/campplus.onnx
  qwen/
    .venv/Scripts/python.exe
    cache/
    tmp/
    models/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/
      conv_frontend.onnx
      encoder.int8.onnx
      decoder.int8.onnx
      tokenizer/
        vocab.json
        merges.txt
        tokenizer_config.json
~~~

本机验证使用 Windows x64、Python 3.12、numpy 2.6.0、sherpa-onnx 2.0.4、sherpa-onnx-core 2.0.4。用独立虚拟环境安装这些依赖，保留主服务现有的 webrtcvad-wheels。模型包来自 [sherpa-onnx 官方发布页](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models)，文件名为上述模型目录名加 ".tar.bz2"，核对来源与摘要后再解包。运行时不会下载模型，也不依赖私有目录内的测试脚本。

## 运行与排查

- 在项目根目录使用主服务的解释器运行下方命令。第一行只检查解释器与模型文件是否存在且非空。第二行运行不依赖真实模型的离线测试。
- 实际推理需再用一条获准的、非敏感的短录音确认。切换模型目录后重启服务。若进程启动失败，优先检查独立解释器能否导入 numpy 和 sherpa_onnx、模型目录和可用内存。

~~~powershell
.\.venv\Scripts\python.exe -B -c "from app import local_asr; print(local_asr.available())"
.\.venv\Scripts\python.exe -B -m pytest -q tests/test_local_asr.py
~~~

主服务只接受前置流程生成的 16 kHz 单声道 16 位 PCM WAV，每个片段最长 5 分钟。按 20 毫秒帧做语音检测，遇到明显停顿就分开。持续说话时在 12 到 18 秒之间寻找较安静的切点。时间戳表示可回放窗口，包含少量上下文，末尾按实际采样数截断。特别轻的声音、极短的回答或多人重叠仍可能漏识别。讲话人由后续模块判断。

单个服务进程串行复用一个推理子进程，最多使用 4 个模型线程。仅将窗口内的 PCM 通过匿名管道发给子进程，文字结果沿返回管道交给主服务。子进程不接收业务密钥和录音文件名。单个窗口超时为 120 秒，闲置约 3 分钟自动释放模型，服务停止时可调用 local_asr.shutdown()。

## 讲话人匹配

使用同一套独立解释器和 [sherpa-onnx 说话人识别模型](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) 中的 3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx。保存为 speakers/campplus.onnx。此版本 SHA-256 为 e6af4d4c444f3dab01d991bb9b7d5af98eb979e329f6c8880a19d5553561ed25。模型文件在本地使用，不要求额外账号。

程序依据清晰人声特征在单次会话内分组，编号本身不代表身份。0.5.0 以上可自愿登记样本，启用[跨日期成员匹配和历史复核](usage.md)。为避免跨段误合并，约一秒以内的短答通常需要人工确认。讲话人模型不可用时初转和高光仍能运行。恢复模型后可在录音页发起重新匹配。备份 SQLite 时应将声纹特征和转写视为私人数据。

## Linux 与容器

在日期对应的发布页下载 Qwen3-ASR 0.6B INT8 归档，按上面的结构解压。使用 Linux 本机部署时，独立解释器的路径是 `private/local-asr/qwen/.venv/bin/python`。可在项目根目录执行以下命令准备推理环境。

```bash
python3.12 -m venv private/local-asr/qwen/.venv
private/local-asr/qwen/.venv/bin/python -m pip install numpy==2.6.0 sherpa-onnx==2.0.4 sherpa-onnx-core==2.0.4
```

直接运行时请为独立解释器创建可写的 `qwen/cache` 和 `qwen/tmp` 目录。

使用仓库提供的 Dockerfile 时，镜像构建会创建独立解释器并安装上面的依赖。Compose 只挂载 `private/local-asr/qwen/models` 和 `private/local-asr/speakers` 两个权重目录，不要把宿主机虚拟环境挂到容器内。构建依赖和下载模型需要联网。模型就绪后本地转写可离线使用。

使用其他设备部署前，按模型作者的要求确认硬件、许可证和用途。没有权重时 Web 界面和配对服务仍可启动，本地转写会等待。

## 切换为私网语音转发

如果已有独立的语音识别服务器，可按[转发说明](../tools/README.md)配置。设置 `DIARY_VOICE_CONFIG` 后，日记只使用该转发路径。即使指定文件错误，也不会自动切换到另一套模型。讲话人识别依旧使用本机的 CAM++，需保留独立解释器和对应权重。

`GET /api/health` 中的 `voice_route` 表示选择的路径，取值为 `local` 或 `relay`。`voice_compute` 可显示 `waiting`，表示模型未装好、转发配置不可用或正在等待重试。健康检查不执行转写，实际可用性请用获准的短录音验证。

## 自动分句和讲话人匹配

可以使用仓库里的[独立说话人模型示例](../tools/diarization/README.md)。转发请求格式见[分段接口](../tools/README.md#可选说话人分段接口)。模型部署和业务服务互相独立，家庭成员名称、登记样本与文稿不会发送给分段模型。

在转发器的语音上游提供 `POST /v1/audio/diarization` 后，为日记服务设置 `DIARY_SPEAKER_TURNS=1` 并重启。健康检查的 `speaker_turns` 表示本地已配置该功能。健康检查不会发送音频或探测模型。

日记服务器处理手机录音和网页导入时，先取得原转写。多句候选和至少 3 秒的长语句会请求分段。使用固定 1.8 秒步长、0.35 聚类阈值、0.14 秒最短语音、0.12 秒合并间隔和自动人数。两轮使用同一配置，分别分析补零输入和原始窗口。只有两轮的声音顺序、时间和文本边界相互印证才会拆句。

若两轮各有至少两种声音分别持续 300 毫秒以上，但存在重叠、边界不稳、分句数不符等情况，原文与完整回听保持不变，并标为「多人待确认」。该标记不会自动认作某位成员或用作声纹样本。可以手动更正，撤销更正后仍显示原标记。分段服务不可用或证据不足时保持原有处理。

**按天重跑录音**　打开「记录」选择日期，网页点「重跑当天录音」，安卓点右上角「⋮ → 重跑当天录音」。确认后重新核对分句和讲话人，不重新转文字。可以关闭页面，回来查看进度或重试失败的片段。

选择日期按北京时间计算。已拆出的子句、人工更正、复转、声纹样本、标记和高光保持原样。回收站或已隐藏的内容不会还原。跨午夜的单句不自动拆分。只对已有转写、音频仍可用的记录运行。重跑要求已启用分段服务和本机声纹模型。

如只想更新角色归属，网页点「重识别」或更多菜单里的「只匹配讲话人」，安卓点「重新识别当天讲话人」。它只核对已有录音的自动成员归属，不重新分句。

随后由原讲话人任务匹配家庭样本。不同声音同时匹配到同一个家庭成员时保留匿名分组，人工指定和样本优先。移除开关并重启可关闭新分句，已保存的分句不回退。
