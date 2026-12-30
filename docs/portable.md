# 资源查找器 Windows 便携版

适用 Windows 10/11 x64，电脑已安装 Microsoft Edge 或 Google Chrome。内置 Python、Node、OpenSERP、PanSou 和 OpenCLI，无需自行安装这些运行环境，也不需要运行 setup.cmd。

1. 下载 `resources-search-0.3.0-windows-x64.zip`，完整解压到有写入权限的文件夹。
2. 双击 `start.cmd`。请勿在压缩包预览窗口内直接运行。
3. 浏览器自动打开 http://127.0.0.1:17860/ 。若未打开，手动访问这个地址。
4. 保留启动窗口；结束时在窗口按 Ctrl+C，或关闭启动窗口。只关闭网页不会退出程序。

支持中文和带空格的路径。解压目录需要可写，配置、日志、缓存和历史任务保存在该目录内。电脑换代理后可在页面“查看工具状态 → Telegram / 漫画数据源”检测本机代理并保存；发布包不含发布者的代理配置、登录信息和搜索记录。

## 浏览器与可选扩展

普通网页、网盘聚合、公开 Telegram 和漫画目录查询可以直接使用。外部站点仍取决于网络、代理、搜索引擎限制和上游可用性。没有找到结果时，可以打开返回的手动搜索入口继续查找。

需要贴吧等渠道的浏览器直查增强时，在自己的 Edge/Chrome 安装并启用 OpenCLI 对应的浏览器桥接扩展，按其说明连接并保持浏览器打开；需要登录的平台由你自行登录。Tampermonkey 是小说下载脚本的管理器，与 OpenCLI 扩展不同。扩展和浏览器账号不包含在 ZIP 中。未连接扩展时仍可使用网页发现和手动入口。

程序自动查找 Edge/Chrome。特殊安装位置可参考 `config.example.json` 新建 `config.json`，设置实际存在的 `browser_path`。无需复制示例里的所有字段。

## 常见问题

- 提示已经运行：使用当前启动窗口和网页，不必重复双击。
- 提示端口被占用：先关闭旧版资源查找器。主页面端口可从终端运行 `start.cmd --port 17861` 更换；OpenSERP/PanSou 默认仍使用 17000/18888。
- 无法启动：完整重新解压，确认目录可写，查看启动窗口错误；不要把新包覆盖进正在运行的目录。
- 升级或换目录：退出旧版后解压新包，需要保留历史时复制旧目录的 `data/` 和自己的 `config.json`。不要复制旧运行环境覆盖新包。
- 分享给别人：直接分享原始发布 ZIP。运行过的目录可能含自己的历史、代理账号和日志，不宜原样重新压缩发送。

## 从源码构建（开发者）

源码压缩包不含运行环境。准备 Windows x64、Python 3.12+、Node.js 与 npm；在源码目录执行：

```powershell
python setup_tools.py
npm ci --ignore-scripts --no-audit --no-fund
python -m unittest discover -s tests
node --test tests/manga_ui.test.js tests/result_ui.test.js
python scripts/build_portable.py
```

首次准备会下载固定的 OpenSERP、Go 和 PanSou 源码并编译。打包器通过 `scripts/runtime-lock.json` 固定 Python 和 SHA256，Node 固定版本和官方校验值，npm 锁文件固定 OpenCLI 依赖。构建需要网络；普通便携版启动无需下载运行环境。构建产物在 `dist/`，包含便携 ZIP、源码 ZIP 和 `SHA256SUMS.txt`。Go 依赖许可证提取需要 `runtime/go125/go/bin/go.exe`，由 setup_tools.py 准备。

ZIP 内 `BUILD-MANIFEST.json` 记录组件版本和文件 SHA256；`licenses/`、各组件目录和 npm 包内保留第三方许可。PanSou 的本地修改仅将监听地址限制为 127.0.0.1，具体见 setup_tools.py 和 THIRD_PARTY.md。

仓库 Actions 中的 Windows portable release 可手动构建。默认仅生成供下载的构建产物；选中 publish 才会在全部测试和整包检查通过后发布当前版本。已公开的版本不会被覆盖，下次发布需提升 scripts/build_portable.py 中的 VERSION，并更新工作流的验证文件名和发行说明。

## 搜索模式与单独重搜

搜索栏可以选择快速（30 秒）、标准（默认 90 秒）、深度（240 秒），均为本轮预算，不要求等满。网盘和聚合会并行补搜网页，PanSou 最多使用 90% 的任务时间，最多读取 5 / 15 / 40 次；查询超时在剩余时间允许时最多重试两次。先到的结果立即合并，停止时保留已收集的链接。

展开任一路线，查阅网页补搜、服务配置及有返回的来源。PanSou 没有逐源完成标志；本轮结束不表示全网都搜完了。各渠道计数可以重叠，总数按网址去重。任务结束后选择模式，再点「仅重搜」可保留历史结果并更新该路线。其他路线的失败状态仍会影响任务汇总。
