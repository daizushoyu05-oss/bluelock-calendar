import requests

URLS = [
    ("公式ニュース", "https://tv.bluelock-pr.com/news/"),
    ("j-hobby 検索", "https://j-hobby.net/?s=%E3%83%96%E3%83%AB%E3%83%BC%E3%83%AD%E3%83%83%E3%82%AF&orderby=date"),
    ("アニメ!アニメ! 記事", "https://animeanime.jp/article/2026/07/11/100967.html"),
    ("ゲームペディア 記事", "https://premium.gamepedia.jp/hobby/archives/132807"),
    ("アニメイト フェア", "https://www.animate-onlineshop.jp/contents/fair_event/detail.php?id=115374"),
]
UA = {"User-Agent": "Mozilla/5.0 (compatible; bluelock-calendar)"}

for name, url in URLS:
    try:
        r = requests.get(url, headers=UA, timeout=20)
        t = r.text
        print(name, "| 状態:", r.status_code, "| 文字数:", len(t),
              "| ブルーロックを含む:", "ブルーロック" in t)
    except Exception as ex:
        print(name, "| 失敗:", str(ex)[:100])
