import json
import math
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from bot import send, CHAT

STATE = Path(".heatmap-state.json")
KST = timezone(timedelta(hours=9))
SINGLE = 1_000_000
CASCADE = 10_000_000

def load():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}

def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False))
    tmp.replace(STATE)

def fetch(key, start, end, minimum):
    params = dict(coin="BTC", **{"from":start.isoformat(), "to":end.isoformat()},
                  minUsd=minimum, limit=1000)
    req = Request("https://api.blockmetric.io/v1/liquidations?"+urlencode(params),
                  headers={"Authorization":"Bearer "+key,"Accept":"application/json"})
    try:
        with urlopen(req, timeout=35) as r:
            result=json.load(r)
    except HTTPError as exc:
        raise RuntimeError(f"Liquidations API HTTP {exc.code}") from None
    if not isinstance(result.get("data"),list):
        raise ValueError("Unexpected liquidation response")
    rows={}
    for row in result["data"]:
        try:
            t=datetime.fromisoformat(row["ts"].replace("Z","+00:00"))
            usd=float(row["usd"])
            if row["coin"].upper()!="BTC" or not start<=t<end or not math.isfinite(usd) or usd<minimum:
                continue
            ident=str(row["id"])
            rows[ident]=(t,usd,row)
        except (KeyError,TypeError,ValueError):
            continue
    meta=result.get("meta",{})
    incomplete=bool(meta.get("nextCursor") or meta.get("restricted") or len(result["data"])>=1000 or len(rows)!=len(result["data"]))
    return rows,incomplete

def money(v):
    return f"${v:,.0f}"

def main():
    key=os.environ.get("BLOCKMETRIC_API_KEY","").strip()
    if not key:
        raise RuntimeError("Missing Blockmetric API key")
    now=datetime.now(timezone.utc)
    state=load()
    seen={str(k):float(v) for k,v in state.get("actual_seen",{}).items() if float(v)>now.timestamp()-86400}
    # Overlap 30 minutes to recover ordinary scheduler delays; stable IDs prevent repeats.
    big,partial=fetch(key,now-timedelta(minutes=30),now,SINGLE)
    for ident,(t,usd,row) in sorted(big.items(),key=lambda x:x[1][0]):
        if ident in seen:
            continue
        side={"long":"🟢 롱","short":"🔴 숏"}.get(row.get("side"),"방향 미확인")
        price=row.get("price")
        p=money(float(price)) if isinstance(price,(int,float)) and math.isfinite(price) else "미확인"
        msg=(f"🚨 BTC 실제 {side} 청산\n"
             f"청산액: {money(usd)}\n청산 가격: {p}\n"
             f"거래소: {row.get('venue','미확인')} | {t.astimezone(KST):%m/%d %H:%M:%S} KST\n"
             "Data by Blockmetric · https://blockmetric.io/")
        send("sendMessage",{"chat_id":CHAT,"text":msg})
        seen[ident]=now.timestamp()
        state["actual_seen"]=seen
        save(state)
    if partial:
        print("Large event feed may be incomplete")
    state["actual_seen"]=seen
    save(state)
    start=now-timedelta(minutes=5)
    recent,partial=fetch(key,start,now,0)
    long=sum(v for _,v,r in recent.values() if r.get("side")=="long")
    short=sum(v for _,v,r in recent.values() if r.get("side")=="short")
    unknown=sum(v for _,v,r in recent.values() if r.get("side") not in ("long","short"))
    total=long+short+unknown
    # Suppress overlapping cascade reports; re-arm after the prior window ends.
    previous_end=float(state.get("actual_cascade_end",0))
    if total>=CASCADE and start.timestamp()>=previous_end:
        verdict="롱 청산 우세" if long>short else "숏 청산 우세" if short>long else "롱·숏 비슷"
        msg=(f"🔥 BTC 최근 5분 실제 청산 집중\n"
             f"합계: {money(total)}\n🟢 롱: {money(long)}\n🔴 숏: {money(short)}\n"
             +(f"방향 미확인: {money(unknown)}\n" if unknown else "")
             +f"{verdict} | {start.astimezone(KST):%H:%M:%S}~{now.astimezone(KST):%H:%M:%S} KST\n"
             +("일부 데이터 제한/페이지 초과: 관측 하한\n" if partial else "")
             +"Data by Blockmetric · https://blockmetric.io/")
        send("sendMessage",{"chat_id":CHAT,"text":msg})
        state["actual_cascade_end"]=now.timestamp()
    save(state)
    print("Actual liquidation check completed; observed events:",len(recent))

if __name__=="__main__":
    main()
