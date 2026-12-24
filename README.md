# FTC 38361 Scouting & Live Leaderboard (BIOBUZZ 2026–2027)

基于 **FTCScout REST API** 的 FTC 实时赛事侦察台与多维实力榜单，默认追踪 `CNCHQ2`（长沙 #2）与 `CNSHQ4`（上海 #4），支持网页端动态添加任意 FTC 赛事、切换己方队伍与搜索全球队伍。开箱即可在本地 `localhost` 一键运行。

## 核心功能

- **零写死实时数据**：从 `api.ftcscout.org` 自动同步赛事名单、赛程比分、奖项与全赛季 OPR（赛中 60 秒轮询，带全局限流与 429 自动退避）。
- **单场作战卡 & 赛程比分**：点击任意场次弹出作战卡（含双方车图、弱点提示、胜率预测与自动分工参考），赛程公布后自动按真实上场名单过滤退赛队伍。
- **队伍档案 & 关系树**：点击任意队伍打开抽屉页，查看同盟队友、交锋对手与同站队伍交互式 SVG 关系树（支持跳转与路径回退）。
- **多维度能力画像与矩阵**：整合 FTCScout 赛事 OPR、逐场计分（DPR 防守、离墙/停车率、循环效率估算）、评审奖项与团队人工侦察笔记。
- **多队对比（最多 4 队）**：6 维能力雷达图 + 7 维能力画像对比 + 历史同场记录 + 分享链接。
- **选盟助手 & 移动端 Pit 巡检**：按与己队互补度自动排序，支持一键标记 `首选 / 备选 / 避雷 / 已选走`、硬件特征点选与手机拍照压缩上传。
- **比赛回放 / 斗鱼直达**：每支队伍参加过的每一站都支持一键跳转斗鱼 FTC 官方频道（8250935）、斗鱼/B站录像搜索，也支持绑定自定义回放链接（全队共享）或挂载本地 `data/replays/` 录像。
- **一键导出 Word 手册**：实时生成简洁版「作战清单」与完整版「榜单报告」（`.docx`）。
- **响应式界面**：统一间距设计令牌、浅/深色双主题，完整适配桌面、平板与手机屏幕。

## 本地一键运行（`localhost`）

环境要求：**Python 3.10+**（无 Node/数据库依赖）。

### Windows（推荐）

直接双击 `start_server.cmd`（首次运行会自动创建 `.venv`、安装依赖并打开浏览器访问 `http://localhost:8361`）。

如需换端口（例如 `8362`）：

```cmd
start_server.cmd 8362
```

### macOS / Linux

```bash
chmod +x start_local.sh
./start_local.sh
```

### 手动命令行启动

```bash
pip install -r requirements.txt
python server.py --open
```

### 常用启动参数

| 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--host` | `127.0.0.1` | 监听地址；仅本机访问用 `127.0.0.1`，想让同一 Wi-Fi 下手机/平板访问改为 `--host 0.0.0.0` |
| `--port` | `8361` | HTTP 监听端口（端口冲突时可改为 `--port 8362`） |
| `--ssl-port` | `8443` | 可选 HTTPS 端口；仅在 `certs/` 存在 `.pem`/`.crt` 与 `.key` 时启用，设 `0` 可关闭 |
| `--open` | 关闭 | 启动后自动用默认浏览器打开 `http://localhost:<port>` |

## 切换为你自己的队伍与赛事

1. **直接在网页操作**：
   - 点击顶部 **`＋ 添加赛事`** 搜索并添加任意 FTCScout 赛事代码；
   - 点击任意队伍，在右上角点 **`设为己队`** 即可切换为你的队号。
2. **或编辑 `config.json`**：

```json
{
  "season": 2026,
  "events": ["CNCHQ2", "CNSHQ4"],
  "myTeam": 38361
}
```

- 可选字段 `"scoutToken": "your-secret"`：部署到公网时开启，写入侦察笔记 / Pit 巡检 / 选盟标记 / 上传照片 / 绑定回放链接需要输入口令。
- 可选字段 `"eventReplays"`：各赛站自定义回放链接（也可直接在网页端添加）。
- 可选本地录像：将比赛录像按 `<赛事代码>_Q<场次>.mp4`（如 `CNCHQ2_Q1.mp4`）放入 `data/replays/`，服务会自动识别并提供分段播放。

## 可选：接入 FIRST 官方 API v2.0（晋级积分与国赛名单监控）

默认仅依赖免密钥的 FTCScout API 即可完整运行。如需开启官方 **`晋级与国赛`** 视图（精确官方晋级积分、已晋级顺延、`CNCMP` 国赛名单实时监测）：

1. 前往 [FTC Events API 注册页](https://ftc-events.firstinspires.org/services/API/register) 免费申请 `Username` 与 `Authorization Key`；
2. 复制 `.env.example` 为 `.env`，填入你的凭据（`.env` 已被 `.gitignore` 忽略，**切勿提交到公开仓库**）：

```dotenv
FTC_API_USER=your_username
FTC_API_KEY=your_authorization_key
FTC_CHAMP_CODE=CNCMP
```

3. 重启服务后，控制台会显示 `FIRST API: enabled`，页面将自动启用双源模式并在 **「晋级与国赛」** 标签页实时同步官方数据。

## 可选：录像自动转存到外接硬盘（只复制不删除）

下载或录制的比赛回放仍优先保存在 `data/replays/`。如需在外接硬盘插入时自动增量备份过去（不改动 `data/replays/` 原件，拔盘自动跳过、写入 `.part` 校验后再重命名防断连损坏）：

1. 在本地 `.env` 中添加（留空或未配置则不启用）：

```dotenv
FTC_REPLAY_BACKUP_DIR=E:\ftc-replays
```

2. 重启 `server.py` 后，后台每 60 秒自动检查硬盘是否插入并增量复制新录像；也可手动执行：

```bash
python archive_replays.py
```

或访问 `/api/replays/archive` 查看备份状态。

## 本地调试与常见问题

- **首次启动等待**：仓库不附带实时缓存 `data/ftc_data.json`，首次启动会立即从 `api.ftcscout.org` 拉取赛事与队伍数据，通常需 **10–20 秒**；网页右上角显示同步状态，完成后自动刷新。
- **端口被占用**：若提示 `Port 8361 is already in use`，改用 `python server.py --port 8362 --open`。
- **无法访问 FTCScout API**：检查本机网络或代理环境变量（`HTTP_PROXY` / `HTTPS_PROXY`），`requests` 会自动继承系统代理设置。
- **重置个人本地数据**：删除 `data/ftc_data.json`（赛事缓存）、`data/scouting.json`（人工侦察笔记）或 `data/picklist.json`（选盟标记）后重启即可。
- **部署到 Ubuntu / Linux 服务器**：参考 `deploy/setup_ubuntu.sh`（systemd 守护）与 `deploy/openfrp.service.example`（可选公网隧道模板）。
