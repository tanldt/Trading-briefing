# Hướng dẫn soxl_timemachine.py — xác suất tham khảo đến hết phiên

Script: `soxl_timemachine.py` (ý tưởng mượn từ `/trader-timemachine` của bộ Day Trader Skill). Mô phỏng trên SOXL US (dữ liệu SOXL.NE trên yfinance không đáng tin), quy mức giá sang CAD theo tỉ lệ SOXL.NE/SOXL.

**Chỉ chạy khi có tín hiệu theo luật** (gap down chạm bậc, hoặc gap up >5%). Ngày "No gap" không cần chạy. Luôn thêm `--md`.

## Setup 1 — Pre-market, dự kiến gap down chạm bậc
Lúc ~08:45 ET, khi giá pre-market SOXL US đã thấp hơn đóng cửa hôm qua từ 8% trở lên.
```
.venv/Scripts/python soxl_timemachine.py --gap -9.5 --md
```
- `--gap`: gap dự kiến lúc mở (%), lấy giá pre-market SOXL US so với đóng cửa hôm qua.
- Tỉ lệ CAD tự lấy từ nến 5 phút SOXL.NE mới nhất (phiên trước nếu đang pre-market). Kiểm tra dòng `SOXL.NE/SOXL = …` trong kết quả; nếu báo "chưa có tỉ lệ CAD" thì truyền `--ne-ratio <SOXL.NE/SOXL>`, không thì offset thủ vốn bị tính 0.10 **USD** thay vì 0.10 CAD (stop lệch ~4 lần).
- Mặc định giả sử bụp đúng ở giá mở.
- Xem: **khớp bậc kế tiếp hôm nay** (cao → đặt sẵn lệnh bậc sau) và bảng **lịch sử gap ≤ X%**.

## Setup 2 — Trong phiên, đã bụp
Lúc ~10:15 hoặc 14:30 ET, sau khi lệnh ở bậc gap down đã khớp.
```
.venv/Scripts/python soxl_timemachine.py --live --entry-ne 9.20 --md
```
- `--live`: chạy tiếp từ nến 5 phút mới nhất hôm nay; tự lấy tỉ lệ CAD theo giá hiện tại.
- `--entry-ne`: giá mua thật trên SOXL.NE. Bỏ trống → coi như mua ở giá hiện tại.
- `--offset 0.10`: offset thủ vốn (CAD), mặc định đã là 0.10.
- Xem:
  - **Kích hoạt thủ vốn**: xác suất giá vượt giá mua + 0.10 để đặt được stop.
  - **Bị stop thủ vốn**: xác suất giá quay lại chạm mức đó.
  - **Không lên tới stop**: xác suất lô còn kẹt tới cuối phiên.
- Báo **"đã xuyên bậc cuối → DỪNG MUA"** → làm theo luật: không mua thêm, đặt bán các lô bậc trên ở đúng giá mua.

## Setup 3 — Gap up >5%, đang giữ share
Đã đẩy 1/5 hoặc 1/3, phần còn lại giữ với stop +5%.
```
.venv/Scripts/python soxl_timemachine.py --live --mode gapup --md                     # trong phiên
.venv/Scripts/python soxl_timemachine.py --gap 7 --mode gapup --md   # pre-market
```
- Stop = đóng cửa hôm qua × 1.05 (có quy CAD).
- Xem: **stop +5% bị chạm trước đóng cửa**.
- **Tin bảng lịch sử hơn cột bootstrap**: bootstrap lấy mẫu từ ngày bình thường, không giữ đà của ngày gap up (chạy thử 22/12/2026: bootstrap 93%, lịch sử thật 50%).

## Setup 4 — Thị trường bear
Khi `soxl_method.py` báo regime bear, thêm `--bear` vào Setup 1 hoặc 2 → bậc −10/−13/−16/−19% thay cho −8/−11/−14/−17%.

## Cách đọc kết quả
| Cột / bảng | Ý nghĩa | Mức tin cậy |
|---|---|---|
| Bootstrap (10.000 lần) | Mỗi nến 5 phút bốc ngẫu nhiên từ cùng khung giờ | Mất đà trong ngày, đuôi phân phối hẹp |
| 58–60 đường thật | Áp nguyên phần còn lại của từng phiên cũ | Giữ được đà, nhưng ít mẫu |
| Lịch sử cùng setup (2 năm nến ngày) | Ngày gap tương tự thực sự đóng cửa ra sao | Gần thực tế nhất, không biết thứ tự giá trong ngày |

- Cả ba cùng hướng → tin hơn. Lệch nhau → ưu tiên bảng lịch sử.
- Gap bất thường trong bảng lịch sử (vd +45% ngày 23/11/2026) thường do yfinance thiếu phiên → bỏ qua dòng đó.

## Tham số phụ
- `--sims 20000`: số lần mô phỏng (mặc định 10.000).
- `--seed 19`: giữ nguyên seed → kết quả lặp lại được.
- `--lookback 40`: số phiên làm mẫu, tối đa 60 (giới hạn nến 5 phút của yfinance).
- `--entry 36.5`: giá mua USD trên SOXL US.
- `--ne-ratio 0.254`: ép tỉ lệ SOXL.NE/SOXL thay vì tự lấy.
- `--no-ne`: bỏ quy đổi CAD.

## Nguyên tắc
Con số chỉ để hiệu chỉnh xác suất chủ quan (mục 3 của bản khuyến nghị), **không thay luật**. Hành động vẫn theo luật: bụp theo bậc, thủ vốn, No Gapup No Sell, không DCA.

## Lịch chạy tự động
Các task `soxl-premarket`, `soxl-open`, `soxl-afternoon` (Claude desktop) có Bước 1b: pre-market luôn chạy `--gap -8` (bear `--bear --gap -10`); trong phiên chỉ chạy `--live` khi có gap down chạm bậc hoặc gap up >5%.
