# Longbridge-US-Stocks
# US Stock Bot

基于 Python、`longbridge` SDK 与 Telegram Bot API 的美股行情监控服务，运行于 `systemd`（`us-stock-bot`）。采用**按需查询 + 阶梯异动提醒**模式，避免高频定时推送干扰。

## 目录与文件

- `~/us-stock-bot/bot.py`：主程序（行情订阅、缓存、阶梯异动、收盘简报、Token 到期检查与 TG 指令处理）
- `~/us-stock-bot/watchlist.json`：动态监控分组持久化文件（`mag7`、`custom`、`index`）
- `~/us-stock-bot/.env`：环境变量配置（Longbridge 密钥、Telegram Token/Chat ID、阈值与开关等；含敏感信息，勿外传）

## 监控分组

- **🌟 美股七姐妹（`mag7`，受保护）**：`AAPL.US`、`MSFT.US`、`NVDA.US`、`AMZN.US`、`GOOGL.US`、`META.US`、`TSLA.US`
- **📌 自定义关注（`custom`，支持 `/add` 与 `/del`）**：默认包含 `ANT.US`、`SPCX.US`、`INTC.US`、`AMD.US`、`ORCL.US`、`CRCL.US`、`COIN.US` 等，可按需增删
- **📊 指数 ETF（`index`）**：`VOO.US`、`QQQ.US`、`SOXX.US`

## Telegram 指令

| 指令 | 说明 | 示例 |
| --- | --- | --- |
| `/status` 或 `/q` | 查看全部分组最新报价与涨跌幅 | `/status` |
| `/q <代码>` | 查看单只标的详情（现价、涨跌幅、昨收/今开、高低、成交量、时段） | `/q nvda` |
| `/list` | 查看当前分组名单与异动档位 | `/list` |
| `/add <代码...>` | 检查后添加到 **自定义组**（自动补全 `.US`） | `/add pltr avgo` |
| `/del <代码...>` | 检查后从 **自定义组** 移除（**禁止删除七姐妹**） | `/del pltr` |
| `/alert [档位]` | 查看或调整涨跌幅阶梯档位（单档或多档逗号分隔） | `/alert 5,8,12` |
| `/ping` | 查看长桥连接状态、最近推送时间、异动档位与 Token 剩余天数 | `/ping` |
| `/help` | 查看使用说明 | `/help` |
| `/disclaimer` | 查看免责与行情数据声明 | `/disclaimer` |

## 常用运维命令

```bash
# 查看服务状态
sudo systemctl status us-stock-bot --no-pager

# 重启服务（修改代码、.env 或手动编辑 watchlist.json 后执行）
sudo systemctl restart us-stock-bot

# 查看实时日志
sudo journalctl -u us-stock-bot -f
