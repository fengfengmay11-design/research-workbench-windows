# Windows 多 Agent 研究工作台

在同一项目内整理资料、切换 Agent 接力对话、派发研究任务，并在人工验收后保存版本化报告。Windows 版采用原生 Tk 窗口与 SQLite，复用原工作台的项目快照、会话历史、任务状态机和 SHA-256 成果校验。

## 启动

1. 在本仓库的 Releases 下载 `ResearchWorkbench-Windows-x64.zip`。
2. 将整个压缩包解压到本机文件夹，双击 `ResearchWorkbench.exe`。请保留旁边的 `_internal` 文件夹。便携包已包含 Python 和 Tk，无需管理员安装。发行包未做 Authenticode 签名。
3. 点「新建项目」填写名称和目标。在「Agent 与技能」检测本机客户端，回到「项目对话」选择 Agent，输入问题，按 Ctrl+Enter 发送。

源码方式需要 Windows x64 上带 Tcl/Tk 的 Python 3.11 或更高版本。先在源码目录运行 `py -3 -m pip install -r requirements.txt` 安装文档渲染依赖，再双击 `start.cmd`，或运行 `py -3 -X utf8 workbench.py`。

## 接入

- **Codex CLI**。先安装官方 CLI 并用自己的 ChatGPT 账号完成 `codex login`。使用支持 `exec --ephemeral --ignore-user-config` 的版本。工作台查找 PATH 中的 codex.exe 和 npm 全局安装包内的原生程序。调用固定为只读、临时会话，消息走标准输入。登录与模型可用性由本机客户端决定。
- **CodeBuddy CLI**。安装并登录腾讯官方 CLI 后点击检测，支持原生程序和 npm 的 Node 入口。此通道调用官方单次文字模式，禁用工具与会话持久化。需要 CLI 支持 `--no-session-persistence`。账户权益以客户端为准。[腾讯安装说明](https://www.codebuddy.cn/docs/cli/installation)
- **Ollama**。先在 Windows 安装并启动 Ollama，并自行下载所需本地模型。点击检测后，每个已安装的本地模型都可以单独选择。工作台只访问 127.0.0.1:11434。发送前会检查模型是否为本地模型。文字通道支持 UTF-8 资料；二进制文件需换用具备读文件能力的客户端。
- **其他本机 Agent**。选择可信的 .exe 接入，启动参数写为 JSON 字符串数组。程序在本轮任务目录内运行，以 UTF-8 标准输入接收完整请求，以 UTF-8 标准输出返回最终正文，以退出码 0 表示成功。程序使用当前 Windows 用户权限和其自身的账户、网络与计费设置。

## 项目与报告

- 在「项目资料」导入文件和网址摘录，或记录已确认要求。同一项目的资料默认共享给每一轮执行。小型 UTF-8 文字资料直接随请求提供，文件副本按 SHA-256 核对。切换 Agent 后会保留本段对话的历史。
- 对话中可以直接要求生成 Word、PDF、Markdown 或纯文本，同一轮以同一份正文生成各格式。点「另存附件」即可选择本段对话的文件。
- 在对话页可将最近一条完整回复导出为 Markdown 或文本。文件任务入口「研究任务」可以建立 Markdown 报告任务、派发、打开返回的正文、填写验收依据或退回。通过验收后，报告保存在项目目录的 reports 文件夹。
- 在「Agent 与技能」可导入含 SKILL.md 的目录。导入的技能供后续任务共享。
- 数据默认位于 %LOCALAPPDATA%\ResearchWorkbench。可以通过 `--root` 指定独立本机数据目录。相同目录只允许一个工作台实例打开。完整备份可在关闭工作台后复制整个数据目录，并恢复到原绝对路径。
- 停止或退出窗口会结束本轮工作进程。异常退出后，正在运行的执行显示「待核对」，可在任务页记录已停止的依据。工作台不会自动重发。

## 当前范围

Windows 版支持文字对话和 Markdown 报告。Mac 版依赖辅助功能或原生客户端的豆包、千问、Mac 版 WorkBuddy ACP 工具调度和原生会话同步尚未移植。Windows 版没有账户额度探测与恢复、关闭窗口后的后台调度或 Mac 备份迁移。单次回复上限 256 KiB，资料与上下文上限 200000 字节。

## 验收

`python scripts/test_session.py python -m unittest discover -v -s tests` 在独立临时数据根中运行。GitHub Actions 在 Windows Server 2022 x64 创建实际 Tk 窗口，测试进程取消、跨 Agent 上下文、报告验收与重启，并启动打包后的 exe。测试使用的命令行夹具不需要模型账号。

