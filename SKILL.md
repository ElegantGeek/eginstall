---
name: eginstall
description: "V1.1.0 · EG Install · 远程装 APK：设备已 ADB 在线之后的安装链路——本地 MD5 校验、分片 push（stderr 进度/心跳）、手机端合并 + md5sum 比对（读不到报 md5_unreadable）、pm install -r、回读 versionName、按需 am start（失败只告警、不算安装失败）/ adb forward + 探活、清理临时文件并回报。配套薄 CLI `eginstall`（status / install / clean）。只做安装与验收；不负责连接设备（走 eglink / easytier-mesh）、不改 APK（走 mmcp）、不卸载 / 清数据 / 重启，签名不一致或降级只提示、先问用户。触发词：装 APK、远程安装 APK、推送 APK 到手机、adb install、安装 APK、eginstall、远程装包。"
metadata:
  version: "1.1.0"
  category: "workflow"
  tags: "adb, android, apk, install, pm-install, forward"
  owner: "ElegantGeek"
---

# Eginstall

`C` = 分片字节数（CLI 默认 1,400,000 B，`--chunk-bytes` 可改）；APK ≤ `C` 单片直推，> `C` 拆 part-000.. 逐片 push。
`R` = 手机端临时目录 `/data/local/tmp/eginstall-<时间戳>/`，成功默认 `rm -rf R`，`--keep` 仅成功时保留并回报（失败路径同样清理）。
CLI：`eginstall`（源码仓库 `cli/eginstall`，Python3 单文件仅 stdlib，装到 PATH；PATH 无 `eginstall` → 告知用户安装）。

## 退出码（唯一权威）

0 安装成功并验收通过；1 无在线设备 / 多设备未给 `--serial`（含 `--serial` 指定设备不在线）；2 APK 不存在或本地读取失败；3 推送 / 合并 / MD5 失败（`push_failed` / `md5_mismatch` / `md5_unreadable`，重试后仍不行）；4 安装失败（pm install 非 Success）；5 验收失败（读不到 versionName / forward 建失败 / 探活失败；**`--launch` 失败不算**，只记 `launch=failed`，照常 exit 0）；6 环境缺 adb / 参数非法等环境错误。输出默认单行 `key=value`，`--json` 单行 JSON；失败带 `status=failed error=<code>`（有阶段时带 `stage=<阶段>`、`elapsed_s=<秒>`）；进度 / 心跳走 stderr（`[eginstall] …`），不混 stdout；成功也带 `elapsed_s`，传了 `--launch` 的带 `launch=started|failed`。

## 流程

1. **看设备**：`eginstall status [--serial S]`。出口：exit 0 → 设备在线，进第 2 步；exit 1 → 无在线设备或多设备缺 `--serial`，停等接入（回 eglink 链路确认接入，不擅自重连）后重来；exit 6 → 环境缺 adb，告知用户并停。
2. **确认装**：覆盖安装、换签名、版本降级先说明影响并获用户明确同意；CLI 识别 `INSTALL_FAILED_UPDATE_INCOMPATIBLE`（签名不一致）/ `INSTALL_FAILED_VERSION_DOWNGRADE`（降级）只提示，不自动卸载。出口：已获同意 → 第 3 步；用户中止 → 停。
3. **推送安装**：`eginstall install <apk> [--serial S] [--chunk-bytes N] [--package P] [--launch P/.Activity] [--forward L:R] [--probe-url U] [--keep] [--json]`。链路：校验本地 APK → 读包名（`--package` 优先，否则 `aapt dump badging`，都没有则包名未知不伪造）→ 分片 push → 手机端 `cat part-* > merged.apk` 合并 → `md5sum` 与本地 MD5 比对（读不到 → `md5_unreadable`；不一致重推并重合并一次再比，仍不一致停、不 install）→ `pm install -r`。出口：exit 0 → 第 4 步；exit 2 / 3 / 4 / 6 → 如实报错并停（exit 4 按提示回告：签名不一致 / 降级需先问用户，不自动卸载）；exit 5 → 见第 4 步验收失败。
4. **验收**：`pm install -r` 成功后 `dumpsys package <pkg>` 回读 `versionName`，读不到 → exit 5。`--launch P/.Activity`：`am start -n` 失败（常见锁屏 / 后台限制）**不算安装失败**：记 `launch=failed` 如实报，照常验收 → exit 0。`--forward L:R` 建 `adb forward tcp:L tcp:R`（失败 exit 5）；`--probe-url U` 发 HTTP GET，任意 HTTP 响应（含 401/403）都算在线，连接失败 / 超时 exit 5；未给 `--forward` 只给 `--probe-url` 可直接探 URL；只给 `--forward` 不探活，结束照样移除。forward 无论成败都 `--remove`。出口：验收通过 → 第 5 步；验收失败 → 清理临时目录与 forward，exit 5 回告。
5. **清理·回报**：成功时未 `--keep` 即 `rm -rf R`；`--keep` 仅成功时保留 R；失败路径同样清理临时目录与 forward，不在手机端留残留。残留 forward 由 `clean` 或本次结束时移除。回报 `serial / package / version_name / md5 / chunks / cleaned`；`--keep` 回报 `R`。`eginstall clean [--serial S]`：清手机端 `eginstall-*` 临时目录 + 按 serial 清残留 forward；exit 0 → 已清理并回报；exit 1 / 6 → 如实报停。出口：已清理并回报，流程结束。

## 实测要点与坑

- **分片规模**：中继实测 13.9MB 整包 123.8s 后 EOF；3.6MB×4 片 100s 超时且设备 offline；1.4MB×10 片秒级。`C` 默认 1,400,000 B 为中继安全值；大片先超时再缩片（CLI 自动减半整体重试一次）。
- **校验**：`md5sum` 一致才 `pm install -r`；`dumpsys package` 取 `versionName`（可参考 `lastUpdateTime`）；`am start` 失败只记 `launch=failed`（锁屏也会失败），不算安装失败；`adb forward tcp:28765 tcp:18765` 后 HTTP 401 即业务在线。
- **边界**：设备接入 / 组网归 eglink / easytier-mesh，不在本 skill 做；参数一律占位，不写死 IP / 端口 / serial；shell 以 uid=2000 运行，无需 root。
- **进度 / 心跳**：分片推与等待都在 stderr 打 `[eginstall] push chunk i/n …` / `… waiting Ns` / `… ok Xs`；stdout 长时间没更新 ≠ 卡死，看 stderr 心跳。
- **md5 读取**：shell 偶发 rc=255 / 超时 → `md5sum` 重试 3 次；仍读不到报 `md5_unreadable`，别当校验不符。
- **重试**：单片 push 超时 / EOF / nonzero 重试该片 1 次；仍失败缩片整体重试一次；再失败 exit 3。MD5 不一致重推并重合并一次再比，仍不一致 exit 3 且绝不 install。

## 红线

- 只做已在线设备的安装与验收：不连设备、不组网、不改 APK、不卸载 / 清数据 / 重启；这些归对应 skill 或先征得用户明确同意。
- 失败不许报成成功：包名未知不伪造，versionName 读不到按验收失败报；不自动卸载旧版、不清应用数据、不 reboot。
- `--keep` 仅成功时保留 `R`；失败路径同样清理临时目录与 forward，不在手机端留残留。
