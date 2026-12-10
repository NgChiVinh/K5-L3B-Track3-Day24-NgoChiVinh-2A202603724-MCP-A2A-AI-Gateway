# Architecture Record · Day 24 · Track 3

Ngo Chi Vinh · 2A202603724. Tài liệu mô tả đúng code trong `src/student_agent/workflow.py`,
`rules.py`, `claims.py`. Không ghi prompt hay chain-of-thought (hệ thống không dùng LLM).

## 1. System overview

```text
inputs/<case_id>.json
   │  (CLI ghi case_received)
   ▼
Coordinator (solve_case) ── parse_claim(message) → ClaimHint (chỉ là gợi ý, không phải bằng chứng)
   │
   ├─ task_assigned ─► Order agent ──── get_order (bắt buộc), get_order_items ─┐
   │   (dừng ở đây nếu order found=false)                                      │
   ├─ task_assigned ─► Payment agent ── get_payments ──────────────────────────┤
   ├─ task_assigned ─► Shipment agent ─ get_shipment ──────────────────────────┤  ResilientGateway
   ├─ task_assigned ─► Refund agent ─── get_refunds ───────────────────────────┤  (idempotency,
   │        (mỗi agent: tool_result_consumed cho từng ref, rồi handoff)        │   retry, timeout)
   │                                                                           │        │
   │   rules.required_policy_topics(bundle, hint)                              │        ▼
   ├─ task_assigned ─► Policy agent ─── get_policy(topic) ×n, policy_decided ──┘   MCP server
   │
   │   rules.decide(bundle, hint) → Decision → build_output (chỉ trích ref của domain cần)
   ├─ task_assigned ─► Verifier ── verify_output: PASS hoặc DOWNGRADED_<lý do>
   ▼                                  verification_completed
outputs/<case_id>.json, traces/trace.jsonl  (CLI ghi case_finalized; results/runs.csv)
```

Ba lớp: `claims.py` đọc lời khách bằng regex → `ClaimHint`; `rules.py` là hàm thuần (dữ liệu
evidence + policy → quyết định, test offline); `workflow.py` là các agent gọi MCP, ghi trace,
ghép output và verifier.

## 2. Agent ownership

| Actor | Input | Trách nhiệm | Output/handoff |
| --- | --- | --- | --- |
| Coordinator (`solve_case`) | case input (`case_id`, `referenced_order_ids`, `customer_message`, `received_at`) | Đọc lời khách thành gợi ý, giao việc theo thứ tự cố định, ghép `Bundle`, gọi `decide`, giao cho verifier. **Không gọi tool** | `task_assigned` (LOOKUP_ORDER, CHECK_PAYMENTS, CHECK_SHIPMENT, CHECK_REFUNDS, LOOKUP_POLICY, VERIFY_OUTPUT) |
| Order/item | `order_id` | `get_order` (bắt buộc), `get_order_items`. Xác định đơn có tồn tại | `handoff` ORDER_FOUND / ORDER_NOT_FOUND / ITEMS_UNAVAILABLE, `item_count` |
| Payment | `order_id` | `get_payments`: các lần capture | `handoff` PAYMENTS_CHECKED / PAYMENTS_UNAVAILABLE, `capture_count` |
| Shipment | `order_id` | `get_shipment`: bàn giao, ngày giao theo hãng | `handoff` SHIPMENT_FOUND / NO_SHIPMENT / SHIPMENT_UNAVAILABLE |
| Refund | `order_id` | `get_refunds`: trạng thái hoàn tiền | `handoff` REFUNDS_CHECKED / REFUNDS_UNAVAILABLE, `refund_count` |
| Policy | danh sách topic do `required_policy_topics` tính | `get_policy(topic)` chỉ cho topic cần; ghi `policy_decided` APPLY_<TOPIC> | `handoff` POLICY_READY / POLICY_UNAVAILABLE |
| Verifier (`verify_output`) | output nháp + tập ref đã consumed trong case | Kiểm invariant mục 6. **Không gọi tool** | `verification_completed` PASS / DOWNGRADED_<LÝ_DO> kèm `evidence_refs` |

Quyền gọi tool: mỗi agent chỉ gọi tool của miền mình như bảng trên. Không agent nào gọi
`get_customer`, `get_product`, `get_seller`: kết luận không cần (seller lấy từ `items`), và trích
các domain đó làm giảm độ chính xác evidence.

## 3. Giao tiếp giữa các agent

- **Envelope giao việc**: `task_assigned` (actor `coordinator`, `target` = agent, `decision_code` =
  nhiệm vụ). Tham số duy nhất là `order_id` lấy từ `referenced_order_ids[0]` của chính case, và
  danh sách topic cho policy agent.
- **Envelope trả về**: hàm agent trả dữ liệu `data` của evidence (hoặc `None` nếu nguồn lỗi) cho
  coordinator; ref được lưu vào `CaseContext.refs[domain]`. Trace ghi `handoff` (actor = agent,
  `target` = `coordinator`, `decision_code` như bảng mục 2, `attributes` chỉ là số đếm).
- **Correlation**: mọi lời gọi và event mang `case_id` của case; `CaseContext` tạo mới mỗi case nên
  không có state chung; CLI gọi `gateway.forget_case(case_id)` sau mỗi case.
- **Điều kiện handoff**: order agent luôn chạy trước. Nếu `get_order` trả `found=false` thì các
  agent payment/shipment/refund/policy **không** được giao việc (không có đơn để điều tra). Nếu
  đơn tồn tại, cả bốn agent chuyên trách đều được giao (thu rộng), policy agent chạy sau cùng với
  topic do luật chọn.
- **Timeout và vòng lặp**: mỗi agent chạy đúng một lần mỗi case, theo thứ tự cố định, không có
  vòng lặp hay gọi lại agent. Timeout từng lời gọi là `RetryPolicy.call_timeout` = 60 s, tối đa 3
  lần thử (`resilience.py`).

## 4. Evidence lifecycle

1. `CaseContext.fetch` gọi `gateway.call` (order, bắt buộc) hoặc `gateway.try_call` (các nguồn
   khác). `EvidenceGateway` của starter đã kiểm envelope theo `mcp-evidence-response-v1`.
2. Lấy `evidence_ref` và `domain` từ envelope, lưu vào `refs[domain]` (policy lưu theo
   `policy:<topic>`), thêm vào `consumed`, và emit `tool_result_consumed` (actor = agent,
   `tool_name`, `evidence_refs=[ref]`) ngay khi agent dùng dữ liệu đó.
3. `found=false` vẫn là evidence: ref của `get_order` không tồn tại được trích khi kết luận
   `insufficient_evidence` (bằng chứng của sự vắng mặt).
4. **Thu rộng, trích hẹp**: `build_output` chỉ trích ref của các domain mà `Decision.domains` cần
   cho loại vấn đề (ví dụ `duplicate_charge`: order + payment + policy `payments`;
   `late_delivery_*`: order + item + shipment + policy `late_delivery` (+ `data_sources` khi xung
   đột)). Bảng đầy đủ: `docs/superpowers/notes/data-findings.md`.
5. Evidence không dùng lại giữa các case: `CaseContext` mới mỗi case, khoá idempotency chứa
   `case_id`, và `forget_case` xoá cache sau case. Không tự tạo hay sửa ref.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Hết lần retry thì `GatewayError(transient)`, case ra `insufficient_evidence` (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found | Không: cache âm theo idempotency key | `try_call` để agent hạ cấp kết luận, hoặc fallback của CLI | `FALLBACK_TOOL_NOT_FOUND` |
| Response sai evidence contract | Không | Fallback, không dùng dữ liệu đó | `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc | Không trace prompt; ghi `provider` vào attributes nếu cần |
| Nguồn không bắt buộc (items, payments, shipment, refunds) hết retry | Có (trong gateway) | `try_call` trả `ok=False`; agent trả `None`; `decide` ra `insufficient_evidence` / `needs_investigation`, refund 0, chỉ trích ref đã nhận | `handoff` `*_UNAVAILABLE` |
| Policy không lấy được | Có (trong gateway) | Không áp luật thiếu policy: `needs_investigation`, confidence 0.3, refund 0, cause thêm `POLICY_UNAVAILABLE` | `handoff` POLICY_UNAVAILABLE |
| Source conflict (order vs shipment lệch `delivered_at`, `handed_to_carrier_at`, `estimated_delivery_date`) | Không (không phải lỗi tạm thời) | Policy agent lấy `get_policy("data_sources")`; dùng nguồn policy chọn (shipment), ghi `data_conflicts` với `selected_source` và `resolution_code` `CARRIER_TRACKING_AUTHORITATIVE`; confidence ≤ 0.8. Policy không nói rõ nguồn → `selected_source=null`, `UNRESOLVED`, hạ cấp `needs_investigation` | `policy_decided` APPLY_DATA_SOURCES |
| Invalid specialist result (output nháp vi phạm invariant mục 6) | Không | Verifier hạ cấp: `needs_investigation`, confidence ≤ 0.4, refund 0, action `ESCALATE_TO_MANUAL_REVIEW`, bỏ ref không consumed; không "sửa" kết luận | `verification_completed` `DOWNGRADED_<LÝ_DO>` |

Kiểm thử offline: `day24 simulate`, `pytest -q` (65 test của khoá) và `pytest tests_student -q`
(test của tôi: luật, trace, hạ cấp khi nguồn lỗi, verifier chặn ref lạ).

Retry có giới hạn và idempotent. Không chuyển missing evidence thành dữ liệu phỏng đoán.

## 6. Verification invariants

`verify_output(output, consumed)` kiểm trước khi chốt; vi phạm đầu tiên thành `decision_code`:

| Invariant | Mã khi vi phạm |
| --- | --- |
| Có ít nhất một `evidence_ref` | `NO_EVIDENCE` |
| Mọi ref trong output đã được consumed **trong case này** (evidence ownership + entity scope) | `UNCONSUMED_REF` |
| `sum(refund_lines.amount_brl)` = `recommended_refund_brl` (2 chữ số) | `REFUND_TOTAL_MISMATCH` |
| `no_action` ⇒ không hoàn tiền | `NO_ACTION_WITH_REFUND` |
| `action_required` ⇒ có `resolution_actions` | `ACTION_WITHOUT_STEPS` |
| `insufficient_evidence` ⇒ refund 0 và confidence ≤ 0.4 | `INSUFFICIENT_BUT_CONFIDENT` |
| confidence ∈ [0, 1] | `CONFIDENCE_OUT_OF_RANGE` |
| Seller chịu trách nhiệm phải nằm trong `affected_entities.seller_ids` | `SELLER_NOT_IN_ENTITIES` |

Schema output do CLI kiểm (`contracts.validate_output`) sau khi `solve_case` trả về. Confidence:
0.9 khi luật khớp rõ, 0.85 cho `unsupported_claim`, 0.8 khi có xung đột nguồn, 0.4 cho
`insufficient_evidence`, 0.3 khi thiếu policy.

## 7. Reproducibility

- Python 3.12.10 (yêu cầu ≥ 3.11), `python -m pip install -e ".[dev]"`; phụ thuộc theo khoảng
  phiên bản trong `pyproject.toml` (`mcp>=2,<3`, `jsonschema>=4.25,<5`, `httpx2>=2,<3`).
- Không dùng LLM (`LLM_PROVIDER` rỗng): kết quả tất định với cùng dữ liệu.
- Concurrency: CLI chạy tuần tự 1 case một lần; trong case các agent chạy tuần tự. Không seed ngẫu
  nhiên trong code của tôi (jitter retry dùng `random.Random()` của starter).
- Dữ liệu: `day26-cases-v2.zip` (SHA-256 `4cc6a307…43cd`) + Olist Kaggle, `day24 build-world` báo
  "matches the course data".
- Lệnh: `day24 mock-server [--fault-rate F]`, `day24 run --note "<điều kiện>"`, `day24 validate`,
  `day24 package`, `day24 verify --mssv 2A202603724`.
- Tài nguyên: CPU, 100 case chạy vài giây khi không lỗi.
