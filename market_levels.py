"""
大盤的壓力和支撐：把月線、前高前低、缺口、斐波那契、布林、成交密集區、整數關卡疊在一起，
幾種方法落在同一區就合併，上下各挑最近的 2～3 區。只用標準函式庫。

回測過（2003～2026，每天只用前一天以前的資料畫線）：這些價位被碰到之後守住的比例，跟同一天隨便畫的線
差不多（HOLD），重疊越多也沒有比較會守。所以它只能說「大家在看的位置」，畫面上不能寫成一定有撐或過不去。
比較有用的是距離：碰到的機會用過去一樣遠的日子算（touch_chance）。
"""
import math

TOL_PCT, TOL_ATR = .007, .35      # 相距多近算同一個區間（取大的）
GAP_ATR = 1.0                     # 兩個區間至少隔多遠
NEAR_ATR, FAR_PCT = .5, .20       # 太近（隨便動一下就碰到）和太遠的不列
# 2020 年以後（規則定案後才看的那段）碰到後守住的比例：先往反方向走 1 個平均波動算守住，先穿過 1 個算失守
HOLD = {"support": (46, 46), "resistance": (33, 33)}   # (這些價位, 隨便畫的線)
TOUCH_DAYS = 20
MA_NAME = {20: "月線", 60: "季線", 120: "半年線", 240: "年線"}


def atr(h, l, c, n=20):
    """近 n 天平均一天波動幾點。"""
    m = len(c)
    k = min(n, m - 1)
    return sum(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(m - k, m)) / k


def nice(x):
    """不小於 x 的最小 1／2／5 × 10^n，用來決定整數關卡的間隔。"""
    e = 10 ** math.floor(math.log10(x))
    return next(m * e for m in (1, 2, 5, 10) if m * e >= x * (1 - 1e-9))


def pivots(h, l, c, k, back=250):
    """前後各 k 天裡最高／最低的那一天。還沒被收盤越過的留原來的角色，越過的角色互換（跌破的低點變壓力）。"""
    n, out = len(c), []
    for i in range(max(k, n - back), n - k):
        for a, sign, side, flip in ((h, 1, "R", "S"), (l, -1, "S", "R")):
            w = [sign * x for x in a[i - k:i + k + 1]]
            if sign * a[i] != max(w) or w.index(sign * a[i]) != k:
                continue
            if max(sign * x for x in c[i + 1:]) <= sign * a[i]:
                out.append((a[i], f"piv{k}_intact", side, i))
            elif sign * c[-1] > sign * a[i]:
                out.append((a[i], f"piv{k}_flip", flip, i))
    return out


def profile(h, l, v, p, days, step=.005, need=1.3, top=5):
    """把每天的成交量平均攤在當天高低點之間，找量最集中的幾個價位。"""
    n = len(h)
    a = max(0, n - days)
    vs = sorted(x for x in v[a:] if x and x == x)
    if len(vs) < days * .5:
        return []
    med, w, lo = vs[len(vs) // 2], p * step, min(l[a:])
    size = int((max(h[a:]) - lo) / w) + 1
    d = [0.0] * size
    for i in range(a, n):
        x = v[i] if v[i] and v[i] == v[i] else med
        r, b0, b1 = h[i] - l[i], int((l[i] - lo) / w), min(size - 1, int((h[i] - lo) / w))
        if r <= 0 or b0 == b1:
            d[b0] += x
            continue
        for b in range(b0, b1 + 1):
            overlap = min(h[i], lo + (b + 1) * w) - max(l[i], lo + b * w)
            if overlap > 0:
                d[b] += x * overlap / r
    s = [sum(d[max(0, b - 1):b + 2]) / len(d[max(0, b - 1):b + 2]) for b in range(size)]
    mean = sum(s) / size
    peaks = [(s[b], lo + (b + .5) * w) for b in range(size)
             if s[b] >= need * mean and (b == 0 or s[b] > s[b - 1]) and (b == size - 1 or s[b] >= s[b + 1])]
    return [q for _, q in sorted(peaks, reverse=True)[:top]]


def candidates(o, h, l, c, v):
    """所有可能的價位：[(價位, 來源, "S"/"R", 哪一天)]。"""
    n, p = len(c), c[-1]
    out = pivots(h, l, c, 5) + pivots(h, l, c, 20)

    def add(x, src, i=None):
        if x and x != p:
            out.append((x, src, "S" if x < p else "R", i))

    for k in (20, 60, 120, 240):
        if n >= k:
            add(sum(c[-k:]) / k, f"ma{k}")
    for k in (120, 250):
        if n >= k:
            for x in profile(h, l, v, p, k):
                add(x, f"vp{k}")
    if n >= 120:
        hs, ls = h[-120:], l[-120:]
        hi, lo = max(hs), min(ls)
        ih, il = hs.index(hi), ls.index(lo)
        if hi / lo - 1 >= .08:
            for r, src in ((.382, "fib382"), (.5, "fib500"), (.618, "fib618")):
                add(lo + r * (hi - lo) if il > ih else hi - r * (hi - lo), src, n - 120 + max(ih, il))
    if n >= 20:
        m = sum(c[-20:]) / 20
        sd = (sum((x - m) ** 2 for x in c[-20:]) / 20) ** .5
        add(m + 2 * sd, "boll")
        add(m - 2 * sd, "boll")
    for frac, src in ((.02, "round"), (.10, "biground")):
        g = nice(p * frac)
        k = math.floor(p * .8 / g)
        while k * g <= p * 1.2:
            add(k * g, src)
            k += 1
    for i in range(max(1, n - 250), n):   # 還沒補滿的跳空缺口
        if l[i] > h[i - 1] * 1.003 and min(l[i:]) > h[i - 1]:
            out.append((h[i - 1], "gapfar", "S", i))
        if h[i] < l[i - 1] * .997 and max(h[i:]) < l[i - 1]:
            out.append((l[i - 1], "gapfar", "R", i))
    return out


def _family(src):
    return next((f for f in ("piv", "vp", "fib", "gap") if src.startswith(f)), "round" if "round" in src else src)


def _reason(src, side, x, i, dates, h, l):
    def day(j):
        y, m, d = dates[j].split("-")
        return f"{m}/{d}" if y == dates[-1][:4] else f"{y}/{m}/{d}"
    if src.startswith("piv"):
        high = x == h[i]
        base = f"{day(i)} 的{'高' if high else '低'}點"
        if src.endswith("intact"):
            return base + ("（還沒被突破）" if high else "（還沒被跌破）")
        return base + ("（突破後變支撐）" if high else "（跌破後變壓力）")
    if src.startswith("ma"):
        return MA_NAME[int(src[2:])]
    if src.startswith("vp"):
        return f"近{'半年' if src == 'vp120' else '一年'}成交量密集的價位"
    if src.startswith("fib"):
        n = len(h); a = max(0, n - 120)
        ih, il = h.index(max(h[a:]), a), l.index(min(l[a:]), a)
        pct = {"fib382": "38.2%", "fib500": "50%", "fib618": "61.8%"}[src]
        return f"{day(ih)} 高點跌到 {day(il)} 低點後，反彈 {pct} 的位置" if il > ih else f"{day(il)} 低點漲到 {day(ih)} 高點後，回檔 {pct} 的位置"
    if src == "boll":
        return "布林通道上軌" if side == "R" else "布林通道下軌"
    if "round" in src:
        return f"整數關卡 {x:,.0f}"
    return f"{day(i)} 跳空缺口的{'下' if side == 'S' else '上'}緣（{'跌' if side == 'S' else '漲'}到這裡缺口就補滿）"


def zones(o, h, l, c, v):
    """所有合併好的區間：[(種類數, 強度, 低, 高, 中, 邊, [候選...])]，還沒挑。"""
    p, at = c[-1], atr(h, l, c)
    tol, out = max(TOL_PCT * p, TOL_ATR * at), []
    for side in "SR":
        left = sorted(x for x in candidates(o, h, l, c, v) if x[2] == side and NEAR_ATR * at <= abs(x[0] - p) <= FAR_PCT * p)
        while left:                                    # 每次先把「種類最多」的那一窗收成一個區間
            best = None
            for a in left:
                g = [y for y in left if a[0] <= y[0] <= a[0] + tol]
                key = (len({_family(y[1]) for y in g}), len(g), -abs(a[0] - p))
                if best is None or key > best[0]:
                    best = (key, g)
            (n, _, _), g = best
            left = [y for y in left if y not in g]
            out.append((n, min(3, n), g[0][0], g[-1][0], sum(y[0] for y in g) / len(g), side, g))
    return out, p, at


def _split(zs, p, at, side, extreme):
    """→ (要列的, 太近而省略的)。含近 60 天最低／最高點的區間一定留，其他由種類多的先留。"""
    keep, drop = [], []
    has = lambda z: extreme is not None and z[2] <= extreme <= z[3]
    for z in sorted((z for z in zs if z[5] == side), key=lambda z: (not has(z), -z[0], abs(z[4] - p))):
        (keep if all(abs(z[4] - k[4]) >= GAP_ATR * at for k in keep) else drop).append(z)
    must = [z for z in keep if has(z)]
    keep.sort(key=lambda z: abs(z[4] - p))
    strong = [z for z in keep if z[1] >= 2 and z not in must]
    row = must + strong[:3 - len(must)]
    if len(row) < 2:
        row += [z for z in keep if z not in row][:2 - len(row)]
    return sorted(row, key=lambda z: abs(z[4] - p)), drop


def touch_chance(h, l, c, dist, up, since=0):
    """過去每一天，往後 20 個交易日內有沒有走到「離當天收盤 dist 個平均波動」那麼遠，走到的比例（%）。"""
    n, hit, all_ = len(c), 0, 0
    tr = [0.0] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, n)]
    for i in range(max(since, 21), n - TOUCH_DAYS):
        a = sum(tr[i - 19:i + 1]) / 20
        far = max(h[i + 1:i + 1 + TOUCH_DAYS]) - c[i] if up else c[i] - min(l[i + 1:i + 1 + TOUCH_DAYS])
        hit += far >= dist * a
        all_ += 1
    return round(100 * hit / all_) if all_ else None


def levels(o, h, l, c, v, dates):
    """由舊到新的日K（最後一根要已經收盤，最少 60 根）→ 現價和上下的價位，由近到遠。
    strength＝有幾種不同的方法落在這一區（3 代表三種以上），nearby＝旁邊被省略的均線和波段高低點。"""
    o, h, l, c = ([float(x) for x in list(a)[-300:]] for a in (o, h, l, c))
    v, dates = [float(x or 0) for x in list(v)[-300:]], list(dates)[-300:]
    zs, p, at = zones(o, h, l, c, v)
    out = {"price": round(p, 2), "atr": round(at, 1), "date": dates[-1]}
    order = {"piv": 0, "gap": 1, "vp": 3, "fib": 4, "boll": 5, "round": 6}
    for side, name, ext in (("R", "resistance", max(h[-60:])), ("S", "support", min(l[-60:]))):
        rows, (chosen, dropped) = [], _split(zs, p, at, side, ext)
        for _, st, lo, hi, mid, _, g in chosen:
            pad = max(0.0, .0015 * p - (hi - lo) / 2)      # 單一價位也給一點寬度，免得看起來像精準到點
            why, seen = [], set()
            for y in sorted(g, key=lambda y: (order.get(_family(y[1]), 2), -(y[3] or 0))):
                key = (_family(y[1]), y[3] if y[1][:3] in ("piv", "gap") else round(y[0]))
                if key not in seen:
                    seen.add(key)
                    why.append(_reason(y[1], side, y[0], y[3], dates, h, l))
            near = {}
            for z in dropped:
                if z[4] and min(chosen, key=lambda q: abs(q[4] - z[4]))[4] == mid and abs(z[4] - mid) < GAP_ATR * at:
                    for y in z[6]:
                        if y[1].startswith("ma") or y[1].startswith("piv20"):
                            near[_reason(y[1], side, y[0], y[3], dates, h, l)] = round(y[0])
            rows.append({"low": round(lo - pad), "high": round(hi + pad), "mid": round(mid), "dist_pct": round((mid / p - 1) * 100, 1),
                         "reasons": why, "strength": st, "nearby": [f"{k} {x:,}" for k, x in list(near.items())[:3]]})
        out[name] = rows
    return out
