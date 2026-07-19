# 绫音办公助手

绫音办公助手是一套 Windows 桌面助手：透明动画角色常驻桌面，点击后打开办公对话窗口；本地 FastAPI 后端负责模型配置、聊天、文件解析、办公工具调用和受限 Python 分析。发布版已经把 Python 解释器与办公分析依赖打包，不要求使用者另装 Python 或 Node.js。

当前角色包含 9 种状态、57 个有效动画帧。向左散步由向右散步逐帧同索引镜像生成，避免左右动作、比例和节奏不一致。

## 功能概览

- 透明桌面角色、拖动、缩放、置顶、自由活动、鼠标穿透和开机启动。
- 点击角色或右键选择“打开绫音办公助手”进入办公对话。
- OpenAI 兼容模型配置，支持流式回复和可选视觉输入。
- Word、Excel、PowerPoint、PDF、文本和图片上传与本地解析。
- 办公 Agent 工具调用、文件生成、下载和本地 Python 分析。
- 每个模型独立保存主系统提示词与补充提示词。
- 设置页显示实际 Python 来源、解释器版本、路径及办公分析依赖状态。
- 完整的角色动作生产、人工批准、图集验证、QA 预览和发布脚本。

## 直接使用发布版

仓库根目录保留两种最新发布物：

- `LingyinOfficeAssistant-Setup.exe`：安装版，适合日常使用。
- `LingyinOfficeAssistant-portable.zip`：解压即用的便携版。

安装版直接运行安装程序。便携版需要先完整解压，再运行其中的 `LingyinOfficeAssistant.exe`，不要只从压缩包预览窗口启动。

首次启动后：

1. 点击角色，或右键角色选择“打开绫音办公助手”。
2. 打开设置，新增模型名称、API Key 和 OpenAI 兼容接口地址。
3. 按需启用流式输出、视觉输入，并填写系统提示词。
4. 在“Python 运行环境”中确认状态为“随程序自带”且办公分析依赖检测通过。

发布版会优先启动同目录下的 `backend\LingyinAgentBackend.exe`。它使用打包的 CPython 与依赖，不读取本机 Python 的第三方包。

## 系统结构

```mermaid
flowchart LR
    A["WinForms 桌面角色"] --> B["WebView2 办公界面"]
    A --> C["LingyinAgentBackend"]
    B -->|"HTTP / SSE"| C
    C --> D["OpenAI 兼容模型"]
    C --> E["文件解析与办公工具"]
    C --> F["打包 Python 分析环境"]
    C --> G["AppData 本地数据库与文件"]
```

桌面程序只监听本机回环地址，并为后端选择空闲端口。关闭绫音办公助手时，所属后端进程也会一起退出。

## 目录说明

```text
绫音/
├─ src/                         C# WinForms 桌面程序与后端进程托管
├─ assistant/
│  ├─ ui/                      React + Vite 办公界面
│  └─ backend/
│     ├─ app/                  FastAPI、模型适配、数据库、解析器和 Agent 服务
│     ├─ packaging/            PyInstaller 配置
│     ├─ tests/                后端测试与便携环境冒烟测试
│     └─ server.py             开发/冻结后端统一入口
├─ pipeline/
│  ├─ config.json              角色状态、帧数、尺寸和时长
│  ├─ references/              当前角色基准图与生成参考
│  ├─ actions/                 各动作源图、批准记录、标准帧和元数据
│  ├─ output/                  已验证的高清图集、Codex 图集和验证报告
│  └─ qa/                      联系表与逐动作 GIF 预览
├─ tools/
│  ├─ pet_production.py        角色生产流水线
│  ├─ prepare_assets.py        C# 图集与图标准备
│  └─ upscale_pet_atlas.py     可选 Real-ESRGAN 逐格超分
├─ tests/                      角色流水线与 C# 状态映射测试
├─ installer/                  安装器源码
├─ run-production.ps1          测试、角色处理与桌面构建总入口
├─ build.ps1                   UI、冻结后端、C#、便携包构建
└─ build-installer.ps1         安装包构建
```

`.venv`、`node_modules`、`build`、`dist`、开发数据库、下载缓存、失败稿和发布包都由根级 `.gitignore` 排除。角色正式源图、人工批准、标准帧、验证报告和 QA 预览不排除，以便保留可复核的生产依据。

## 源码环境

### 必需环境

- Windows 10/11 x64。
- Python 3.11 或更高版本，推荐 3.12；角色流水线需要 `numpy`、`opencv-python` 和 `Pillow`。
- Node.js 与 npm；前端依赖由 `package-lock.json` 锁定。
- Windows 自带的 .NET Framework x64 C# 编译器：`C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe`。
- Microsoft Edge WebView2 Runtime。构建用 WebView2 SDK 缓存缺失时，`build.ps1` 会从 NuGet 下载指定版本。

当前开发机验证版本为 Python 3.12.6、Node.js 25.9.0、npm 11.12.1；这些是已验证版本，不是强制写死的唯一版本。

### 安装角色流水线依赖

推荐在项目根目录创建独立环境，并在运行生产脚本前激活：

```powershell
# 以下命令均在项目根目录执行
py -3.12 -m venv .venv-character
.\.venv-character\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r .\requirements.txt
```

`run-production.ps1` 会自动建立 `assistant\backend\.venv` 并安装后端依赖，也会在缺少 `assistant\ui\node_modules` 时执行 `npm ci`。根目录的角色图像依赖仍由上面已激活的 Python 提供。

如果 PowerShell 禁止激活脚本，可仅对当前窗口执行：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
```

## 开发运行

只运行 Web 办公界面与后端：

```powershell
Push-Location .\assistant\ui
npm.cmd ci
npm.cmd run build
Pop-Location

Push-Location .\assistant\backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\requirements.txt
.\.venv\Scripts\python.exe -m pip install -r .\sandbox-requirements.txt
.\.venv\Scripts\python.exe .\server.py --host 127.0.0.1 --port 8765
Pop-Location
```

然后访问 `http://127.0.0.1:8765/assistant/`。开发模式的分析解释器按以下顺序选择：

1. 环境变量 `SANDBOX_PYTHON` 指定的解释器。
2. `assistant\backend\.sandbox-venv`。
3. 启动后端本身使用的解释器；标准开发流程中就是 `assistant\backend\.venv`。

如果 C# 开发程序找不到后端虚拟环境，它才会退回 `python.exe`。设置页会如实显示项目虚拟环境、指定环境或本机 Python，并检查 13 项办公分析依赖。也可以直接检查健康接口：

```powershell
Invoke-RestMethod http://127.0.0.1:8765/api/health |
  ConvertTo-Json -Depth 6
```

## 测试与构建

### 完整生产流程

在已安装根目录角色依赖的 PowerShell 中运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\run-production.ps1 -Step All
```

它会依次完成：

1. 创建/复用后端虚拟环境并安装后端依赖。
2. 后端编译检查和单元/集成测试。
3. 前端测试与 TypeScript 类型检查。
4. 根目录角色流水线测试。
5. 重新裁帧、镜像左行、组装图集、生成验证报告和 QA 预览。
6. 构建 React 界面、PyInstaller 后端和 C# 桌面程序。
7. 执行桌面程序自检并生成便携 ZIP。

可单独执行：

```powershell
# 只测试并重做角色输出，不编译桌面程序
.\run-production.ps1 -Step Process

# 使用现有已验证图集编译程序
.\run-production.ps1 -Step Build

# 用明确指定的图集直接构建
.\build.ps1 -Atlas .\pipeline\output\lingyin-atlas-hd.png

# 在 dist 完成后生成安装包
.\build-installer.ps1
```

主要输出：

```text
dist\LingyinOfficeAssistant.exe
dist\backend\LingyinAgentBackend.exe
LingyinOfficeAssistant-portable.zip
LingyinOfficeAssistant-Setup.exe
```

发布前可再次执行自检：

```powershell
.\dist\LingyinOfficeAssistant.exe --self-test
.\LingyinOfficeAssistant-Setup.exe --self-test
```

## 自定义角色外观

角色替换不是简单换一张立绘。桌面程序读取 16 列 × 9 行运行时动画图集，同时保留标准 8 列 × 9 行 Codex 兼容图集；因此需要保持状态顺序、关键帧数、动作语义、尺寸、透明通道和锚点不变。

### 最终图集规范

- 高清运行时图集：`12288 × 7488` RGBA PNG，单格 `768 × 832`，16 列 × 9 行。
- Codex 兼容图集：`1536 × 1872`，单格 `192 × 208`，8 列 × 9 行。
- 生产标准帧：单帧 `768 × 832` RGBA。
- 左右散步源动作各有 8 个关键帧；程序运行时使用 RIFE 补成的 16 帧，循环总时长仍为 `1060 ms`。
- 未使用格必须完全透明，透明像素下的 RGB 必须为 0。
- 人物、头发、衣袖、脚和道具必须完整留在格内，并留出安全边距。
- 同一动作除跳跃外保持脚底基线稳定；所有动作的人头与身体比例要与待机基准一致。

### 状态与动作源图

每张独立动作源图都是 `1536 × 1024 PNG`，使用纯 `#00ff00` 背景，按从左到右、从上到下排列。

| 行 | 状态 ID | 布局 | 有效帧 | 语义与约束 |
| ---: | --- | ---: | ---: | --- |
| 0 | `idle` | 3×2 | 6 | 平静待机、呼吸、眨眼；也是所有动作的比例基准 |
| 1 | `running-right` | 4×2 | 8 | 向右散步，前后半周期必须清楚交换领先腿 |
| 2 | `running-left` | 4×2 | 8 | 不制作源图；由右行每个同索引帧水平镜像 |
| 3 | `waving` | 2×2 | 4 | 静止、抬起空闲手、挥手、收回；身体比例贴合待机 |
| 4 | `jumping` | 3×2 | 5 | 预备、起跳、最高点、下落、落地；第 6 格留空 |
| 5 | `failed` | 4×2 | 8 | 安静的失落反应，不使用悬浮符号或特效 |
| 6 | `waiting` | 3×2 | 6 | 等待用户确认或补充信息 |
| 7 | `running` | 3×2 | 6 | 办公任务进行中的专注动作，不是走路 |
| 8 | `review` | 3×2 | 6 | 检查、审阅和确认结果 |

共需 8 张独立源图：`idle` 加 7 张非派生动作。`running-left` 没有 `source.png` 和 `approval.json`，也不能对它执行 `approve` 或 `reject`。

### 第一步：准备待机基准

先准备一张完整角色设定图，再据此制作 6 帧待机动作表。待机表必须：

- 尺寸为 `1536 × 1024`，3 列 × 2 行。
- 六格人物身份、脸、发型、服装、道具、相机尺度和光照一致。
- 角色完整可见，头、袖口、裙摆/腿、脚和长发不碰分格边缘。
- 仅做呼吸与眨眼等细微变化，不能六帧完全静止。
- 使用纯绿色背景，不加地面、阴影、文字、粒子或速度线。

将待机表保存到项目外的工作路径，例如 `C:\Art\new-character-idle.png`。项目中的正式基准只保存在 `pipeline\references\canonical-sheet.png`。

### 第二步：更新角色身份锁

打开 `tools\pet_production.py`，搜索 `Identity lock:`，把旧角色的外形描述改成新角色的稳定身份特征，包括发型、眼睛、服装、道具、配色、画风和头身比。不要删掉动作通用的防错约束。

然后用新待机表重新初始化，并明确覆盖旧提示词和布局图：

```powershell
python -B .\tools\pet_production.py init `
  --reference "C:\Art\new-character-idle.png" `
  --force `
  --regenerate-prompts
```

这一步会：

- 替换 `pipeline\references\canonical-sheet.png`。
- 把它复制为 `pipeline\actions\idle\source.png`。
- 自动批准并裁切 `idle`，生成第一个标准帧作为参考。
- 删除与旧基准对应的旧输出和 QA 文件。
- 刷新所有动作的 `prompt.md`、布局图和步态参考。

不要只运行 `run-production.ps1 -Step Init` 后就直接生成其他动作：该包装命令会替换基准，但默认不会覆盖已经存在的 `prompt.md`。更换角色身份时必须使用上面的 `--regenerate-prompts`。

聊天首页头像与桌面动画是两套资源。如果还要替换办公窗口头像，用一张透明或有背景的正方形 PNG 覆盖：

```text
assistant\ui\src\assets\lingyin-avatar.png
```

头像会按完整正方形显示，不参与九行动画裁帧；替换后需要重新构建前端或完整程序。

### 第三步：制作并批准 7 张独立动作

对下面每个状态，组合使用：

- `pipeline\references\canonical-sheet.png`
- `pipeline\actions\<状态>\prompt.md`
- `pipeline\actions\<状态>\layout-guide.png`
- 需要行走时参考 `pipeline\references\gait-guides\running-right.png`

需要制作的状态：

```text
running-right
waving
jumping
failed
waiting
running
review
```

把每张结果保存为 `pipeline\actions\<状态>\source.png`。逐格人工检查身份、头身比例、帧数、动作方向、越界、额外肢体和禁用特效后，再记录批准：

```powershell
python -B .\tools\pet_production.py approve `
  --state running-right `
  --note "身份、比例、步态、分格和背景检查通过"
```

对其余 6 个状态分别执行同样命令。批准记录绑定当前源图 SHA-256 和当前待机基准；之后只要替换了源图或基准，旧批准就会失效。

如果动作不合格，可先归档拒绝原因：

```powershell
python -B .\tools\pet_production.py reject `
  --state waving `
  --note "头身比例与待机不一致，需要重做"
```

`reject` 会移动不合格源图并清掉该动作的派生帧。`rejected` 属于本地工作记录，已被 `.gitignore` 排除，可按需删除。

### 第四步：生成左行动作、图集和 QA

新角色的 `running-right` 批准后，先提取 8 个标准关键帧，再运行 RIFE 2× 补帧。RIFE 仓库和模型权重不纳入项目；把下面两个示例路径替换为本机实际位置。`--promote` 只会在确定性检查通过后更新正式运行帧，线程上限固定为 12：

```powershell
python -B .\tools\pet_production.py extract --state running-right

python -B .\tools\rife_interpolate_trial.py `
  --rife-root "C:\Models\Practical-RIFE" `
  --model-dir "C:\Models\RIFE\train_log" `
  --model-label "RIFEv4.26_0921" `
  --threads 12 `
  --promote
```

补帧通过后再生成左行动作并组装全部图集：

```powershell
python -B .\tools\pet_production.py extract --state running-left
python -B .\tools\pet_production.py all
```

左行动作会先解析 `running-right`，再对 8 个关键帧和 16 个运行帧逐帧进行同索引水平镜像，并保持帧顺序和帧时长不变。不要镜像整张 4×2 动作表，否则格子顺序也会倒转。

重点检查：

- `pipeline\qa\contact-sheet.png`
- `pipeline\qa\runtime-contact-sheet.png`
- `pipeline\qa\previews\idle.gif`
- `pipeline\qa\previews\running-right.gif`
- `pipeline\qa\previews\running-left.gif`
- `pipeline\qa\previews\waving.gif` 等其余动作 GIF
- `pipeline\output\validation.json`

`validation.json` 必须满足 `ok: true`、运行时总帧数 73、Codex 关键帧总数 57、左右 16 帧逐像素镜像、RIFE 偶数关键帧与原始 8 帧完全一致、锚点/基线合格、未使用格透明且透明像素 RGB 为 0。视觉检查还要确认动作自然、身份无漂移，并特别比较 `waving` 与 `idle` 的头身比例。

### 第五步：嵌入新角色并发布

```powershell
.\run-production.ps1 -Step Build
.\build-installer.ps1
```

桌面程序嵌入的是 `pipeline\output\lingyin-atlas-hd.png`，不是动作源图。只替换 `source.png` 而不重新运行流水线和构建，不会改变程序中的角色。

### 只替换一个动作

如果角色身份和待机基准不变，可以只重做一个非派生动作。以 `waving` 为例：

```powershell
# 用新图覆盖 pipeline\actions\waving\source.png 后重新批准
python -B .\tools\pet_production.py approve `
  --state waving `
  --note "新挥手动作的身份、比例、四帧顺序和分格检查通过"

python -B .\tools\pet_production.py extract --state waving
python -B .\tools\pet_production.py assemble
python -B .\tools\pet_production.py preview
python -B -m unittest discover -s .\tests -v
```

先检查新的 GIF、联系表和验证报告，再运行 `run-production.ps1 -Step Build`。如果要修改 `idle` 或角色身份，应执行完整初始化，因为所有其他动作的审批都绑定当前 canonical；如果要修改左右散步，应修改并批准 `running-right`，重新运行 RIFE `--promote`，然后重新提取左行动作。

### 可选：Real-ESRGAN 超分

标准流水线已经直接生成 `12288 × 7488` 高清运行时图集。旧的 Real-ESRGAN 工具面向 8×9 Codex 图集，不能直接作为当前 16×9 桌面运行时图集的构建输入；只有需要单独导出 8×9 超分兼容图集时才安装：

```powershell
python -m pip install -r .\requirements-upscale.txt
python .\tools\upscale_pet_atlas.py --model x4plus_anime_6B
```

脚本逐格处理，避免相邻动画格互相污染。它不会下载权重；需自行把对应文件放入 `tools`：

- `RealESRGAN_x4plus_anime_6B.pth`（默认动漫模型）
- `RealESRGAN_x4plus.pth`（通用模型）

权重文件较大，已被 `.gitignore` 排除。输出为 `pipeline\output\lingyin-atlas-upscaled.png`，使用前仍需人工检查透明边缘与动作一致性。该 8×9 文件用于兼容导出，不要传给当前桌面版 `build.ps1`。

## 自定义助手身份与说话方式

角色外观和模型人格是两套独立配置。更换动画不会自动修改系统提示词。

在办公窗口中打开“设置 → 模型连接”：

- “主系统提示词”定义助手核心身份、办公工具规则和输出要求；不能为空，清空保存会恢复内置默认值。
- “绫音的补充提示词”叠加在主提示词之后，适合填写称呼、语气、格式和个人偏好。
- 每个模型配置各自保存这两个字段，并在真实请求构造时注入，不是只显示在界面的无效选项。

如果把产品整体改成另一个名字，还需要同步修改 C#、前端 `PRODUCT_NAME`、默认系统提示词、安装器名称和角色配置；不要只改 README。

## 数据位置与安全

发布版运行数据不写入源码目录，而是保存在当前 Windows 用户的 AppData：

```text
%APPDATA%\LingyinDesktopPet\settings.ini
%APPDATA%\LingyinDesktopPet\assistant-window.ini
%APPDATA%\LingyinDesktopPet\agent-data\lingyin.sqlite3
%APPDATA%\LingyinDesktopPet\agent-data\uploads\
%LOCALAPPDATA%\LingyinDesktopPet\WebView2\
```

其中数据库可能包含模型配置、API Key、聊天记录和任务记录。不要提交数据库、`.env`、`testapi.txt`、日志、上传文件或任何真实密钥。根级 `.gitignore` 已覆盖这些路径，但提交前仍应做一次敏感信息扫描。

源码开发时的 `assistant\backend\data` 只用于本地运行和测试，会自动重建，也不应纳入版本控制。删除项目缓存不会删除上面的 AppData 用户数据。

## 仓库清理与重新生成

本仓库只应长期保留：

- C#、Python、TypeScript 源码与锁文件。
- 测试和必要测试夹具。
- 当前角色的 canonical、独立动作源图、批准记录、标准帧和元数据。
- 已验证生产图集、验证报告和 QA 预览。
- 构建与安装脚本。

以下内容可删除并重新生成：

- `assistant\backend\.venv`、`assistant\ui\node_modules`
- 所有 `build`、开发 `dist`、`__pycache__`、`.pyc` 和 `*.tsbuildinfo`
- `assistant\backend\data`
- `vendor` 中下载的 WebView2 SDK
- `pipeline\actions\*\raw` 和 `rejected`

项目根目录的 `dist`、便携 ZIP 和安装包是面向使用者的当前发布物，虽然不会提交到 Git，但可以在本地保留；运行完整构建会重新生成它们。

## 常见问题

### 设置页显示“本机 Python”

这通常表示正在运行源码模式，且项目虚拟环境不存在或配置指向了系统解释器。创建 `assistant\backend\.venv` 并从项目构建，或使用正式发布包。发布包正常应显示“随程序自带”。

### 办公分析依赖检测失败

点击设置中的“重新检测”。源码模式重新安装 `assistant\backend\sandbox-requirements.txt`；发布模式重新执行完整构建，确保便携后端冒烟测试通过。

### 角色有绿色边缘

确保源图背景是纯 `#00ff00`、角色没有绿色半透明光晕，并重新运行 `pet_production.py all`。流水线会处理与边界连通的色键背景，但不会把角色内部合法的绿色装饰全部删除。

### 角色被裁切或在格内跳动

源图人物碰到格边时必须重做，后期放大画布不能恢复被截掉的内容。检查 `metadata.json` 的包围盒、中心和底线，并用联系表逐帧比较。

### 左右散步仍不一致

确认 `pipeline\actions\running-left` 下没有独立 `source.png`，重新执行：

```powershell
python -B .\tools\pet_production.py extract --state running-left
python -B .\tools\pet_production.py assemble
python -B .\tools\pet_production.py preview
```

验证报告中的 `pixel_exact_mirror` 应为 `true`。

### WebView2 无法打开

安装或修复 Microsoft Edge WebView2 Runtime。构建时缺少的是 SDK，`build.ps1` 会下载；运行时缺少的是系统 WebView2 Runtime，两者不是同一个组件。
