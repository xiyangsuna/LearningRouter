# 参与贡献

## 本地运行（零依赖）

```bash
git clone https://github.com/xiyangsuna/LearningRouter.git
cd LearningRouter
python3 -m learn_signal_hub.cli doctor   # 自检
python3 -m learn_signal_hub.cli demo     # 离线演示，不联网
```

要求 Python 3.10+，只用标准库；新增功能请保持零第三方依赖（可选依赖放 `pyproject.toml` 的 extras）。

## 跑测试

```bash
for f in tests/test_*.py; do python3 "$f"; done   # 无 pytest 也能跑
python3 -m pytest -q                               # 有 pytest 时
```

改代码请同步加/改测试，并更新 README 与 `docs/` 中受影响的说明；
改公网页面模板时改 `learn_signal_hub/web/public.html`，再运行
`python3 -m learn_signal_hub.cli build-site --sample` 同步 `docs/index.html`
（注意不要把样例 data.json 提交覆盖真实数据，提交前检查 `git diff docs/`）。

## 约定

- 个人数据（`data/`、`config.json`、`.env`）不进仓库；密钥只走环境变量，见 `.env.example`。
- 单个信息源失败必须降级，不能拖垮整次采集；报错要人话化（说清哪错了、下一步怎么办）。
- 采集遵守来源条款：优先官方 API / RSS，低频，不做违规爬取，不搬运原视频/全文。
- 提交信息简洁说明改了什么；一个 PR 只做一件事。
