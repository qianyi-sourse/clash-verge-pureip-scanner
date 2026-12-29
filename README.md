# Clash Verge PureIP Scanner

面向 **Clash Verge Rev（Mihomo 内核）** 的多订阅纯净 IP 实测筛选与动态聚合工具。

自动读取 Clash Verge Rev 中的全部远程订阅，拉起独立临时 Mihomo 内核并发测速并实测每个节点的真实出口 IP 属性（机房 / 住宅 ISP / VPN / 公开代理 / 风险分），筛出纯净节点并生成基于 `proxy-providers` 的动态聚合配置，无需再在多个机场订阅之间来回切换。

## 核心特性

- **零第三方依赖**：仅使用 Python 3 标准库，无需 `pip install`。
- **不干扰当前代理**：使用独立的临时 `verge-mihomo` 进程与本地端口（`19097` / `17900–17907`）并发检测，不中断正在使用的网络。
- **真实出口 IP 纯净度实测**：支持主/备 IP 检测接口，过滤数据中心/机房、VPN、公开代理、Tor 及高风险滥用 IP，并输出完整 CSV 明细报告（`purity_report.csv`）。
- **动态聚合免维护**：输出的 `PureIP_Aggregate.yaml` 采用 `proxy-providers` 直接同步原订阅更新，配合精确 `filter` 正则仅放行实测通过的纯净节点。
- **规则模式（Rule）全外网分流**：内置 `geodata-mode`、`sniffer`、AI 服务专用组（默认避开香港）、国际流媒体、Telegram、地区自动测速（美/日/台/新/港/其他）、故障转移及全外网兜底规则。
- **交互式重扫与便捷导入**：支持标准纯净 / 严格家宽两种模式，扫描结束后可直接选择再次扫描或退出；若 Clash Verge Rev 正在运行会自动定位生成的 YAML 方便拖入，未运行时则直接写入订阅列表并自动备份 `profiles.yaml.bak`。

## 快速开始

### 1. 环境要求
- Windows 10 / 11
- 已安装 **Clash Verge Rev**（含 `verge-mihomo.exe`）
- Python 3.8+

### 2. 配置检测接口
复制 `endpoints.example.json` 为 `endpoints.json`，填入你使用的 IP 纯净度检测接口和延迟测速 URL，例如：
- `primary_api`：支持 `ipapi.is` 格式 JSON 的接口地址
- `fallback_api`：支持 `ip-api.com` JSON 格式的备用接口地址（建议包含 `status,query,countryCode,isp,org,as,mobile,proxy,hosting` 字段）
- `delay_url`：204 连通性测速地址（如 `generate_204` 接口）

### 3. 运行筛选
直接双击 `run_pure_ip_scanner.bat`，或在终端执行：

```bash
python -X utf8 pure_ip_scanner.py --interactive --install
```

常用命令行参数：

| 参数 | 说明 | 默认值 |
| --- | --- | --- |
| `--mode` | `standard`（标准纯净）或 `strict`（严格家宽/ISP） | `standard` |
| `--max-risk` | 允许的最大风险分 | `0.01` |
| `--max-delay` | 测速超时（毫秒） | `5000` |
| `--workers` | 并发检测线程数（1–16） | `8` |
| `--clash-dir` | Clash Verge Rev 数据目录 | 自动检测 `%APPDATA%\io.github.clash-verge-rev.clash-verge-rev` |
| `--mihomo` | 手动指定 `verge-mihomo.exe` 路径 | 自动检测 |
| `--install` | 完成后自动导入或弹出定位配置文件 | 关闭（`.bat` 默认开启） |

### 4. 导入 Clash Verge Rev
- 若运行期间 Clash Verge Rev 处于打开状态，脚本会自动打开资源管理器并选中 `PureIP_Aggregate.yaml`，直接拖入软件的 **订阅（Profiles）** 页面并切换到 **规则（Rule）** 模式即可。
- 若运行期间 Clash Verge Rev 已关闭，脚本会自动注册为本地订阅「纯净IP动态聚合」，下次打开软件切换启用即可。

## 安全提示

`.gitignore` 已默认忽略 `PureIP_Aggregate.yaml`、`purity_report.csv`、`last_run.log` 和 `endpoints.json`。请勿将包含个人订阅链接或 Token 的配置文件提交到公开仓库。

## License

MIT
