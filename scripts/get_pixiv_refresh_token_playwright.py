"""
pixivのrefresh tokenをPlaywright経由で取得する手動実行用スクリプト。

get_pixiv_refresh_token.py の自動捕捉版です。ログイン用URLをブラウザで開き、
ログイン後に発生するリダイレクト（pixiv://account/login?code=...）を
ネットワークリクエストとして自動で捕捉してトークンと交換します。
アドレスバーから手動でcodeをコピーする必要はありません。

事前準備（ローカル環境のみ。プロジェクトの依存には入れません）:
    .venv/bin/python -m pip install playwright
    .venv/bin/python -m playwright install chromium

使い方:
    .venv/bin/python scripts/get_pixiv_refresh_token_playwright.py

    1. Chromiumが開くので、収集用アカウントでログインする（2要素認証含む）
    2. ログインが完了するとリダイレクトを自動で捕捉し、refresh_tokenを表示する

取得したrefresh tokenの扱いは get_pixiv_refresh_token.py と同じです
（GitHub Secretsの PIXIV_REFRESH_TOKEN へ登録し、チャットやコミットには入れない）。
"""

import argparse
import base64
import hashlib
import secrets
import urllib.parse
from datetime import datetime, timezone

import requests

# pixiv公式モバイルアプリの公開クライアント情報（pixivpy3と同一のもの）
CLIENT_ID = "MOBrBDS8blbauoSck0ZfDbtuzpyT"
CLIENT_SECRET = "lsACyCD94FhDUtGTXi3QzcFE2uU1hqtDaKeqrdwj"
HASH_SECRET = "28c1fdd170a5204386cb1313c7077b34f83e4aaf4aa829ce78c231e05b0bae2c"

LOGIN_URL = "https://app-api.pixiv.net/web/v1/login"
AUTH_TOKEN_URL = "https://oauth.secure.pixiv.net/auth/token"
REDIRECT_URI = "https://app-api.pixiv.net/web/v1/users/auth/pixiv/callback"


def _s256(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")


def _extract_code_from_url(url: str) -> str | None:
    if "code=" not in url:
        return None
    values = urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("code")
    return values[0] if values else None


def _exchange_code(code: str, code_verifier: str) -> str | None:
    local_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    headers = {
        "x-client-time": local_time,
        "x-client-hash": hashlib.md5((local_time + HASH_SECRET).encode("utf-8")).hexdigest(),
        "app-os": "ios",
        "app-os-version": "14.6",
        "user-agent": "PixivIOSApp/7.13.3 (iOS 14.6; iPhone13,2)",
    }
    response = requests.post(
        AUTH_TOKEN_URL,
        data={
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "include_policy": "true",
            "redirect_uri": REDIRECT_URI,
        },
        headers=headers,
        timeout=30,
    )
    if response.status_code != 200:
        print(f"トークン取得に失敗しました (HTTP {response.status_code}): {response.text}")
        return None
    return response.json().get("refresh_token")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="pixivのrefresh tokenをブラウザの遷移から自動捕捉して取得する"
    )
    parser.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("playwrightがインストールされていません。次を実行してください:")
        print("  .venv/bin/python -m pip install playwright")
        print("  .venv/bin/python -m playwright install chromium")
        return 1

    code_verifier = secrets.token_urlsafe(32)
    code_challenge = _s256(code_verifier.encode("ascii"))
    login_params = {
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "client": "pixiv-android",
    }
    login_url = f"{LOGIN_URL}?{urllib.parse.urlencode(login_params)}"

    captured: dict[str, str] = {}

    def capture(url: str) -> None:
        if captured:
            return
        code = _extract_code_from_url(url)
        if code:
            captured["code"] = code

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=False, channel="chrome")
        except Exception:
            browser = p.chromium.launch(headless=False)
        page = browser.new_page()
        page.on("request", lambda req: capture(req.url))
        page.on("framenavigated", lambda frame: capture(frame.url))

        print("ブラウザでpixivのログイン画面を開きます。収集用アカウントでログインしてください。")
        print("ログイン完了後、リダイレクトを自動で捕捉してトークンを取得します。")
        try:
            page.goto(login_url, timeout=60000)
        except Exception:
            # pixiv:// へのリダイレクトで遷移エラーになるのが正常なケースがある
            pass

        # ログイン完了（リダイレクト発生）まで最大3分待つ
        for _ in range(360):
            if captured:
                break
            try:
                capture(page.url)
                page.wait_for_timeout(500)
            except Exception:
                pass

        browser.close()

    if not captured:
        print("認可コードを捕捉できませんでした。ログインが完了していない可能性があります。")
        return 1

    refresh_token = _exchange_code(captured["code"], code_verifier)
    if not refresh_token:
        print("codeの期限切れの可能性があります。スクリプトを再実行してください。")
        return 1

    print("\n取得できました。GitHub Secretsの PIXIV_REFRESH_TOKEN に登録してください。")
    print("(この値はチャットやコミットに貼らないでください)")
    print(f"\n{refresh_token}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
