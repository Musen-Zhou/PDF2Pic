# PDF2Pic

PDF2Pic 是面向 Windows 办公批处理场景的离线开源工具，提供两个相互独立的功能页面：

- 文档转图片：批量把 PDF、Word、PowerPoint 逐页输出为 PNG 或 JPEG。
- PPTX 媒体提取：提取演示文稿中的原始图片、音频、视频，并生成页码与重复素材清单。

所有文档均在本机处理。Windows x64 免安装版不要求目标电脑安装 Python。

**[下载 v0.2.0 · Windows x64 免安装版](https://github.com/Musen-Zhou/PDF2Pic/releases/download/v0.2.0/PDF2Pic-v0.2.0-windows-x64.zip)** · [更新说明](docs/releases/v0.2.0.md) · [简明使用说明](docs/简明使用说明.md) · [改版评审](docs/改版评审.md)

## v0.2.0 新增功能

| 使用场景 | 操作 |
| --- | --- |
| 多份同名稿件集中交付 | 按 `Ctrl+P` 打开[输出计划](docs/输出计划.png)，核对目录、命名示例、数量和估算体积。确认无误后按计划开始。 |
| 固定规格重复出图 | 在“我的方案”保存尺寸、格式、质量、命名和分块设置。应用时保留当前页码、输出位置与冲突策略。 |
| 大批任务中断 | 开始前勾选“保留断点”。重新打开后从“续跑记录”载入队列，文档可复用完整页面，媒体按文件继续。 |
| 在幻灯片里找原图 | 勾选“同时生成缩略图索引”，可在[离线素材索引](docs/素材索引.png)按文件名、页码、类型和重复组筛选。 |
| 输出长海报或大幅图纸 | 选择 PNG，勾选“超大 PNG 分块渲染”。每页由独立进程分段渲染，最终生成一张完整 PNG。 |

## 主要功能

- PDF 使用 PDFium 逐页渲染，不依赖 PyMuPDF/MuPDF。
- 支持按 DPI、指定宽度或指定高度等比输出。
- 支持全部、奇数、偶数及 `1-5,8,10-12` 自定义页码范围。
- 内置网页图片、4K 图片、普通印刷、高清印刷预设。
- 支持创建新目录、跳过已有结果、覆盖已有结果三种冲突策略。
- 设置保存在 `%APPDATA%\PDF2Pic\settings.json`，日志保存在 `logs` 子目录。
- 每个文件独立显示状态；单文件失败不阻塞后续任务。
- 自动清理输出目录中的 Windows 非法尾字符、保留名和过长名称，并处理清理后的重名冲突。
- PPTX 素材按图片、音频、视频和其他类型分类。
- 媒体清单包含幻灯片页码、SHA-256、重复组及图片尺寸，CSV 可直接用 Excel 打开。
- 支持从资源管理器拖入文件或文件夹，按需勾选“包含子文件夹”。扫描、预检和转换都在后台运行。
- 选中 PDF 即可按当前页码设置预览，查看原文页码、预计输出像素尺寸和总张数。
- 浅色双栏界面，左侧管理文件队列，右侧独立滚动设置，开始按钮固定在底部。

![文档转图片界面](docs/界面预览.png)

## 快速开始

免安装版：

1. 从 [GitHub Releases](https://github.com/Musen-Zhou/PDF2Pic/releases/latest) 下载文件名以 `windows-x64.zip` 结尾的压缩包。
2. 完整解压 ZIP，不要只从压缩包预览窗口运行。
3. 双击 `PDF2Pic.exe`。
4. 把文件拖到对应功能页，确认输出设置后开始处理。

源码运行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## 支持格式与依赖

| 功能 | 输入 | 目标电脑要求 |
|---|---|---|
| PDF 转图片 | `.pdf` | 无 Office 依赖 |
| Word 转图片 | `.doc`、`.docx` | Microsoft Word 或另行安装的 LibreOffice |
| PowerPoint 转图片 | `.ppt`、`.pptx` | Microsoft PowerPoint 或另行安装的 LibreOffice |
| PPTX 媒体提取 | `.pptx` | 无 Office 依赖 |

`自动选择`会优先使用 Microsoft Office，其次查找本机 LibreOffice。首版不会把 LibreOffice 打进发布包。

## 输出规则

- 未勾选自定义目录时，文档图片输出到源文件旁的同名目录。
- 未勾选自定义目录时，PPTX 素材输出到源文件旁的 `文件名_原始媒体` 目录。
- “覆盖已有结果”会先在同一磁盘的临时目录完整生成结果，再替换同一来源且清单未变的目录。请为新旧两份结果预留空间。
- 旧版结果缺少清单摘要、同名目录属于其他文件、文件新增或被修改时会另建目录。输出目录内的 `.pdf2pic-source` 记录来源绝对路径及清单摘要，分享图片时可只发送图片文件。
- 图片文件名可选 `报告_page_0008`、`报告_0008`、`0008_报告`、`0008`，序号对应原文页码。按 DPI 渲染时写入相应打印分辨率。
- 普通模式单页上限为 1.2 亿像素，单边上限 65,500 像素。手动开启 PNG 分块后，单页最多 6 亿像素，单边最多 120,000 像素。请确认接收方的看图软件能打开这么大的图片。
- 查看计划时不会创建输出目录或启动 Office。PDF 体积是估算值，Office 的页数和体积待转换后确定。素材体积不包含 CSV 和索引。
- 媒体清单为 UTF-8 BOM CSV，字段固定，可直接用 Excel 打开。
- 加密 PDF 暂不支持输入密码；该文件会明确报错，队列中的其他文件继续处理。

## 构建与测试

项目统一使用 Windows x64 Python 3.12 构建：

```powershell
.\build.ps1
```

脚本会安装构建依赖、运行测试、扫描禁止依赖、构建 PyInstaller `onedir` 目录并再次扫描。输出位置：

```text
dist\PDF2Pic\PDF2Pic.exe
```

本地试用版可用 `.\build.ps1 -Preview` 单独构建到 `dist\preview\PDF2Pic`，保留原发布目录。若已安装 3.12 x64 虚拟环境，可加 `-PythonExecutable .\.venv\Scripts\python.exe`。

也可以分别运行：

```powershell
py -3.12 -m unittest discover -v
py -3.12 scripts\check_forbidden_dependencies.py --source
dist\PDF2Pic\PDF2Pic.exe --version
dist\PDF2Pic\PDF2Pic.exe --self-test
```

## 隐私

- 文档在本地处理。日志不保存正文。配置文件可包含上次使用的输出目录，`profiles.json` 中的图片方案不含目录和覆盖策略。
- “保留断点”默认关闭。勾选后，未完成文件的路径和设置保存在 `%APPDATA%\PDF2Pic\recovery-*.json`。输出位置下的 `.pdf2pic-resume-*` 目录中含页面图像，可通过“续跑记录”清理。
- 可选的 `素材索引.html` 内嵌缩略图，分享时请检查其内容。
- 日志只记录文件路径、任务阶段、输出位置和异常信息。
- 软件没有账户、遥测、云同步或自动更新。

如果文件名或路径本身包含敏感信息，提交 Issue 前请先从日志中移除。

## 已知限制

- Word/PPT 的实际版式转换由 Microsoft Office 或 LibreOffice 完成，结果可能因软件版本、字体和打印设置不同而变化。
- Office 自动化要求桌面用户已登录，Office 已正确安装并激活。
- LibreOffice 对复杂版式的还原可能与 Microsoft Office 不一致。
- 正在执行的 Office 导出无法安全强制中止；取消会在当前 Office 文件结束后停止。
- 未签名的早期版本可能触发 Windows SmartScreen 提示。
- 首版不包含 OCR、PDF 编辑、合并拆分、安装程序和自动更新。

## 故障排查

- 程序打不开：确认 ZIP 已完整解压，再运行 `PDF2Pic.exe --self-test`。
- Word/PPT 转换失败：在“Office 高级设置”查看 Office/LibreOffice 检测状态，并先确认源文件可被对应软件正常打开。
- 输出尺寸异常：检查是否选择了 DPI、指定宽度或指定高度，预设发生手动修改后会切换为“自定义”。
- 拖拽无反应：不要以不同权限级别运行资源管理器和 PDF2Pic；Windows 会阻止跨权限级别拖拽。

## 开源与参与

本项目采用 [MIT License](LICENSE)。第三方组件及其许可证见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

提交代码前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题请按
[SECURITY.md](SECURITY.md) 中的方式报告。工程计划见 [ROADMAP.md](ROADMAP.md)。
