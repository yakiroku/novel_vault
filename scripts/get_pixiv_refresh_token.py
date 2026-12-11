"""
pixivのrefresh tokenを1回だけ取得するための手動実行用スクリプト。

pixivpy3（App API）で使うrefresh tokenは、パスワードログインではなく
OAuth（PKCE）のログインで取得します。このスクリプトはログイン用URLを
ブラウザで開き、ログイン後に発行される認可コード（code）を
oauth.secure.pixiv.net/auth/token と交換して refresh_token を表示します。

使い方:
    python scripts/get_pixiv_refresh_token.py

    1. ブラウザでpixivのログインページが開くので、収集用アカウントでログインする
    2. ログイン後、コールバックURL（.../callback?state=...&code=...）のページに
       遷移します。アドレスバーから code の値（またはURL全体）をコピーする
       ※ code の有効期限は短い（目安30秒）ため、素早く貼り付けること
    3. プロンプトに貼り付けてEnterを押すと refresh_token が表示される

取得したrefresh tokenの扱い:
    - GitHubリポジトリの Settings > Secrets and variables > Actions に
      PIXIV_REFRESH_TOKEN として登録する
    - ローカルで試す場合は .env に PIXIV_REFRESH_TOKEN=... と書く（.envは非公開）
    - refresh tokenはパスワードと同等の権限を持つため、コミット・チャット送信厳禁
    - 表示されたトークンをファイルへは自動保存しません

--url-only を付けると、ブラウザを自動で開かずログイン用URLだけを表示します。
"""

import argparse
import base64
import hashlib
import secrets
import sys
import urllib.parse
import webbrowser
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


def _extract_code(text: str) -> str:
    """入力された文字列からcodeを取り出す（URL全体が貼られた場合にも対応）"""
    text = text.strip()
    if "code=" in text:
        query = urllib.parse.urlparse(text).query
        values = urllib.parse.parse_qs(query).get("code")
        if values:
            return values[0]
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description="pixivのrefresh tokenを取得する")
    parser.add_argument(
        "--url-only",
        action="store_true",
        help="ブラウザを開かず、ログイン用URLだけを表示する",
    )
    args = parser.parse_args()

    code_verifier = secrets.token_urlsafe(32)
    code_challenge = _s256(code_verifier.encode("ascii"))
    login_params = {
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "client": "pixiv-android",
    }
    login_url = f"{LOGIN_URL}?{urllib.parse.urlencode(login_params)}"

    print("pixivのログインページを開きます。収集用アカウントでログインしてください。")
    print("ログイン後、アドレスバーのURL（...&code=...）からcodeをコピーして貼り付けてください。")
    print("codeの有効期限は短いため、ログインしたらすぐコピーしてください。")
    if args.url_only:
        print(f"\n{login_url}\n")
    else:
        webbrowser.open(login_url)

    pasted = input("\ncode（またはコールバックURL全体）: ").strip()
    code = _extract_code(pasted)
    if not code:
        print("codeが入力されませんでした。", file=sys.stderr)
        return 1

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
        print(
            f"トークン取得に失敗しました (HTTP {response.status_code}): {response.text}",
            file=sys.stderr,
        )
        print("codeの期限切れの可能性があります。スクリプトを再実行してください。", file=sys.stderr)
        return 1

    refresh_token = response.json().get("refresh_token")
    if not refresh_token:
        print(f"レスポンスにrefresh_tokenがありません: {response.text}", file=sys.stderr)
        return 1

    print("\n取得できました。GitHub Secretsの PIXIV_REFRESH_TOKEN に登録してください。")
    print("(この値はチャットやコミットに貼らないでください)")
    print(f"\n{refresh_token}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
