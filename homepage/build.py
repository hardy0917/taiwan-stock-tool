"""產生公開的介紹網站（GitHub Pages）：python homepage/build.py [--deploy]

成績直接讀回測結果檔，不手抄。頁面只放規則和彙總統計，不放股價、個股代號或名單：
行情資料的來源網站大多不准轉載。輸出在 homepage/dist/（不進版控）；--deploy 會推到 gh-pages 分支。
"""
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = "https://github.com/hardy0917/taiwan-stock-tool"
load = lambda p: json.loads((ROOT / p).read_text(encoding="utf-8"))
M, S, G = load("radar/methods_stats.json"), load("radar/strategy_stats.json"), load("signal_stats.json")["rules"]
C = load("radar/compare_stats.json")
PERIODS = M["periods"]

# 舊配對（程式已移除）：近 60 天選配對，重跑 2018～2026（2026-12-25），報酬以兩邊總投入計
OLD_PAIR = dict(win=(39, 38, 38), avg=(-0.00299, -0.00597, -0.00747))
# 今日進場訊號往回補算 60 個交易日（signal_track 的 past），2026-12-24
TRACK = dict(range="2026/9/24～12/23", n=903, avg=-7.3, base=-5.5)

pct = lambda x: f"{x * 100:.0f}%"
num = lambda x: ("+" if x > 0 else "−") + f"{abs(x) * 100:.1f}"
span = lambda v, f, unit="": (lambda a, b: f"{a}{unit}" if a == b else f"{a}～{b.lstrip('+−')}{unit}")(*map(f, sorted(v, key=abs)[::len(v) - 1]))


def rows():
    P = lambda k: [M[k]["periods"][p["key"]]["avg"] for p in PERIODS]
    R = lambda k: [S["rules"][k][x]["avg"] for x in ("holdout", "research")]
    E = lambda t: next([x[y]["avg"] for y in ("holdout", "research")] for x in S["existing"] if t in x["label"])
    D = lambda k, r: [G[k][r][x]["avg"] / 100 for x in ("a", "b")]
    out = [("處置股一多一空", "使用中", P("pair")), ("處置股做多", "使用中", P("disposal")), ("營收強勢股", "使用中", P("revenue")),
           ("處置前強勢股", "使用中", R("disposal")), ("投信認養股拉回", "沒通過，移除", R("trust")),
           ("超跌反彈（日 K）", "證據還不夠", D("1d", "rebound")), ("順勢突破（日 K）", "證據還不夠", D("1d", "breakout")), ("順勢突破（60 分 K）", "證據還不夠", D("60m", "breakout")),
           ("多空配對（舊版）", "移除", OLD_PAIR["avg"]), ("放空篩選", "移除", E("放空篩選")), ("高點反轉黑 K 放空", "移除", E("高點反轉")),
           ("法人買超", "只用來篩選", E("法人買超")), ("選股篩選", "只用來篩選", E("選股篩選")),
           ("開盤突破（5 分 K）", "不單獨使用", D("5m", "breakout")), ("轉弱跌破放空（日 K）", "只提醒避開", D("1d", "breakdown"))]
    for n, _, v in out:
        assert min(v) > 0 or max(v) < 0, f"{n} 有賺有賠，主圖要改畫法"
    return sorted(out, key=lambda r: -sum(r[2]) / len(r[2]))


def chart():
    top, R = 8.0, rows()
    html = ""
    for up in (True, False):
        part = [r for r in R if (r[2][0] > 0) == up]
        side, w = "left" if up else "right", lambda x: abs(x) * 100 / top * 100
        names = f'<div class="nm{"" if up else " neg"}"><h2>{"平均賺錢的方法" if up else "平均賠錢的方法"}</h2>' + "".join(f'<div class="row"><small>{s}</small><span>{n}</span></div>' for n, s, _ in part) + "</div>"
        marks = f'<div class="{"fu" if up else "fd"}"><h2>平均每筆{"賺" if up else "賠"}多少</h2>'
        for n, _, v in part:
            a, b = min(map(w, v)), max(map(w, v))
            dots = "".join(f'<span class="dot" style="{side}:calc({w(x):.1f}% + 12px){"" if up else ";margin:0 -6px 0 0"}"></span>' for x in v)
            marks += f'<div class="row"><span class="rg" style="{side}:calc({a:.1f}% + 12px);width:{b - a:.1f}%"></span>{dots}<span class="vl" style="{side}:calc({b:.1f}% + 26px)">{span(v, num, "%")}</span></div>'
        html += names + marks + "</div>" if up else marks + "</div>" + names
    return html


def bars(k):
    X = [M[k]["periods"][p["key"]] for p in PERIODS]
    head = f'<div class="big"><div><b>{span([x["win"] for x in X], lambda v: f"{v * 100:.0f}", "%")}</b><span>三段期間的勝率</span></div><div><b class="up">{span([x["avg"] for x in X], num, "%")}</b><span>平均每筆</span></div><div><b class="down">−{abs(min(x["worst"] for x in X)) * 100:.0f}%</b><span>最慘一筆</span></div></div>'
    if k == "pair":
        bar = lambda x, t, c="": f'<i class="{c if x > 0 else "l"}" style="--w:{abs(x) * 1000:.0f}%">{t} {num(x)}%</i>'
        body = "".join(f'<div class="b"><span>{m["label"]}</span>{bar(m["avg"], "一多一空")}{bar(m["long_avg"], "只買進", "r")}</div>' for m in M["pair"]["markets"])
        return head + f'<div class="bars"><h4>抱著的期間，大盤漲跌時平均賺多少</h4>{body}</div>'
    body = "".join(f'<div class="b"><span>{p["label"]}<br>{x["n"]} 筆</span><i style="--w:{x["win"] * 100:.0f}%">這套規則 {pct(x["win"])}</i><i class="r" style="--w:{x["base_win"] * 100:.0f}%">隨便買 {pct(x["base_win"])}</i></div>' for p, x in zip(PERIODS, X))
    return head + f'<div class="bars"><h4>勝率，跟同一天隨便買一檔比</h4>{body}</div>'


def candles(data, x0, step, y, w=13):
    out = ""
    for i, (o, h, l, c) in enumerate(data):
        x, col = x0 + i * step, "var(--upt)" if c >= o else "var(--downt)"
        out += f'<path stroke="{col}" stroke-width="1.6" d="M{x:.1f} {y(h):.1f}V{y(l):.1f}"/><rect x="{x - w / 2:.1f}" y="{y(max(o, c)):.1f}" width="{w}" height="{max(abs(y(o) - y(c)), 2):.1f}" fill="{col}"/>'
    return out


T = lambda x, y, s, a="start", f="var(--ink)", w=500, z=13: f'<text x="{x}" y="{y}" text-anchor="{a}" fill="{f}" font-size="{z}" font-weight="{w}">{s}</text>'


def svg_disposal():
    d = [(50, 54, 49, 53), (53, 60, 53, 59), (60, 68, 59, 67), (68, 78, 67, 77), (79, 88, 77, 86),
         (85, 88, 80, 82), (82, 85, 79, 83), (84, 88, 82, 87), (87, 92, 85, 90), (91, 94, 88, 92)]
    v = [18, 28, 38, 50, 58, 30, 17, 20, 22, 24]
    x0, st = 30, 33.3
    y = lambda p: 236 - (p - 46) * 3.75
    X = lambda i: x0 + i * st
    s = f'<svg viewBox="0 0 360 330" role="img" aria-label="處置股做多的示意圖：處置第 1、2 天觀察，第 3 天開盤買，漲 10% 或最後一天賣出">'
    s += f'<rect x="{X(5) - 17:.0f}" y="0" width="{5 * st + 1:.0f}" height="330" fill="var(--ink)" opacity=".07"/>' + T(f"{X(7):.0f}", 24, "處置期間", "middle", w=700)
    s += f'<path d="M{X(7) - 12:.0f} {y(92.4):.1f}H352" stroke="var(--upt)" stroke-width="1.6" stroke-dasharray="5 4"/>' + T(352, f"{y(92.4) - 7:.0f}", "賺 10% 就賣", "end", "var(--upt)", 700)
    s += candles(d, x0, st, y, 15)
    s += "".join(f'<rect x="{X(i) - 7.5:.1f}" y="{300 - q}" width="15" height="{q}" fill="var(--mute)" opacity=".55"/>' for i, q in enumerate(v))
    s += f'<path d="M{X(7):.1f} {y(76):.0f}v-14m-5 5l5-6 5 6" fill="none" stroke="var(--ink)" stroke-width="2.4"/>' + T(f"{X(7):.0f}", f"{y(76) + 16:.0f}", "開盤買", "middle", w=700)
    s += T(18, y(82), "短期漲太多，") + T(18, y(82) + 18, "被列入處置")
    s += T(f"{X(5.5):.0f}", 232, "量縮", "middle", "var(--mute)")
    s += "".join(T(f"{X(5 + i):.0f}", 319, f"第{i + 1}天", "middle", z=11.5) for i in range(5)) + T(18, 319, "成交量", f="var(--mute)")
    return s + "</svg>"


def svg_pair():
    a = [150, 146, 152, 143, 139, 144, 135, 131, 136, 128]
    b = [150, 155, 163, 160, 172, 180, 178, 191, 199, 206]
    m = [96, 100, 106, 105, 113, 118, 117, 126, 131, 137]
    X = lambda i: 24 + i * 25
    line = lambda v: "M" + "L".join(f"{X(i)} {q}" for i, q in enumerate(v))
    s = '<svg viewBox="0 0 360 270" role="img" aria-label="一多一空的示意圖：大盤下跌時，處置股小漲，同產業最弱的股票下跌，兩者的差距就是獲利">'
    s += f'<path d="{line(a)}L{"L".join(f"{X(i)} {b[i]}" for i in range(9, -1, -1))}Z" fill="var(--up)" opacity=".16"/>'
    s += f'<path d="{line(m)}" transform="translate(0 -62)" fill="none" stroke="var(--mute)" stroke-width="2" stroke-dasharray="4 4"/>' + T(256, 79, "大盤", f="var(--mute)")
    s += f'<path d="{line(a)}" fill="none" stroke="var(--upt)" stroke-width="3.5"/><path d="{line(b)}" fill="none" stroke="var(--downt)" stroke-width="3.5"/>'
    s += T(256, 126, "買進：", f="var(--upt)", w=700) + T(256, 143, "處置股", f="var(--upt)", w=700) + T(256, 206, "放空：同產業", f="var(--downt)", w=700) + T(256, 223, "裡最弱的", f="var(--downt)", w=700)
    s += T(200, 168, "差距＝獲利", "middle", w=700) + T(24, 250, "進場") + T(249, 250, "處置最後一天出場", "middle")
    return s + f'<path d="M24 228v8M249 228v8M24 232H249" stroke="var(--ink)" stroke-width="1.6"/></svg>'


def svg_revenue():
    rev = [30, 34, 31, 38, 36, 41, 39, 45, 43, 50, 48, 64]
    p = [200, 192, 197, 183, 188, 172, 176, 158, 163, 146, 150, 134, 140, 127, 118, 122, 113]
    X = lambda i: 20 + i * 20
    s = '<svg viewBox="0 0 360 330" role="img" aria-label="營收強勢股的示意圖：股價在一年高點附近，月營收創 12 個月新高">'
    s += '<rect x="0" y="0" width="360" height="62" fill="var(--up)"/>' + "".join(T(x, 26, a, "middle", "#fff", 700) + T(x, 46, b, "middle", "#fff") for x, a, b in ((90, "大盤", "在季線上"), (270, "外資台指期", "部位偏多")))
    s += '<rect x="20" y="104" width="320" height="15" fill="var(--up)" opacity=".22"/>' + T(20, 97, "離一年高點 3% 內", f="var(--upt)", w=700)
    s += f'<path d="M{"L".join(f"{X(i)} {q}" for i, q in enumerate(p))}" fill="none" stroke="var(--ink)" stroke-width="3"/><circle cx="340" cy="113" r="6" fill="var(--upt)"/>'
    s += "".join(f'<rect x="{20 + i * 27}" y="{300 - q}" width="19" height="{q}" fill="{"var(--upt)" if i == 11 else "var(--mute)"}" opacity="{1 if i == 11 else .5}"/>' for i, q in enumerate(rev))
    return s + T(340, 226, "月營收創新高", "end", "var(--upt)", 700) + T(20, 319, "近 12 個月營收", f="var(--mute)") + "</svg>"


def patterns():
    """12 種常見線型在三種 K 線的成績，每種線型把各段期間合起來算。"""
    pool = lambda ps, k: sum(p[k] * p["n"] for p in ps) / sum(p["n"] for p in ps)
    out = ""
    for k, name in (("day", "日 K"), ("m60", "60 分 K"), ("m5", "5 分 K 當沖")):
        R = [r["periods"] for r in C["common"][k]["rows"]]
        win, any_, avg = ([pool(p, x) for p in R] for x in ("win", "any_win", "avg"))
        lo, hi = min(avg), max(avg)
        rg = lambda v: "～".join(dict.fromkeys(f"{x * 100:.0f}" for x in (min(v), max(v)))) + "%"
        note = "只有不到 3 個月的資料，剛好又是大跌，只能參考。" if k == "m5" else ""
        out += f'<div><h3>{name}</h3><p class="n">{rg(win)}</p><p>12 種線型的勝率。同一時間隨便買一檔是 {rg(any_)}。平均每筆 {num(lo)}%～{num(hi)}%。{note}</p></div>'
    return out


def page():
    d, n = M["disposal"], M["disposal"]["new_rule"]
    bad = next(y for y in d["years"] if y["label"] == "2022")
    ex = lambda t: next(x for x in S["existing"] if t in x["label"])
    sh, rv = ex("放空篩選"), ex("高點反轉")
    wins = lambda x: span([x["holdout"]["win"], x["research"]["win"]], lambda v: f"{v * 100:.0f}", "%")
    avgs = lambda x: "−" + span([abs(x["holdout"]["avg"]), abs(x["research"]["avg"])], lambda v: f"{v * 100:.1f}", "%")
    off = [("放空篩選", avgs(sh), f"股票漲到布林通道上軌之上，在進處置前放空。勝率只有 {wins(sh)}，這種股票反而常常繼續漲。"),
           ("高點反轉黑 K", avgs(rv), f"衝高後收長上影線的黑 K，隔天放空。勝率 {wins(rv)}，跟隨便放空一檔差不多。"),
           ("多空配對（舊版）", span(OLD_PAIR["avg"], num, "%"), f"等兩檔股票的價差縮小。勝率只有 {min(OLD_PAIR['win'])}～{max(OLD_PAIR['win'])}%，扣掉成本後三段期間都賠。")]
    limits = [("過去有效，不代表以後有效", "規則是從很多組合裡挑出來的，實際成績可能比測試差。"),
              ("成績會稍微偏好", "歷史資料裡沒有已經下市的股票。"),
              ("最近這段行情不好做", f"「全市場進場訊號」在 {TRACK['range']} 往回算 {TRACK['n']} 筆，平均每筆賠 {abs(TRACK['avg'])}%，同期隨便買賠 {abs(TRACK['base'])}%。"),
              ("成交會有落差", "用隔天開盤價計算，實際買到的價格不一定一樣。")]
    menu = [("今日", [("明日進場清單", "所有方法的進場股票放在一張表"), ("全市場進場訊號", "每天收盤後掃全市場"), ("重點新聞", "濾掉廣告和重複的消息")]),
            ("個股", [("走勢圖", "日 K、60 分 K、5 分 K 和均線"), ("進出場位置", "進場、停損、出場標在圖上"), ("分點籌碼", "哪些券商分點在買賣"), ("量化評估", "和全市場比動能、風險")]),
            ("選股", [("哪種方法比較準", "所有方法的勝率放在一起比"), ("處置股、營收強勢股、一多一空", "一個方法一個畫面"), ("拉回低接篩選", "用趨勢、營收、本益比縮小範圍"), ("處置股回檔觀察", "處置股跌回月線以下")]),
            ("籌碼", [("隔日沖分點", "漲停股是誰買的，隔天可能賣"), ("法人買超", "外資、投信連續買進的股票")]),
            ("市場", [("大盤預測", "開盤前猜漲跌，附過去準不準"), ("大盤壓力支撐", "上面、下面各有哪些關卡"), ("大盤底部訊號", "止跌到反攻走到第幾步"), ("族群強度", "現在最強的 5 個族群"), ("產業資金流向", "會動的泡泡圖，看資金往哪走")])]
    parts = dict(
        REPO=REPO, MAP=chart(), ASOF=M["range"][1].replace("-", "/"),
        SVG_DISPOSAL=svg_disposal(), SVG_PAIR=svg_pair(), SVG_REVENUE=svg_revenue(),
        BARS_DISPOSAL=bars("disposal"), BARS_PAIR=bars("pair"), BARS_REVENUE=bars("revenue"),
        NOTE_DISPOSAL=f"沒有停損，單筆可能賠三成以上。{n['since'].replace('-', '/')} 處置改制、多半縮成 5 天之後，{n['n']} 筆的勝率是 {pct(n['win'])}，平均 {num(n['avg'])}%，比以前弱。{bad['label']} 年行情差，平均只有 {num(bad['avg'])}%。",
        NOTE_PAIR="大盤漲的時候會少賺。放空那一檔要能融券，實際能不能空以券商為準；兩邊都沒有停損，最慘一組賠將近一半。",
        NOTE_REVENUE="三個方法裡證據最弱的一個：2018～2021 那段贏隨便買的幅度，在統計上不夠明顯。",
        OFF="".join(f'<div><h3>{a}</h3><p class="n">{b}</p><p>平均每筆。{c}</p></div>' for a, b, c in off),
        PATTERNS=patterns(), TRIED=f"{sum(x['tried'] for x in C['combos']) / 1e4:.0f}", KEPT=str(sum(x["kept"] for x in C["combos"])), PASSED="一組都沒過" if not any(x["passed"] for x in C["combos"]) else "只有少數通過",
        LIMITS="".join(f"<dt>{a}</dt><dd>{b}</dd>" for a, b in limits),
        MENU="".join(f'<div><h3>{g}</h3>' + "".join(f"<p>{a}<small>{b}</small></p>" for a, b in items) + "</div>" for g, items in menu))
    html = (HERE / "template.html").read_text(encoding="utf-8")
    for k, v in parts.items():
        html = html.replace("{{%s}}" % k, v)
    left = re.findall(r"\{\{\w+\}\}", html)
    assert not left, left
    return html


def deploy(html):
    git = lambda *a, data=None: subprocess.run(["git", *a], cwd=ROOT, input=data, capture_output=True, check=True).stdout.decode().strip()
    git("fetch", "origin")
    blobs = {"index.html": git("hash-object", "-w", "--stdin", data=html.encode()), ".nojekyll": git("hash-object", "-w", "--stdin", data=b"")}
    tree = git("mktree", data="".join(f"100644 blob {h}\t{n}\n" for n, h in blobs.items()).encode())
    old = git("ls-remote", "origin", "refs/heads/gh-pages").split("\t")[0]
    commit = git("commit-tree", tree, *(["-p", old] if old else []), "-m", f"Publish homepage from {git('rev-parse', '--short', 'HEAD')}")
    git("push", "origin", f"{commit}:refs/heads/gh-pages")
    print("已推到 gh-pages：", commit[:7])


if __name__ == "__main__":
    out = page()
    (HERE / "dist").mkdir(exist_ok=True)
    (HERE / "dist" / "index.html").write_text(out, encoding="utf-8", newline="\n")
    print(f"homepage/dist/index.html {len(out.encode()) / 1024:.0f} KB")
    if "--deploy" in sys.argv:
        deploy(out)
