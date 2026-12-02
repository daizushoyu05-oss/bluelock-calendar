import feedparser, re, hashlib, urllib.parse, json, os, sys, time
import html as htmllib
import requests
from datetime import date, timedelta

sys.stdout.reconfigure(line_buffering=True)
START = time.time()
TOTAL_SECONDS = 900  # 全体でこの秒数を超えたら、残りはあきらめる


def time_left():
    return TOTAL_SECONDS - (time.time() - START)


QUERIES = ["ブルーロック 発売", "ブルーロック 予約", "ブルーロック 開催",
           "ブルーロック 決定", "ブルーロック アニメ",
           "ブルーロック イベント", "ブルーロック コラボ"]

# アニメ!アニメ!の「ブルーロック」一覧ページ（新しい記事が上）
ANIME_URL = ("https://animeanime.jp/special/1819/recent/"
             "%E3%83%96%E3%83%AB%E3%83%BC%E3%83%AD%E3%83%83%E3%82%AF")
ANIME_PAGES = 2  # 何ページ目まで読むか

# 見出しにこの言葉があったらAIに渡さず除外（Googleニュースの記事だけ。自由に追加OK）
EXCLUDE = ["舞台", "実写", "THE STAGE", "ミュージカル", "綱啓永", "高橋", "菊池"]

# Geminiに渡す記事の最大数
MAX_ARTICLES = 60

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

# Geminiが失敗した日の「従来の方法」で、予定名を短くする言葉
SHORT = ["アニメイトカフェ", "コラボカフェ", "ローソン", "ポップアップ",
         "一番くじ", "ガチャ", "フェア", "カフェ",
         "コミックス", "単行本", "Blu-ray", "DVD"]

# 従来の方法のタイトルに【予約】などの括弧をつけるか
# False: 「アニメイトカフェ予約」  True: 「【予約】ブルーロック アニメイトカフェ」
USE_BRACKETS = False

# 予定名の末尾につける識別用の空白文字
MARK = "\u3164"
KINDS = ("予約", "発売", "イベント")

API_KEY = os.environ.get("GEMINI_API_KEY", "")

PROMPT_A = """今日は__TODAY__です。以下は、アニメ「ブルーロック」に関するニュース記事の一覧です。
各行は「番号|公開日|見出し（と、記事の冒頭の概要）」です。公開日は、記事が出た日で、予定の日付ではありません。

見出しと概要から、グッズ・書籍・Blu-ray・イベント・コラボ・カフェ・くじなどの予定を抜き出し、JSONだけで返してください。
日付が確定しているものは "events"、月までしか分からないものは "undated" に入れてください。

ルール:
- 舞台、実写、ドラマ、俳優の話題は除外
- アニメ本編の放送・配信は除外
- 日付も月も書かれていない情報は、どちらにも入れない
- 見出しと概要に書かれていないことは推測しない
- 概要に書かれた日付・期間・場所・受注開始日なども使う
- 1つの記事から複数の予定を作ってよい（予約開始日は日付が確定、発売は「下旬」など、という場合は、予約を events、発売を undated に入れる）
- 同じ内容の重複は1つにまとめる
- 年が書かれていなければ公開日から推定する
- name: 短く。グッズ名・商品名・イベント名・店名だけ。「予約」「発売」は含めない
  例: まるほぺ / ウエハース / 単行本41巻 / アニメイトカフェ / カラオケBanBan
- kind: 予約開始・受注開始なら"予約"、発売なら"発売"、イベント・カフェ・ポップアップ等なら"イベント"
- events の項目
  - start: 開始日 YYYY-MM-DD、end: 終了日 YYYY-MM-DD（1日だけならnull）
  - place: 場所（書かれている場合のみ、なければnull）
  - note: 1行の概要（なければnull）
- undated の項目
  - month: 月 YYYY-MM
  - when: 「上旬」「中旬」「下旬」「月内」など、書かれた表現（なければnull）
- article: 元になった記事の番号

返す形式:
{"events":[{"article":0,"name":"","kind":"","start":"","end":null,"place":null,"note":null}],
 "undated":[{"article":0,"name":"","kind":"","month":"","when":null}]}

記事一覧:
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
UA = {"User-Agent": "Mozilla/5.0 (compatible; bluelock-calendar)"}

# ---- 記事あつめ①：Googleニュース ----
gn_articles = {}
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
        gn_articles[e.link] = (title, pub)

# ---- 記事あつめ②：アニメ!アニメ!（見出し＋冒頭の概要） ----
ani_articles = {}
ART_RE = re.compile(r"/article/(\d{4})/(\d{2})/(\d{2})/\d+\.html")
for page in range(1, ANIME_PAGES + 1):
    url = ANIME_URL + ("" if page == 1 else "?page=" + str(page))
    try:
        resp = requests.get(url, headers=UA, timeout=20)
        print("アニメ!アニメ! ページ", page, "| 状態:", resp.status_code)
        if resp.status_code != 200:
            continue
        page_html = resp.text
    except Exception as ex:
        print("アニメ!アニメ! ページ", page, "| 失敗:", str(ex)[:100])
        continue
    found = {}
    for href, inner in re.findall(r'<a\s[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                                  page_html, flags=re.S):
        m = ART_RE.search(href)
        if not m:
            continue
        link = urllib.parse.urljoin("https://animeanime.jp/", href)
        text = htmllib.unescape(re.sub(r"<[^>]+>", " ", inner))
        text = re.sub(r"\d{4}\.\d{1,2}\.\d{1,2}\s+[A-Za-z]{3}\s+\d{1,2}:\d{2}",
                      " ", text)
        text = re.sub(r"\s+", " ", text).replace(" 画像 ", " ").strip()
        if not text:
            continue
        pub = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        found.setdefault(link, (pub, []))
        if text not in found[link][1]:
            found[link][1].append(text)
    for link, (pub, texts) in found.items():
        joined = " ".join(texts)
        if "ブルーロック" not in joined:
            continue
        if pub < today - timedelta(days=60):
            continue
        ani_articles[link] = (joined[:350], pub)
print("アニメ!アニメ!の記事:", len(ani_articles), "件")

# Googleニュースの記事のうち、アニメ!アニメ!と同じものは省く
ani_texts = [t for (t, p) in ani_articles.values()]


def covered(title):
    key = title[:18]
    return any(key in t for t in ani_texts)


gn_all = sorted(gn_articles.items(), key=lambda kv: kv[1][1], reverse=True)
gn_new = [(l, tp) for (l, tp) in gn_all if not covered(tp[0])]

all_items = sorted(list(ani_articles.items()) + gn_new,
                   key=lambda kv: kv[1][1], reverse=True)
items = all_items[:MAX_ARTICLES]
print(len(gn_all), "件のGoogleニュース記事、合計", len(all_items),
      "件のうちGeminiに送るのは", len(items), "件")

# 記事が0件のときは、古いbluelock.icsを残すためここで止める
if not items:
    print("記事が取れなかったので、カレンダーは更新しません")
    sys.exit(1)


def esc(s):
    return (str(s).replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def write_ics(evs, months):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//bluelock-calendar//JP",
             "X-WR-CALNAME:ブルーロック情報"]
    for key, v in evs.items():
        uid = hashlib.md5("|".join(map(str, key)).encode()).hexdigest()
        end = v["last"] + timedelta(days=1)
        lines += ["BEGIN:VEVENT", f"UID:{uid}@bluelock",
                  f"DTSTAMP:{today:%Y%m%d}T000000Z",
                  f"DTSTART;VALUE=DATE:{v['d']:%Y%m%d}",
                  f"DTEND;VALUE=DATE:{end:%Y%m%d}",
                  "SUMMARY:" + esc(v["summary"]) + MARK]
        if v["place"]:
            lines.append("LOCATION:" + esc(v["place"]))
        if v["desc"]:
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


def build_old(old_items):
    """Gemini版を始める前の方法：見出しの日付を読む（Googleニュースだけ）"""
    out = {}
    seen = set()
    for link, (title, pub) in old_items:
        # 期間（12月1日〜25日 など）を先に探す
        r = re.search(
            r"(\d{1,2})月(\d{1,2})日\s*[〜～~\-–]\s*(?:(\d{1,2})月)?(\d{1,2})日?",
            title)
        if r:
            sm, sd = int(r.group(1)), int(r.group(2))
            em = int(r.group(3)) if r.group(3) else sm
            ed = int(r.group(4))
        else:
            m = re.search(r"(\d{1,2})月(\d{1,2})日", title)
            if not m:
                continue
            sm, sd = int(m.group(1)), int(m.group(2))
            em, ed = sm, sd

        y = re.search(r"(20\d{2})年", title)
        year = int(y.group(1)) if y else pub.year
        try:
            d = date(year, sm, sd)
            if not y and d < pub - timedelta(days=30):
                year += 1
                d = date(year, sm, sd)
            last = date(year, em, ed)
            if last < d:
                last = date(year + 1, em, ed)
        except ValueError:
            continue
        if last < today - timedelta(days=7):
            continue

        name = next((w for w in SHORT if w in title), None)
        if USE_BRACKETS:
            tag = ("予約" if "予約" in title
                   else "発売" if "発売" in title else "開催")
            summary = (f"【{tag}】ブルーロック {name}" if name
                       else f"【{tag}】{title}")
        else:
            suffix = ("予約" if "予約" in title
                      else "発売" if "発売" in title else "")
            summary = (name + suffix) if name else title

        if (d, summary) in seen:
            continue
        seen.add((d, summary))
        out[(link,)] = dict(d=d, last=last, summary=summary,
                            place=None, desc="", link=link)
    return out


def run_fallback(reason):
    print(reason)
    print("従来の方法で作ります")
    old = build_old(gn_all)
    if not old:
        print("従来の方法でも予定が0件だったので、カレンダーは更新しません")
        sys.exit(1)
    write_ics(old, {})
    print(len(old), "件のイベントを書き出しました（従来の方法）")
    sys.exit(0)


def ask(prompt, search=False):
    for model in MODELS:
        if time_left() < 60:
            print("時間が足りないので中止します")
            return None
        url = ("https://generativelanguage.googleapis.com/v1beta/models/"
               + model + ":generateContent")
        body = {"contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0,
                                     "maxOutputTokens": 8192}}
        if search:
            body["tools"] = [{"google_search": {}}]
        else:
            body["generationConfig"]["responseMimeType"] = "application/json"
        try:
            r = requests.post(
                url,
                headers={"x-goog-api-key": API_KEY,
                         "Content-Type": "application/json"},
                json=body, timeout=90)
        except requests.RequestException as ex:
            print("  失敗:", model, str(ex)[:120])
            continue  # 返事が来ないモデルは次へ
        if r.status_code == 200:
            try:
                parts = r.json()["candidates"][0]["content"]["parts"]
                text = "".join(x.get("text", "") for x in parts).strip()
                a, b = text.find("{"), text.rfind("}")
                data = json.loads(text[a:b + 1])
                print("使用モデル:", model, "(検索あり)" if search else "")
                return data
            except Exception as ex:
                print("  失敗:", model, "返答を読めませんでした", str(ex)[:100])
                continue
        print("  失敗:", model, "HTTP", r.status_code,
              r.text.replace("\n", " ")[:160])
        if search and r.status_code == 429:
            break  # 検索の利用枠が足りないときは、ほかのモデルも試さない
    print("Gemini失敗: 全部のモデルで失敗しました")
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
        parts = [ev.get("note"), "記事: " + title[:50], link]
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


# ---- 1段目：ニュースの見出しと概要（まとめて1回） ----
if not API_KEY:
    run_fallback("GEMINI_API_KEY が見つかりません")

listing = "\n".join(
    f"{n}|{pub}|{title}" for n, (link, (title, pub)) in enumerate(items))
res = ask(PROMPT_A.replace("__TODAY__", str(today))
          .replace("__ARTICLES__", listing))

if res is None:
    run_fallback("Gemini版が失敗しました")

for ev in res.get("events", []):
    try:
        link, (title, pub) = items[int(ev["article"])]
    except Exception:
        continue
    add_event(ev, link, title, False)
for ev in res.get("undated", []):
    add_pending(ev)

n1 = len(events)
print("1段目（見出し・概要）:", n1, "件")

if n1 == 0 and not pending:
    run_fallback("Geminiは成功しましたが、予定が1件も取れませんでした")

# ---- 2段目：Google検索で補完（失敗しても止めない） ----
for theme in THEMES:
    if time_left() < 200:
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

write_ics(events, months)
print(len(events), "件のイベントを書き出しました（Gemini版）")
