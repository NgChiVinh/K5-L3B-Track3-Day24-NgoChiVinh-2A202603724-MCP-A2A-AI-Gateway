# Báo cáo Day 24 · Track 3 · Ngo Chi Vinh · 2A202603724

Fork: https://github.com/NgChiVinh/K5-L3B-Track3-Day24-NgoChiVinh-2A202603724-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `5875fa2` (2026-12-10 16:10:52 +07:00 = 09:10:52Z), trước lần chạy thí nghiệm đầu tiên `fault=0` lúc 09:11:18Z trong `results/runs.csv`.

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

| Điều kiện | `retries` dự đoán → đo | `failures` dự đoán → đo | `fallback_cases` dự đoán → đo |
|---|---|---|---|
| `fault=0` | 0 → 0 | 0 → 0 | 0 → 0 |
| `fault=0.05` | ≈ 29 → 31 | 0 → 0 | 0 → 0 |
| `fault=0.2` | ≈ 135 → 143 | ≈ 4,5 → 5 | 0–2 → 0 |

- Cả ba dự đoán `retries` nằm trong khoảng đã nêu: ở `fault=0.05` đo 31 so với 29 kỳ vọng (lệch
  +2), ở `fault=0.2` đo 143 so với 135 (lệch +8, ≈ +6 %). Độ lệch này là nhiễu ngẫu nhiên của lỗi
  tiêm (độ lệch chuẩn của số retry ở `fault=0.2` ≈ √(561·0,24·0,76) ≈ 10), không phải sai cơ chế.
- Chỗ dự đoán **chưa đủ**: tôi giả định `requests` giữ nguyên 561. Ở `fault=0.2` đo được
  `requests` = 558 (ít hơn 3). Cơ chế: 3 case có `get_payments` hỏng hẳn bị luật kết luận
  `insufficient_evidence` ngay, nên policy agent không cần lấy `get_policy` cho 3 case đó: mỗi case
  bớt 1 request. Lỗi ở một nguồn làm thay đổi cả số lời gọi phía sau.
- Dự đoán `fallback_cases` = 0–2 đúng (đo 0): 5 lời gọi hỏng hẳn đều rơi vào tool dùng `try_call`
  (3 × `get_payments`, 2 × `get_shipment`), không lời gọi `get_order` nào hỏng cả 3 lần.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `fd057f1f0341` | 561 | 561 | 0 | 0 | 0 |
| `fault=0.05` | `fd057f1f0341` | 561 | 592 | 31 | 0 | 0 |
| `fault=0.2` | `fd057f1f0341` | 558 | 701 | 143 | 5 | 0 |

Lần chạy được chấm là `final` (server không lỗi, cùng `workflow_sha` `fd057f1f0341`): 561
`requests`, 561 `server_calls`, 0 `retries`, 0 `failures`, 0 `fallback_cases`.

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? Ở `fault=0.05`, retry che **toàn bộ**: 31 lần lỗi 503
  được thử lại thành công, `failures` = 0, 100/100 case cho cùng kết luận như `fault=0`. Ở
  `fault=0.2`, retry che được 143 trên 148 lần lỗi tạm thời gặp phải (≈ 97 %); 5 lời gọi hỏng cả 3
  lần (`failures` = 5, gần với kỳ vọng 558 · 0,2³ ≈ 4,5). Với giới hạn 3 lần thử, tỉ lệ lời gọi
  hỏng hẳn là f³: 0,0125 % ở `fault=0.05` so với 0,8 % ở `fault=0.2`, nên khoảng `fault` 0,2 là lúc
  bắt đầu có lời gọi không cứu được trong một lần chạy 100 case.
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? Mỗi lần retry là một
  lời gọi thật tới server nhưng vẫn cùng một request logic. Không có cache hit nên
  `server_calls` = `requests` + `retries`: `fault=0.05`: 592 = 561 + 31 (+5,5 %); `fault=0.2`:
  701 = 558 + 143 (+25,6 %). Ở `fault=0`, 561 = 561 (không retry).
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? Không case nào
  bị fallback (`fallback_cases` = 0), vì 5 lời gọi hỏng hẳn không rơi vào `get_order`, tool duy nhất
  dùng `gateway.call`. Tuy vậy 3 case bị **hạ cấp** do `get_payments` hỏng hẳn: `L3A_MOCK_055` và
  `L3A_MOCK_068` (ở `fault=0`: `valid_split_payment`, `no_action`, confidence 0,9) và
  `L3A_MOCK_074` (ở `fault=0`: `canceled_order_paid`, hoàn tiền) đều thành `insufficient_evidence`
  / `needs_investigation`, confidence 0,4, refund 0, cause `PAYMENT_SOURCE_UNAVAILABLE`, chỉ trích
  ref `get_order` đã nhận. Hai lời gọi `get_shipment` hỏng (`L3A_MOCK_054`, `L3A_MOCK_056`) không đổi
  kết luận vì loại vấn đề của hai case đó (`unavailable_order_paid`, `refund_pending`) không cần
  shipment. Kết luận được chấm lấy từ lần `final` với server không lỗi, nên 3 case này không bị mất
  điểm trong bài nộp.

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- `server_503_twice`: client naive gọi `get_order` 1 lần, gặp `503 service unavailable` và crash
  (`RuntimeError`), mất cả case. `ResilientGateway._call_with_retry` dùng `classify()` thấy chuỗi
  `503` / `unavailable` thuộc `TRANSIENT_MARKERS` → `ErrorKind.TRANSIENT`, chờ theo
  `RetryPolicy.delay` (backoff 0,5 s → 1 s, có jitter) và thử lại: 4 lời gọi, 2 retry, kết quả OK.
- `duplicate_calls`: naive gửi 5 lời gọi tới server cho cùng một `(case_id, tool, args)`; resilient
  chỉ gửi 2, 3 lời gọi còn lại được gộp (`dedup` = 3) nhờ khoá `idempotency_key` (băm
  `case_id` + tool + args): kết quả đã có trả từ `_results`, lời gọi đang chạy dùng chung
  `_inflight` future. Server không cấp ref mới cho request trùng.
- `full_outage`: hết 3 lần thử, resilient raise `GatewayError(transient)` và case rơi về
  `insufficient_evidence` (FALLBACK) thay vì crash hay đoán dữ liệu.

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.
Số liệu từ lần chạy `final`.

### 3.1 Một case `insufficient_evidence`

`L3A_MOCK_007`: "I paid for order 17730abf… and never heard back. What happened?"

- Coordinator giao `LOOKUP_ORDER` cho order-agent. `get_order` trả `found=false` (có warning
  "entity not found in source system"), ref `ev_MOCK_mtMAG7Ps0egOGebbLFiCQeA39zsPxq1P`
  (`tool_result_consumed`, order-agent). Order-agent handoff `ORDER_NOT_FOUND`; coordinator không
  giao việc cho payment/shipment/refund/policy vì không có đơn để điều tra.
- Kết luận: `insufficient_evidence`, `needs_investigation`, confidence 0,4, refund 0, responsible
  `unknown`, action `ESCALATE_TO_MANUAL_REVIEW`. Verifier `PASS` (invariant: insufficient ⇒ refund 0,
  confidence ≤ 0,4).
- Vì sao không phải `unsupported_claim`: `unsupported_claim` cần evidence **có** dữ liệu nói ngược
  lời khách (ví dụ đơn giao đúng hạn). Ở đây hệ thống không có dữ liệu nào về đơn (cũng không có
  payment), nên không thể khẳng định hay bác bỏ việc khách đã trả tiền. Ref `found=false` là bằng
  chứng của sự vắng mặt, được trích dẫn. 9/100 case thuộc nhóm này.

### 3.2 Một case có `data_conflicts`

`L3A_MOCK_022`: "Order e6b23db7… arrived 11 days late. I want compensation."

- order-agent: `get_order` (`ev_MOCK_q8GV6K9DZNaqB_v_8va9NjWxS2W9hXKu`), `get_order_items`
  (`ev_MOCK_zI_RtOs2Mb5-jISh43kGSNZoS2c_aqxB`, 2 item, 2 seller, tổng freight 32,65);
  shipment-agent: `get_shipment` (`ev_MOCK_mOSnNcApSFXT59dFo8F7_I0yjhbqS4_W`); payment-agent và
  refund-agent cũng chạy nhưng ref của họ không được trích (không liên quan tới trễ hàng).
- Xung đột: order ghi giao ngày 2017-05-17, shipment ghi 2017-05-18. `required_policy_topics` thấy
  xung đột nên policy-agent lấy `get_policy("data_sources")`
  (`ev_MOCK_vZSTzhOdlBEKLpYESM3JVe91bZlC2Cvx`): "Carrier tracking (shipment) is authoritative".
  Output ghi `data_conflicts` = `delivered_at`, sources `order`/`shipment`, `selected_source`
  `shipment`, `CARRIER_TRACKING_AUTHORITATIVE`.
- Luật `late_delivery` (`ev_MOCK_ODZzwB5K452Thk46JrmmuPJQt72QBT1t`): ngày giao 2017-05-18 > ngày dự
  kiến 2017-05-12 (so ngày lịch) → trễ. Bàn giao cho hãng 2017-05-04 11:36 sau `shipping_limit_date`
  muộn nhất 2017-04-26 21:01 → lỗi seller.
- Kết luận: `late_delivery_seller`, `action_required`, hoàn 32,65 BRL (tổng freight, entity
  order_id), 2 seller chịu trách nhiệm, confidence 0,8 (hạ từ 0,9 vì hai nguồn lệch nhau). Ở case
  này xung đột không đổi kết luận (cả 17 và 18 đều sau 12), nhưng trong test
  `test_delivered_at_conflict_uses_policy_source` nguồn được chọn đổi kết luận từ đúng hạn sang trễ.

### 3.3 Một case bạn làm sai hoặc không chắc

`L3A_MOCK_005`: "Order 68664ce4…: item out of stock and I was charged anyway."

- order-agent: `get_order` (`ev_MOCK_j687MP9Z-OdkZKMT3VMLk2ifUft3xi2W`, `order_status` =
  `unavailable`), `get_order_items` (`ev_MOCK_ZWKsWWcwg_wTtTBJU9talm-zWyoLGyEi`, `items: []`);
  payment-agent: `get_payments` (`ev_MOCK_3u03IsIYkZuicenJCsP7YESvE0k6srgF`, 1 capture 245,66);
  policy `refund` (`ev_MOCK_K0dB6FOwxAcqG-IR5GU4YOPrbrovchCr`): hoàn toàn bộ số đã capture.
- Kết luận: `unavailable_order_paid`, hoàn 245,66 BRL, confidence 0,9.
- Chỗ **không chắc**: bên chịu trách nhiệm. Policy không nói ai chịu trách nhiệm khi hàng hết. Tôi
  chọn `platform` (party_id null) vì `items: []` nên không có `seller_id` có evidence; ghi
  `seller` với id null có thể bị scorer coi là thiếu nhất quán (seller không nằm trong
  `seller_ids`). Nếu đáp án mong đợi `seller`, cả 9 case `unavailable_order_paid` mất phần điểm
  responsible party. Tương tự, `refund_pending` / `valid_split_payment` / `unsupported_claim` tôi
  để `responsible_parties` rỗng. Cách sửa: đọc phần phản hồi của scorer (điểm theo thành phần của
  partition public); nếu điểm `semantic` của nhóm này thấp, thử `seller` / `payment_provider` và so
  điểm trước/sau với cùng điều kiện `fault=0`.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Mỗi case chỉ có đúng một bất thường được tiêm (phân bố 9–10 case/loại), nên luật xét theo thứ tự cố định không gặp case có hai vấn đề cùng lúc (ví dụ vừa trễ vừa trừ trùng). Trên dữ liệu thật, thứ tự ưu tiên trong `_diagnose` có thể bỏ sót vấn đề thứ hai. Mọi capture đều `captured`, nên luật không xử lý authorization bị huỷ hay chargeback |
| Lời khiếu nại sinh từ mẫu câu | Có 18 mẫu câu tiếng Anh; 9 regex trong `claims.py` phân loại đúng 100/100 câu, nhưng chỉ vì câu theo mẫu. Lời khách thật (nhiều ngôn ngữ, mơ hồ, gõ sai) sẽ làm hint sai nhánh, ví dụ khách viết "cobrança duplicada" sẽ không vào nhánh thanh toán; cần LLM qua `llm_gateway.py` có rule fallback |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi tiêm độc lập, đều theo từng lời gọi, luôn là 503 và hết ngay ở lần sau, nên retry 3 lần đủ che 97 % lỗi ở `fault=0.2`. Lỗi thật thường theo đợt (cả nguồn sập vài phút) và có độ trễ lớn: khi đó 3 lần thử với backoff 0,5–1 s không đủ, số case hạ cấp sẽ cao hơn nhiều so với 3/100 đo được |
| Chấm bằng scorer so với đáp án có sẵn | Điểm chỉ đo khớp với đáp án của người ra đề (mã `reason_code`, action, bên chịu trách nhiệm có thể khác cách tôi đặt tên); tôi không có đáp án nên không đo được độ chính xác thật ở local. `day24 validate` chỉ chứng minh đúng schema, không chứng minh đúng nghiệp vụ; nhân viên chăm sóc khách hàng thật có thể đánh giá khác |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

- **AI**: Claude Code (model Claude Opus 5.5) trong IDE Antigravity: đọc đề và lập kế hoạch
  (`docs/superpowers/plans/2026-12-10-day24-solve-case.md`), viết script khảo sát dữ liệu
  `dev/probe_mcp.py`, viết `claims.py`, `rules.py`, `workflow.py` theo kiểu test trước
  (`tests_student/`), chạy thí nghiệm, nháp `ARCHITECTURE.md` và báo cáo này. Tôi đã đọc lại và chịu
  trách nhiệm giải thích từng dòng code.
- **Tài liệu**: README, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `RUBRIC.md`,
  `RULES.md`, JSON Schema trong `contracts/`, nội dung 5 policy lấy qua `get_policy`;
  `docs/advanced/01-mcp-apps.md`, mã nguồn `mcp.server.apps` (mcp 2.3.0) và `examples/basic-host`
  của repo ext-apps cho bài bonus 1; `docs/advanced/02-ag-ui.md` và SDK `ag-ui-protocol` 1.0.0
  (`ag_ui.core`, `ag_ui.encoder`) cho bài bonus 2. Claude Code cũng viết server/UI/test của cả hai
  bonus và các script demo Playwright.
- **Người**: không trao đổi với học viên khác.

## 6. Bonus (nếu làm)

Cả hai bài, code trong `advanced/`, hướng dẫn chạy và trả lời câu hỏi thảo luận:
[advanced/README.md](../../advanced/README.md). `pytest advanced/tests -q` → 26 passed.

### Bài 1 · MCP Apps

- Server `case-review` (`advanced/case_review/server.py`) chỉ đọc `outputs/` và `traces/`, chỉ ghi
  `review/flags.jsonl`, không gọi Evidence Gateway. Tool `review_case(case_id)` gắn UI
  `ui://case-review/review.html` (MIME `text/html;profile=mcp-app`), `flag_case` chỉ cho UI
  (`visibility=["app"]`), cùng `list_cases` và `list_flagged` cho model.
- UI (`advanced/case_review/review.html`) là HTML tự chứa, JSON-RPC qua `postMessage`, chỉ nhận
  message từ `window.parent`, render bằng `textContent`.
- Test: `pytest advanced/tests -q` → 16 passed, client in-process `mcp.Client`. Có test cho
  `_meta.ui`, MIME của resource, phát hiện ref không có `tool_result_consumed`, chặn `../secrets`,
  `flag_case` idempotent (2 lần gọi → 1 dòng) và không sửa `outputs/`, và CORS cho host trình duyệt.
- Demo trong `basic-host` của ext-apps, chạy tự động bằng Chromium headless
  (`advanced/demo/demo.mjs`): duyệt 3 case (`L3A_MOCK_022`, `L3A_MOCK_007`, `L3A_MOCK_005`) và đánh
  dấu 1 case (`L3A_MOCK_005`, `WRONG_RESPONSIBLE_PARTY`, chính là điểm tôi không chắc ở mục 3.3).
  Bấm lần 2 cùng lý do, UI báo "không ghi trùng" và `review/flags.jsonl` vẫn có 1 dòng.

| Bước | Ảnh |
|---|---|
| `review_case` case 022: xung đột `delivered_at`, 5 ref đều có agent `tool_result_consumed`, timeline 23 event | ![case 022](../../advanced/screenshots/01-review-L3A_MOCK_022-data-conflict.png) |
| Đổi sang case 007 trong UI (`tools/call` từ view): `insufficient_evidence`, 1 ref | ![case 007](../../advanced/screenshots/02-review-L3A_MOCK_007-insufficient.png) |
| Case 005: `unavailable_order_paid` | ![case 005](../../advanced/screenshots/03-review-L3A_MOCK_005-unavailable.png) |
| Đánh dấu case 005 | ![flag](../../advanced/screenshots/04-flag-L3A_MOCK_005.png) |
| Bấm lại cùng lý do: idempotent | ![flag again](../../advanced/screenshots/05-flag-again-idempotent.png) |

### Bài 2 · AG-UI

- Web app hai khung (`advanced/agui_timeline/`): chọn `case_id`, backend chạy chính `solve_case`
  đã nộp (không sửa) với `ObservingGateway` bọc `ResilientGateway` và `ObservingTrace` bọc
  `TraceWriter`, rồi stream AG-UI qua SSE (`POST /agui`, Starlette + `EventEncoder`). Mỗi lời gọi
  MCP thành `TOOL_CALL_START/ARGS/END/RESULT`; `RESULT` chỉ có `evidence_ref`, `domain`, `found`,
  số lần thử, số retry, không có `data`. `task_assigned`/`handoff` thành `STEP_STARTED/FINISHED`;
  mỗi trace event thành `STATE_DELTA add /timeline/-`; output cuối thành `replace /output` cộng
  một tin nhắn tóm tắt.
- Chat hỏi tiếp ("hoàn bao nhiêu?", "ai chịu trách nhiệm?", "bằng chứng nào?", "xung đột dữ
  liệu?") trả lời bằng rule, chỉ đọc output gần nhất của cùng `threadId`, không gọi MCP hay LLM.
- Frontend thuần (`static/index.html`): `fetch` + `ReadableStream` tự tách frame SSE, tự áp JSON
  Patch, chỉ dùng `textContent`.
- Trace demo ghi vào `traces/agui-trace.jsonl`, không đụng `traces/trace.jsonl`, `outputs/`,
  `results/runs.csv`. Tôi kiểm SHA-256 ba file nộp bài trước và sau demo: không đổi.
- Test (`advanced/tests/test_agui.py`, 10 test, gateway giả có 503 có chủ ý):
  - quy tắc thứ tự event;
  - replay `STATE_SNAPSHOT` + `STATE_DELTA` → `status=done`, đủ 5 loại event;
  - `get_payments` lỗi 2 lần → `retries=2` mà vẫn xong;
  - hỏi tiếp trong cùng thread, không có lời gọi MCP mới;
  - solver ném `NotImplementedError` → `RUN_ERROR`;
  - case lạ → `RUN_ERROR`;
  - endpoint HTTP trả `text/event-stream`;
  - client ngắt giữa chừng → task `solve_case` bị huỷ.
- Demo với `day24 mock-server --fault-rate 0.05` (`advanced/demo/agui_demo.mjs`, Chromium
  headless). Các case 001 và 002 chạy không có lỗi nào. Case `L3A_MOCK_003` có `get_shipment` bị
  503 một lần và thành công ở lần thử 2 (`server_calls 7` cho `requests 6`, `retries 1`); case vẫn
  `done` (`canceled_order_paid`, hoàn 187.67 BRL). Sau đó hỏi 3 câu trong cùng thread.

| Bước | Ảnh |
|---|---|
| Đang chạy: step `order-agent` mở, tool call `get_order` vừa gửi | ![running](../../advanced/screenshots/06-agui-running.png) |
| Xong, `get_shipment` có badge `retry ×1` / `2 attempts`, stats `retries 1` | ![retry](../../advanced/screenshots/07-agui-done-with-retries.png) |
| Chat hỏi tiếp, trả lời từ output (187.67 BRL, platform, 3 evidence ref) | ![chat](../../advanced/screenshots/08-agui-chat-follow-up.png) |
