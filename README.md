# Clash Verge PureIP Scanner

面向 **Clash Verge Rev（Mihomo 内核）** 的多订阅纯净 IP 实测筛选、桌面可视化 GUI 与定时动态聚合工具。

自动读取 Clash Verge Rev 中的全部远程订阅，拉起独立临时 Mihomo 内核并发测速并实测每个节点的真实出口 IP 属性（机房 / 住宅 ISP / VPN / 公开代理 / 风险分），筛出纯净节点并生成基于 `proxy-providers` 的动态聚合配置，同时支持原地自动更新已导入的本地配置文件。

## 核心特性

- **零第三方依赖**：命令行与简约风桌面 GUI 均仅使用 Python 3 标准库（含 `tkinter`），无需 `pip install`。
- **简约风可视化 GUI**：内置 8 通道并发连线传输光点动画，节点通过/淘汰均有即时视觉动效、实时统计卡片、搜索筛选与一键管理定时任务。
- **不干扰当前代理**：使用独立的临时 `verge-mihomo` 进程与本地端口（`19097` / `17900–17907`）并发检测，不中断正在使用的网络。
- **真实出口 IP 纯净度实测**：默认内置公开检测接口（`endpoints.json`），过滤数据中心/机房、VPN、公开代理、Tor 及高风险滥用 IP，并输出完整 CSV 明细报告（`purity_report.csv`）。
- **原地更新与 Windows 定时任务**：已导入 Clash Verge Rev 的聚合配置支持扫描后原子级原地覆盖更新（不破坏正在运行的软件配置），并可注册后台无黑框定时计划任务自动刷新节点。
- **规则模式（Rule）全外网分流**：内置 `geodata-mode`、`sniffer`、AI 服务专用组（含 Gemini 桌面端与相关域名规则，默认避开香港）、国际流媒体、Telegram、地区自动测速（美/日/台/新/港/其他）、故障转移及全外网兜底规则。

## 快速开始

### 1. 环境要求
- Windows 10 / 11
- 已安装 **Clash Verge Rev**（含 `verge-mihomo.exe`）
- Python 3.8+

### 2. 启动方式（推荐 PureIP Studio）
仓库已包含默认 `endpoints.json`，克隆或下载后可直接运行：

- **PureIP Studio 桌面应用（推荐）**：双击 `run_pure_ip_studio.bat` 无黑框启动（多客户端自动检测、世界地图实时遥测、IP 缓存、同 IP 去重、AI/流媒体解锁探测、历史 Diff 对比、配置中心与 Webhook 通知告警），或运行：
  ```bash
  python -X utf8 pure_ip_studio.py
  ```
  如需打包独立 `.exe`，双击 `build_exe.bat` 即可生成 `dist\PureIP_Studio.exe`。
- **经典 Tkinter GUI**：双击 `run_pure_ip_gui.bat`，或运行 `python -X utf8 pure_ip_gui.py`。
- **命令行交互模式**：双击 `run_pure_ip_scanner.bat`，或运行：
  ```bash
  python -X utf8 pure_ip_scanner.py --interactive --install
  ```

### 3. 定时任务与常用命令行参数

| 参数 | 说明 | 默认值 |
| --- | --- | --- |
| `--mode` | `standard`（标准纯净）或 `strict`（严格家宽/ISP） | `standard` |
| `--max-risk` | 允许的最大风险分 | `0.01` |
| `--max-delay` | 测速超时（毫秒） | `5000` |
| `--workers` | 并发检测线程数（1–16） | `8` |
| `--dedup-ip` | 同出口 IP 去重上限（0 表示不去重，如 `1` 或 `2` 仅保留延迟最低的 N 条线路） | `0` |
| `--probe-unlock` | 对通过纯净度筛选的节点追加 AI（ChatGPT / Claude / Gemini）与流媒体（Netflix / YouTube）真实解锁检测，并自动生成实测解锁策略组 | 关闭 |
| `--no-cache` | 禁用出口 IP 本地 6 小时纯净度缓存，强制重新查询 | 关闭 |
| `--cache-ttl` | 出口 IP 纯净度缓存有效期（秒） | `21600` |
| `--install` | 完成后自动原地更新已导入配置（并尝试自动热重载）或注册新配置 | 关闭（`.bat` 默认开启） |
| `--silent` | 静默执行（供 Windows 定时任务后台运行） | 关闭 |
| `--install-schedule` | 创建/更新 Windows 定时任务（可配合 `--schedule-freq` / `--schedule-time` / `--schedule-interval`） | - |
| `--schedule-status` | 查看当前 Windows 定时任务状态与近期执行记录 | - |
| `--remove-schedule` | 删除已注册的 Windows 定时任务 | - |

### 4. 导入 Clash Verge Rev
- 首次运行若 Clash Verge Rev 正在运行，会自动打开资源管理器并选中 `PureIP_Aggregate.yaml`，拖入软件 **订阅（Profiles）** 页面并切换到 **规则（Rule）** 模式即可；后续再次扫描或定时任务执行时会自动原地覆盖更新，无需重复拖入。
- 若运行期间 Clash Verge Rev 已关闭，脚本会自动注册为本地订阅「纯净IP动态聚合」，下次打开软件切换启用即可。

### 5. 模块结构与全自动测试
- **核心模块（`core/`）**：已拆分 `core/settings.py`（配置与接口读写）、`core/notify.py`（Windows 桌面通知与多平台 Webhook）、`core/diff.py`（历史对比与 CSV 报告）、`core/web_assets.py`（外部 `web/` 静态前端加载与回退），打包脚本 `build_exe.bat` 已同步适配。
- **全自动测试与新功能用例自动同步（`tests/`）**：
  - 双击 `run_tests.bat` 或运行 `python -X utf8 tests/run_all_tests.py --auto-sync -v`，即可离线全自动测试全部核心功能、配置中心、Webhook、YAML 生成、Studio HTTP API 与 Token 鉴权。
  - 当代码库新增公开函数或 `/api/...` 路由时，`tests/sync_tests.py` 会自动检测并向 `tests/test_auto_generated.py` 追加基础测试用例，同时 `tests/test_feature_guard.py` 会在测试阶段守卫任何未同步测试的新增功能。

## 安全提示

`.gitignore` 已默认忽略 `PureIP_Aggregate.yaml`、`purity_report.csv`、`ip_purity_cache.json`、`studio_settings.json`、`last_run.log` 和 `schedule_history.log`。请勿将包含个人订阅链接或 Token 的配置文件提交到公开仓库。

## License

MIT
