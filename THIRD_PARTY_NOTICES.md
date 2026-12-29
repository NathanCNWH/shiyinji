# 第三方代码声明

## AllDayRec

`app/cloud.py` 的百炼临时上传、录音文件转写和句尾时间修正改编自 [AllDayRec 的 qwen_asr.py](https://github.com/suyiiyii/alldayrec/blob/06e7514ece816c325fc439d985d39e59b7c37e2d/server/alldayrec/qwen_asr.py)，固定提交 `06e7514ece816c325fc439d985d39e59b7c37e2d`。本项目改为同步 HTTP 请求、从文件流上传、保留方言并检查本地音频时长。

[上游许可证](https://github.com/suyiiyii/alldayrec/blob/06e7514ece816c325fc439d985d39e59b7c37e2d/LICENSE)

```text
MIT License

Copyright (c) 2026 suyiiyii

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
