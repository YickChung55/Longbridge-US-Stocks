import base64
import datetime as dt
import json
import os
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
import httpx
from longbridge.openapi import Config, QuoteContext, SubType, PushQuote

load_dotenv()

ET_TZ = ZoneInfo("America/New_York")
LOCAL_TZ = dt.datetime.now().astimezone().tzinfo or dt.timezone.utc

TG_TOKEN = os.environ["TG_BOT_TOKEN"].strip()
TG_CHAT_ID = os.environ["TG_CHAT_ID"].strip()
WATCHLIST_FILE = Path(os.environ.get("WATCHLIST_FILE", "/home/ubuntu/us-stock-bot/watchlist.json"))

ALERT_COOLDOWN_SEC = int(os.environ.get("ALERT_COOLDOWN_SEC", "180"))
REFRESH_INTERVAL_SEC = int(os.environ.get("REFRESH_INTERVAL_SEC", "300"))
CLOSE_SUMMARY_ENABLED = os.environ.get("CLOSE_SUMMARY_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")

ALIASES = {
    "AAPL.US": "苹果",
    "MSFT.US": "微软",
    "NVDA.US": "英伟达",
    "AMZN.US": "亚马逊",
    "GOOGL.US": "Alphabet",
    "META.US": "Meta",
    "TSLA.US": "特斯拉",
    "ANT.US": "Anthropic",
    "SPCX.US": "SpaceX",
    "INTC.US": "Intel",
    "AMD.US": "AMD",
    "ORCL.US": "Oracle",
    "CRCL.US": "Circle",
    "COIN.US": "Coinbase",
    "VOO.US": "标普500ETF",
    "QQQ.US": "纳指100ETF",
    "SOXX.US": "半导体ETF",
}

HELP_TEXT = (
    "📖 <b>美股行情机器人使用说明</b>\n\n"
    "<b>1. 查询行情</b>\n"
    "• <code>/status</code> 或 <code>/q</code>：查看全部分组报价（七姐妹 / 自定义 / 指数 ETF）\n"
    "• <code>/q 代码</code>：查单只标的详情，如 <code>/q nvda</code>\n\n"
    "<b>2. 自定义组管理（自动保存并订阅）</b>\n"
    "• <code>/list</code>：查看当前分组与异动档位\n"
    "• <code>/add 代码...</code>：添加到<b>自定义组</b>（先检查是否已存在），如 <code>/add pltr</code>\n"
    "• <code>/del 代码...</code>：从<b>自定义组</b>删除（先检查是否存在，<b>禁止删除七姐妹</b>），如 <code>/del pltr</code>\n\n"
    "<b>3. 异动与状态</b>\n"
    "• <code>/alert [档位]</code>：查看或调整涨跌幅提醒档位，如 <code>/alert 3</code> 或 <code>/alert 5,8,12</code>\n"
    "• <code>/ping</code>：查看连接状态、最近推送时间与 Token 有效期\n"
    "• <code>/disclaimer</code>：查看免责与行情数据声明"
)

DISCLAIMER_TEXT = (
    "⚠️ <b>免责与数据声明</b>\n"
    "• 本机器人推送与查询的行情数据来自第三方接口，可能存在<b>延时（如 15 分钟延时）</b>、时段状态差异或偶发推送延迟/中断，<b>不构成实时交易依据</b>。\n"
    "• 所有价格、涨跌幅、简报及异动提醒仅供参考，<b>不构成任何投资建议、买卖推荐或收益承诺</b>。\n"
    "• 美股交易及盘前/盘后/夜盘波动剧烈，请结合券商官方盘口自主判断并控制风险。发送 <code>/help</code> 可查看完整指令。"
)


def to_float(val) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def parse_tiers_from_env() -> list[float]:
    raw_tiers = os.environ.get("ALERT_TIERS", "").strip()
    if raw_tiers:
        tiers = sorted({abs(float(x.strip())) for x in raw_tiers.split(",") if x.strip()})
        if tiers:
            return tiers
    base_pct = abs(to_float(os.environ.get("ALERT_PCT")) or 5.0)
    defaults = [base_pct, 8.0, 12.0, 15.0]
    return sorted({t for t in defaults if t >= base_pct})


def calc_pct(price: float | None, prev_close: float | None) -> float | None:
    if price is None or prev_close is None or prev_close <= 0:
        return None
    return ((price - prev_close) / prev_close) * 100.0


def norm_sym(raw: str) -> str:
    s = raw.strip().upper()
    if not s:
        return ""
    return s if "." in s else f"{s}.US"


def parse_env_list(key: str, default: str) -> list[str]:
    out = []
    for item in os.environ.get(key, default).split(","):
        sym = norm_sym(item)
        if sym and sym not in out:
            out.append(sym)
    return out


def load_groups() -> dict[str, list[str]]:
    if WATCHLIST_FILE.exists():
        try:
            data = json.loads(WATCHLIST_FILE.read_text(encoding="utf-8"))
            return {
                "mag7": [norm_sym(x) for x in data.get("mag7", []) if norm_sym(x)],
                "custom": [norm_sym(x) for x in data.get("custom", []) if norm_sym(x)],
                "index": [norm_sym(x) for x in data.get("index", []) if norm_sym(x)],
            }
        except Exception as e:
            print(f"[WATCHLIST LOAD WARN] {e}", flush=True)

    groups = {
        "mag7": parse_env_list("MAG7_SYMBOLS", "AAPL.US,MSFT.US,NVDA.US,AMZN.US,GOOGL.US,META.US,TSLA.US"),
        "custom": parse_env_list("CUSTOM_SYMBOLS", "ANT.US,SPCX.US,INTC.US,AMD.US,ORCL.US,CRCL.US,COIN.US"),
        "index": parse_env_list("INDEX_SYMBOLS", "VOO.US,QQQ.US,SOXX.US"),
    }
    save_groups(groups)
    return groups


def save_groups(groups: dict[str, list[str]]) -> None:
    WATCHLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
    WATCHLIST_FILE.write_text(json.dumps(groups, ensure_ascii=False, indent=2), encoding="utf-8")


def parse_token_expiry(token: str) -> tuple[dt.datetime | None, float | None]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None, None
        payload_b64 = parts[1] + "=" * ((4 - len(parts[1]) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64).decode("utf-8"))
        exp = payload.get("exp")
        if exp is None:
            return None, None
        exp_dt = dt.datetime.fromtimestamp(float(exp), tz=dt.timezone.utc)
        days_left = (exp_dt - dt.datetime.now(dt.timezone.utc)).total_seconds() / 86400.0
        return exp_dt, days_left
    except Exception:
        return None, None


groups = load_groups()
alert_tiers: list[float] = parse_tiers_from_env()
latest_quotes: dict[str, dict] = {}
triggered_tiers: set[tuple[str, str, int, float]] = set()
last_alert_ts_by_sym: dict[str, float] = {}
current_et_date: str = dt.datetime.now(ET_TZ).strftime("%Y-%m-%d")
last_push_ts: float | None = None
last_close_summary_date: str = ""
last_token_warn_date: str = ""
ctx_connected: bool = False

lock = threading.Lock()
quote_ctx: QuoteContext | None = None


def format_label(sym: str) -> str:
    name = ALIASES.get(sym, "")
    return f"{sym} ({name})" if name else sym


def send_tg(text: str) -> None:
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(url, json={"chat_id": TG_CHAT_ID, "text": text, "parse_mode": "HTML"})
            if resp.status_code != 200:
                print(f"[TG HTTP {resp.status_code}] {resp.text}", flush=True)
    except Exception as e:
        print(f"[TG ERROR] {e}", flush=True)


def rollover_et_day_locked(et_now: dt.datetime) -> None:
    global current_et_date
    et_date_str = et_now.strftime("%Y-%m-%d")
    if et_date_str != current_et_date:
        current_et_date = et_date_str
        triggered_tiers.clear()
        last_alert_ts_by_sym.clear()


def check_and_push_alert(sym: str, price: float | None, pct: float | None, session: str) -> None:
    if price is None or pct is None:
        return
    abs_pct = abs(pct)
    direction_sign = 1 if pct > 0 else (-1 if pct < 0 else 0)
    if direction_sign == 0:
        return

    now = time.time()
    et_now = dt.datetime.now(ET_TZ)
    et_date_str = et_now.strftime("%Y-%m-%d")

    reached_tier: float | None = None
    with lock:
        rollover_et_day_locked(et_now)
        tiers_snapshot = list(alert_tiers)
        for t in tiers_snapshot:
            if abs_pct >= t and (et_date_str, sym, direction_sign, t) not in triggered_tiers:
                reached_tier = t

        if reached_tier is None:
            return

        prev_ts = last_alert_ts_by_sym.get(sym, 0.0)
        if now - prev_ts < ALERT_COOLDOWN_SEC:
            return

        triggered_tiers.add((et_date_str, sym, direction_sign, reached_tier))
        last_alert_ts_by_sym[sym] = now

    tag = "🚀 暴涨提醒" if direction_sign > 0 else "🔻 暴跌提醒"
    sign_str = "+" if pct > 0 else ""
    msg = (
        f"🚨 <b>{tag}（突破 ±{reached_tier:g}% 档位）</b>\n"
        f"• 标的: <b>{format_label(sym)}</b>\n"
        f"• 最新价: <code>{price:.3f}</code>\n"
        f"• 涨跌幅: <code>{sign_str}{pct:.2f}%</code>\n"
        f"• 时段: <code>{session}</code>"
    )
    threading.Thread(target=send_tg, args=(msg,), daemon=True).start()


def update_quote_record(
    sym: str,
    price: float | None,
    prev_close: float | None,
    session: str,
    trigger_alert: bool,
    open_p: float | None = None,
    high_p: float | None = None,
    low_p: float | None = None,
    volume: int | None = None,
    turnover: float | None = None,
) -> None:
    now = time.time()
    et_now = dt.datetime.now(ET_TZ)
    with lock:
        rollover_et_day_locked(et_now)
        existing = latest_quotes.get(sym) or {}
        if price is None:
            price = existing.get("price")
        if prev_close is None:
            prev_close = existing.get("prev_close")
        pct = calc_pct(price, prev_close)
        latest_quotes[sym] = {
            "price": price,
            "prev_close": prev_close,
            "open": open_p if open_p is not None else existing.get("open"),
            "high": high_p if high_p is not None else existing.get("high"),
            "low": low_p if low_p is not None else existing.get("low"),
            "volume": volume if volume is not None else existing.get("volume"),
            "turnover": turnover if turnover is not None else existing.get("turnover"),
            "pct": pct,
            "session": session or existing.get("session") or "Snapshot",
            "ts": now,
        }
    if trigger_alert:
        check_and_push_alert(sym, price, pct, session or "Unknown")


def all_symbols(g: dict[str, list[str]]) -> list[str]:
    return list(dict.fromkeys(g["mag7"] + g["custom"] + g["index"]))


def sync_symbols(syms: list[str], trigger_alert: bool = False) -> None:
    global ctx_connected
    if not syms or quote_ctx is None:
        return
    try:
        snapshots = quote_ctx.quote(syms)
        ctx_connected = True
        for q in snapshots:
            price = to_float(getattr(q, "last_done", None))
            prev_close = to_float(getattr(q, "prev_close", None))
            open_p = to_float(getattr(q, "open", None))
            high_p = to_float(getattr(q, "high", None))
            low_p = to_float(getattr(q, "low", None))
            vol_raw = getattr(q, "volume", None)
            volume = int(vol_raw) if vol_raw is not None else None
            turnover = to_float(getattr(q, "turnover", None))
            session = str(getattr(q, "trade_session", "Snapshot")).replace("TradeSession.", "")
            update_quote_record(
                q.symbol,
                price,
                prev_close,
                session,
                trigger_alert=trigger_alert,
                open_p=open_p,
                high_p=high_p,
                low_p=low_p,
                volume=volume,
                turnover=turnover,
            )
    except Exception as e:
        print(f"[QUOTE SYNC WARN] {e}", flush=True)
    try:
        quote_ctx.subscribe(syms, [SubType.Quote])
        ctx_connected = True
    except Exception as e:
        print(f"[SUBSCRIBE WARN] {e}", flush=True)


def on_quote(symbol: str, event: PushQuote) -> None:
    global last_push_ts, ctx_connected
    last_push_ts = time.time()
    ctx_connected = True
    price = to_float(getattr(event, "last_done", None))
    prev_close = to_float(getattr(event, "prev_close", None))
    open_p = to_float(getattr(event, "open", None))
    high_p = to_float(getattr(event, "high", None))
    low_p = to_float(getattr(event, "low", None))
    vol_raw = getattr(event, "volume", None)
    volume = int(vol_raw) if vol_raw is not None else None
    turnover = to_float(getattr(event, "turnover", None))
    session = str(getattr(event, "trade_session", "")).replace("TradeSession.", "")
    update_quote_record(
        symbol,
        price,
        prev_close,
        session,
        trigger_alert=True,
        open_p=open_p,
        high_p=high_p,
        low_p=low_p,
        volume=volume,
        turnover=turnover,
    )


def render_group(title: str, symbols: list[str], quotes_snap: dict[str, dict], tag: str = "") -> list[str]:
    lines = [f"<b>{title}</b>"]
    if not symbols:
        lines.append("• （无）")
        return lines
    for sym in symbols:
        label = format_label(sym)
        prefix = f"[{tag}] " if tag else ""
        info = quotes_snap.get(sym)
        if info and info.get("price") is not None:
            price_str = f"{info['price']:.3f}"
            pct = info.get("pct")
            pct_str = f" ({'+' if pct > 0 else ''}{pct:.2f}%)" if pct is not None else ""
            lines.append(f"• {prefix}<b>{label}</b>: <code>{price_str}</code>{pct_str} [{info['session']}]")
        else:
            lines.append(f"• {prefix}<b>{label}</b>: 暂无数据")
    return lines


def format_status_msg() -> str:
    with lock:
        g = {k: list(v) for k, v in groups.items()}
        quotes_snap = {k: dict(v) for k, v in latest_quotes.items()}
    has_any = any(sym in quotes_snap and quotes_snap[sym].get("price") is not None for sym in all_symbols(g))
    if not has_any:
        return "⏳ 尚未收到行情数据，请稍后再试。"
    sections = [
        render_group("🌟 【美股七姐妹 · Magnificent 7】", g["mag7"], quotes_snap, tag="七姐妹"),
        render_group("📌 【自定义关注】", g["custom"], quotes_snap),
        render_group("📊 【指数 ETF】", g["index"], quotes_snap),
    ]
    return "\n\n".join("\n".join(sec) for sec in sections)


def format_single_quote(raw_sym: str) -> str:
    sym = norm_sym(raw_sym)
    with lock:
        info = dict(latest_quotes.get(sym) or {})
    if not info or info.get("price") is None:
        sync_symbols([sym], trigger_alert=False)
        with lock:
            info = dict(latest_quotes.get(sym) or {})
    if not info or info.get("price") is None:
        return f"❓ 未查到 <code>{sym}</code> 的有效报价，请确认代码或稍后再试。"

    pct = info.get("pct")
    pct_str = f"{'+' if pct > 0 else ''}{pct:.2f}%" if pct is not None else "N/A"
    prev_c = f"{info['prev_close']:.3f}" if info.get("prev_close") is not None else "N/A"
    open_s = f"{info['open']:.3f}" if info.get("open") is not None else "N/A"
    high_s = f"{info['high']:.3f}" if info.get("high") is not None else "N/A"
    low_s = f"{info['low']:.3f}" if info.get("low") is not None else "N/A"
    vol_s = f"{info['volume']:,}" if info.get("volume") is not None else "N/A"
    age_s = f"{int(max(0, time.time() - info['ts']))}s前" if info.get("ts") else "N/A"

    return (
        f"🔎 <b>{format_label(sym)}</b>\n"
        f"• 最新价: <code>{info['price']:.3f}</code> (<code>{pct_str}</code>)\n"
        f"• 昨收/今开: <code>{prev_c}</code> / <code>{open_s}</code>\n"
        f"• 最高/最低: <code>{high_s}</code> / <code>{low_s}</code>\n"
        f"• 成交量: <code>{vol_s}</code>\n"
        f"• 时段/更新: <code>{info['session']}</code> · {age_s}"
    )


def format_ping() -> str:
    token = os.environ.get("LONGBRIDGE_ACCESS_TOKEN", "").strip()
    exp_dt, days_left = parse_token_expiry(token)
    with lock:
        g = {k: list(v) for k, v in groups.items()}
        tiers_str = ", ".join(f"±{t:g}%" for t in alert_tiers)
        valid_cnt = sum(1 for s in all_symbols(g) if latest_quotes.get(s, {}).get("price") is not None)
        push_age = f"{int(max(0, time.time() - last_push_ts))}s前" if last_push_ts else "尚未收到推送"
        conn_str = "正常" if ctx_connected else "未连接"

    if exp_dt and days_left is not None:
        exp_local = exp_dt.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
        token_info = f"{days_left:.1f} 天后到期 ({exp_local})"
    else:
        token_info = "无法解析或未设置"

    et_now = dt.datetime.now(ET_TZ).strftime("%Y-%m-%d %H:%M ET")
    return (
        f"🩺 <b>系统健康检查</b>\n"
        f"• 长桥行情状态: <code>{conn_str}</code>（已缓存 {valid_cnt}/{len(all_symbols(g))} 只）\n"
        f"• 最近行情推送: <code>{push_age}</code>\n"
        f"• 异动阶梯档位: <code>{tiers_str}</code>（冷却 {ALERT_COOLDOWN_SEC}s）\n"
        f"• Access Token: <code>{token_info}</code>\n"
        f"• 美东当前时间: <code>{et_now}</code>"
    )


def build_close_summary(et_date_str: str) -> str:
    with lock:
        g = {k: list(v) for k, v in groups.items()}
        quotes_snap = {k: dict(v) for k, v in latest_quotes.items()}

    ranked: list[tuple[str, float, float]] = []
    for sym in all_symbols(g):
        info = quotes_snap.get(sym)
        if info and info.get("price") is not None and info.get("pct") is not None:
            ranked.append((sym, float(info["price"]), float(info["pct"])))

    if not ranked:
        return ""

    ranked.sort(key=lambda x: x[2], reverse=True)
    lines = [f"🔔 <b>美股收盘简报（{et_date_str} ET）</b>"]
    for sym, price, pct in ranked:
        sign = "+" if pct > 0 else ""
        lines.append(f"• <b>{format_label(sym)}</b>: <code>{price:.3f}</code> (<code>{sign}{pct:.2f}%</code>)")
    lines.append("\n<i>数据仅供参考，不构成投资建议（<code>/disclaimer</code>）</i>")
    return "\n".join(lines)


def handle_add_command(raw_items: list[str]) -> str:
    if not raw_items:
        return "用法：<code>/add 股票代码...</code>（添加到自定义组），例如 <code>/add pltr</code> 或 <code>/add pltr avgo</code>"

    added: list[str] = []
    in_custom: list[str] = []
    in_mag7: list[str] = []
    in_index: list[str] = []

    with lock:
        for raw in raw_items:
            sym = norm_sym(raw)
            if not sym:
                continue
            if sym in groups["custom"]:
                if sym not in in_custom:
                    in_custom.append(sym)
            elif sym in groups["mag7"]:
                if sym not in in_mag7:
                    in_mag7.append(sym)
            elif sym in groups["index"]:
                if sym not in in_index:
                    in_index.append(sym)
            else:
                groups["custom"].append(sym)
                if sym not in added:
                    added.append(sym)
        if added:
            save_groups(groups)

    if added:
        threading.Thread(target=sync_symbols, args=(added, False), daemon=True).start()

    lines: list[str] = []
    if added:
        lines.append(f"✅ 已加入<b>自定义组</b>：<code>{', '.join(added)}</code>")
    if in_custom:
        lines.append(f"ℹ️ 已在<b>自定义组</b>中（跳过）：<code>{', '.join(in_custom)}</code>")
    if in_mag7:
        lines.append(f"ℹ️ 已在<b>美股七姐妹</b>中（无需重复添加）：<code>{', '.join(in_mag7)}</code>")
    if in_index:
        lines.append(f"ℹ️ 已在<b>指数 ETF</b>中（无需重复添加）：<code>{', '.join(in_index)}</code>")

    return "\n".join(lines) if lines else "ℹ️ 未识别到有效股票代码。"


def handle_del_command(raw_items: list[str]) -> str:
    if not raw_items:
        return "用法：<code>/del 股票代码...</code>（仅从自定义组删除），例如 <code>/del pltr</code>"

    deleted: list[str] = []
    protected_mag7: list[str] = []
    missing_custom: list[str] = []

    with lock:
        for raw in raw_items:
            sym = norm_sym(raw)
            if not sym:
                continue
            if sym in groups["custom"]:
                groups["custom"].remove(sym)
                if sym not in deleted:
                    deleted.append(sym)
            elif sym in groups["mag7"]:
                if sym not in protected_mag7:
                    protected_mag7.append(sym)
            else:
                if sym not in missing_custom:
                    missing_custom.append(sym)
        if deleted:
            save_groups(groups)

    lines: list[str] = []
    if deleted:
        lines.append(f"🗑️ 已从<b>自定义组</b>移除：<code>{', '.join(deleted)}</code>")
    if protected_mag7:
        lines.append(f"⛔ <b>美股七姐妹</b>受保护，禁止删除：<code>{', '.join(protected_mag7)}</code>")
    if missing_custom:
        lines.append(f"ℹ️ <b>自定义组</b>中未找到：<code>{', '.join(missing_custom)}</code>")

    return "\n".join(lines) if lines else "ℹ️ 未识别到有效股票代码。"


def handle_command(text: str) -> str | None:
    parts = text.strip().split()
    if not parts:
        return None
    cmd = parts[0].split("@")[0].lower()

    if cmd in ("/help", "/start"):
        return HELP_TEXT

    if cmd == "/disclaimer":
        return DISCLAIMER_TEXT

    if cmd == "/status":
        return format_status_msg()

    if cmd == "/q":
        if len(parts) >= 2:
            return format_single_quote(parts[1])
        return format_status_msg()

    if cmd == "/ping":
        return format_ping()

    if cmd == "/alert":
        global alert_tiers
        if len(parts) < 2:
            with lock:
                tiers_str = ", ".join(f"±{t:g}%" for t in alert_tiers)
            return f"当前异动档位：<code>{tiers_str}</code>\n用法：<code>/alert 3</code> 或 <code>/alert 5,8,12</code>"
        try:
            raw_vals = [x.strip() for x in " ".join(parts[1:]).replace("，", ",").split(",") if x.strip()]
            parsed = sorted({abs(float(v)) for v in raw_vals if abs(float(v)) > 0})
            if not parsed:
                return "❌ 阈值需大于 0，例如 <code>/alert 3</code> 或 <code>/alert 5,8,12</code>"
            with lock:
                alert_tiers = parsed
                tiers_str = ", ".join(f"±{t:g}%" for t in alert_tiers)
            return f"✅ 已更新异动档位为：<code>{tiers_str}</code>"
        except ValueError:
            return "❌ 格式无效，请输入数字，例如 <code>/alert 3</code> 或 <code>/alert 5,8,12</code>"

    if cmd == "/list":
        with lock:
            g = {k: list(v) for k, v in groups.items()}
            tiers_str = ", ".join(f"±{t:g}%" for t in alert_tiers)
        return (
            "📋 <b>当前监控分组</b>\n"
            f"• 🌟 七姐妹（受保护）: <code>{', '.join(g['mag7']) or '无'}</code>\n"
            f"• 📌 自定义（可增删）: <code>{', '.join(g['custom']) or '无'}</code>\n"
            f"• 📊 指数: <code>{', '.join(g['index']) or '无'}</code>\n"
            f"• 🚨 异动档位: <code>{tiers_str}</code>"
        )

    if cmd == "/add":
        return handle_add_command(parts[1:])

    if cmd == "/del":
        return handle_del_command(parts[1:])

    return None


def poll_tg_commands() -> None:
    offset = 0
    url = f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates"
    with httpx.Client(timeout=30.0) as client:
        while True:
            try:
                resp = client.get(url, params={"offset": offset, "timeout": 20}).json()
                for item in resp.get("result", []):
                    offset = item["update_id"] + 1
                    msg = item.get("message", {})
                    chat_id = str(msg.get("chat", {}).get("id", ""))
                    text = (msg.get("text") or "").strip()
                    if chat_id != TG_CHAT_ID:
                        continue
                    reply = handle_command(text)
                    if reply:
                        send_tg(reply)
            except Exception as e:
                print(f"[POLL ERROR] {e}", flush=True)
                time.sleep(3)


def check_token_expiry_alert() -> None:
    global last_token_warn_date
    token = os.environ.get("LONGBRIDGE_ACCESS_TOKEN", "").strip()
    exp_dt, days_left = parse_token_expiry(token)
    if exp_dt is None or days_left is None:
        return
    today_str = dt.datetime.now(LOCAL_TZ).strftime("%Y-%m-%d")
    if days_left <= 7.0 and last_token_warn_date != today_str:
        last_token_warn_date = today_str
        exp_local = exp_dt.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
        send_tg(
            f"⚠️ <b>Longbridge Access Token 即将过期</b>\n"
            f"• 剩余时间: <code>{days_left:.1f} 天</code>\n"
            f"• 到期时间: <code>{exp_local}</code>\n"
            f"请及时更新服务器 <code>.env</code> 中的 <code>LONGBRIDGE_ACCESS_TOKEN</code> 并重启服务。"
        )


def scheduler_loop() -> None:
    global last_close_summary_date
    last_refresh = time.time()
    while True:
        time.sleep(15)
        now = time.time()
        et_now = dt.datetime.now(ET_TZ)
        et_date_str = et_now.strftime("%Y-%m-%d")

        with lock:
            rollover_et_day_locked(et_now)
            syms = all_symbols(groups)

        if now - last_refresh >= REFRESH_INTERVAL_SEC:
            last_refresh = now
            sync_symbols(syms, trigger_alert=True)
            check_token_expiry_alert()

        if (
            CLOSE_SUMMARY_ENABLED
            and et_now.weekday() < 5
            and (et_now.hour, et_now.minute) >= (16, 5)
            and last_close_summary_date != et_date_str
        ):
            last_close_summary_date = et_date_str
            summary = build_close_summary(et_date_str)
            if summary:
                send_tg(summary)


def main() -> None:
    global quote_ctx
    config = Config.from_apikey_env()
    quote_ctx = QuoteContext(config)
    quote_ctx.set_on_quote(on_quote)

    with lock:
        syms = all_symbols(groups)
        tiers_str = ", ".join(f"±{t:g}%" for t in alert_tiers)

    sync_symbols(syms, trigger_alert=False)
    check_token_expiry_alert()

    print(f"Subscribed to {len(syms)} symbols | Tiers: {tiers_str}", flush=True)
    send_tg(
        f"✅ 监控服务已就绪（共 {len(syms)} 只，异动档位 <code>{tiers_str}</code>）\n"
        f"• 查报价：<code>/status</code> / <code>/q</code> / <code>/q nvda</code>\n"
        f"• 自定义组：<code>/add pltr</code> / <code>/del pltr</code> / <code>/list</code>\n"
        f"• 说明与声明：<code>/help</code> · <code>/disclaimer</code>"
    )

    threading.Thread(target=poll_tg_commands, daemon=True).start()
    threading.Thread(target=scheduler_loop, daemon=True).start()
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
