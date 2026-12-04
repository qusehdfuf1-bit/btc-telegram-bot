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

def interpret(prices, times, marks, longs, shorts, valid, i, step):
    import numpy as np
    mark = float(marks[i])
    def masks(p, pct):
        return ((prices >= p) & (prices+step <= p*(1+pct)),
                (prices+step <= p) & (prices >= p*(1-pct)))
    def totals(j, pct):
        u,l=masks(marks[j],pct)
        return float(shorts[j,u].sum()),float(longs[j,l].sum())
    def money(v):
        return f"${v/1e6:,.2f}M"
    def change(a,b):
        return f"{(a-b)/b*100:+.1f}%" if b>0 else ("신규 관측" if a>0 else "변화 없음")
    def summary(pct):
        u,l=totals(i,pct)
        total=u+l
        share=f"숏 {u/total:.1%} / 롱 {l/total:.1%}" if total>0 else "관측액 없음"
        return f"±{pct:.0%}: 상단 {money(u)} / 하단 {money(l)} ({share})"
    def zone(mask,values):
        ids=np.flatnonzero(mask & (values>0))
        if not len(ids):
            return None
        j=int(ids[np.argmax(values[ids])])
        return j
    upper,lower=masks(mark,.15)
    up,down=totals(i,.15)
    lines=["📊 BTC 청산 히트맵 자동 해석",
           f"기준가격: ${mark:,.0f} | Hyperliquid",
           f"관측 구간: {times[i]:%m/%d %H:%M} KST",
           "", "1. 상·하단 잠재 청산액",summary(.15),summary(.03),summary(.01)]
    if up+down>0:
        share=up/(up+down)
        lines.append("상단 우세" if share>=.6 else "하단 우세" if share<=.4 else "상하단 비교적 균형")
        if min(up,down)>0:
            lines.append(f"큰 쪽은 작은 쪽의 {max(up,down)/min(up,down):.2f}배")
    target=times[i]-timedelta(hours=1)
    candidates=[int(j) for j in np.flatnonzero(valid) if j<i and abs((times[j]-target).total_seconds())<=900]
    lines+=["","2. 약 1시간 전 대비"]
    if candidates:
        j=min(candidates,key=lambda j:abs((times[j]-target).total_seconds()))
        oldup,olddown=totals(j,.15)
        lines += [f"비교 시각: {times[j]:%H:%M} → {times[i]:%H:%M} KST",
                  f"기준가격 {(mark/marks[j]-1)*100:+.2f}%",
                  f"상단 {money(oldup)} → {money(up)} ({change(up,oldup)})",
                  f"하단 {money(olddown)} → {money(down)} ({change(down,olddown)})",
                  "각 시점 기준가 ±15% 비교: 가격 이동에 따라 집계 범위도 달라짐."]
        for name,arr,mask in [("숏",shorts,upper),("롱",longs,lower)]:
            diff=arr[i]-arr[j]
            for label,sign in [("증가",1),("감소",-1)]:
                k=zone(mask,sign*diff)
                if k is not None:
                    lines.append(f"{name} 최대 {label}: ${prices[k]:,.0f}~${prices[k]+step:,.0f} ({money(abs(diff[k]))})")
        lines.append("같은 가격 버킷의 변화이며 신규 진입·청산 발생을 직접 입증하지 않음.")
    else:
        lines.append("비교 가능한 1시간 전 스냅샷 없음.")
    lines+=["","3. 상승·하락 시나리오"]
    distances=[]
    for name,arr,mask,side in [("상승",shorts,upper,1),("하락",longs,lower,-1)]:
        k=zone(mask,arr[i])
        if k is None:
            lines.append(f"{name}: 관측된 주요 구간 없음")
            continue
        edge=prices[k] if side>0 else prices[k]+step
        distance=abs(edge/mark-1)*100
        distances.append((distance,name))
        lines.append(f"{name}: ${prices[k]:,.0f}~${prices[k]+step:,.0f} ({distance:.2f}% 거리, {money(arr[i,k])})")
        lines.append("도달 시 숏 청산으로 상승 변동성 확대 가능." if side>0 else "도달 시 롱 청산으로 하락 변동성 확대 가능.")
        ids=np.flatnonzero(mask & (arr[i]>0))
        n=int(ids[0] if side>0 else ids[-1])
        near=prices[n] if side>0 else prices[n]+step
        lines.append(f"가장 가까운 관측 구간: ${near:,.0f} ({abs(near/mark-1)*100:.2f}%, {money(arr[i,n])})")
    lines+=["","4. 종합 판단"]
    if len(distances)==2:
        lines.append(f"최대 밀집 구간 중 {min(distances)[1]} 쪽이 더 가까움." if abs(distances[0][0]-distances[1][0])>0.01 else "최대 밀집 구간까지의 거리가 비슷함.")
    lines += ["청산액은 가격 방향의 예측 확률이 아님. 가격 도달 여부 및 실제 청산 규모는 불확실.",
              "추적 포지션 잠재 명목액 기준; 전체 거래소 데이터 아님. 구간 경계에 걸친 버킷 제외.",
              "Data by Blockmetric · https://blockmetric.io/"]
    return "\n".join(lines)

def market_report():
    import math
    def get(url, payload=None):
        req=urllib.request.Request(url, data=json.dumps(payload).encode() if payload is not None else None, headers={"Content-Type":"application/json","User-Agent":"PersonalBTCBot/1.0"})
        with urllib.request.urlopen(req,timeout=20) as r:
            return json.load(r)
    now=datetime.now(timezone.utc)
    lines=["📈 BTC 파생·현물 수급 종합 분석",f"조회: {now.astimezone(timezone(timedelta(hours=9))):%m/%d %H:%M} KST"]
    funding=None
    oi_delta=None
    price_delta=None
    cvd=None
    try:
        meta,ctx=get("https://api.hyperliquid.xyz/info",{"type":"metaAndAssetCtxs"})
        k=next(i for i,a in enumerate(meta["universe"]) if a["name"]=="BTC")
        a=ctx[k]
        oi=float(a["openInterest"]); mark=float(a["markPx"]); funding=float(a["funding"])
        if not all(map(math.isfinite,[oi,mark,funding])) or oi<0 or mark<=0:
            raise ValueError("Invalid market context")
        lines += ["","1. Hyperliquid BTC 무기한 선물",
                  f"미결제약정: {oi:,.2f} BTC (약 ${oi*mark/1e6:,.2f}M)",
                  f"현재 펀딩비: {funding*100:+.5f}% / 1시간",
                  "롱이 숏에 지급" if funding>0 else "숏이 롱에 지급" if funding<0 else "펀딩비 중립"]
    except Exception as e:
        funding=None
        lines += ["","1. Hyperliquid OI·펀딩비 조회 실패 ("+type(e).__name__+")"]
    try:
        rows=get("https://fapi.binance.com/futures/data/openInterestHist?symbol=BTCUSDT&period=1h&limit=3")
        rows=sorted(rows,key=lambda r:int(r["timestamp"]))
        a,b=rows[-2:]
        old,new=float(a["sumOpenInterest"]),float(b["sumOpenInterest"])
        if not (old>0 and new>=0 and math.isfinite(new) and math.isfinite(old) and int(b["timestamp"])-int(a["timestamp"])==3600000 and 0<=now.timestamp()*1000-int(b["timestamp"])<=7200000):
            raise ValueError("Invalid OI history")
        oi_delta=(new/old-1)*100
        lines += [f"Binance 선물 OI 1시간 변화: {oi_delta:+.2f}% ({new:,.2f} BTC)", "OI 증가는 포지션 총량 증가이며 롱·숏 방향 자체는 알 수 없음."]
    except Exception as e:
        lines += ["Binance 선물 OI 1시간 변화: 조회 불가 ("+type(e).__name__+")"]
    lines += ["","2. CVD (공격적 매수량 − 매도량)"]
    for label,url in [("Binance 선물","https://fapi.binance.com/fapi/v1/klines"),("Binance 현물","https://data-api.binance.vision/api/v3/klines")]:
        try:
            rows=get(url+"?symbol=BTCUSDT&interval=5m&limit=290")
            closed=sorted([r for r in rows if int(r[6])<now.timestamp()*1000],key=lambda r:int(r[0]))
            bars=closed[-288:]
            if len(bars)!=288 or any(int(b[0])-int(a[0])!=300000 for a,b in zip(bars,bars[1:])) or now.timestamp()*1000-int(bars[-1][6])>600000:
                raise ValueError("Incomplete or stale candles")
            deltas=[]
            for r in bars:
                total,buy=float(r[5]),float(r[9])
                if not (math.isfinite(total) and math.isfinite(buy) and 0<=buy<=total):
                    raise ValueError("Invalid volumes")
                deltas.append(2*buy-total)
            h=sum(deltas[-12:]); day=sum(deltas)
            p=(float(bars[-1][4])/float(bars[-12][1])-1)*100
            lines += [f"{label}: 1시간 {h:+,.2f} BTC / 24시간 {day:+,.2f} BTC",
                      f"1시간 가격 {p:+.2f}% | "+("공격적 매수 우세" if h>0 else "공격적 매도 우세" if h<0 else "균형")]
            if label=="Binance 선물":
                cvd=h; price_delta=p
            if label=="Binance 현물" and cvd is None:
                lines.append("현물 CVD는 선물 CVD를 대체하지 않음.")
        except Exception as e:
            lines.append(f"{label}: 조회 불가 ({type(e).__name__})")
    # Independent OKX fallback; never combine venues as if identical.
    if oi_delta is None or cvd is None:
        lines += ["","보완 데이터: OKX BTC 파생상품"]
        def okx(path):
            r=get("https://www.okx.com/api/v5/"+path)
            if r.get("code")!="0":
                raise ValueError("OKX API rejected request")
            return sorted(r["data"],key=lambda row:int(row[0]))
        def err(e):
            return f"HTTP {e.code}" if isinstance(e,urllib.error.HTTPError) else type(e).__name__
        try:
            rows=okx("rubik/stat/contracts/open-interest-volume?ccy=BTC&period=1H")
            a,b=rows[-2:]
            old,new=float(a[1]),float(b[1])
            if not (math.isfinite(old) and math.isfinite(new) and old>0 and new>=0 and int(b[0])-int(a[0])==3600000 and 0<=now.timestamp()*1000-int(b[0])<=7200000):
                raise ValueError("Invalid OI history")
            lines.append(f"OKX BTC 합산 파생 OI 명목액 1시간 변화: {(new/old-1)*100:+.2f}% (가격 변동 영향 포함)")
        except Exception as e:
            lines.append("OKX OI 조회 불가 ("+err(e)+")")
        try:
            rows=okx("rubik/stat/taker-volume?ccy=BTC&instType=CONTRACTS&period=1H")
            # Exclude the current hour even if the API includes a partial bar.
            boundary=int(now.timestamp()//3600)*3600000
            bars=[r for r in rows if int(r[0])<boundary][-24:]
            if len(bars)!=24 or any(int(b[0])-int(a[0])!=3600000 for a,b in zip(bars,bars[1:])) or int(bars[-1][0])!=boundary-3600000:
                raise ValueError("Incomplete hourly series")
            volumes=[(float(r[1]),float(r[2])) for r in bars]
            if not all(math.isfinite(s) and math.isfinite(b) and s>=0 and b>=0 for s,b in volumes):
                raise ValueError("Invalid taker volume")
            for label,vs in [("1시간",volumes[-1:]),("24시간",volumes)]:
                sell=sum(s for s,b in vs); buy=sum(b for s,b in vs)
                if buy+sell<=0:
                    lines.append(f"OKX {label} CVD: 거래량 없음")
                else:
                    # Normalize so no cross-venue volume-unit assumption is needed.
                    lines.append(f"OKX {label} 정규화 CVD: {(buy-sell)/(buy+sell)*100:+.2f}% (순공격 거래량 / 전체)")
            lines.append("OKX 합산 파생상품 지표는 Binance BTCUSDT 선물과 범위가 다름.")
        except Exception as e:
            lines.append("OKX CVD 조회 불가 ("+err(e)+")")
    lines += ["","3. 종합 해석"]
    if oi_delta is not None and cvd is not None and price_delta is not None:
        if oi_delta>0 and cvd>0 and price_delta>0:
            lines.append("Binance 선물: 가격·OI·CVD 동반 상승. 신규 위험 노출 증가와 공격적 매수 우세가 동반됨.")
        elif oi_delta>0 and cvd<0 and price_delta<0:
            lines.append("Binance 선물: 가격 하락·OI 증가·CVD 감소. 신규 위험 노출 증가와 공격적 매도 우세가 동반됨.")
        elif oi_delta<0:
            lines.append("Binance 선물: OI 감소. 포지션 축소가 관측되나 청산과 자발적 종료는 구분 불가.")
        else:
            lines.append("Binance 선물 지표 방향이 혼재하여 뚜렷한 수급 방향을 단정하기 어려움.")
    else:
        lines.append("동일 거래소 선물 OI 변화·CVD·가격 자료가 충분하지 않아 결합 방향 판단 보류.")
    if funding is not None:
        lines.append("Hyperliquid 펀딩비는 청산 맵과 함께 참고하되, 부호만으로 과열이나 가격 방향을 확정하지 않음.")
    lines.append("청산 맵의 상·하단 밀집 가격은 조건부 변동성 구간. CVD는 지정 기간 누적값이며 전체 시장 합산이 아님.")
    lines.append("출처: Hyperliquid / Binance / OKX 공개 API")
    return "\n".join(lines)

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
    if not key:
        raise RuntimeError("BLOCKMETRIC_API_KEY must be configured for five-minute polling")
    hours = 24
    endpoint = "https://api.blockmetric.io/v1/heatmap/BTC?tf=5m&hours=24&cells=sides&venue=hyperliquid"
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
    # Compare with previous available five-minute snapshot, without extra API calls.
    import math
    state_path = Path(".heatmap-state.json")
    try:
        state = json.loads(state_path.read_text())
    except (OSError, ValueError):
        state = {}
    mode = os.getenv("REPORT_MODE", "full")
    now = datetime.now(timezone.utc)
    upper_watch = (prices >= mark) & (prices+step <= mark*1.01)
    lower_watch = (prices+step <= mark) & (prices >= mark*.99)
    alerts = []
    def state_save():
        state_path.write_text(json.dumps(state, ensure_ascii=False))
    for label, values, mask in [("숏", shorts, upper_watch), ("롱", longs, lower_watch)]:
        ids = np.flatnonzero(mask & (values[i] > 0))
        if len(ids):
            j = int(ids[np.argmax(values[i,ids])])
            amount = float(values[i,j])
            # User-adjustable thresholds; defaults are heuristics, not predictions.
            if amount >= 10_000_000:
                alerts.append(f"{label} ${prices[j]:,.0f}~${prices[j]+step:,.0f} | ${amount/1e6:.2f}M")
        old_ids = np.flatnonzero(valid[:i])
        if len(old_ids):
            k = int(old_ids[-1])
            elapsed = (times[i]-times[k]).total_seconds()
            if 0 < elapsed <= 600:
                previous = values[k]
                delta = values[i]-previous
                candidates = np.flatnonzero(mask & (delta>=5_000_000) & (delta>=.3*previous) & (values[i]>=10_000_000))
                if len(candidates):
                    j = int(candidates[np.argmax(delta[candidates])])
                    alerts.append(f"{label} 급증 ${prices[j]:,.0f}~${prices[j]+step:,.0f} | +${delta[j]/1e6:.2f}M")
    # One special message per 30 minutes, only for a new snapshot.
    last_alert = float(state.get("last_alert",0))
    fresh = -300 <= (now-stamp).total_seconds() <= 900
    if mode=="watch":
        if alerts and fresh and now.timestamp()-last_alert>=1800 and state.get("snapshot")!=snapshot:
            send("sendMessage", {"chat_id":CHAT,"text":"⚡ BTC 근접 청산 주의 (1% 이내)\\n"+f"기준가 ${mark:,.0f}\\n"+"\\n".join(alerts)+"\\nHyperliquid 잠재 청산액 · M=백만 달러 · 방향 예측 아님."})
            state["last_alert"]=now.timestamp()
            state["snapshot"]=snapshot
        state_save()
        print("Watch check completed")
        return
    x = mdates.date2num(times)
    xedges = np.r_[x, x[-1]+5/1440]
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
    upper = (prices >= mark) & (prices+step <= mark*1.15)
    lower = (prices+step <= mark) & (prices >= mark*.85)
    def money(v):
        return f"${v/1e6:,.2f}M"
    def row(j, values, side):
        edge = prices[j] if side == "short" else prices[j]+step
        return f"${prices[j]:,.0f}~${prices[j]+step:,.0f} | {money(values[j])} ({(edge/mark-1)*100:+.2f}%)"
    def top(values, mask, side):
        ids = np.flatnonzero(mask & (values>0))
        ids = ids[np.argsort(values[ids])[::-1]][:3]
        return "\n".join(row(j, values, side) for j in ids) or "관측 없음"
    def near(values, mask, side):
        edge = prices if side == "short" else prices+step
        ids = np.flatnonzero(mask & (values>0) & (abs(edge/mark-1)<=.01))
        if not len(ids):
            return "1% 이내 관측 없음"
        j = ids[np.argmin(abs(edge[ids]-mark))]
        return row(j, values, side)
    up = float(shorts[i,upper].sum())
    down = float(longs[i,lower].sum())
    total = up+down
    verdict = ("상단 우세" if up/total>=.6 else "하단 우세" if up/total<=.4 else "비슷") if total>0 else "관측 없음"
    ratio = f"상단 {up/total:.0%} / 하단 {down/total:.0%}" if total>0 else "비율 없음"
    caption = (
        f"📊 BTC 청산 맵 | {stamp.astimezone(timezone(timedelta(hours=9))):%m/%d %H:%M} KST\n"
        f"현재 기준가: ${mark:,.0f}\n\n"
        f"🔴 상단 숏 청산 TOP 3\n{top(shorts[i],upper,'short')}\n\n"
        f"🟢 하단 롱 청산 TOP 3\n{top(longs[i],lower,'long')}\n\n"
        f"⚡ 근접 청산 (현재가 1% 이내)\n숏: {near(shorts[i],upper,'short')}\n롱: {near(longs[i],lower,'long')}\n\n"
        f"⚖️ {verdict} | {ratio}\n"
        f"상단 {money(up)} / 하단 {money(down)}\n"
        "Hyperliquid ±15% 잠재 청산액. 근접 구간은 고배율 확정 아님. 방향 예측 아님.\n"
        "M=백만 달러 | Data by Blockmetric"
    )
    send("sendPhoto", {"chat_id":CHAT,"caption":caption}, image.getvalue())
    print("Compact heatmap delivered")
if __name__ == "__main__":
    main()
