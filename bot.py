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
    now = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")
    caption = f"BTC 청산 히트맵 페이지 | {now}\nCoinGlass 화면 (표시 기간 및 종목은 이미지에서 확인)\n{URL}"
    photo = None
    print("Testing Telegram connection")
    send("getMe", {})
    send("getChat", {"chat_id": CHAT})
    print("Telegram token and chat verified")
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1400, "height": 1000}, device_scale_factor=1)
            response = page.goto(URL, wait_until="domcontentloaded", timeout=60000)
            if not response or response.status >= 400:
                print("CoinGlass HTTP status:", response.status if response else "no response")
                raise RuntimeError("Page unavailable")
            page.wait_for_timeout(12000)
            body = page.locator("body").inner_text(timeout=10000).lower()
            if any(x in body for x in ["verify you are human", "access denied", "just a moment", "checking your browser"]):
                raise RuntimeError("Access restricted")
            canvases = page.locator("canvas")
            for i in range(canvases.count()):
                canvas = canvases.nth(i)
                bounds = canvas.bounding_box()
                if bounds and bounds["width"] >= 500 and bounds["height"] >= 250 and ("liquidation" in body or "heatmap" in body):
                    canvas.scroll_into_view_if_needed()
                    photo = page.screenshot(timeout=15000)
                    break
            browser.close()
    except Exception as exc:
        print("Heatmap capture unavailable:", type(exc).__name__)
    if not photo:
        print("No verified chart; sending source link only.")
    if photo:
        send("sendPhoto", {"chat_id": CHAT, "caption": caption}, photo)
    else:
        send("sendMessage", {"chat_id": CHAT, "text": f"BTC 청산 맵 | {now}\n자동 이미지 수집을 확인하지 못했습니다. 원본에서 확인하세요.\n{URL}"})
        print("Source link sent; image not verified.")
if __name__ == "__main__":
    main()
