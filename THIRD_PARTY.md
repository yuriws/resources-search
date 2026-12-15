# 上游组件

便携包额外包含 Python 3.12.10 Windows embeddable（PSF License，含其第三方声明）和 Node.js 24.21.0（MIT 及所附第三方声明）。Python 原始 LICENSE 保存在 runtime/python，Node 完整 LICENSE 保存在 runtime/node。npm 包保留各自的 LICENSE/NOTICE；Go 模块版本和对应许可证集中在 licenses/。项目自身源码使用 MIT，第三方组件分别按其许可分发。

自编写本项目前后端，未复制 PanSou 前端。

| 组件 | 固定版本 | 许可证 | 来源 |
| --- | --- | --- | --- |
| OpenSERP | 0.8.22 Windows amd64 | MIT | https://github.com/karust/openserp |
| PanSou 后端 | 221665fb2c9279f22af4684ea2d8c0c331eac1cc | MIT | https://github.com/fish2018/pansou |
| OpenCLI | 2.1.0 | Apache-2.0 | https://github.com/jackwener/opencli |
| Go 构建工具链 | 1.25.0 | BSD-3-Clause | https://go.dev |

PanSou 本地构建修改 main.go：监听地址从 `":" + port` 改为 `"127.0.0.1:" + port`，限定本机访问。修改由 setup_tools.py 执行，其余源码来自固定提交。上游许可证随 runtime 与 node_modules 保留；分发这些组件时须一并保留许可证与声明。依赖各自许可证以安装内容为准。

OpenSERP 下载 SHA256：`d2c3bb48e5df2b71c557061a60d626f77ab7ae9c8e8d40a514927219ec9e0c76`。Go 归档按官方清单校验 SHA256。
