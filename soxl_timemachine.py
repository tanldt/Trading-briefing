"""
soxl_timemachine.py — "cỗ máy thời gian": phát lại phần còn lại của phiên N lần để ước xác suất
cho các quyết định theo phương pháp "Máy in tiền SOXL". Ý tưởng mượn từ /trader-timemachine
(bootstrap nến 5 phút cùng khung giờ trong ~60 phiên gần nhất, seed cố định → lặp lại được).

Mô phỏng trên SOXL US (dữ liệu SOXL.NE trên yfinance không đáng tin), quy đổi mức giá sang CAD
theo tỉ lệ giá SOXL.NE / SOXL hiện tại. Không thay soxl_method.py; chỉ là thông tin tham khảo.

Hai cách phát lại, báo cả hai:
  • bootstrap : mỗi nến 5 phút bốc ngẫu nhiên từ cùng khung giờ của 60 phiên (10.000 lần).
                Mất tính quán tính trong ngày → đuôi phân phối thường hẹp hơn thật.
  • 60 đường thật: áp nguyên phần còn lại của từng phiên lịch sử (giữ quán tính, nhưng chỉ ~60 mẫu).

Kịch bản:
  buy   — vừa bụp ở bậc gap down: xác suất kích hoạt thủ vốn (giá > giá mua + offset), bị stop thủ vốn,
          đóng cửa trên giá mua, chạm +5%, khớp bậc kế tiếp hôm nay.
  gapup — đang giữ share, hôm nay gap up >5%: xác suất stop +5% (đóng cửa hôm trước × 1.05) bị chạm.

Chạy:
  python soxl_timemachine.py --live                     # theo phiên đang chạy, giá mua = giá hiện tại
  python soxl_timemachine.py --live --entry-ne 9.20     # giá mua thật trên SOXL.NE (CAD)
  python soxl_timemachine.py --gap -8                   # pre-market: giả sử mở gap −8% và bụp ở giá mở
  python soxl_timemachine.py --gap 6 --mode gapup       # giả sử gap up 6%, đang giữ share
  thêm --md để in markdown, --sims 10000 --seed 19 --lookback 60
"""
import sys, json, argparse
from datetime import datetime
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd

from soxl_method import fetch, session_mode, LADDER_SIDEWAY, LADDER_BEAR

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

ET = ZoneInfo("America/New_York")
SLOTS = 78  # 09:30 → 15:55, nến 5 phút


# ----------------------------------------------------------------------------- data
def load_intraday(ticker, lookback, today):
    """Trả (ratios dict các mảng (D, 78), list ngày, df hôm nay)."""
    df = fetch(ticker, period="60d", interval="5m")
    df.index = df.index.tz_convert(ET)
    df = df[(df.index.time >= datetime.strptime("09:30", "%H:%M").time())
            & (df.index.time < datetime.strptime("16:00", "%H:%M").time())]
    today_df = df[df.index.date == today]
    hist = df[df.index.date != today]
    days, rh, rl, rc = [], [], [], []
    for d, g in hist.groupby(hist.index.date):
        if len(g) != SLOTS:          # bỏ phiên nửa ngày / thiếu nến
            continue
        o, h, l, c = (g[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
        prev = np.concatenate([[o[0]], c[:-1]])   # nến đầu so với giá mở (không tính gap qua đêm)
        rh.append(h / prev); rl.append(l / prev); rc.append(c / prev); days.append(d)
    days, rh, rl, rc = days[-lookback:], rh[-lookback:], rl[-lookback:], rc[-lookback:]
    return {"h": np.array(rh), "l": np.array(rl), "c": np.array(rc)}, days, today_df, df


def slot_of(ts):
    return (ts.hour * 60 + ts.minute - (9 * 60 + 30)) // 5


# ----------------------------------------------------------------------------- simulation
def paths(R, start_slot, p0, idx):
    """idx: (n, T) chỉ số phiên cho từng nến. Trả H, L, C (n, T)."""
    cols = np.arange(start_slot, SLOTS)
    rh, rl, rc = R["h"][idx, cols], R["l"][idx, cols], R["c"][idx, cols]
    C = p0 * np.cumprod(rc, axis=1)
    prev = np.concatenate([np.full((C.shape[0], 1), p0), C[:, :-1]], axis=1)
    return prev * rh, prev * rl, C


def first_hit(mask):
    """Chỉ số nến đầu tiên True, -1 nếu không có."""
    any_ = mask.any(axis=1)
    return np.where(any_, mask.argmax(axis=1), -1)


def outcomes_buy(H, L, C, entry, stop, next_rung):
    trig = first_hit(H > stop)
    T = H.shape[1]
    after = np.arange(T)[None, :] > trig[:, None]          # chỉ xét các nến SAU nến kích hoạt
    stopped = (trig >= 0) & ((L <= stop) & after).any(axis=1)
    close = C[:, -1]
    res = {
        "p_kich_hoat_thu_von": (trig >= 0).mean(),
        "p_bi_stop_thu_von": stopped.mean(),
        "p_kich_hoat_va_giu_toi_dong_cua": ((trig >= 0) & ~stopped).mean(),
        "p_khong_bao_gio_len_tren_stop": (trig < 0).mean(),
        "p_dong_cua_tren_gia_mua": (close > entry).mean(),
        "p_cham_+5%": (H >= entry * 1.05).any(axis=1).mean(),
    }
    if next_rung is not None:
        res["p_khop_bac_ke_tiep"] = (L <= next_rung).any(axis=1).mean()
    res["dong_cua_pct_vs_gia_mua"] = pct_quantiles(close / entry - 1)
    return res


def outcomes_gapup(H, L, C, stop, p0):
    close = C[:, -1]
    return {
        "p_stop_+5%_bi_cham": (L <= stop).any(axis=1).mean(),
        "p_dong_cua_tren_gia_hien_tai": (close > p0).mean(),
        "dong_cua_pct_vs_gia_hien_tai": pct_quantiles(close / p0 - 1),
    }


def pct_quantiles(x):
    q = np.quantile(x, [0.1, 0.25, 0.5, 0.75, 0.9])
    return {k: round(float(v) * 100, 2) for k, v in zip(["p10", "p25", "p50", "p75", "p90"], q)}


# ----------------------------------------------------------------------------- daily history
def daily_history(ticker, mode, gap_pct, today):
    """Cùng setup trong ~2 năm nến ngày (không biết thứ tự trong ngày, chỉ O/H/L/C). Không tính hôm nay."""
    d = fetch(ticker, period="2y", interval="1d")
    d = d[d.index.date < today]
    pc = d["Close"].shift(1)
    gap = d["Open"] / pc - 1
    if mode == "buy":
        sel = d[gap <= gap_pct / 100]
        rows = [{"date": str(i.date()), "gap_%": round(float(gap[i]) * 100, 1),
                 "close_vs_open_%": round(float(r.Close / r.Open - 1) * 100, 1),
                 "high_vs_open_%": round(float(r.High / r.Open - 1) * 100, 1),
                 "low_vs_open_%": round(float(r.Low / r.Open - 1) * 100, 1)} for i, r in sel.iterrows()]
        n = len(rows)
        summ = {"n": n, "p_dong_cua_tren_gia_mo": round(sum(r["close_vs_open_%"] > 0 for r in rows) / n, 2) if n else None}
    else:
        sel = d[gap >= gap_pct / 100]
        rows = [{"date": str(i.date()), "gap_%": round(float(gap[i]) * 100, 1),
                 "low_vs_prevclose_%": round(float(r.Low / pc[i] - 1) * 100, 1),
                 "close_vs_prevclose_%": round(float(r.Close / pc[i] - 1) * 100, 1)} for i, r in sel.iterrows()]
        n = len(rows)
        summ = {"n": n, "p_stop_+5%_bi_cham": round(sum(r["low_vs_prevclose_%"] <= 5 for r in rows) / n, 2) if n else None}
    return summ, rows[-12:]


# ----------------------------------------------------------------------------- main logic
def run(args):
    now = datetime.now(ET)
    today = now.date()
    R, days, today_df, us5 = load_intraday("SOXL", args.lookback, today)
    D = len(days)
    if D < 20:
        raise RuntimeError(f"chỉ có {D} phiên đủ 78 nến — quá ít để mô phỏng")

    daily = fetch("SOXL", period="10d", interval="1d")
    daily_hist = daily[daily.index.date < today]
    prev_close = float(daily_hist["Close"].iloc[-1])

    # điểm bắt đầu
    if args.live:
        if today_df.empty:
            raise RuntimeError("chưa có nến 5 phút hôm nay — bỏ --live, dùng --gap")
        last_ts = today_df.index[-1]
        start_slot = slot_of(last_ts) + 1          # nến cuối có thể chưa đóng: coi như xong
        p0 = float(today_df["Close"].iloc[-1])
        open_ = float(today_df["Open"].iloc[0])
        day_low = float(today_df["Low"].min())
        start_label = f"{last_ts.strftime('%H:%M')} ET (sau nến cuối), giá {p0:.2f}"
    else:
        start_slot = 0
        open_ = p0 = prev_close * (1 + args.gap / 100)
        day_low = p0
        start_label = f"09:30 ET, giả sử mở gap {args.gap:+.1f}% → {p0:.2f}"
    if start_slot >= SLOTS:
        raise RuntimeError("phiên đã đóng — không còn gì để mô phỏng")
    gap_today = open_ / prev_close - 1

    # quy đổi CAD
    fx = None
    if not args.no_ne:
        try:
            ne = fetch("SOXL.NE", period="5d", interval="5m", attempts=1)
            ne.index = ne.index.tz_convert(ET)
            ne = ne[ne["Volume"] > 0] if "Volume" in ne else ne
            if args.ne_ratio is None and not ne.empty:
                # tỉ lệ theo giá cùng lúc: nến 5 phút SOXL.NE mới nhất (hôm nay, hoặc phiên trước khi pre-market)
                us_at = us5["Close"].asof(ne.index[-1])
                if pd.notna(us_at):
                    fx = float(ne["Close"].iloc[-1]) / float(us_at)
        except Exception:
            pass
        if args.ne_ratio:
            fx = args.ne_ratio

    def cad(x):
        return round(x * fx, 2) if fx else None

    # mức giá theo kịch bản
    ladder = LADDER_BEAR if args.bear else LADDER_SIDEWAY
    out = {"generated_at_et": now.isoformat(timespec="minutes"), "session": session_mode(now),
           "ticker_simulated": "SOXL", "mode": args.mode, "start": start_label,
           "prev_close": round(prev_close, 2), "open": round(open_, 2), "gap_today_%": round(gap_today * 100, 2),
           "sessions_used": D, "sample_range": f"{days[0]} → {days[-1]}",
           "sims": args.sims, "seed": args.seed, "ne_per_us": round(fx, 4) if fx else None}

    rng = np.random.default_rng(args.seed)
    T = SLOTS - start_slot
    idx_boot = rng.integers(0, D, size=(args.sims, T))
    idx_real = np.repeat(np.arange(D)[:, None], T, axis=1)
    Hb, Lb, Cb = paths(R, start_slot, p0, idx_boot)
    Hr, Lr, Cr = paths(R, start_slot, p0, idx_real)

    if args.mode == "buy":
        if args.entry_ne and fx:
            entry = args.entry_ne / fx
        elif args.entry:
            entry = args.entry
        else:
            entry = p0
        # offset thủ vốn: $0.10 trên SOXL.NE (CAD) → quy ra USD; không có tỉ giá thì 0.10 USD
        offset = args.offset / fx if fx else args.offset
        stop = entry + offset
        rungs = [prev_close * (1 + r / 100) for r in ladder]
        filled = [r for r in rungs if day_low <= r] if args.live else [r for r in rungs if p0 <= r]
        nxt = next((r for r in rungs if r < min([day_low] + filled)), None)
        out["levels"] = {
            "gia_mua": {"usd": round(entry, 2), "cad": cad(entry)},
            "stop_thu_von": {"usd": round(stop, 2), "cad": cad(stop), "offset": args.offset},
            "+5%": {"usd": round(entry * 1.05, 2), "cad": cad(entry * 1.05)},
            "bac_ke_tiep": {"usd": round(nxt, 2), "cad": cad(nxt), "pct": round((nxt / prev_close - 1) * 100, 1)} if nxt else None,
            "bac_da_cham": [round((r / prev_close - 1) * 100) for r in filled],
        }
        if day_low <= rungs[-1]:
            out["note"] = (f"giá đã xuyên bậc cuối {ladder[-1]}% (low {day_low:.2f}) → theo luật DỪNG MUA hôm nay; "
                           "đặt bán các lô bậc trên ở giá mua. Bảng dưới coi như lô mua ở giá hiện tại.")
        out["bootstrap"] = rnd(outcomes_buy(Hb, Lb, Cb, entry, stop, nxt))
        out["real_paths"] = rnd(outcomes_buy(Hr, Lr, Cr, entry, stop, nxt))
        hist_gap = min(ladder[0], round(gap_today * 100)) if gap_today < 0 else ladder[0]
    else:
        stop = prev_close * 1.05
        out["levels"] = {"stop_+5%": {"usd": round(stop, 2), "cad": cad(stop)}}
        if p0 <= stop:
            out["note"] = "giá hiện tại đã ≤ stop +5% — stop đã/đang bị chạm"
        out["bootstrap"] = rnd(outcomes_gapup(Hb, Lb, Cb, stop, p0))
        out["real_paths"] = rnd(outcomes_gapup(Hr, Lr, Cr, stop, p0))
        hist_gap = max(5, round(gap_today * 100))
    summ, rows = daily_history("SOXL", args.mode, hist_gap, today)
    out["daily_history"] = {"rule": f"gap {'≤' if args.mode == 'buy' else '≥'} {hist_gap:+d}% (2 năm nến ngày)",
                            "summary": summ, "recent": rows}
    return out


def rnd(d):
    return {k: (round(float(v), 3) if isinstance(v, (float, np.floating)) else v) for k, v in d.items()}


LABELS = {
    "p_kich_hoat_thu_von": "Kích hoạt thủ vốn (giá vượt stop)",
    "p_bi_stop_thu_von": "Bị stop thủ vốn trong ngày",
    "p_kich_hoat_va_giu_toi_dong_cua": "Kích hoạt và còn giữ tới đóng cửa",
    "p_khong_bao_gio_len_tren_stop": "Không lên tới stop (còn kẹt dưới giá mua+offset)",
    "p_dong_cua_tren_gia_mua": "Đóng cửa trên giá mua",
    "p_cham_+5%": "Chạm +5% từ giá mua",
    "p_khop_bac_ke_tiep": "Khớp bậc gap down kế tiếp hôm nay",
    "p_stop_+5%_bi_cham": "Stop +5% bị chạm trước đóng cửa",
    "p_dong_cua_tren_gia_hien_tai": "Đóng cửa trên giá hiện tại",
}


def to_markdown(o):
    L = [f"# Time machine SOXL — {o['generated_at_et']} ({o['session']})", "",
         f"- Kịch bản: **{o['mode']}** · bắt đầu {o['start']}",
         f"- Đóng cửa hôm trước {o['prev_close']} · mở {o['open']} (gap {o['gap_today_%']:+.2f}%)",
         f"- Mẫu: {o['sessions_used']} phiên ({o['sample_range']}) · {o['sims']:,} lần bootstrap, seed {o['seed']}"
         + (f" · SOXL.NE/SOXL = {o['ne_per_us']}" if o["ne_per_us"] else " · chưa có tỉ lệ CAD"), ""]
    L += ["## Mức giá", "| Mức | USD (SOXL) | CAD (SOXL.NE) |", "|---|---|---|"]
    for k, v in o["levels"].items():
        if isinstance(v, dict):
            L.append(f"| {k} | {v['usd']} | {v['cad'] if v['cad'] is not None else '—'} |")
        elif v is not None and k == "bac_da_cham":
            L.append(f"| bậc đã chạm hôm nay | {', '.join(f'{x}%' for x in v) or 'chưa'} | |")
    if o.get("note"):
        L += ["", f"> {o['note']}"]
    L += ["", "## Xác suất đến hết phiên", "| Kết quả | Bootstrap | 60 đường thật |", "|---|---|---|"]
    for k, v in o["bootstrap"].items():
        if k.startswith("p_"):
            L.append(f"| {LABELS.get(k, k)} | {v:.0%} | {o['real_paths'][k]:.0%} |")
    qk = next(k for k in o["bootstrap"] if k.startswith("dong_cua"))
    qb, qr = o["bootstrap"][qk], o["real_paths"][qk]
    L += ["", f"Đóng cửa so với {'giá mua' if o['mode'] == 'buy' else 'giá hiện tại'} (%):",
          "| | p10 | p25 | p50 | p75 | p90 |", "|---|---|---|---|---|---|",
          "| Bootstrap | " + " | ".join(str(qb[k]) for k in qb) + " |",
          "| 60 đường thật | " + " | ".join(str(qr[k]) for k in qr) + " |"]
    h = o["daily_history"]
    L += ["", f"## Cùng setup trong lịch sử — {h['rule']}", f"Số phiên: {h['summary']['n']} · "
          + ", ".join(f"{k} = {v}" for k, v in h["summary"].items() if k != "n")]
    if h["recent"]:
        cols = list(h["recent"][0].keys())
        L += ["", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        L += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in h["recent"]]
    L += ["", "> Tham khảo, không thay luật. Bootstrap bốc từng nến độc lập nên mất quán tính trong ngày; "
          "ngày gap down lớn thường biến động mạnh hơn mẫu 60 phiên. Mô phỏng trên SOXL US, quy CAD theo tỉ lệ hiện tại."]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["buy", "gapup"], default="buy")
    ap.add_argument("--live", action="store_true", help="bắt đầu từ nến 5 phút mới nhất hôm nay")
    ap.add_argument("--gap", type=float, default=-8.0, help="không --live: gap giả định lúc mở (%%)")
    ap.add_argument("--entry", type=float, help="giá mua SOXL (USD)")
    ap.add_argument("--entry-ne", type=float, help="giá mua SOXL.NE (CAD)")
    ap.add_argument("--offset", type=float, default=0.10, help="offset thủ vốn trên SOXL.NE (CAD), mặc định 0.10")
    ap.add_argument("--ne-ratio", type=float, help="ép tỉ lệ giá SOXL.NE/SOXL (mặc định tự lấy từ nến 5 phút mới nhất)")
    ap.add_argument("--no-ne", action="store_true")
    ap.add_argument("--bear", action="store_true", help="dùng bậc bear −10/−13/−16/−19")
    ap.add_argument("--sims", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=19)
    ap.add_argument("--lookback", type=int, default=60)
    ap.add_argument("--md", action="store_true")
    args = ap.parse_args()
    try:
        out = run(args)
    except Exception as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    if args.md:
        print("\n" + to_markdown(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
