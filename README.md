# eginstall
> EG Install · 远程装 APK：设备已 ADB 在线之后的分片推送、MD5 校验、pm install -r、versionName 回读与探活清理 skill + CLI

## 功能
- 设备已 ADB 在线后的装包链路：本地 MD5 → 分片 push（默认 1,400,000 B）→ 手机端合并 + md5sum 比对 → pm install -r → 回读 versionName → 清理临时目录
- 进度 / 心跳走 stderr（`[eginstall] push chunk i/n …`、`… waiting Ns`、`… ok Xs`），stdout 保持单行 key=value/JSON；失败 payload 带 `elapsed_s`
- MD5 读取重试 3 次，读不到报 `md5_unreadable`（区别于 `md5_mismatch`）
- 按需验收：--launch 用 am start 启动一次（失败只记 `launch=failed`，不算安装失败）；--forward L:R + --probe-url 做 HTTP 探活（含 401 算在线）并移除 forward
- 失败分层：推送重试与缩片、MD5 不一致重推重合并后仍不一致绝不安装、签名不一致/降级只提示先问用户不自动卸载
- 配套薄 CLI `eginstall`：status / install / clean，Python 3 单文件仅 stdlib，退出码 0–6；不依赖 root，不写死 serial / IP / 端口

## 技术栈 / 目录
- 技术栈：Python 3（仅标准库）、Markdown / Agent Skills
- 关键目录：SKILL.md、cli/、tests/

## 构建与运行
```bash
# 安装依赖
install -m 755 cli/eginstall ~/.local/bin/eginstall；把 SKILL.md 放到用户 skill 根 .user_skills/eginstall/SKILL.md

# 构建
无构建步骤（Python 3 单文件脚本 + Markdown 单文件 skill）

# 运行
eginstall status [--serial S] [--json]；eginstall install <apk> [--serial S] [--chunk-bytes N] [--package P] [--launch P/.Activity] [--forward L:R] [--probe-url U] [--keep] [--json]；eginstall clean [--serial S] [--json]

# 测试 / 校验
python3 -m py_compile cli/eginstall && python3 -m unittest discover -s tests -v；egs-lint SKILL.md（EGS 4.1.3 硬项 H1–H7 全 PASS）
```

## 使用
在对话中让 Agent 给已 ADB 在线的手机装 APK（如“把这个 APK 装到手机上并启动”“装完探一下 MCP 端口”）：先 eglink 的 E→D 连上设备，再由 Agent 按 eginstall skill 流程调用 eginstall install；也可直接运行 eginstall status / install / clean。设备不在线先回 eglink（E→D）；改 APK 走 mmcp。

## 版本与发布
- 当前版本：1.1.0
- 产物 / 下载：GitHub Releases：https://github.com/ElegantGeek/eginstall/releases
