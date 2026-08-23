# Contributing to PDF2Pic

感谢你愿意改进 PDF2Pic。

## 开发环境

- Windows 10 或 Windows 11 x64
- Python 3.12 x64
- 与 `requirements-build.txt` 一致的依赖

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m unittest discover -v
```

## 提交前检查

1. 为行为变更添加或更新自动测试。
2. 运行全部测试与禁止依赖扫描。
3. 不提交 `build/`、`dist/`、`release/`、日志、虚拟环境或个人文档。
4. 不引入 PyMuPDF、`fitz` 或 MuPDF 文件。
5. 新增运行时依赖时，说明用途、体积影响与许可证，并更新 `THIRD_PARTY_NOTICES.md`。
6. UI 变更至少人工检查 Windows 亮色、深色和 125%/150%/200% 缩放。

```powershell
py -3.12 -m unittest discover -v
py -3.12 scripts\check_forbidden_dependencies.py --source
```

## 代码与 Issue

- 一个 Pull Request 尽量只解决一个明确问题。
- 用户可见文本优先使用清楚的中文，错误信息要说明下一步。
- 不在日志、测试样本或 Issue 中提交真实敏感文档。
- 大型新功能请先创建 Feature Request，说明目标用户、工作流与维护成本。

提交贡献即表示你同意按项目的 MIT License 发布该贡献。
