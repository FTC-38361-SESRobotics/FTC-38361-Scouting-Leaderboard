# FTC 38361 Scouting & Live Leaderboard (BIOBUZZ 2026–2027)

基于 **FTCScout REST API** 的 FTC 实时赛事侦察台与多维实力榜单，默认追踪 `CNCHQ2`（长沙 #2）与 `CNSHQ4`（上海 #4），支持网页上动态添加任意 FTC 赛事与搜索全球队伍。

## 核心功能

- **零写死实时数据**：从 `api.ftcscout.org` 自动同步赛事名单、赛程比分、奖项与全赛季 OPR（赛中 60 秒轮询，带全局限流与 429 自动退避）。
- **队伍档案 & 关系树**：点击任意队伍打开抽屉页，支持查看同盟队友、交锋对手与同站队伍关系树（SVG 交互跳转 + 路径回退）。
- **多维度能力画像与矩阵**：整合 FTCScout 赛事 OPR、对手本季其他站逐场比分（DPR 防守、离墙/停车率、循环效率估算）、评审奖项与团队人工侦察笔记。
- **多队对比（最多 4 队）**：6 维能力雷达图 + 7 维能力画像对比 + 历史同场记录 + 分享链接。
- **比赛回放 / 斗鱼直达**：每支队伍参加过的每一站都支持一键跳转斗鱼 FTC 官方频道（8250935）、斗鱼/B站录像搜索，也支持为任意赛事绑定自定义回放链接（全队共享）。
- **一键导出 Word 报告**：`/api/download/word` 实时按当前追踪赛事生成 `.docx` 实力与排名手册。

## 快速启动

```bash
pip install -r requirements.txt
python server.py --host 0.0.0.0 --port 8361
```

Windows 也可以直接双击 `start_server.cmd`，启动后访问 `http://127.0.0.1:8361`。

## 配置说明（`config.json`）

```json
{
  "season": 2026,
  "events": ["CNCHQ2", "CNSHQ4"],
  "myTeam": 38361
}
```

- 可选字段 `"scoutToken": "your-secret"`：对外网开放（如通过 OpenFRP 绑定公网域名）时开启，写入侦察笔记或绑定回放链接需要输入口令。
- 可选字段 `"eventReplays"`：各赛站自定义回放链接（也可直接在网页端添加）。
