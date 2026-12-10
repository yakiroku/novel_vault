import requests


class NocturneHelper:
    # リクエストごとに新しい接続を作らず、同一Sessionで接続を再利用する
    _session: requests.Session | None = None

    @staticmethod
    def request(url: str) -> requests.Response:
        if NocturneHelper._session is None:
            session = requests.Session()
            session.headers.update(
                {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.36"
                }
            )
            NocturneHelper._session = session

        # ブラウザから取得したクッキーをここに追加
        cookies = {
            "over18": "yes",  # 例: "session_id": "abcd1234"
            # 必要なクッキーをすべて追加
        }

        return NocturneHelper._session.get(url, cookies=cookies, timeout=10)
