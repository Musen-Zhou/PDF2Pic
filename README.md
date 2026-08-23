# PDF2Pic

PDF2Pic 是面向 Windows 办公批处理场景的离线开源工具，提供两个相互独立的功能页面：

- 文档转图片：批量把 PDF、Word、PowerPoint 逐页输出为 PNG 或 JPEG。
- PPTX 媒体提取：提取演示文稿中的原始图片、音频、视频，并生成页码与重复素材清单。

所有文档均在本机处理。Windows x64 免安装版不要求目标电脑安装 Python。

> 当前版本：`v0.1.0`。项目仓库：https://github.com/Musen-Zhou/PDF2Pic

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
- 支持从 Windows 资源管理器拖拽文件或文件夹。
- 默认使用接近原版 Windows 控件的浅色界面，并提供高 DPI 可滚动布局。

## 快速开始

免安装版：

1. 从 GitHub Releases 下载 `PDF2Pic-v0.1.0-windows-x64.zip`。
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

也可以分别运行：

```powershell
py -3.12 -m unittest discover -v
py -3.12 scripts\check_forbidden_dependencies.py --source
dist\PDF2Pic\PDF2Pic.exe --version
dist\PDF2Pic\PDF2Pic.exe --self-test
```

## 隐私

- 不上传文件，不读取或记录文档正文。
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
- Word/PPT 转换失败：在“高级设置”查看 Office/LibreOffice 检测状态，并先确认源文件可被对应软件正常打开。
- 输出尺寸异常：检查是否选择了 DPI、指定宽度或指定高度，预设发生手动修改后会切换为“自定义”。
- 拖拽无反应：不要以不同权限级别运行资源管理器和 PDF2Pic；Windows 会阻止跨权限级别拖拽。

## 开源与参与

本项目采用 [MIT License](LICENSE)。第三方组件及其许可证见
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

提交代码前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)，安全问题请按
[SECURITY.md](SECURITY.md) 中的方式报告。工程计划见 [ROADMAP.md](ROADMAP.md)。
