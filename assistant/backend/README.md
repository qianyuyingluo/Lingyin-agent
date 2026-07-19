# 绫音办公助手后端

后端只包含桌面办公助手实际使用的五组接口：健康检查、模型配置、聊天记录、文件和办公任务。旧通用聊天、Plan Mode、实验分析 Skill 与旧提示词版本链均不在此运行结构中。

```text
backend/
├─ app/
│  ├─ adapters/       OpenAI 兼容模型适配
│  ├─ api/            health、models、chats、files、runs
│  ├─ core/           配置、数据库入口、统一错误
│  ├─ db/             办公助手持久化模型与兼容迁移
│  ├─ parsers/        Word、Excel、PowerPoint、PDF、文本解析
│  ├─ services/       Office Agent、文档工具、Python 沙箱与运行状态
│  └─ application.py  FastAPI 应用组装
├─ data/              仅供源码开发使用的本地数据，不进入发布包
├─ packaging/         PyInstaller 配置
├─ tests/             后端单元与集成测试、便携后端冒烟测试
├─ server.py          开发与冻结后端的统一入口
└─ build.ps1          生成 dist/LingyinAgentBackend
```

常用检查：

```powershell
cd "C:\Users\a1721\Desktop\绫音\assistant\backend"
.\.venv\Scripts\python.exe -m compileall -q app server.py tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

开发启动：

```powershell
.\.venv\Scripts\python.exe .\server.py --host 127.0.0.1 --port 8765
```
