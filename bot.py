import os
import json
import urllib.request
import urllib.error
import re
import urllib.parse
from datetime import datetime, timezone, timedelta
from pathlib import Path

URL = "https://www.coinglass.com/pro/futures/LiquidationHeatMap"
TOKEN = os.environ["TELEGRAM_BOT_TOKEN"].strip()
CHAT = os.environ["TELEGRAM_CHAT_ID"].strip()
BASE = "https://api.telegram.org/bot" + TOKEN
if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", TOKEN):
    raise RuntimeError("Invalid token format in TELEGRAM_BOT_TOKEN")
if not re.fullmatch(r"-?\d+", CHAT):
    raise RuntimeError("Invalid numeric TELEGRAM_CHAT_ID")

def send(method, fields, photo=None):
    if photo:
        import uuid
        boundary = uuid.uuid4().hex
        chunks = []
        for key, value in fields.items():
            chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="heatmap.png"\r\nContent-Type: image/png\r\n\r\n'.encode() + photo + b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode())
        data = b"".join(chunks)
        content_type = "multipart/form-data; boundary=" + boundary
    else:
        data = urllib.parse.urlencode(fields).encode()
        content_type = "application/x-www-form-urlencoded"
    try:
        req = urllib.request.Request(BASE + "/" + method, data=data, headers={"Content-Type": content_type})
        with urllib.request.urlopen(req, timeout=40) as response:
            result = json.load(response)
        if not result.get("ok"):
            raise RuntimeError("Telegram rejected request")
    except urllib.error.HTTPError as exc:
        try:
            description = json.loads(exc.read()).get("description", "")
        except Exception:
            description = ""
        known = next((s for s in ("chat not found", "bot was blocked", "bot can't initiate conversation", "Unauthorized", "Not Found", "Too Many Requests") if s.lower() in description.lower()), "other API error")
        raise RuntimeError(f"Telegram HTTP {exc.code}: {known}") from None
    except Exception as exc:
        raise RuntimeError("Telegram request failed: " + type(exc).__name__) from None

def main():
    import io
    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    from matplotlib.ticker import FuncFormatter
    from matplotlib.colors import PowerNorm

    send("getMe", {})
    send("getChat", {"chat_id": CHAT})
    key = os.getenv("BLOCKMETRIC_API_KEY", "").strip()
    hours = 24
    endpoint = "https://api.blockmetric.io/v1/heatmap/BTC?tf=15m&hours=24&cells=sides&venue=hyperliquid"
    headers = {"Accept": "application/json", "User-Agent": "PersonalBTCBot/1.0"}
    if key:
        headers["Authorization"] = "Bearer " + key
    else:
        headers["X-Blockmetric-Access"] = "public"
    try:
        with urllib.request.urlopen(urllib.request.Request(endpoint, headers=headers), timeout=60) as response:
            d = json.load(response)["data"]
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Blockmetric HTTP {exc.code}; check API quota or access") from None
    prices = np.asarray(d["prices"], dtype=float)
    times = [datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=9))) for t in d["times"]]
    marks = np.asarray(d["mark"], dtype=float)
    longs = np.asarray(d["longCells"], dtype=float)
    shorts = np.asarray(d["shortCells"], dtype=float)
    valid = np.asarray(d["hasSnapshot"], dtype=bool) & np.isfinite(marks) & (marks > 0)
    shape = (len(times), len(prices))
    if not len(prices) or not valid.any() or longs.shape != shape or shorts.shape != shape:
        raise RuntimeError("No usable heatmap data")
    if not np.isfinite(longs[valid]).all() or not np.isfinite(shorts[valid]).all() or (longs[valid]<0).any() or (shorts[valid]<0).any():
        raise RuntimeError("Invalid liquidation values")
    i = np.flatnonzero(valid)[-1]
    mark = marks[i]
    snapshot = (d.get("snapshotAt") or d["times"])[i] or d.get("updatedAt") or d["times"][i]
    stamp = datetime.fromisoformat(snapshot.replace("Z","+00:00"))
    if datetime.now(timezone.utc)-stamp > timedelta(hours=2):
        raise RuntimeError("Latest snapshot is over two hours old")
    band = (prices >= mark*.85) & (prices <= mark*1.15)
    if not band.any():
        raise RuntimeError("No price buckets near mark")
    grid = (longs+shorts)[:,band].copy()
    grid[~valid,:] = np.nan
    if not np.any(grid > 0):
        raise RuntimeError("No positive liquidation amounts in chart range")
    p = prices[band]
    step = float(d["bucketSize"])
    x = mdates.date2num(times)
    xedges = np.r_[x, x[-1]+15/1440]
    yedges = np.r_[p,p[-1]+step]
    fig, ax = plt.subplots(figsize=(11,6), facecolor="#111827")
    ax.set_facecolor("#111827")
    mesh = ax.pcolormesh(xedges,yedges,grid.T/1e6,cmap="inferno",norm=PowerNorm(gamma=.5,vmin=0,vmax=float(np.nanmax(grid))/1e6),shading="flat")
    ax.plot(x,np.where(valid,marks,np.nan),color="cyan",linewidth=1.3,label="Mark price")
    ax.set_ylim(yedges[0],yedges[-1])
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%m/%d %H:%M",tz=times[0].tzinfo))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v,_: f"${v:,.0f}"))
    ax.tick_params(colors="white")
    ax.set_title("BTC liquidation heatmap | Hyperliquid | 24h (KST)",color="white")
    ax.legend(loc="upper left")
    cb=fig.colorbar(mesh,ax=ax,pad=.02)
    cb.set_label("Tracked position notional (USD millions)",color="white")
    cb.ax.tick_params(colors="white")
    fig.text(.1,.02,"Data by Blockmetric | Source: Blockmetric Research | blockmetric.io | Potential, not executed liquidations",color="white",fontsize=8)
    fig.tight_layout(rect=(0,.05,1,1))
    image=io.BytesIO()
    fig.savefig(image,format="png",dpi=140,facecolor=fig.get_facecolor())
    plt.close(fig)
    def top(values, mask):
        idx=np.flatnonzero(mask & (values>0))
        idx=idx[np.argsort(values[idx])[::-1]][:3]
        return "\n".join(f"${prices[j]:,.0f} ~ ${prices[j]+step:,.0f} | ${values[j]/1e6:,.2f}M" for j in idx) or "해당 범위 데이터 없음"
    caption = (
        f"BTC 24시간 청산 히트맵 (Hyperliquid)\n"
        f"기준가격: ${mark:,.0f}\n"
        f"데이터 시각: {stamp.astimezone(timezone(timedelta(hours=9))):%m/%d %H:%M} KST\n"
        f"🔴 상단 숏 청산 밀집 TOP 3\n{top(shorts[i],band & (prices>=mark))}\n"
        f"🟢 하단 롱 청산 밀집 TOP 3\n{top(longs[i],band & (prices+step<=mark))}\n"
        "기준가 ±15% 범위, 추적 포지션의 잠재 청산액이며 실제 발생액 아님.\n"
        "Data by Blockmetric · https://blockmetric.io/"
    )
    send("sendPhoto", {"chat_id":CHAT,"caption":caption}, image.getvalue())
    print("Heatmap photo delivered")
if __name__ == "__main__":
    main()
