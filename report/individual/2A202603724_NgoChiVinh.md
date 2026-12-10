# Báo cáo Day 24 · Track 3 · Ngo Chi Vinh · 2A202603724

Fork: https://github.com/NgChiVinh/K5-L3B-Track3-Day24-NgoChiVinh-2A202603724-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: <điền mã commit>

Cơ sở: lần chạy `dev` cuối (server không lỗi) có `requests` = 561, `server_calls` = 561 cho 100
case. Mỗi lời gọi tới server hỏng độc lập với xác suất `f` (lỗi 503 tiêm ngẫu nhiên).
`ResilientGateway` thử tối đa 3 lần, nên một lời gọi logic có số retry kỳ vọng `f + f²` và hỏng hẳn
với xác suất `f³`. Chỉ `get_order` dùng `gateway.call` (hỏng hẳn → `GatewayError` → CLI fallback);
các tool khác dùng `try_call` (hỏng hẳn → case bị hạ cấp, **không** tính là fallback). Vì vậy
fallback kỳ vọng ≈ 100 · f³, còn `failures` kỳ vọng ≈ 561 · f³.

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Không có lỗi tiêm; `server_calls` = `requests` = 561 |
| `fault=0.05` | ≈ 29 (561 · 0,0525), khoảng 18–42 | 0 | Hỏng hẳn cần 3 lỗi liên tiếp: 0,05³ = 1,25·10⁻⁴; kỳ vọng 0,07 lời gọi hỏng hẳn trên 561 → gần như chắc chắn `failures` = 0 |
| `fault=0.2` | ≈ 135 (561 · 0,24), khoảng 110–160 | 0–2 (kỳ vọng 0,8) | 0,2³ = 0,008: kỳ vọng ≈ 4,5 lời gọi hỏng hẳn (`failures` ≈ 2–8), nhưng chỉ phần rơi vào `get_order` (≈ 100 · 0,008 = 0,8) thành fallback; số còn lại làm vài case bị hạ cấp `needs_investigation` / `insufficient_evidence`. `server_calls` ≈ `requests` + `retries` ≈ 700 |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

<điền: bài nào, thư mục `advanced/...`, cách chạy, ảnh chụp hoặc GIF, test>
