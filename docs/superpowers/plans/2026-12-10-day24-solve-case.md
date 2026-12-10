# Day 24 · Multi-Agent MCP `solve_case` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Viết `solve_case()` đa agent (coordinator → order/payment/shipment/refund/policy → verifier) điều tra 100 khiếu nại chỉ bằng evidence lấy qua MCP, chạy thí nghiệm độ bền, viết `ARCHITECTURE.md` + báo cáo, đóng gói và `day24 verify --mssv 2A202603724` PASS cả 9 mục.

**Architecture:** Tách 3 lớp: `claims.py` (đọc lời khách bằng regex, chỉ là *gợi ý*), `rules.py` (hàm thuần: từ dữ liệu evidence + nội dung policy ra quyết định, test offline được), `workflow.py` (coordinator, các specialist agent gọi `gateway` và ghi trace, verifier). Chiến lược evidence: **thu rộng, trích hẹp** — lấy order/items/payments/shipment/refunds cho mọi case, nhưng output chỉ trích ref thuộc các domain mà loại vấn đề đó cần (bảng GUIDE §2), vì scorer phạt evidence không liên quan.

**Tech Stack:** Python 3.11+ (máy có 3.11/3.12), `mcp`, `jsonschema`, `pytest`. Không dùng LLM (rule-based đủ; tránh phụ thuộc API key).

**Spec:** `README.md`, `docs/GUIDE.md`, `RULES.md`, `RUBRIC.md`, `CHECKPOINTS.md`, `SUBMISSION.md`, `contracts/schemas/l3a-output-v2.schema.json`, `contracts/scoring/scoring-policy-v2.json`.

## Global Constraints

- Hạn: **23:59 ngày 10/12/2026 (UTC+7)**. Commit sau hạn không tính.
- Biến thể là **`l3a`** (`VARIANT_ID = "l3a"`, schema `day24-l3a-output-v2`) dù tên repo có `L3B`. Không đổi.
- MSSV `2A202603724`, họ tên `NgoChiVinh`. `.env`: `MCP_API_KEY=sk-team-2A202603724_<chuỗi ngẫu nhiên>` (phần sau `sk-team-` ≥ 16 ký tự). Không commit `.env`.
- Báo cáo: `report/individual/2A202603724_NgoChiVinh.md` (đúng 1 file khớp `2A202603724_*.md`).
- **Chỉ được sửa**: `src/student_agent/workflow.py`, module mới trong `src/student_agent/`, `TRANSIENT_MARKERS`/`NOT_FOUND_MARKERS`/`RetryPolicy` trong `resilience.py`, `ARCHITECTURE.md`, `report/individual/`. **Không sửa** `tests/`, `contracts/`, `src/evidence_mock/`, `verify.py`, `submission.py`, `results.py`, `cli.py`, `scripts/`, `.github/` (vi phạm → trần 60 điểm).
- Mọi file trong `src/student_agent/` do mình viết **không được chứa chuỗi** `world.json`, `audit.jsonl`, `mock-data` — kể cả trong comment/docstring (`verify` check 5 quét text).
- `solve_case` chỉ dùng `case`, `gateway`, `trace`. Không tự tạo/sửa `evidence_ref`. Luôn truyền `case_id` của case hiện tại; chỉ dùng id lấy từ `referenced_order_ids` hoặc từ evidence của chính case.
- Test của mình đặt trong `tests_student/` (không đụng `tests/`). Chạy: `pytest tests_student -q`.
- `--note "dev"` khi đang code. `--note "fault=..."` **chỉ sau** khi commit dự đoán. Lần chạy cuối: server không lỗi, `--note "final"`.
- Mọi so sánh trong báo cáo phải có metric + điều kiện (ví dụ "fault=0.2: 41 retries, 3 fallback").
- Trace: không ghi prompt, suy luận hay dữ liệu cá nhân; `attributes` ≤ 20 khoá, giá trị scalar.
- Người học phải giải thích được mọi dòng `workflow.py` (coach hỏi vấn đáp) và ghi nhận AI ở mục 5 báo cáo.

## Review Focus

1. **Bàn giao cùng ngày nhưng muộn giờ**: `handed_to_carrier_at` = `2018-03-05T18:00` > `shipping_limit_date` muộn nhất `2018-03-05T10:00` → `late_delivery_seller`; còn tính trễ tới khách thì so **ngày lịch** (`delivered_at` 2018-03-10T23:59 vs `estimated` 2018-03-10T00:00 → *không* trễ). Test ở Task 3.
2. **Nhiều lần trừ tiền**: cùng `authorization_id` + cùng số tiền → duplicate; tổng > hàng+ship → mismatch; tổng = hàng+ship (sai số 0,01) → split. So sánh float phải làm tròn 2 chữ số. Test ở Task 3.
3. **Lời khách sai**: khách nói "trễ 10 ngày"/"bị trừ 2 lần" nhưng evidence nói ngược → `unsupported_claim` (có evidence) chứ không phải `insufficient_evidence` (không có evidence). Test ở Task 3.
4. **Nguồn lỗi giữa chừng** (shipment/refund trả `GatewayError` sau 3 lần retry): agent dùng `try_call`, case hạ cấp `needs_investigation` nhưng vẫn trích ref đã nhận, không đoán. Test ở Task 4.
5. **Ref trích dẫn không có trong trace**: mọi ref trong `output.evidence_refs` phải có ở một `tool_result_consumed` cùng case; verifier phải chặn. Test ở Task 4.

---

## File Structure

| File | Trách nhiệm |
|---|---|
| `dev/probe_mcp.py` (tạo, ngoài `src/`) | Script khảo sát: gọi tool cho vài case, in cấu trúc data + nội dung 5 policy |
| `docs/superpowers/notes/data-findings.md` (tạo) | Ghi tên field thật, nội dung policy, công thức tiền hoàn rút ra |
| `src/student_agent/claims.py` (tạo) | `parse_claim()` — regex đọc lời khách → gợi ý loại vấn đề |
| `src/student_agent/rules.py` (tạo) | Hàm thuần: phân loại thanh toán, trễ hàng, refund, xung đột nguồn, `decide()` |
| `src/student_agent/workflow.py` (sửa) | Coordinator, specialist agents, verifier, ghép output, trace |
| `tests_student/test_claims.py`, `test_rules.py`, `test_workflow.py` (tạo) | Test offline (fake gateway, fake trace) |
| `ARCHITECTURE.md` (sửa) | 7 mục, không còn `TODO` |
| `report/individual/2A202603724_NgoChiVinh.md` (tạo từ TEMPLATE) | Báo cáo |

---

### Task 0: Cài môi trường và dữ liệu (Checkpoint 0:00–0:15)

**Files:** `.env` (không commit)

- [ ] **Step 1:** `py -3.12 -m venv .venv`, kích hoạt, `python -m pip install -e ".[dev]"`, `Copy-Item .env.example .env`.
- [ ] **Step 2:** Sửa `.env`: `MCP_API_KEY=sk-team-2A202603724_<16+ ký tự ngẫu nhiên>`.
- [ ] **Step 3:** `powershell -ExecutionPolicy Bypass -File scripts\download_data.ps1`. **Cần người dùng**: script hỏi Kaggle token (thử Enter để bỏ qua; nếu Kaggle từ chối thì người dùng tự dán token hoặc tải tay CSV vào `data/olist/`).
  Expected: `OK: l3a / olist-v2 / 100 cases`.
- [ ] **Step 4:** `pytest -q` → PASS. `day24 mock-server` chạy nền (terminal riêng). `day24 mcp-tools` → 9 tool. `day24 run --note "dev"` → `NotImplementedError` (đúng trạng thái đề).

### Task 1: Khảo sát dữ liệu qua MCP (Checkpoint 0:15–0:30)

**Files:** Create `dev/probe_mcp.py`, `docs/superpowers/notes/data-findings.md`

**Interfaces:** Consumes `student_agent.mcp_gateway.connect_gateway(endpoint, api_key, contracts)`, `student_agent.config.Settings.load(root)`, `student_agent.cases.load_case_set(root)`.

- [ ] **Step 1:** Viết `dev/probe_mcp.py <case_id>...`: với mỗi case gọi `get_order`, `get_order_items`, `get_payments`, `get_shipment`, `get_refunds` theo `referenced_order_ids[0]`, in `data` (không cần ref); gọi một lần `get_policy` cho 5 topic `refund`, `late_delivery`, `refund_sla`, `payments`, `data_sources`.
- [ ] **Step 2:** In tất cả 100 `customer_message`, nhóm thủ công theo từ khoá ("canceled", "twice", "late", "refund", "out of stock"...). Chạy probe cho ~15 case trải đều các nhóm, kể cả case có `referenced_order_ids` rỗng hoặc order `found=false`.
- [ ] **Step 3:** Ghi vào `data-findings.md`: tên field thật của từng tool (đặc biệt `order_status`, `estimated_delivery_date` nằm ở order hay shipment, `authorization_id`, `payment_value`, `price`, `freight_value`, refund `status`/`deadline`/`failure_reason`, `handed_to_carrier_at`); **nguyên văn** từng policy; và bảng: `primary_issue` → công thức `recommended_refund_brl`, `reason_code`, `entity_id`, `responsible party_type`, `resolution_actions`, `cause_code`, `case_status` lấy từ policy nào. Policy là nguồn duy nhất cho các giá trị này — không đoán.
- [ ] **Step 4:** Commit `dev/` + notes: `git commit -m "chore: probe MCP data and record policy findings"`.

### Task 2: `claims.py` — đọc lời khách

**Files:** Create `src/student_agent/claims.py`, `tests_student/test_claims.py`

**Interfaces — Produces:**
```python
@dataclass(frozen=True)
class ClaimHint:
    families: frozenset[str]   # ⊂ {"cancel","unavailable","duplicate","overcharge","split","late","refund"}
    claimed_amount: float | None
def parse_claim(message: str) -> ClaimHint
```

- [ ] **Step 1: Test** — `test_claims.py` dùng câu thật lấy từ Task 1 cho mỗi family, ví dụ `parse_claim("My order X was canceled but I was still charged R$ 67.11.")` → `families == {"cancel"}`, `claimed_amount == 67.11`; câu không khớp gì → `families == frozenset()`.
- [ ] **Step 2:** `pytest tests_student/test_claims.py -q` → FAIL (module chưa có).
- [ ] **Step 3:** Cài bằng bảng `{family: compiled regex}` case-insensitive; số tiền theo `R\$\s*([\d.,]+)`.
- [ ] **Step 4:** PASS. Commit `feat: rule-based claim parser`.

### Task 3: `rules.py` — luật nghiệp vụ thuần

**Files:** Create `src/student_agent/rules.py`, `tests_student/test_rules.py`

**Interfaces — Consumes:** `ClaimHint` (Task 2). **Produces:**
```python
@dataclass
class Bundle:                       # data đã lấy, chưa có ref
    order: dict | None; items: list[dict] | None; payments: list[dict] | None
    shipment: dict | None; refunds: list[dict] | None
    policies: dict[str, dict]       # topic -> policy data
@dataclass
class Decision:
    primary_issue: str; case_status: str; confidence: float
    domains: list[str]              # domain cần trích: "order","item","payment","shipment","refund","policy"
    policy_topics: list[str]
    refund_lines: list[dict]        # {"reason_code","amount_brl","entity_id"}
    responsible: list[dict]         # {"party_type","party_id"}
    cause_codes: list[str]; actions: list[str]; data_conflicts: list[dict]
    entities: dict[str, list[str]]  # khớp affected_entities
def latest_shipping_limit(items: list[dict]) -> datetime | None
def is_late(delivered_at: str, estimated: str) -> bool            # so NGÀY LỊCH
def seller_handed_late(handed_at: str, items: list[dict]) -> bool # so ngày + GIỜ
def classify_payments(payments: list[dict], items: list[dict]) -> str  # "duplicate"|"overcharge"|"split"|"single"|"none"
def detect_conflicts(order: dict, shipment: dict, data_sources_policy: dict) -> tuple[list[dict], dict]  # (conflicts, giá trị đã chọn)
def decide(bundle: Bundle, hint: ClaimHint) -> Decision
```

Thứ tự quyết định trong `decide` (evidence quyết định, `hint` chỉ chọn nhánh khi evidence có nhiều nhánh khả dĩ):
1. order `found=false` / không có order id → `insufficient_evidence`, `needs_investigation`, confidence 0.3, refund 0, party `unknown`, domain `["order"]`.
2. order canceled + có payment → `canceled_order_paid`.
3. order unavailable (thường `items: []`) + có payment → `unavailable_order_paid`, `seller_ids` rỗng.
4. refund `failed` → `refund_failed`; refund pending còn trong SLA → `refund_pending`.
5. `classify_payments`: duplicate → `duplicate_charge`; overcharge → `payment_mismatch`; split (và khách kêu về nhiều lần trừ) → `valid_split_payment` (`no_action`, refund 0).
6. Khách kêu trễ: resolve xung đột ngày giao theo policy `data_sources` → nếu `is_late` thì seller/logistics theo `seller_handed_late`; nếu không trễ → `unsupported_claim`.
7. Còn lại: có evidence ngược lời khách → `unsupported_claim`; thiếu → `insufficient_evidence`.
Tiền hoàn/actions/party/cause theo bảng trong `data-findings.md`.

- [ ] **Step 1: Test** — một test cho mỗi trong 11 `primary_issue` dựng `Bundle` tổng hợp (field name theo Task 1, số liệu tự đặt, không chép dòng Olist), assert `primary_issue`, `case_status`, `round(sum(amount_brl),2) == recommended`. Thêm 3 test biên của Review Focus #1–#3:
  - `test_same_day_later_hour_is_seller_fault`: handed `2018-03-05T18:00:00`, limit `2018-03-05T10:00:00` → `seller_handed_late(...) is True`.
  - `test_lateness_uses_calendar_day`: `is_late("2018-03-10T23:59:00", "2018-03-10T00:00:00") is False`, `is_late("2018-03-11T00:01:00", "2018-03-10T00:00:00") is True`.
  - `test_split_vs_overcharge_rounding`: captures `[33.33, 33.33, 33.34]` (auth khác nhau) vs hàng+ship `100.0` → `"split"` (so bằng `abs(tổng − kỳ vọng) <= 0.01`); `[60.0, 50.0]` → `"overcharge"`; hai capture cùng auth cùng tiền → `"duplicate"`.
  - `test_customer_claims_late_but_on_time` → `unsupported_claim` (không phải `insufficient_evidence`).
  - `test_delivered_at_conflict_uses_policy_source`: order và shipment lệch `delivered_at` → `data_conflicts == [{"field": ..., "sources": [...], "selected_source": <nguồn policy chọn>, "resolution_code": ...}]`.
- [ ] **Step 2:** `pytest tests_student/test_rules.py -q` → FAIL.
- [ ] **Step 3:** Cài các hàm trên. Parse ISO bằng `datetime.fromisoformat` (chuẩn hoá `Z`).
- [ ] **Step 4:** PASS. Commit `feat: pure business rules for 11 issue types`.

### Task 4: `workflow.py` — coordinator, agents, verifier (Checkpoint 0:30–2:00)

**Files:** Modify `src/student_agent/workflow.py`; Create `tests_student/test_workflow.py`

**Interfaces — Consumes:** `parse_claim`, `Bundle`, `decide`, `Decision` (Task 2–3); `ResilientGateway.call/try_call`, `ToolOutcome`, `TraceWriter.emit` (sẵn có). **Produces:** `async def solve_case(case, gateway, trace) -> dict` (chữ ký giữ nguyên).

Cấu trúc trong `workflow.py`:
- `EvidenceLog` (per-case): map `domain -> list[ref]`, `consumed: set[str]`.
- Agents (mỗi agent: `task_assigned` từ coordinator → gọi tool → `tool_result_consumed` cho từng ref → `handoff` về coordinator với `decision_code`):
  - `order_agent`: `gateway.call` `get_order` (nguồn bắt buộc: lỗi thì để CLI fallback), `try_call` `get_order_items`. Handoff `ORDER_FOUND`/`ORDER_NOT_FOUND`.
  - `payment_agent`: `try_call get_payments`. Handoff `PAYMENTS_CHECKED`/`PAYMENTS_UNAVAILABLE`.
  - `shipment_agent`: `try_call get_shipment`. `refund_agent`: `try_call get_refunds`.
  - `policy_agent`: `try_call get_policy(topic)` cho các topic `decide()` yêu cầu (+ `data_sources` khi có xung đột); emit `policy_decided`.
  - Actor names cố định: `coordinator`, `order-agent`, `payment-agent`, `shipment-agent`, `refund-agent`, `policy-agent`, `verifier`.
- `build_output(case_id, decision, log) -> dict`: `evidence_refs` = ref của các domain trong `decision.domains` + policy đã dùng (không trích customer/product/seller nếu không cần).
- `verify(output, log) -> tuple[dict, str]`: kiểm 6 invariant GUIDE §6 (tổng refund, `no_action`⇒refund 0, `action_required`⇒có action, mọi ref ∈ `log.consumed`, insufficient⇒confidence ≤ 0.4 + refund 0, confidence ∈ [0,1]). Vi phạm → hạ cấp `needs_investigation`, confidence ≤ 0.4, decision_code `DOWNGRADED_<LÝ_DO>`; qua hết → `PASS`. Emit `verification_completed` kèm `evidence_refs`.
- Nguồn không bắt buộc lỗi (`try_call` not ok) mà `decide` cần domain đó → `needs_investigation`, confidence thấp, refund 0, vẫn trích ref đã nhận.

- [ ] **Step 1: Test** — `test_workflow.py` với `FakeGateway` (trả envelope `{"evidence_ref": "ev_" + 24 ký tự, "domain", "data"}`, có thể cấu hình tool nào raise) và `FakeTrace` (ghi list event):
  - `test_trace_order`: thứ tự event mỗi agent là `task_assigned` → `tool_result_consumed` → `handoff`; event cuối do `verifier` ghi là `verification_completed`.
  - `test_every_cited_ref_was_consumed`: `set(output["evidence_refs"]) <= refs trong các tool_result_consumed`.
  - `test_shipment_outage_degrades` (Review Focus #4): `get_shipment` trả ToolOutcome not ok → output `case_status == "needs_investigation"`, refund 0, không raise.
  - `test_verifier_blocks_unconsumed_ref` (Review Focus #5): gọi `verify` với output chứa ref lạ → bị hạ cấp, decision_code bắt đầu bằng `DOWNGRADED_`.
  - `test_output_matches_schema`: `Contracts(Path("contracts/schemas")).validate_output(output, "x")` không lỗi.
- [ ] **Step 2:** `pytest tests_student -q` → FAIL.
- [ ] **Step 3:** Cài như mô tả. Không chứa chuỗi cấm (Global Constraints).
- [ ] **Step 4:** `pytest tests_student -q` và `pytest -q` → PASS.
- [ ] **Step 5: Chạy thật** — `day24 run --note "dev"`; `day24 validate` → PASS; `Fallback cases: 0`. In phân bố `primary_issue` của `outputs/*.json`: phải có đủ 11 loại, không loại nào chiếm > ~30%. Mở ≥ 1 output mỗi loại so với lời khách và `data-findings.md`; sửa luật nếu lệch rồi lặp lại step này (luôn `--note "dev"`).
- [ ] **Step 6:** Commit `feat: multi-agent solve_case with verifier and trace`.

### Task 5: `ARCHITECTURE.md`

**Files:** Modify `ARCHITECTURE.md`

- [ ] **Step 1:** Điền đủ 7 mục theo code thật: sơ đồ luồng; bảng agent ↔ tool được gọi (đúng danh sách Task 4); envelope giao/nhận + `decision_code` handoff, correlation theo `case_id`, không vòng lặp (mỗi agent chạy ≤ 1 lần/case); evidence lifecycle (thu rộng, trích hẹp, `forget_case`); 2 dòng `TODO` của bảng Failure policy (Source conflict → hỏi `data_sources`, ghi `data_conflicts`, không retry; Invalid specialist result → verifier hạ cấp, `DOWNGRADED_*`); 6 invariant; reproducibility (Python version, `pip install -e .[dev]`, tuần tự 1 case/lần, không LLM, lệnh chạy).
- [ ] **Step 2:** `Select-String -Path ARCHITECTURE.md -Pattern TODO` → không có kết quả. Commit `docs: architecture record`.

### Task 6: Dự đoán thí nghiệm — commit TRƯỚC khi chạy fault (Checkpoint 2:00)

**Files:** Create `report/individual/2A202603724_NgoChiVinh.md` (chép `TEMPLATE.md`)

- [ ] **Step 1:** Điền tiêu đề, URL fork, mục 0: dự đoán `retries`/`fallback_cases` cho fault 0 / 0.05 / 0.2 kèm cơ chế. Cơ sở tính: N = `server_calls` của lần `dev` cuối; retry kỳ vọng ≈ N·f/(1−f); xác suất một lời gọi hỏng cả 3 lần = f³ (0.05 → 1,25e-4; 0.2 → 0,008) → số lời gọi `get_order` hỏng hẳn ≈ 100·f³ là nguồn fallback (các tool khác dùng `try_call` → hạ cấp chứ không fallback).
- [ ] **Step 2:** `git add report/individual/2A202603724_NgoChiVinh.md; git commit -m "Du doan thi nghiem"`. Ghi lại hash commit vào mục 0 ở Task 8.

### Task 7: Thí nghiệm độ bền (Checkpoint 2:00–2:30)

- [ ] **Step 1:** Với F ∈ {0, 0.05, 0.2}: dừng server, `day24 mock-server --fault-rate F`, `day24 run --note "fault=F"` (F=0.2 mất ~1,5 phút, không phải treo). Lưu stderr `FALLBACK ...`.
- [ ] **Step 2:** `day24 simulate` → lưu bảng output.
- [ ] **Step 3:** Khởi động lại `day24 mock-server` (không fault), `day24 run --note "final"`; xác nhận `Fallback cases: 0`.

### Task 8: Báo cáo, đóng gói, verify (Checkpoint 2:30–3:00)

- [ ] **Step 1:** Điền báo cáo: mục 0 (hash commit dự đoán + đối chiếu), mục 1 (bảng **chép đúng** từ `results/runs.csv`, giải thích bằng số), mục 2 (bảng simulate + 1 kịch bản naive crash/gọi trùng và cơ chế `resilience.py` sửa: idempotency key / in-flight join / bounded retry), mục 3 (3 case: 1 `insufficient_evidence`, 1 có `data_conflicts`, 1 không chắc — lấy từ `outputs/` + trace), mục 4 (4 phần mô phỏng, mỗi phần 1 hệ quả), mục 5 "Ghi nhận hỗ trợ" (ghi rõ dùng Claude Code cho phần nào). Không còn `<điền`.
- [ ] **Step 2:** Nếu sửa code sau lần `final` → chạy lại `day24 run --note "final"`.
- [ ] **Step 3:** `day24 package`; `day24 verify --mssv 2A202603724` → 9 dòng `[PASS]`.
- [ ] **Step 4:** `git add -- src/student_agent/ tests_student/ dev/ docs/superpowers/ ARCHITECTURE.md results/runs.csv submission/submission.zip report/individual/2A202603724_NgoChiVinh.md`; `git diff --cached --name-only` không có `.env`; commit `Nộp bài Day 24 Track 3`.
- [ ] **Step 5 (người dùng xác nhận):** `git push`; mở fork bằng cửa sổ ẩn danh; nộp link trên LMS.

### Task 9 (tuỳ chọn, sau khi Task 8 xong): Bonus

Chỉ làm nếu còn thời gian trước hạn: `docs/advanced/01-mcp-apps.md` (+5) hoặc `02-ag-ui.md` (+5), code trong `advanced/` có README + test, ảnh chụp trong báo cáo mục 6. Lập plan riêng khi tới.
