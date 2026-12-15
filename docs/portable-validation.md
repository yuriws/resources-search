# v0.2.0 便携包验证（2026-12-15）

验证系统：Windows x64。本次交付包含当前小说、学习资料、漫画多渠道查找功能及此前的结果质量优化。

- Python 全量测试：186 项通过。
- Node 前端测试：11 项通过；两份前端 JavaScript 语法检查通过。
- 便携包独立审查通过；旧 OpenCLI 桥接会降级提示手动更新，避免 CLI 自动替换电脑上已有的旧桥接进程。
- 实际 ZIP 解压到含中文、空格的临时路径；校验 BUILD-MANIFEST 中全部文件的 SHA256。
- 测试进程 PATH 仅保留 Windows 目录，移除系统 Python/Node 的入口，并清除 PYTHONHOME/PYTHONPATH。
- 内置 Python 3.12.10 可加载主程序及 SSL、SQLite、ctypes；内置 Node 24.21.0 和 OpenCLI 命令可运行。
- start.cmd 在该环境可调用；独立启动随包 OpenSERP、PanSou，健康接口返回正常。
- 启动随包主程序后 HTTP 和任务接口正常；隔离网络 worker 可通过内置解释器执行本机 JSON 请求。
- 重复启动保留原进程；强制结束启动器后，所属主程序端口释放。测试使用新建的 Windows Job 管理子进程。
- 包内没有 config.json、data/、OpenCLI 状态、搜索历史、浏览器账号、开发缓存和日志。

整包检查命令：

```powershell
python scripts/smoke_portable.py dist/resources-search-0.2.0-windows-x64.zip
```

整包检查在备用端口分别启动组件，主程序使用 --no-services；未以此声称验证默认端口下服务自动启动或外部站点的真实搜索成功率。本机原有服务与任务不受该检查清理。网络、代理、验证码、站点登录和上游限流仍可能影响查询；可选浏览器扩展由使用者自行安装。

测试曾发现并修复内置 Python `_pth` 解析正斜杠父路径的差异；打包配置使用 Windows 原生反斜杠，并通过真实内置解释器导入主程序复测。
