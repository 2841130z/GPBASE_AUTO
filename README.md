# GP Base 批量视频生成器

把「GP Base 界面」做成参数化模板：填字 → 预览 → 出片。
不需要 Premiere / After Effects。

## 启动

**双击 `GPBase启动器.exe`** —— 自动起服务并打开浏览器。

关掉那个窗口，服务就停了。缺依赖时双击一次 `安装环境.bat`。

> 端口固定 8777；已经开着的话再双击只会打开浏览器，不会重复启动。

## 前端怎么用

1. 左边改字（改完 0.4 秒自动刷新右边预览，不用点按钮）
2. 「片头预览」tab 单独看 logo 出场
3. 满意 → 「生成视频」→ 进度条 → 「打开视频」

### BGM：试听 + 拖选起止 + 精确输入

- 下拉选 BGM，点 **▶ 试听** 从选区起点播，播到选区终点自动停
- 下面是全曲波形，**按住拖动**框选区间；拖两端亮条可以微调
- 选区下方两个输入框可**直接敲时间**，和波形双向联动：
  - 支持 `90.5`、`1:30.5`、`01:02:03`，全角 `：` `，` 也认
  - `↑` / `↓` 微调 0.1 秒，`Shift + ↑/↓` 调 1 秒，回车生效
- 选区就是成片用的那段：**成片时长 = 选区长度**（选 12 秒就出 12 秒）
- 右侧实时显示「时长」

### 声音：片头原声 / BGM 进场，各自可选

两个独立开关（前端）：

| 选项 | 取值 | 效果 |
|---|---|---|
| 片头原声 | 使用 / 静音 | 片头视频（如 `PPSE.avi`）自带的音轨，按视频起止播 |
| BGM 进场 | 底图出现时开始 / 从片子开头铺 | 前者片头静音、底图一扫入就进 BGM；后者 BGM 从头铺满 |

四种组合都支持，时长规则一致：**成片总长 = 片头时长 + 选区长度**。
也就是说不管 BGM 何时进，底图之后固定播放你选的那么多秒。

> 选图片（PNG）当片头时没有原声，会自动忽略「片头原声」开关。
> 视频本身没有音轨时也会自动跳过并写日志。

### 音乐律动柱子开关

勾选 = 上下两条跟着 BGM 律动的频谱；取消 = 干净的纯卡片。
选「底图出现时进 BGM」时，片头段没有 BGM，柱子自然也是平的。

## 原理：贴底图 + 只叠字

所有框线、色块、PPSE 标志都来自 `底图.png`（480×800，无文字）。
程序只负责把字排进对应位置，所以版式 100% 跟底图一致，不会走形。

换底图 = 换版式，只要改 `render.py` 里的 `A` 锚点表。

```
A = {
  'box1': (104, 452, 154, 207),      # BUILDER 名字框 (x0, x1, y0, y1)
  'box2': (104, 452, 250, 302),      # FIGHTER
  'rows': [('scale', 176, 376.5, 20.0), ...],   # 数值 (键, x, 中心y, 字高)
  'big':  (32, 452, 459, 600),       # 大 NAME 框
  'big_lines': [(489, 521), (525, 557)],
}
```

## 目录

```
gpbase-auto/
├─ GPBase启动器.exe   ← 双击这个
├─ 安装环境.bat        ← 缺依赖时双击
├─ app.py             # 网页前端（预览 + 生成）
├─ batch.py           # 命令行批量：CSV 一行一条
├─ render.py          # 渲染器：底图锚点 + 字号 + 片头 + 频谱
├─ config.json        # 尺寸 / 时长 / 片头 / 字体 / 底图 / 输出目录
├─ entries.csv        # 批量清单
├─ bgm/               # ← 丢 BGM 进来，前端下拉自动出现
├─ logo/              # ← 丢 logo 进来，前端下拉自动出现
├─ logs/app.log       # 运行日志
└─ out/               # 成品
```

## 主题（底图 + 片头）

一个主题 = 一张底图 + 一个片头视频，选中主题两者一起换。

```
plates/xxx.png        ← 底图，480×800
logo/xxx_latest.mp4   ← 片头
```

**配对靠名字**（大小写不敏感，`_latest` 后缀可省）：

| 底图 | 片头 |
|---|---|
| `plates/PPSE.png` | `logo/PPSE_latest.mp4` |
| `plates/YAJIMA.png` | `logo/YAJIMA_latest.mp4` |

加新主题：丢两个文件进去即可，**不用重新打包**。
`plates/` 和 `logo/` 都在 exe 旁边，首次运行会从内置资源自动铺一份。

前端「主题」下拉里还有一项 **自定义**：底图不变，只换片头
（旧的那几个片头比如 `PPSE.avi` 就在这里选）。

> 两张底图的版面必须一致（框线、色块、tab 坐标），因为文字锚点是全局共用的一张表。
> 想换版式就得同时改 `render.py` 里的 `A`。

## 参数表（config.json）

| 字段 | 说明 |
|---|---|
| plate | 底图路径（480×800 设计稿，任意分辨率会等比缩放） |
| font | 字体，默认 `PPSE\汉仪综艺体简.TTF` |
| port | 前端端口，默认 8777（被占用时改成 8778 等） |
| width / height | 输出尺寸，默认 480×800（对齐硬件） |
| duration_sec | 单条时长（含片头） |
| intro.* | 片头各段时长，见下 |
| bgm / bgm_start_sec | BGM 与截取起点 |
| output.* | 输出格式，见下 |

## 输出格式

默认 **AVI + MJPEG + PCM S16LE 48kHz 立体声**，480×800 / 30fps。
前端「输出格式」下拉可切四种，对应 `PRESETS`：

| 预设 | 容器 | 视频 | 音频 | 12 秒约 |
|---|---|---|---|---|
| `mjpeg`（默认） | avi | mjpeg / yuvj420p | pcm_s16le | 19 MB |
| `device` | mp4 | **h264 Constrained Baseline** / bf=0 | **mp3** 44.1k | 1.6 MB |
| `mv1` | avi | msvideo1 / CRAM / rgb555 | pcm_s16le | 4 MB |
| `raw` | avi | rawvideo / bgr24 | pcm_s16le | 398 MB |
| `mp4` | mp4 | libx264 High / yuv420p | aac | 0.5 MB |

`device` 是照设备自带那 22 个片子反推出来的：**H.264 Constrained Baseline + 无 B 帧 +
MP3**，解码压力最小、读卡最少，电池场景首选。

```json
"output": {
  "container": "avi", "vcodec": "mjpeg", "qscale": 3,
  "acodec": "pcm_s16le", "audio_rate": 48000, "audio_channels": 2
}
```

> 注意：ffmpeg 的 `msvideo1` 编码器只支持 `rgb555le`，**做不出参考片那种 pal8**。
> 要 pal8 得用别的工具再转一道。`qscale` 越小画质越好、文件越大（1~5 常用）。


片头现在是四段串联：

```
黑场 → 片头素材（视频或 PNG）→ 淡出到黑 → 底图整体从左到右扫入 → 文字逐条扫出
```

- **片头素材**：`logo/` 里的 `.mp4/.mov/.avi/.mkv/.webm` 走视频，图片走淡入
- 用视频时，段长自动取视频实际时长（`delay` 之前那段固定，`logo_in/logo_hold` 不再起作用）
- `logo_fade_out` 是视频末尾淡到黑的时长（默认 0.22s）
- `card_in` 现在是**底图左→右扫入**的时长（不再是整体淡入）

```json
"intro": {
  "enabled": true, "delay": 0.25,
  "logo_in": 0.45, "logo_hold": 0.85,     // 用 PNG 时生效
  "gap": 0.10, "card_in": 0.45,
  "logo_w": 340, "logo_fade_out": 0.22    // 用视频时生效
}
```

## 文字依次扫出

卡片出来后，所有用户输入的文字**一条接一条从左到右扫出来**，扫过的边缘有一道光标线。

顺序固定为：`BUILDER → FIGHTER → SCALE → CLASS → MODEL NO. → 机体名第一行 → 第二行`

```json
"reveal": {
  "enabled": true,
  "start": 0.20,    // 卡片出现后多久开始
  "step": 0.28,     // 每条间隔
  "dur": 0.28,      // 每条扫出的时长
  "cursor": true    // 扫过时的那道光标
}
```

七条走完约 `0.2 + 6×0.28 + 0.28 ≈ 2.2 秒`。
想更快就把 `step` 和 `dur` 一起调小；想关掉就 `"enabled": false`（那样文字整块出现）。

> 网页预览显示的是**最终状态**，扫出效果只在成片里看得到。

## 字号怎么调

`render.py` 里三处：

- BUILDER/FIGHTER 名字：`40*q`（字高）
- 数值行：`A['rows']` 里每行的第 4 个数
- 大 NAME：`A['big_lines']` 决定行位置，`(ly1-ly0)*q` 决定字高

中文字会比拉丁字母大一点，程序已自动按字面高对齐（`sprite()` 里的 CJK 判断）。

## 打包成 exe（分发用）

```powershell
pyinstaller --noconfirm --clean --onefile --noconsole --name GPBase ^
  --hidden-import imageio_ffmpeg ^
  --add-data "resources;resources" ^
  --add-binary "%LOCALAPPDATA%\Programs\Python\Python310\lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v9.0.2.exe;imageio_ffmpeg/binaries" ^
  app.py
```

产物 `dist/GPBase.exe`，约 **58 MB**，里面已经带了：

- Python 运行时 + numpy + Pillow
- **ffmpeg**（生成视频全靠它）
- **字体**（`resources/font.ttf`）
- **底图**（`resources/plate.png`）和默认 PPSE 标志

所以用户拿到**一个 exe 就能跑**，不用装 Python、不用装 ffmpeg、不用装字体。

首次运行会在 exe 旁边自动长出：

```
GPBase.exe
config.json     ← 自动生成，可改尺寸/时长/片头
bgm/  logo/  out/  logs/
```

素材（BGM、片头视频）丢进 `bgm/` `logo/` 就会出现在下拉框里。

> 打包产物不进 git（`.gitignore` 里挡了 `dist/ build/ *.spec`）。
> `resources/font.ttf` 也不进库（汉仪是商业字体），要重新打包时本地放一份即可。

## 输出目录

前端「输出目录」可以改成任意路径（比如 `D:\成品`），点「应用」立即生效并记到 `settings.json`，
下次启动还在。旁边「打开」按钮直接弹资源管理器。

## 日志

`logs/app.log`（5MB 滚动 ×3），网页右上角「查看日志」直接看，
或访问 `http://127.0.0.1:8777/api/log`。

记录：启动环境、每次预览耗时、每个任务的参数/耗时/文件大小、完整报错堆栈。

## 速度

- 预览 ~0.3 秒
- 出片：10 秒片约 3 秒
