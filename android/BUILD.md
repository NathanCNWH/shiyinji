# 拾音记安卓构建

在 Windows 安装 JDK 17 或 21 和 Android SDK，准备 platforms/android-35 及 build-tools/35.0.1。使用原生 Java 源码，无需安装 Android Studio 或额外运行库。在项目根目录执行以下 PowerShell 命令。

```powershell
./android/build.ps1 -SdkRoot $env:ANDROID_HOME -JdkHome $env:JAVA_HOME
```

输出带有清单内版本号的文件，如 android/build/VoiceDiary-0.3.9.apk。验证版本和签名后再将它发布到本机服务正在使用的 android/build/family-voice-diary.apk。采用 apksigner 验证 v2 和 v3 签名。首次运行创建仅本机使用的签名，存放在 Git 忽略目录 private/android-signing。请在受保护的位置备份此目录，后续覆盖安装需要使用同一份签名。服务器的 DIARY_APK 指向最新安装包。NAS 部署时将签名 APK 以固定文件名 family-voice-diary.apk 发布到 updates 目录，该目录作为只读卷挂入容器。不要发布私钥。

测试时运行 android/tests/PcmRecorderTest.java，以普通 Java 8 兼容模式编译、在本地运行。覆盖手动保存与取消、静音和瞬态声、低音量短句、间隔与停止、长段切分和风扇背景弱声。测试不需要麦克风。真机需另验录音权限、网络和系统后台行为。

## 常驻人声检测

版本 0.3.2 集成四种 ABI 的 WebRTC VAD 库。构建时保留 android/vendor/webrtc-vad 下的原生库、来源和许可文件。构建脚本将它们打包到 APK 中。音频采样率为 16 kHz，单声道。检测帧长 20 ms，最近 10 帧中至少 6 帧判为人声后触发录音。设备在本机完成检测，无需等待服务器。

更新时先停止并保存当前收音，在「设置」手动检查更新，按系统提示覆盖安装，完成后重新开始常驻收音。请勿卸载或清除数据。真机验证应包含关屏运行、不同距离的轻声与短句、环境噪声以及断网补传。

## 定时暂停

从 0.3.9 起，「录音 → 定时暂停」默认按手机本地时间每天 23:00 至次日 07:00 暂停。可添加或修改多个时段，重叠和首尾相接的时段连续暂停。定时只管理已手动开启的常驻收音。暂停时保存此前的有声片段，释放麦克风，待传录音继续上传。结束时新建录音引擎。手动停止、重启或被系统终止后需重新手动开启。

暂停期间保留前台服务和停止按钮。停止旧引擎并完成保存后释放 CPU 唤醒锁，恢复时重新获取。Android 12 及以上可在「录音 → 定时暂停 → 允许准时恢复」主动前往本应用的「闹钟和提醒」设置，使用可选的 SCHEDULE_EXACT_ALARM 特殊访问权。未允许时使用普通 RTC 唤醒，锁屏下可能延迟，不阻止普通录音。授权后回到应用会重算已有常驻任务，无需重启手机。系统撤销权限可能终止应用，请确认收音状态。时钟或时区变化时重新计算边界，系统深度省电可能延迟恢复。跨过暂停边界的最后一个录音块会舍弃，手动停止仍保存此前音频。不同手机的后台调度与省电限制需真机验证。建议以临近当前时间的短时段测试锁屏切换、通知、麦克风使用指示、跨日恢复和暂停期间手动停止。

在仓库根目录运行以下离线测试。仅使用模拟时间与合成 PCM。

```powershell
$classes = New-Item -ItemType Directory -Path (Join-Path $env:TEMP ("pause-" + [guid]::NewGuid()))
$source = "android/src/cn/family/voicediary"
& "$env:JAVA_HOME/bin/javac.exe" -encoding UTF-8 -d $classes.FullName "$source/PcmRecorder.java" "$source/PauseSchedule.java" android/tests/PauseScheduleTest.java
& "$env:JAVA_HOME/bin/java.exe" -cp $classes.FullName cn.family.voicediary.PauseScheduleTest
```

## 服务器切换离线测试

在 Windows PowerShell 中设置 ANDROID_JSON_JAR 指向 com.vaadin.external.google:android-json:0.0.20131108.vaadin1 的本地测试用 JAR，JAVA_HOME 指向 JDK 8 或 21，执行以下命令。该 JAR 和模拟类只用于测试。

```powershell
./android/tests/switching/Run-SwitchTests.ps1 -JsonJar $env:ANDROID_JSON_JAR -ScratchRoot $env:TEMP
```

模拟旧版配对与待传 WAV 后在另一个 JVM 重新打开，确认两台服务器上的音频归属、无效回执与失败恢复。网络替身只接收模拟请求，不会向真实设备上传。实际覆盖更新前先停止并保存录音，检查包名 cn.family.voicediary、版本号递增且签名证书 SHA-256 与旧版一致。切勿卸载待升级的应用。

## 网络和回放回归

运行下列命令前，确保环境指向 JDK 21 与上面的 JSON 测试依赖。使用两个回环地址，HTTP 客户端和旧服务器簿使用真实源码，系统回调和播放器使用 JVM 替身。

~~~powershell
./android/tests/network/Run-Loopback.ps1 -RepoRoot (Get-Location).Path -JdkHome $env:JAVA_HOME -JsonJar $env:ANDROID_JSON_JAR -ScratchRoot $env:TEMP
~~~

打包前比较旧版签名证书和版本码。升级原有安装时若本机签名不存在，请先恢复原密钥，不要用重新生成的证书给旧用户覆盖安装。

## 检查更新

构建脚本根据 AndroidManifest.xml 生成 assets/diary-update.json，并在签名前打入 APK。发布时仅替换这一份 APK，无需发布单独版本清单。服务端检查接口为 /api/android/latest，安卓通过已配对的 /api/device/diary/android/latest 调用，从同一地址下载 /download/android。请在发布前对照旧包的签名、包名与版本码。建议先上传到同卷临时位置，校验后一次性改名覆盖正式文件。记录中不得携带登录凭据。若旧服务没有更新接口，手机应连接已升级的 NAS。

~~~powershell
./android/tests/update/Run-UpdateTests.ps1 -RepoRoot (Get-Location).Path -JdkHome $env:JAVA_HOME -JsonJar $env:ANDROID_JSON_JAR -ScratchRoot $env:TEMP
~~~

安卓 8 及以上可能会提示用户授权此来源安装 APK。只允许用户确认安装，禁止在常驻收音进行中直接发起安装。

## 按天重跑录音

从 0.3.10 起，在「记录」选好日期，打开右上角「更多操作 → 重跑当天录音」。确认后，服务器对该日的可用录音重新分句和匹配讲话人，保留原文、音频及人工修改。页面的搜索和讲话人筛选不改变处理范围。仅需按家庭样本复核身份时，仍可选择「重新识别当天讲话人」。

重跑面板显示任务日期、片段进度和句子统计。运行期间不能重复提交，关闭面板后可重新进入查看进度。任务结束后有失败片段时可单独重试。旧服务器没有提供重跑状态时隐藏入口，服务未启用时无法启动。

检查安卓更新时确认版本码为 14，包名和原安装包签名一致。回归覆盖跨日选取、重复点击、失败重试和配对鉴权。实际设备还需核对滚动位置、切换日期和程序退到后台后恢复进度。
