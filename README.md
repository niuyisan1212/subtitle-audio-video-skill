# 字幕驱动的讲解视频制作

> 从一段 SRT 字幕和旁白音频出发，生成「白板手绘动画 + 单行字幕 + 旁白」的 1080p 教学视频。

这是一个 **Agent Skill** 包：`SKILL.md` 定义完整的制作流程与质量规则，`scripts/` 提供可复用的自动化脚本，`templates/` 提供提示词与配置模板。把整个目录放入 Agent 的 skills 目录即可被加载调用，也可以完全手工按流程执行。

整个流程**不生成、不下载、不混入背景音乐**。

## 核心能力

| 能力 | 实现 | 说明 |
|---|---|---|
| 字幕语义分组 | `SKILL.md` 阶段 1 | 把 SRT 相邻字幕按语义合并成讲解单元，保留原始编号与时间码 |
| 结构化分镜 | `templates/storyboard_prompt.md` | 输出含教学目标、视觉主体、动作关系、画面文字的审阅稿 |
| 文本生图 | `scripts/comfy_batch_generate.py` | 调用本地 ComfyUI API 跑 Qwen Image 2.1，逐张生成、逐张确认 |
| 白板动画 | `scripts/generate_whiteboard.py` | 把静态图拆成「线稿绘制 → 上色 → 结尾停留」的 60 fps 动画 |
| 字幕合成 | `build_final_video.py` | 画面等比放入上方区域，底部固定白色字幕带，烧录单行 SRT |
| 音视频成片 | FFmpeg | H.264 High / yuv420p / 1920×1080 / 30 fps，AAC 44.1 kHz，faststart |

## 工作流程

流程分六个阶段，中间有 **三个必须由用户确认的检查点**，任一检查点未确认都不会进入下一阶段。

```
阶段 1  读取 SRT，建立内容时间线（讲解单元、教学目标、关键事实）
          ↓
阶段 2  把抽象内容转成结构化分镜（NEW / EXTEND / EMPHASIZE）
          ↓
       ◆ 审阅点 A：分镜稿确认
          ↓
阶段 3  分镜编译为 Qwen 生图提示词（统一风格头尾、逐字标注画面文字）
          ↓
       ◆ 审阅点 B：提示词与生图顺序确认
          ↓
阶段 4  ComfyUI 逐张生成 → 每张图单独确认，绝不预先批量提交
          ↓
阶段 5  核对素材与时间线，写 scene_plan.json
          ↓
阶段 6  生成白板动画 → 合成字幕与旁白 → 输出 MP4
          ↓
       ◆ 审阅点 C：ffprobe 校验 + 抽帧预览后交付
```

分镜的三种更新方式决定了画面连续性：

- **NEW**：新知识点或需要独立总结画布，重新构图但继承全片角色与视觉身份
- **EXTEND**：在同一画布上逐步叠加内容，必须写明继承自哪个场景
- **EMPHASIZE**：不引入新知识，只强化当前结论

## 目录结构

```
subtitle-audio-video-skill/
├── SKILL.md                              # 流程定义与质量规则（技能入口）
├── README.md                             # 本文件
├── build_final_video.py                  # 串联动画、字幕、旁白，输出最终视频
├── assets/
│   └── drawing-hand.png                  # 白板动画的手部素材
├── scripts/
│   ├── setup_env.py                      # 创建 .venv 并安装动画依赖
│   ├── comfy_batch_generate.py           # 本地 ComfyUI 生图客户端
│   ├── generate_whiteboard.py            # 单张图 → 白板手绘动画
│   ├── batch_generate.py                 # 多张图串行批量生成动画
│   └── ensure_subtitle_safe_area.py      # 可选：把画面缩入上方区域留出字幕带
└── templates/
    ├── storyboard_prompt.md              # SRT → 结构化分镜稿的提示词模板
    ├── scene_plan.example.json           # 动画/字幕/旁白合成配置模板
    └── comfyui/
        └── qwen-image-2.1.example.json   # Qwen Image 2.1 生图配置模板
```

## 环境要求

| 依赖 | 版本 / 说明 |
|---|---|
| Python | 3.8 及以上 |
| FFmpeg + ffprobe | 需要能从 PATH 直接调用 |
| Python 包 | `opencv-python`、`numpy`、`av`（由 `setup_env.py` 自动安装） |
| ComfyUI | 本地服务，默认 `http://127.0.0.1:8188` |
| 生图模型 | Qwen Image 2.1（GGUF UNet + Qwen3-VL 文本编码器 + 对应 VAE） |
| 自定义节点 | `UnetLoaderGGUF`、`CLIPLoader`、`TextEncodeQwenImage21` 等 |

生图使用的工作流参数（来自本机已跑通的 ComfyUI 配置）：

| 项目 | 参数 |
|---|---|
| UNet | `qwen_image_2.1-Q4_K.gguf`（`UnetLoaderGGUF`） |
| CLIP | `qwen3vl_8b_int8_convrot.safetensors`（类型 `qwen_image`） |
| 文本编码 | `TextEncodeQwenImage21`，resolution 1024 |
| VAE | `qwen_image_2.1_vae_bf16.safetensors` |
| 潜空间尺寸 | 1920×1080，batch size 1 |
| 采样 | 30 steps，CFG 1.5，Euler，simple，denoise 1.0 |

> 输出高度可能因潜空间对齐变成 1920×1088，合成前需等比裁切到 1920×1080，**不要直接拉伸**。

## 快速开始

### 1. 准备动画环境

```powershell
python .\scripts\setup_env.py
```

脚本会创建 `.venv` 并安装 `opencv-python`、`numpy`、`av`，最后一行输出虚拟环境解释器路径：

```
PYTHON_PATH=D:\...\subtitle-audio-video-skill\.venv\Scripts\python.exe
```

只检查不安装：

```powershell
python .\scripts\setup_env.py --check
```

### 2. 生成分镜图（可选，已有图片可跳过）

复制 `templates/comfyui/qwen-image-2.1.example.json` 为 `comfyui/S01.json`，填入场景 ID、seed、完整正向提示词和输出目录。**每次只保留一个场景**：

```powershell
python .\scripts\comfy_batch_generate.py .\comfyui\S01.json
```

脚本轮询任务直到返回 `DONE` 和图片路径，并写出 manifest 记录 seed、prompt 与 prompt_id，便于追溯。

### 3. 合成最终视频

复制 `templates/scene_plan.example.json` 为项目目录下的 `scene_plan.json`，按实际场景修改后运行：

```powershell
& "<PYTHON_PATH>" "<技能目录>\build_final_video.py" --plan ".\scene_plan.json"
```

成功时最后一行输出：

```
FINAL_VIDEO=D:\...\output\final_video.mp4
```

## 脚本速查

| 脚本 | 命令 | 作用 |
|---|---|---|
| `setup_env.py` | `python scripts/setup_env.py [--check]` | 建 `.venv`、装依赖、输出解释器路径 |
| `comfy_batch_generate.py` | `python scripts/comfy_batch_generate.py <config.json> [--timeout 900] [--manifest <path>]` | 提交生图任务并等待结果 |
| `generate_whiteboard.py` | `python scripts/generate_whiteboard.py <image> [--output-dir ./output] [--duration 10000] [--no-hand]` | 单张图生成白板动画（时长单位毫秒） |
| `batch_generate.py` | `python scripts/batch_generate.py --images a.png b.png --durations 8000 12000 [--output-dir ./out]` | 多图串行生成，时长单位毫秒，数量必须与图片一致 |
| `ensure_subtitle_safe_area.py` | `python scripts/ensure_subtitle_safe_area.py --output-dir <dir> [--scale 0.76] <images...>` | 把画面缩入上方区域，生成带底部留白的版本 |
| `build_final_video.py` | `python build_final_video.py --plan scene_plan.json` | 全流程合成，输出最终 MP4 |

## 配置说明：`scene_plan.json`

```jsonc
{
  "title": "讲解视频",
  "fps": 30,
  "draw_hand": true,              // 是否绘制手部素材
  "force_regenerate": true,       // true 时忽略已缓存的动画片段
  "animation_python": "",         // 生成动画用的解释器；留空则用当前 Python
  "source_srt": "media/narration.srt",
  "source_audio": "media/narration.wav",
  "clips_dir": "generated_clips", // 分段动画的缓存目录
  "subtitle_style": {
    "font_name": "Microsoft YaHei",
    "font_size": 18,
    "primary_colour": "&H00FFFFFF",
    "outline_colour": "&H80000000",
    "outline": 2,
    "shadow": 0,
    "alignment": 2,
    "margin_v": 30,
    "canvas_width": 1920,
    "canvas_height": 1080,
    "artwork_height": 960,        // 画面区域高度
    "band_height": 120,           // 底部字幕带高度
    "band_color": "#FFFFFF"
  },
  "output_video": "output/final_video.mp4",
  "scenes": [
    {
      "id": "S01",
      "start_ms": 0,
      "end_ms": 10000,
      "duration_ms": 10000,
      "image": "images/S01.png",
      "subtitle_ids": [1],
      "animation_design": "开场画面"
    }
  ]
}
```

相对路径以 `scene_plan.json` 所在目录为基准。运行前脚本会校验：

- `duration_ms == end_ms - start_ms`
- 各场景时间连续、不重叠
- 最后一段 `end_ms` 等于全片总时长
- 每段动画至少 3000 毫秒（动画算法需要约 3 秒结尾停留）

## 字幕与画面规则

- **字幕不与画面重叠**：画面等比缩放进上方 `artwork_height`（默认 960），底部 `band_height`（默认 120）是纯白字幕带。
- **单行字幕**：`build_final_video.py` 会把 SRT 中时间重叠的字幕合并成同一行，并生成 `*.singleline.srt`；`WrapStyle=2` 降低自动换行风险。
- **绝对时间烧录**：字幕按 SRT 时间轴写入，`subtitle_ids` 仅供人工追溯。
- **画面文字由模型绘制**：需要出现在图里的文字必须在提示词中逐字标注并用双引号包裹，引号本身不画出来。
- **不使用负面提示词**：`negative` 留空，所有排除项写进正向提示词的约束段。
- **不做字幕框**：不要让模型画边框、横线、矩形或分隔线，字幕留白完全由后期合成负责。
- **生图不做动画**：生图只产出每个场景的完整静态终态图，动态先后由白板动画阶段实现。

## 输出规格

| 项目 | 参数 |
|---|---|
| 容器 | MP4（`+faststart`） |
| 视频 | H.264 High，Level 4.1，1920×1080，30 fps，yuv420p，CRF 20，maxrate 6000k |
| 音频 | AAC，44.1 kHz，192 kbps，双声道 |
| 白板动画 | 分段 60 fps 生成，合成时统一到 30 fps |
| 长度 | FFmpeg `-shortest`：音视频取较短者，出现截断说明素材时长不一致 |

## 常见问题

**合成时报 `场景图片不存在`**
`scene_plan.json` 里的 `image` 路径写错，或该场景的生图还没确认。相对路径基于 plan 文件所在目录。

**视频高度是 1088 而不是 1080**
Qwen 工作流按潜空间对齐输出 1920×1088。等比裁切到 1920×1080 后再进合成，直接拉伸会让人物变形。

**字幕压到画面上 / 被截断**
调整 `subtitle_style.artwork_height` 与 `band_height` 之和保持 1080，或先用 `ensure_subtitle_safe_area.py` 把画面缩入上方区域。长句仍需在 SRT 里重新分句。

**`ffmpeg` 命令找不到**
FFmpeg 未加入 PATH。装好后新开终端验证 `ffmpeg -version`。

**`setup_env.py` 报依赖安装失败**
多半是网络或 pip 源问题。可手动执行 `.venv\Scripts\python.exe -m pip install opencv-python numpy av -i https://pypi.tuna.tsinghua.edu.cn/simple`。

**动画片段重复生成、很慢**
`force_regenerate` 设为 `false` 时会复用 `clips_dir` 下已生成的片段；调参阶段建议开启复用。

## 交付物

一次完整制作会产出：最终分镜稿、每张已确认的生图及其 prompt/seed 记录、动画与合成配置、单行 SRT、最终 MP4。项目素材与输出放在项目目录，本仓库只保留可复用的脚本、模板和说明。
