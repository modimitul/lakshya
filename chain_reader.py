"""Read an NSE option chain from a screenshot or from the page's own "Download (.csv)" file.

Nothing is fetched from NSE: the person takes the screenshot or downloads the CSV themselves (NSE's
website terms forbid automated collection) and uploads it.

Screenshots: NSE's option-chain table always has the same 21 columns (calls | STRIKE | puts). The
column-name row is white text on purple, which OCR reads badly, so the columns are found from the
table's own grid lines in that row instead, and every column is located by its distance from the
STRIKE column — the widest cell in the middle. Each needed column is then read as one narrow strip
with Tesseract (digits only). NSE prints every price with two decimals, so a decimal point the OCR
drops is put back. The underlying symbol, spot, time and expiry come from the page header when it is in
the shot. Anything doubtful is flagged for the person to check before it is saved.
"""

from __future__ import annotations

import csv
import io
import re

import numpy as np
import pandas as pd

from .option_scan import implied_vol, prob_beyond

CHAIN_COLUMNS = ["strike", "c_ltp", "c_iv", "c_bid", "c_ask", "p_ltp", "p_iv", "p_bid", "p_ask"]
LABELS = {"strike": "Strike", "c_ltp": "Call LTP", "c_iv": "Call IV", "c_bid": "Call bid", "c_ask": "Call ask",
          "p_ltp": "Put LTP", "p_iv": "Put IV", "p_bid": "Put bid", "p_ask": "Put ask"}
# offsets from the STRIKE column in NSE's layout
_OFFSETS = {"c_iv": -7, "c_ltp": -6, "c_bid": -3, "c_ask": -2, "p_bid": 2, "p_ask": 3, "p_ltp": 6, "p_iv": 7}
_MONTH_DATE = r"\d{1,2}-[A-Za-z]{3}-\d{4}"


class ChainReadError(ValueError):
    """The file could not be read as an NSE option chain (message is shown to the person)."""


def tesseract_available() -> bool:
    try:
        import pytesseract

        pytesseract.get_tesseract_version()
        return True
    except Exception:  # noqa: BLE001 - missing module or binary
        return False


# ------------------------------------------------------------------ helpers --
def _price(t: str) -> float:
    t = str(t).replace(",", "").replace(" ", "").strip().strip(".")
    if not re.fullmatch(r"-?\d+(\.\d+)?", t):
        return float("nan")
    if "." not in t and len(t) >= 3:          # NSE prints two decimals; OCR sometimes drops the point
        t = t[:-2] + "." + t[-2:]
    return float(t)


def _otsu(a: np.ndarray) -> int:
    hist = np.bincount(a.ravel(), minlength=256).astype(float)
    w = np.cumsum(hist)
    mu = np.cumsum(hist * np.arange(256))
    wt, mt = w[-1], mu[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mt * w - mu * wt) ** 2 / (w * (wt - w))
    between = np.nan_to_num(between)
    return int(np.argmax(between))


def _gray(data: bytes) -> np.ndarray:
    from PIL import Image

    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as exc:  # noqa: BLE001
        raise ChainReadError("This file is not an image that can be opened.") from exc
    return np.asarray(im.convert("L"))


def _layout(g: np.ndarray):
    """Header band (top, bottom) and the x positions of the column separators in the column-name row."""
    gf = g.astype(float)
    rowmed = np.median(gf, axis=1)
    dark = np.where(rowmed < 110)[0]
    if len(dark) == 0:
        raise ChainReadError("Couldn't find the option-chain table. Keep the purple column-name row "
                             "(OI · CHNG IN OI · … · STRIKE · …) in every screenshot.")
    groups = [gr for gr in np.split(dark, np.where(np.diff(dark) > 1)[0] + 1) if len(gr) >= 8]
    if not groups:
        raise ChainReadError("Couldn't find the purple column-name row of the option chain in this screenshot.")
    band_rows = groups[-1]
    top = groups[-2][0] if len(groups) >= 2 and band_rows[0] - groups[-2][-1] <= 4 else band_rows[0]
    bot = band_rows[-1]
    band = gf[band_rows[0] + 1:band_rows[-1], :]
    base = np.median(band)
    frac = (band > base + 35).mean(axis=0)
    sep = np.where(frac > 0.9)[0]
    if len(sep) < 10:
        raise ChainReadError("Couldn't make out the table's columns. Take the screenshot on a computer at normal "
                             "zoom, with the whole width of the table visible.")
    xs = [int(s.mean()) for s in np.split(sep, np.where(np.diff(sep) > 2)[0] + 1)]
    return int(top), int(bot), xs


def _ocr_strip(g: np.ndarray, a: int, b: int, y0: int, y1: int, scale: int = 3, variant: int = 0):
    """Lines of digits in one column strip, with their centre y in the original image. Three image
    preparations (variant 0, 1, 2) give three independent readings to vote on."""
    import pytesseract
    from PIL import Image

    crop = g[y0:y1, a + 3:max(a + 4, b - 2)]
    if crop.size == 0:
        return []
    size = (crop.shape[1] * scale, crop.shape[0] * scale)
    if variant == 1:                       # smooth enlargement, kept in grey
        th = np.asarray(Image.fromarray(crop).resize(size, Image.BICUBIC))
        if np.median(th) < 127:
            th = 255 - th
    else:                                  # sharp (0) or soft (2) enlargement, then black and white
        arr = np.asarray(Image.fromarray(crop).resize(size, Image.LANCZOS if variant == 0 else Image.BILINEAR))
        th = np.where(arr > _otsu(arr), 255, 0).astype(np.uint8)
        if th.mean() < 127:
            th = 255 - th
    pad = 20
    th = np.pad(th, pad, constant_values=255)
    d = pytesseract.image_to_data(Image.fromarray(th), output_type=pytesseract.Output.DICT,
                                  config="--psm 6 -c tessedit_char_whitelist=0123456789.,-")
    lines: dict = {}
    for i, t in enumerate(d["text"]):
        t = t.strip()
        if not t:
            continue
        key = (d["block_num"][i], d["par_num"][i], d["line_num"][i])
        yc = (d["top"][i] - pad + d["height"][i] / 2) / scale + y0
        lines.setdefault(key, []).append((d["left"][i], t, yc))
    out = []
    for ws in lines.values():
        ws.sort()
        out.append(("".join(w[1] for w in ws), float(np.mean([w[2] for w in ws]))))
    return sorted(out, key=lambda r: r[1])


def _header_info(g: np.ndarray, top: int) -> dict:
    """Symbol, spot, time and expiry from the page header above the table, when it is in the shot."""
    info = {"symbol": "", "spot": float("nan"), "as_of": pd.NaT, "expiry": None}
    if top < 40:
        return info
    import pytesseract
    from PIL import Image

    area = Image.fromarray(g[:top, :])
    txt = pytesseract.image_to_string(area.resize((area.width * 2, area.height * 2), Image.BICUBIC),
                                      config="--psm 6")
    m = re.search(r"Underlying\s+Symbol\s*:?\s*([A-Z0-9&\-]+)\s+([\d,]+\.\d+)\s+As\s+on\s+(" + _MONTH_DATE +
                  r")\s+(\d{1,2}:\d{2}(?::\d{2})?)", txt)
    if m:
        info["symbol"] = m.group(1).upper()
        info["spot"] = _price(m.group(2))
        info["as_of"] = pd.to_datetime(f"{m.group(3)} {m.group(4)}", format="mixed", errors="coerce")
    dates = [pd.to_datetime(x, format="%d-%b-%Y", errors="coerce") for x in re.findall(_MONTH_DATE, txt)]
    as_of_day = info["as_of"].normalize() if pd.notna(info["as_of"]) else None
    exp = [d for d in dates if pd.notna(d) and (as_of_day is None or d != as_of_day)]
    if exp:
        info["expiry"] = exp[0].date()
    return info


# ------------------------------------------------------------------ readers --
def read_screenshot(data: bytes) -> dict:
    """{table, symbol, spot, as_of, expiry, source} from an NSE option-chain screenshot."""
    if not tesseract_available():
        raise ChainReadError("Reading screenshots needs Tesseract on the server (the setup script installs it). "
                             "You can upload the option chain's CSV instead.")
    g = _gray(data)
    top, bot, xs = _layout(g)
    cells = list(zip(xs[:-1], xs[1:]))
    widths = np.array([b - a for a, b in cells])
    med = float(np.median(widths))
    mid = (xs[0] + xs[-1]) / 2
    wide = [i for i, w in enumerate(widths) if w > 1.25 * med]
    if not wide:
        raise ChainReadError("Couldn't find the STRIKE column in this screenshot.")
    si = min(wide, key=lambda i: abs(sum(cells[i]) / 2 - mid))
    regions = [(y0, y1) for y0, y1 in ((0, top), (bot + 1, g.shape[0])) if y1 - y0 >= 15]

    def readings(ci):
        """[(value, y)] from each of the three image preparations."""
        out = []
        for v in (0, 1, 2):
            vals = []
            for y0, y1 in regions:
                vals += [(_price(t), y) for t, y in _ocr_strip(g, *cells[ci], y0, y1, variant=v)]
            out.append(vals)
        return out

    def vote(cands):
        """Majority of the readings (None when they all differ)."""
        vals = [c for c in cands if c == c]
        for c in vals:
            if sum(abs(c - d) < 1e-9 for d in vals) >= 2:
                return c
        return None

    # strike rows: cluster the three readings by height, vote on each row
    allr = sorted(((v, y, k) for k, lst in enumerate(readings(si)) for v, y in lst if v == v and v > 0),
                  key=lambda r: r[1])
    rows, cur = [], []
    for r in allr:
        if cur and r[1] - cur[-1][1] > 8:
            rows.append(cur)
            cur = []
        cur.append(r)
    if cur:
        rows.append(cur)
    strikes = []
    for grp in rows:
        y = float(np.mean([r[1] for r in grp]))
        win = vote([r[0] for r in grp])
        strikes.append((win if win is not None else grp[0][0], y, win is None, [r[0] for r in grp]))
    if len(strikes) < 2:
        raise ChainReadError("Couldn't read the strike prices in this screenshot.")
    rh = float(np.median(np.diff([y for _, y, _, _ in strikes])))
    med_strike = float(np.median([v for v, _, _, _ in strikes]))
    kept = []
    for v, y, unsure, cands in strikes:
        if unsure:                          # all readings differ: take one that keeps the strikes rising
            ok = [c for c in cands if 0.3 * med_strike < c < 3 * med_strike and (not kept or c > kept[-1][0])]
            if not ok:
                continue
            v = min(ok)
        if v < 0.3 * med_strike or v > 3 * med_strike:
            continue
        if any(y0 <= y < y1 and (y - y0 < rh * 0.3 or y1 - y < rh * 0.3) for y0, y1 in regions):
            continue                        # half-cut row at the edge of the picture
        if kept and v <= kept[-1][0]:
            continue
        kept.append((v, y))
    table = pd.DataFrame({"strike": [v for v, _ in kept]})
    ys = np.array([y for _, y in kept])
    doubts = [[] for _ in range(len(table))]
    side_dir = {"c_ltp": -1, "c_bid": -1, "c_ask": -1, "p_ltp": 1, "p_bid": 1, "p_ask": 1}

    for name, off in _OFFSETS.items():
        ci = si + off
        if not (0 <= ci < len(cells) and len(ys)):
            table[name] = float("nan")
            continue
        per = [[float("nan")] * len(table) for _ in range(3)]
        for k, lst in enumerate(readings(ci)):
            for v, y in lst:
                j = int(np.argmin(np.abs(ys - y)))
                if abs(ys[j] - y) < rh * 0.45:
                    per[k][j] = v
        out = []
        for j in range(len(table)):
            cands = [per[k][j] for k in range(3)]
            have = [c for c in cands if c == c]
            win = vote(cands)
            if not have:
                out.append(float("nan"))
                continue
            if win is not None:
                out.append(win)
                if len(have) < 3 and len(set(have)) > 1:
                    doubts[j].append(f"{LABELS[name]} unclear")
                continue
            # no majority: prefer the reading that fits between its neighbours, and flag it
            pick = have[0]
            d = side_dir.get(name)
            if d and j > 0 and out and out[-1] == out[-1]:
                fits = [c for c in have if (c - out[-1]) * d >= -0.05]
                if fits:
                    pick = min(fits, key=lambda c: abs(c - out[-1]))
            out.append(pick)
            doubts[j].append(f"{LABELS[name]} read as " + " / ".join(f"{c:g}" for c in dict.fromkeys(have)))
        table[name] = out
    table["doubt"] = ["; ".join(d) for d in doubts]
    info = _header_info(g, top)
    return {"table": table[CHAIN_COLUMNS + ["doubt"]], "source": "Screenshot", **info}


_FILE_RE = re.compile(r"option-chain-[A-Z]{2}-(.+?)-(" + _MONTH_DATE + r")", re.I)


def read_csv(data: bytes, filename: str = "") -> dict:
    """{table, symbol, spot, as_of, expiry, source} from the CSV NSE's option-chain page downloads."""
    text = data.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    try:
        hi = next(i for i, r in enumerate(rows) if any(c.strip().upper() == "STRIKE" for c in r))
    except StopIteration as exc:
        raise ChainReadError("This CSV has no STRIKE column — is it the option chain's Download (.csv)?") from exc
    hdr = [c.strip().upper() for c in rows[hi]]
    si = hdr.index("STRIKE")

    def find(names, left):
        rng = range(si - 1, -1, -1) if left else range(si + 1, len(hdr))
        for i in rng:
            if hdr[i] in names:
                return i
        return None

    idx = {"c_ltp": find({"LTP"}, True), "c_iv": find({"IV"}, True),
           "c_bid": find({"BID", "BID PRICE"}, True), "c_ask": find({"ASK", "ASK PRICE"}, True),
           "p_ltp": find({"LTP"}, False), "p_iv": find({"IV"}, False),
           "p_bid": find({"BID", "BID PRICE"}, False), "p_ask": find({"ASK", "ASK PRICE"}, False)}
    out = []
    for r in rows[hi + 1:]:
        if len(r) <= si:
            continue
        k = _price(r[si]) if "." in r[si] else pd.to_numeric(r[si].replace(",", ""), errors="coerce")
        if not (pd.notna(k) and k > 0):
            continue
        rec = {"strike": float(k)}
        for n, i in idx.items():
            v = r[i].replace(",", "").strip() if i is not None and i < len(r) else ""
            rec[n] = float(v) if re.fullmatch(r"-?\d+(\.\d+)?", v) else float("nan")
        out.append(rec)
    if not out:
        raise ChainReadError("No strike rows found in this CSV.")
    table = pd.DataFrame(out).sort_values("strike").drop_duplicates("strike").reset_index(drop=True)
    info = {"symbol": "", "spot": float("nan"), "as_of": pd.NaT, "expiry": None}
    m = _FILE_RE.search(filename or "")
    if m:
        info["symbol"] = m.group(1).upper()
        d = pd.to_datetime(m.group(2), format="%d-%b-%Y", errors="coerce")
        info["expiry"] = d.date() if pd.notna(d) else None
    return {"table": table[CHAIN_COLUMNS], "source": "CSV", **info}


def read_file(data: bytes, filename: str) -> dict:
    name = (filename or "").lower()
    if name.endswith(".csv"):
        return read_csv(data, filename)
    return read_screenshot(data)


# --------------------------------------------------------- combine / check --
def merge(tables: list[pd.DataFrame]) -> pd.DataFrame:
    """One chain from several screenshots/files of the same stock: rows joined by strike, a blank in one
    filled from another."""
    tables = [t for t in tables if t is not None and not t.empty]
    if not tables:
        return pd.DataFrame(columns=CHAIN_COLUMNS + ["doubt"])
    out = pd.concat(tables, ignore_index=True)
    if "doubt" not in out.columns:
        out["doubt"] = ""
    out["doubt"] = out["doubt"].fillna("")
    doubt = out.groupby("strike")["doubt"].agg(lambda s: "; ".join(dict.fromkeys(x for x in s if x)))
    out = out.drop(columns="doubt").groupby("strike", as_index=False).first()
    out["doubt"] = out["strike"].map(doubt).fillna("")
    return out.sort_values("strike").reset_index(drop=True)[CHAIN_COLUMNS + ["doubt"]]


def checks(table: pd.DataFrame) -> list[str]:
    """A short note per row where the numbers look wrong (to compare with the screenshot)."""
    notes = []
    t = table.reset_index(drop=True)
    for i, r in t.iterrows():
        bad = []
        for side in ("c", "p"):
            b, a = r.get(f"{side}_bid"), r.get(f"{side}_ask")
            if pd.notna(b) and pd.notna(a) and b > a:
                bad.append(f"{'call' if side == 'c' else 'put'} bid above ask")
            iv = r.get(f"{side}_iv")
            if pd.notna(iv) and not (2 <= iv <= 150):
                bad.append(f"{'call' if side == 'c' else 'put'} IV {iv:g}")
        if i > 0:
            p = t.iloc[i - 1]
            for col, label in (("c_ask", "call ask"), ("c_bid", "call bid")):
                if pd.notna(r[col]) and pd.notna(p[col]) and r[col] > p[col] * 1.02 + 0.05:
                    bad.append(f"{label} higher than at a lower strike")
            for col, label in (("p_ask", "put ask"), ("p_bid", "put bid")):
                if pd.notna(r[col]) and pd.notna(p[col]) and r[col] < p[col] * 0.98 - 0.05:
                    bad.append(f"{label} lower than at a lower strike")
        d = str(r.get("doubt", "") or "")
        if d and d != "nan":
            bad.insert(0, d)
        notes.append("; ".join(bad))
    return notes


# ------------------------------------------------------------- using it --
def premium_at(chain: pd.DataFrame, strike: float, kind: str) -> tuple[float, float, float]:
    """(premium, bid, ask) for one strike: the last traded price, or the middle of bid and ask when it
    has not traded. NaNs when the strike is not in the chain."""
    side = "c" if kind == "call" else "p"
    hit = chain[np.isclose(chain["strike"].astype(float), float(strike))]
    if hit.empty:
        return float("nan"), float("nan"), float("nan")
    r = hit.iloc[0]
    ltp, bid, ask = (pd.to_numeric(r.get(f"{side}_{k}"), errors="coerce") for k in ("ltp", "bid", "ask"))
    prem = ltp if pd.notna(ltp) and ltp > 0 else (
        (bid + ask) / 2 if pd.notna(bid) and pd.notna(ask) and ask >= bid > 0 else float("nan"))
    return float(prem) if pd.notna(prem) else float("nan"), float(bid), float(ask)


def last_strike(chain: pd.DataFrame, kind: str, spot: float):
    """The last strike out of the money — the lowest put / highest call — that has a price today.
    Returns (strike, premium) or None."""
    if chain is None or chain.empty or not spot > 0:
        return None
    ks = sorted(chain["strike"].astype(float))
    cands = [k for k in ks if k < spot] if kind == "put" else [k for k in reversed(ks) if k > spot]
    for k in cands:
        prem = premium_at(chain, k, kind)[0]
        if prem > 0:
            return k, float(prem)
    return None


def pick_strike(chain: pd.DataFrame, kind: str, spot: float, tau: float, prob: float):
    """The listed strike closest to the price whose own market premium gives at least `prob` chance of
    expiring worthless. Returns (strike, premium, chance) or None when the chain has no such strike.
    prob = 100%: no strike is certain, so the last strike with a price (the furthest out) is taken."""
    if chain is None or chain.empty or not (spot > 0 and tau > 0):
        return None
    if prob >= 0.99995:                                  # exactly 100%
        ls = last_strike(chain, kind, spot)
        if not ls:
            return None
        iv = implied_vol(spot, ls[0], tau, ls[1], kind)
        return ls[0], ls[1], (prob_beyond(spot, ls[0], tau, iv, kind) if iv == iv else float("nan"))
    ks = sorted(chain["strike"].astype(float))
    cands = [k for k in reversed(ks) if k < spot] if kind == "put" else [k for k in ks if k > spot]
    for k in cands:
        prem, _b, _a = premium_at(chain, k, kind)
        if not (prem > 0):
            continue
        iv = implied_vol(spot, k, tau, prem, kind)
        if iv != iv:
            continue
        p = prob_beyond(spot, k, tau, iv, kind)
        if p >= prob:
            return k, prem, p
    return None


def implied_spot(chain: pd.DataFrame, tau: float, r: float = 0.065) -> float:
    """The underlying price implied by call and put prices near the money (put-call parity:
    spot = call − put + strike × e^(−r·τ)), median of the three strikes where call and put are closest.
    NaN when no strike has both."""
    if chain is None or chain.empty or not tau > 0:
        return float("nan")
    est = []
    for _, row in chain.iterrows():
        c = premium_at(chain, row["strike"], "call")[0]
        p = premium_at(chain, row["strike"], "put")[0]
        if c > 0 and p > 0:
            est.append((abs(c - p), c - p + float(row["strike"]) * np.exp(-r * tau)))
    if not est:
        return float("nan")
    est.sort()
    return float(np.median([v for _, v in est[:3]]))


def nearest_listed(chain: pd.DataFrame, target: float, kind: str, beyond: float) -> float:
    """The listed strike nearest `target` on the far side of `beyond` (for a spread's insurance leg)."""
    ks = chain["strike"].astype(float)
    ks = ks[ks < beyond] if kind == "put" else ks[ks > beyond]
    if ks.empty:
        return float("nan")
    return float(ks.iloc[(ks - target).abs().argmin()])


__all__ = ["read_screenshot", "read_csv", "read_file", "merge", "checks", "premium_at", "pick_strike",
           "nearest_listed", "implied_spot", "tesseract_available", "ChainReadError", "CHAIN_COLUMNS", "LABELS"]
