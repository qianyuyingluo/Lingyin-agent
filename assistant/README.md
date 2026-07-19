# 办公助手模块

这里是绫音办公助手实际使用的 Web 界面与后端。它们已经与旧的实验工作台拆分，不再依赖旧前端、旧 npm 启动器或 Plan Mode 代码。

```text
assistant/
├─ backend/     FastAPI 办公助手、文档与 Python 工具、测试、打包配置
└─ ui/          嵌入 WebView2 的 React 聊天界面
```

开发时先构建 `ui`，再启动 `backend/server.py`。发布时由项目根目录的 `build.ps1` 统一构建 UI、冻结 Python 后端并编译桌面程序。
