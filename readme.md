# US Stock Bot（Longbridge + Telegram）

基于 Longbridge（长桥）行情接口与 Telegram Bot 的美股监控服务，运行于 OCI Ubuntu并通过 `systemd`（`us-stock-bot`）托管。系统采用**按需查询 + 阶梯异动提醒**模式，减少日常高频推送干扰，同时支持群内动态管理自选与查看系统状态。

---

## 1. 前置环境安装

在 `ubuntu@:~$` 终端中执行以下命令，安装系统依赖、创建项目目录、初始化 Python 虚拟环境并安装核心三方库：

```bash
sudo apt update && sudo apt install -y python3-pip python3-venv
mkdir -p ~/us-stock-bot && cd ~/us-stock-bot
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install longbridge httpx python-dotenv
```

---

## 2. 配置文件与目录结构

- `~/us-stock-bot/.env`：存放 Longbridge API 密钥（`LONGBRIDGE_APP_KEY`、`LONGBRIDGE_APP_SECRET`、`LONGBRIDGE_ACCESS_TOKEN`、`LONGBRIDGE_ENABLE_OVERNIGHT=true`）、Telegram 凭证与群聊 ID（`TG_BOT_TOKEN`、`TG_CHAT_ID=-1005623928733`）及初始分组配置（`MAG7_SYMBOLS`、`CUSTOM_SYMBOLS`、`INDEX_SYMBOLS`）。注意妥善保管密钥，避免泄露。
- `~/us-stock-bot/watchlist.json`：运行时持久化的自选分组文件（包含 `mag7`、`custom`、`index`）。首次启动若不存在则自动从 `.env` 初始化，之后通过 Telegram 指令修改会实时写入该文件。
- `~/us-stock-bot/bot.py`：核心服务脚本，负责行情订阅与快照刷新、涨跌幅阶梯异动计算、美东收盘简报、Token 有效期预警及 Telegram 指令轮询。
- `~/us-stock-bot/.venv/`：独立 Python 虚拟环境。

---

## 3. 注册为 systemd 后台服务并启动

创建 `systemd` 服务单元并启动 `us-stock-bot`：

```bash
sudo tee /etc/systemd/system/us-stock-bot.service > /dev/null <<'EOF'
[Unit]
Description=Longbridge US Stock Quote Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/us-stock-bot
EnvironmentFile=/home/ubuntu/us-stock-bot/.env
ExecStart=/home/ubuntu/us-stock-bot/.venv/bin/python /home/ubuntu/us-stock-bot/bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now us-stock-bot
```

常用运维命令：

```bash
# 重启服务以应用配置或代码变更
sudo systemctl restart us-stock-bot

# 查看服务运行状态
sudo systemctl status us-stock-bot --no-pager

# 查看最新运行日志
sudo journalctl -u us-stock-bot -n 30 --no-pager

# 退出 Python 虚拟环境 (.venv)
deactivate

# 重新连上机器并回到 us-stock-bot 目录、启用虚拟环境：
ssh ubuntu@IP或域名
cd ~/us-stock-bot
source .venv/bin/activate
```

---

## 4. 核心功能与调整记录

1. **打通 Telegram 群聊与服务运行**：确认 Supergroup消息收发正常，配置 `.env` 并启动 `us-stock-bot`。
2. **从定时推送改为按需查询**：取消高频自动刷屏，后台持续订阅行情更新缓存，仅在发送查询指令时回复报价。
3. **三组划分与七姐妹标示**：
   - **美股七姐妹（`mag7`）**：`AAPL.US`、`MSFT.US`、`NVDA.US`、`AMZN.US`、`GOOGL.US`、`META.US`、`TSLA.US`（带 `[七姐妹]` 标示，受删除保护）。
   - **自定义关注（`custom`）**：如 `ANT.US`、`SPCX.US`、`INTC.US`、`AMD.US`、`ORCL.US`、`CRCL.US`、`COIN.US` 等。
   - **指数 ETF（`index`）**：`VOO.US`、`QQQ.US`、`SOXX.US`。
4. **阶梯异动提醒与定时巡检**：
   - 默认阶梯档位为 `±5%, ±8%, ±12%, ±15%`，按美东时间（`America/New_York`）交易日跨日重置，同一交易日同一方向每档触发一次并设有冷却防刷屏。
   - 定期刷新快照与基准价、美东收盘后发送当日涨跌幅简报、在 Longbridge `ACCESS_TOKEN` 到期前 7 天内发出续期提醒。
5. **自选增删规则与分组修正**：
   - `/add` 仅写入 `custom` 组，添加前先检查是否已存在于各分组；`/del` 仅从 `custom` 组删除，删除前先检查是否存在，并**禁止删除美股七姐妹**。

---

## 5. Telegram 指令说明

- `/status` 或 `/q`：查看全部监控标的当前报价与涨跌幅（按美股七姐妹、自定义关注、指数 ETF 分组）。
- `/q <代码>`：查询单只标的详情（最新价、涨跌幅、昨收/今开、最高/最低、成交量、时段与更新时间），例如 `/q nvda`。
- `/list`：查看当前各分组标的与异动档位。
- `/add <代码...>`：添加到 `custom` 组（先检查是否已存在，自动补全 `.US` 后缀），例如 `/add pltr` 或 `/add pltr avgo`。
- `/del <代码...>`：仅从 `custom` 组移除标的（先检查是否存在，禁止删除美股七姐妹），例如 `/del pltr`。
- `/alert [档位]`：查看或动态调整涨跌幅异动档位，例如 `/alert 3` 或 `/alert 5,8,12`。
- `/ping`：查看长桥连接状态、最近推送距今时间、异动阶梯档位、Token 剩余天数与美东时间。
- `/help`：在群内查看使用说明。
- `/disclaimer`：在群内查看免责与行情数据声明。

---

## 6. 免责与数据声明

本机器人推送与查询的行情数据来自第三方接口，可能存在延时、时段状态差异或偶发推送波动，仅供参考，不构成实时交易依据或任何投资建议。请结合券商官方盘口自主判断并控制风险。
