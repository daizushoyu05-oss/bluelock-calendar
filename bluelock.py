import feedparser, re, hashlib, urllib.parse, json, os, sys, time
import requests
from datetime import date, timedelta

sys.stdout.reconfigure(line_buffering=True)
START = time.time()
TOTAL_SECONDS = 900  # 全体でこの秒数を超えたら、検索はあきらめる


def time_left():
    return TOTAL_SECONDS - (time.time() - START)


QUERIES = ["ブルーロック 発売", "ブルーロック 予約", "ブルーロック 開催",
           "ブルーロック 決定", "ブルーロック アニメ",
           "ブルーロック イベント", "ブルーロック コラボ"]

# 見出しにこの言葉があったらAIに渡さず除外（自由に追加OK）
EXCLUDE = ["舞台", "実写", "THE STAGE", "ミュージカル", "綱啓永", "高橋", "菊池"]

# 使うモデル名（上から順に試す）
MODELS = ["gemini-3.5-flash", "gemini-3.6-flash",
          "gemini-3.7-flash", "gemini-3.8-flash"]

# 2段目の検索テーマ（自由に追加OK。増やすと検索回数も増えます）
THEMES = [
    "単行本・Blu-ray・DVD・CD・ゲームなど、書籍や映像・音楽の発売",
    "コラボカフェ・ポップアップストア・展示・コラボキャンペーンなど、店舗や企業とのイベント",
    "新しいグッズの予約・受注・通販（食品・食玩・雑貨・くじなど、どこの店・企業でも）",
    "AGFなど毎年開かれるイベントへの出展と、イベント後の事後通販",
]

# お試し：検索を1回だけにする（元に戻すときは、この1行を消す）
THEMES = THEMES[:1]

# 予定名の末尾につける識別用の空白文字
MARK = "\u3164"
KINDS = ("予約", "発売", "イベント")

API_KEY = os.environ.get("GEMINI_API_KEY", "")
if not API_KEY:
    print("GEMINI_API_KEY が見つかりません")
    sys.exit(1)

PROMPT_A = """今日は__TODAY__です。以下は、アニメ「ブルーロック」に関するニュース記事の見出し一覧です。
各行は「番号|公開日|見出し」です。

見出しから、グッズ・書籍・Blu-ray・イベント・コラボ・カフェ・くじなどの予定を抜き出し、JSONだけで返してください。
日付が確定しているものは "events"、月までしか分からないものは "undated" に入れてください。

ルール:
- 舞台、実写、ドラマ、俳優の話題は除外
- アニメ本編の放送・配信は除外
- 日付も月も書かれていない情報は、どちらにも入れない
- 見出しに書かれていないことは推測しない
- 1つの記事から複数の予定を作ってよい（予約開始日は日付が確定、発売は「下旬」など、という場合は、予約を events、発売を undated に入れる）
- 同じ内容の重複は1つにまとめる
- 年が書かれていなければ公開日から推定する
- name: 短く。グッズ名・商品名・イベント名・店名だけ。「予約」「発売」は含めない
  例: まるほぺ / ウエハース / 単行本41巻 / アニメイトカフェ / カラオケBanBan
- kind: 予約開始なら"予約"、発売なら"発売"、イベント・カフェ・ポップアップ等なら"イベント"
- events の項目
  - start: 開始日 YYYY-MM-DD、end: 終了日 YYYY-MM-DD（1日だけならnull）
  - place: 場所（見出しに書かれている場合のみ、なければnull）
  - note: 1行の概要（なければnull）
- undated の項目
  - month: 月 YYYY-MM
  - when: 「上旬」「中旬」「下旬」「月内」など、見出しに書かれた表現（なければnull）
- article: 元になった記事の番号

返す形式:
{"events":[{"article":0,"name":"","kind":"","start":"","end":null,"place":null,"note":null}],
 "undated":[{"article":0,"name":"","kind":"","month":"","when":null}]}

見出し一覧:
__ARTICLES__
"""

PROMPT_B = """今日は__TODAY__です。Google検索を使って、アニメ「ブルーロック」の、今日以降に始まる、または現在開催・販売中の「__THEME__」を調べ、JSONだけで返してください。

ルール:
- 公式サイト、公式アカウント、ショップの商品ページ、信頼できるニュースの情報だけを使う
- 舞台、実写、ドラマ、俳優の話題は除外
- 分からないことは推測せず、null にする
- 別の作品の情報を混ぜない
- 日付が確定しているものは "events"、月までしか分からないものは "undated" に入れる。日付も月も分からないものは入れない
- 最大15件まで
- name: 短く。グッズ名・商品名・イベント名・店名だけ。「予約」「発売」は含めない
  例: まるほぺ / ウエハース / 単行本41巻 / アニメイトカフェ / カラオケBanBan
- kind: 予約開始・受注開始なら"予約"、発売・販売開始なら"発売"、イベント・カフェ・ポップアップ・展示等なら"イベント"
- events の項目
  - start: 開始日 YYYY-MM-DD、end: 終了日 YYYY-MM-DD（1日だけ、または不明ならnull）
  - place: 場所（分かる場合のみ、なければnull）
  - note: 1〜2行の概要。内容・価格・特典など（なければnull）
  - source: 情報源のURL（分かる場合のみ、なければnull）
- undated の項目
  - month: 月 YYYY-MM
  - when: 「上旬」「中旬」「下旬」「月内」など（なければnull）

返す形式:
{"events":[{"name":"","kind":"","start":"","end":null,"place":null,"note":null,"source":null}],
 "undated":[{"name":"","kind":"","month":"","when":null}]}
"""

today = date.today()
articles = {}

for q in QUERIES:
    url = ("https://news.google.com/rss/search?q="
           + urllib.parse.quote(q) + "&hl=ja&gl=JP&ceid=JP:ja")
    for e in feedparser.parse(url).entries:
        title = re.sub(r"\s[-－–—]\s[^-－–—]*$", "", e.title)
        if "ブルーロック" not in title:
            continue
        if any(w in title for w in EXCLUDE):
            continue
        p = e.get("published_parsed")
        if not p:
            continue
        pub = date(p[0], p[1], p[2])
        if pub < today - timedelta(days=60):
            continue
        articles[e.link] = (title, pub)

items = list(articles.items())
print(len(items), "件の記事を見つけました")

# 記事が0件のときは、古いbluelock.icsを残すため、ここで止める
if not items:
    print("記事が取れなかったので、カレンダーは更新しません")
    sys.exit(1)


def ask(prompt, search=False):
    last = ""
    for model in MODELS:
        if search and time_left() < 60:
            print("時間が足りないので中止します")
            return None
        url = ("https://generativelanguage.googleapis.com/v1beta/models/"
               + model + ":generateContent")
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0}}
        if search:
            body["tools"] = [{"google_search": {}}]
        else:
            body["generationConfig"]["responseMimeType"] = "application/json"
        for attempt in range(2):
            try:
                r = requests.post(
                    url,
                    headers={"x-goog-api-key": API_KEY,
                             "Content-Type": "application/json"},
                    json=body, timeout=120)
            except requests.RequestException as ex:
                last = model + ": " + str(ex)[:150]
                if search:
                    break  # 検索は、返事が来ないモデルは次へ
                time.sleep(5)
                continue
            if r.status_code == 200:
                try:
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    text = "".join(x.get("text", "") for x in parts).strip()
                    a, b = text.find("{"), text.rfind("}")
                    data = json.loads(text[a:b + 1])
                    print("使用モデル:", model, "(検索あり)" if search else "")
                    return data
                except Exception as ex:
                    last = model + ": 返答を読めませんでした " + str(ex)[:100]
                    break
            last = model + ": HTTP " + str(r.status_code) + " " + r.text[:200]
            if r.status_code in (429, 500, 503) and attempt == 0:
                time.sleep(20)
                continue
            break
    print("Gemini失敗:", last)
    return None


events = {}
pending = {}   # 日付未定: (name, kind, "YYYY-MM") -> when


def clean_name(s):
    return re.sub(r"(予約開始|予約|発売)$", "", str(s).strip())


def add_event(ev, link, title, from_search):
    try:
        name = clean_name(ev["name"])
        kind = ev["kind"]
        d = date.fromisoformat(ev["start"])
        last = date.fromisoformat(ev["end"]) if ev.get("end") else d
    except Exception:
        return
    if not name or kind not in KINDS:
        return
    if last < d:
        last = d
    if last < today - timedelta(days=7):
        return
    key = (name, kind, d)
    if key in events:
        return
    if from_search:
        # 見出しから作った予定と同じものは、追加しない
        for (n2, k2, d2) in events:
            if k2 == kind and (name in n2 or n2 in name) and abs((d - d2).days) <= 7:
                return
        src = ev.get("source") or ""
        link = src if src.startswith("http") else ""
        parts = ["【検索で補完・要確認】", ev.get("note"),
                 ("情報源: " + link) if link else None]
    else:
        parts = [ev.get("note"), "記事: " + title, link]
    summary = name + (kind if kind in ("予約", "発売") else "")
    events[key] = dict(d=d, last=last, summary=summary,
                       place=ev.get("place"),
                       desc="\n".join(x for x in parts if x), link=link)


def add_pending(ev):
    try:
        name = clean_name(ev["name"])
        kind = ev["kind"]
        month = str(ev["month"])[:7]
        date.fromisoformat(month + "-01")
        when = str(ev.get("when") or "").strip()
    except Exception:
        return
    if not name or kind not in KINDS:
        return
    if month < today.strftime("%Y-%m"):
        return
    pending[(name, kind, month)] = when


# ---- 1段目：ニュースの見出し ----
failed = False
for i in range(0, len(items), 25):
    chunk = items[i:i + 25]
    listing = "\n".join(
        f"{n}|{pub}|{title}" for n, (link, (title, pub)) in enumerate(chunk))
    prompt = PROMPT_A.replace("__TODAY__", str(today)).replace("__ARTICLES__", listing)
    res = ask(prompt)
    if res is None:
        failed = True
        continue
    for ev in res.get("events", []):
        try:
            link, (title, pub) = chunk[int(ev["article"])]
        except Exception:
            continue
        add_event(ev, link, title, False)
    for ev in res.get("undated", []):
        add_pending(ev)

# 失敗したときは古いbluelock.icsを残すため、ここで止める
if failed:
    print("Geminiの処理に失敗したので、カレンダーは更新しません")
    sys.exit(1)

n1 = len(events)
print("1段目（見出し）:", n1, "件")

# ---- 2段目：Google検索で補完（失敗しても止めない） ----
for theme in THEMES:
    if time_left() < 150:
        print("時間が足りないので、残りの検索は行いません")
        break
    res = ask(PROMPT_B.replace("__TODAY__", str(today))
              .replace("__THEME__", theme), search=True)
    if res is None:
        print("検索に失敗したテーマ:", theme[:20])
        continue
    for ev in res.get("events", []):
        add_event(ev, "", "", True)
    for ev in res.get("undated", []):
        add_pending(ev)
    time.sleep(3)

print("2段目（検索）で追加:", len(events) - n1, "件")

# 日付が確定した予定と重なるものは、月のメモから外す
months = {}
for (name, kind, month), when in pending.items():
    if any(k2 == kind and (name in n2 or n2 in name) for (n2, k2, d2) in events):
        continue
    label = name + (kind if kind in ("予約", "発売") else "")
    m = int(month[5:7])
    line = f"・{label}（{m}月{when}）" if when else f"・{label}（{m}月・日付未定）"
    months.setdefault(month, []).append(line)
print("日付未定のメモ:", sum(len(v) for v in months.values()), "件")


def esc(s):
    return (str(s).replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
         "PRODID:-//bluelock-calendar//JP",
         "X-WR-CALNAME:ブルーロック情報"]
for key, v in events.items():
    uid = hashlib.md5("|".join(map(str, key)).encode()).hexdigest()
    end = v["last"] + timedelta(days=1)
    lines += ["BEGIN:VEVENT", f"UID:{uid}@bluelock",
              f"DTSTAMP:{today:%Y%m%d}T000000Z",
              f"DTSTART;VALUE=DATE:{v['d']:%Y%m%d}",
              f"DTEND;VALUE=DATE:{end:%Y%m%d}",
              "SUMMARY:" + esc(v["summary"]) + MARK]
    if v["place"]:
        lines.append("LOCATION:" + esc(v["place"]))
    lines.append("DESCRIPTION:" + esc(v["desc"]))
    if v["link"]:
        lines.append("URL:" + v["link"])
    lines.append("END:VEVENT")

# 日付未定のメモ（月ごとに1つ、その月の1日）
for month, memo in sorted(months.items()):
    d = date.fromisoformat(month + "-01")
    end = d + timedelta(days=1)
    uid = hashlib.md5(("monthly|" + month).encode()).hexdigest()
    lines += ["BEGIN:VEVENT", f"UID:{uid}@bluelock",
              f"DTSTAMP:{today:%Y%m%d}T000000Z",
              f"DTSTART;VALUE=DATE:{d:%Y%m%d}",
              f"DTEND;VALUE=DATE:{end:%Y%m%d}",
              "SUMMARY:" + esc(f"【日付未定】{int(month[5:7])}月分") + MARK,
              "DESCRIPTION:" + esc("\n".join(memo)),
              "END:VEVENT"]
lines.append("END:VCALENDAR")

with open("bluelock.ics", "w", encoding="utf-8", newline="") as f:
    f.write("\r\n".join(lines) + "\r\n")

print(len(events), "件のイベントを書き出しました")
