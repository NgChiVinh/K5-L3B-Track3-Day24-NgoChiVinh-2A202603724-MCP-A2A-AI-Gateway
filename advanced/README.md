# Bài nâng cao: Bonus 1 · MCP Apps và Bonus 2 · AG-UI

- [Bonus 1 · MCP Apps: `case-review`](#bonus-1--mcp-apps-case-review)
- [Bonus 2 · AG-UI: timeline điều tra + chat](#bonus-2--ag-ui-timeline-điều-tra--chat)

`pytest advanced/tests -q` chạy cả hai: 26 test (16 MCP Apps + 10 AG-UI).

## Bonus 1 · MCP Apps: `case-review`

MCP server cho người vận hành duyệt kết luận của agent trước khi nộp
([đề](../docs/advanced/01-mcp-apps.md)). Server chỉ **đọc** `outputs/` và `traces/`, chỉ **ghi**
`review/flags.jsonl`; không gọi Evidence Gateway, không tạo hay sửa `ev_...`.

| Tool | Ai gọi | Việc |
| --- | --- | --- |
| `review_case(case_id)` | model + UI | Trả `structuredContent`: `assessment`, refund + `refund_lines`, `responsible_parties`, `data_conflicts`, timeline trace, mỗi `evidence_ref` kèm agent đã `tool_result_consumed` nó (`linked=false` + `unlinked_refs` nếu không có). Gắn UI `ui://case-review/review.html`; `content` text cho host không hỗ trợ Apps |
| `flag_case(case_id, reason_code)` | chỉ UI (`visibility=["app"]`) | Ghi một dòng vào `review/flags.jsonl`; cùng `(case_id, reason_code)` chỉ ghi một lần |
| `list_cases()` | model + UI | Danh sách case có output: issue, status, confidence, refund, đã đánh dấu chưa |
| `list_flagged()` | model | Các cờ đã đặt |

An toàn: `case_id` kiểm bằng `CASE_ID_PATTERN` (chặn `../secrets`), `reason_code` theo
`^[A-Z][A-Z0-9_]{2,79}$`. UI là một file HTML tự chứa, nói chuyện với host bằng JSON-RPC qua
`postMessage` (`ui/initialize` → `ui/notifications/initialized` → nhận `tool-input`/`tool-result`
→ `tools/call` `flag_case` → `ui/notifications/size-changed`), chỉ nhận message có
`event.source === window.parent`, render bằng `textContent`.

## Chạy

Từ thư mục gốc repo, trong `.venv`, sau khi đã có `outputs/` và `traces/` (`day24 run`):

```sh
pytest advanced/tests/test_case_review.py -q  # 16 test, client in-process `mcp.Client`

cd advanced
# stdio (cho host như Claude Desktop):
PYTHONPATH=../src python -m case_review.server --root ..
# Streamable HTTP + CORS cho host chạy trong trình duyệt:
PYTHONPATH=../src python -m case_review.server --root .. --http --port 8002
```

PowerShell: `$env:PYTHONPATH="..\src"; python -m case_review.server --root .. --http --port 8002`.

## Demo với `basic-host` của ext-apps

```sh
git clone https://github.com/modelcontextprotocol/ext-apps.git
cp -r ext-apps/examples/basic-host basic-host && cd basic-host   # tách khỏi npm workspace
npm install && npm install tsx
npx cross-env NODE_ENV=development INPUT=index.html vite build
npx cross-env NODE_ENV=development INPUT=sandbox.html vite build
SERVERS='["http://localhost:8002/mcp"]' npx tsx serve.ts         # mở http://localhost:8080
```

Trong host: chọn server, gọi `review_case` với `L3A_MOCK_022` (có `data_conflicts`), đổi case
bằng ô chọn trong UI (`L3A_MOCK_007`, `L3A_MOCK_005`), bấm **Đánh dấu case** để ghi cờ.

Chạy tự động bằng Chromium headless (chụp ảnh vào `advanced/screenshots/`):

```sh
cd basic-host && npm install playwright && npx playwright install chromium
node <repo>/advanced/demo/demo.mjs <repo>/advanced/screenshots
```

Kết quả đã chụp: [01 case 022 (xung đột nguồn)](screenshots/01-review-L3A_MOCK_022-data-conflict.png),
[02 case 007 (insufficient_evidence)](screenshots/02-review-L3A_MOCK_007-insufficient.png),
[03 case 005](screenshots/03-review-L3A_MOCK_005-unavailable.png),
[04 đánh dấu case 005](screenshots/04-flag-L3A_MOCK_005.png),
[05 bấm lại cùng lý do: không ghi trùng](screenshots/05-flag-again-idempotent.png).

## Câu hỏi thảo luận

1. **Vì sao tách server duyệt khỏi Evidence Gateway?** Hai server khác quyền: gateway cấp evidence
   và ghi audit, mọi lời gọi đều sinh `ev_...` mới; server duyệt chỉ đọc kết quả đã có. Gộp lại thì
   thao tác của người duyệt lẫn vào audit, UI có thể vô tình gọi tool dữ liệu và sinh ref mới, và
   key của gateway phải lộ cho host UI.
2. **Khi nào để con người duyệt trước khi hoàn tiền?** Khi `confidence` < 0,8, khi có
   `data_conflicts` (nguồn lệch nhau, kết luận phụ thuộc policy chọn nguồn), khi số tiền hoàn lớn
   (ví dụ > 500 BRL hoặc bằng toàn bộ đơn), khi có `unlinked_refs`, và mọi case `needs_investigation`.
3. **Dữ liệu nào không được đi qua `postMessage`?** `MCP_API_KEY`, `.env`, token LLM, prompt hay
   chain-of-thought, nội dung `audit.jsonl` của người khác, dữ liệu cá nhân không cần cho việc duyệt
   (`customer_id`, địa chỉ). Server chỉ gửi output, các trường quan sát được của trace và cờ.

## Bonus 2 · AG-UI: timeline điều tra + chat

([đề](../docs/advanced/02-ag-ui.md)) Web app hai khung: chọn `case_id` → backend chạy **chính
`solve_case` đã nộp** (không sửa) và stream tiến trình bằng AG-UI qua SSE; sau đó hỏi tiếp trong
khung chat, agent trả lời **chỉ từ output vừa có** (rule, không gọi LLM).

| File | Việc |
| --- | --- |
| `agui_timeline/agent.py` | `ObservingGateway` bọc `ResilientGateway`, `ObservingTrace` bọc `TraceWriter`; cả hai đẩy event vào `asyncio.Queue`. `Investigator.run(RunAgentInput)` là async generator các event AG-UI |
| `agui_timeline/server.py` | Starlette: `POST /agui` (SSE, `EventEncoder`), `GET /cases` (chỉ id), `GET /` (trang) |
| `agui_timeline/static/index.html` | Frontend thuần: `fetch` + `ReadableStream` tự tách frame SSE, tự áp JSON Patch, render bằng `textContent` |
| `tests/test_agui.py` | 10 test (gateway giả có lỗi 503 có chủ ý, không cần server) |
| `demo/agui_demo.mjs` | Playwright: chạy demo và chụp ảnh |

Ánh xạ sự kiện:

| Trong `solve_case` | Event AG-UI |
| --- | --- |
| mỗi lời gọi MCP (`call` / `try_call`) | `TOOL_CALL_START` → `ARGS` (`case_id` + tham số) → `END` → `RESULT` |
| `TOOL_CALL_RESULT.content` | chỉ `{evidence_ref, domain, found}` hoặc `{error}` + `attempts`, `retries`, `cached`; **không** có `data` |
| `task_assigned` (target = agent) | `STEP_STARTED(stepName=agent)` |
| `handoff` / `verification_completed` của agent đó | `STEP_FINISHED` (đóng mọi step lồng bên trong trước) |
| mọi trace event | `STATE_DELTA add /timeline/-` (chỉ `occurred_at, actor, event_type, target, decision_code, tool_name`) |
| sau mỗi lời gọi MCP | `STATE_DELTA replace /stats` (requests, server_calls, retries, cache_hits, failures) |
| output cuối | `STATE_DELTA replace /output` + `replace /status = done`, rồi 1 tin nhắn tóm tắt |
| `solve_case` ném lỗi (kể cả `NotImplementedError`) | `STATE_DELTA status = error` + `RUN_ERROR(code=SOLVER_ERROR, "Loại: thông báo")`, không gửi gì thêm |
| `GatewayError` (`get_order` hết retry) | như CLI: `insufficient_evidence_output` + `emit_fallback_trace`, vẫn `RUN_FINISHED` |
| `case_id` không có trong case-set | `RUN_ERROR(code=UNKNOWN_CASE)` |

Trace của demo ghi vào `traces/agui-trace.jsonl` (đã bị `.gitignore`), không đụng
`traces/trace.jsonl`, `outputs/` hay `results/runs.csv`. Mock server của demo ghi audit vào một
file tạm (`--audit`), không vào `mock-data/audit.jsonl`.

### Chạy

```sh
pip install -e ".[dev,advanced]"                     # ag-ui-protocol, uvicorn
pytest advanced/tests/test_agui.py -q                 # 10 test

# terminal 1: mock Evidence Gateway có lỗi 503 ngẫu nhiên 5%
day24 mock-server --fault-rate 0.05 --latency-ms 120 --audit /tmp/agui-audit.jsonl
# terminal 2: AG-UI server (đọc MCP_ENDPOINT, MCP_API_KEY từ .env)
python advanced/agui_timeline/server.py --root . --port 8090
# mở http://127.0.0.1:8090/
```

Gọi thẳng endpoint (không cần trình duyệt):

```sh
curl -N -X POST http://127.0.0.1:8090/agui -H "Content-Type: application/json" \
  -d '{"threadId":"t1","runId":"r1","state":{},"messages":[],"tools":[],"context":[],
       "forwardedProps":{"case_id":"L3A_MOCK_005"}}'
```

Trong chat: gõ một `case_id` (ví dụ `L3A_MOCK_013`) để điều tra; hoặc hỏi "hoàn bao nhiêu?",
"ai chịu trách nhiệm?", "bằng chứng nào?", "xung đột dữ liệu?", "hành động gì?". Câu trả lời
chỉ đọc output gần nhất của cùng `threadId` (mỗi tab là một thread); thread khác chưa điều tra
thì được nhắc chọn case trước.

### Test (`tests/test_agui.py`)

| Test | Kiểm tra |
| --- | --- |
| `test_investigation_follows_order_rules` | `RUN_STARTED` đầu; đúng một `RUN_FINISHED`/`RUN_ERROR` ở cuối; `TEXT_MESSAGE_*` cùng `messageId`; mỗi `toolCallId` đủ START/ARGS/END/RESULT theo thứ tự; `STEP_*` khớp `stepName` kiểu ngăn xếp |
| `test_state_replay_reaches_done` | áp `STATE_SNAPSHOT` + mọi `STATE_DELTA` → `status=done`, `output.case_id` đúng, timeline đủ 5 loại event bắt buộc |
| `test_tool_result_is_a_summary_and_shows_retries` | `get_payments` lỗi 503 hai lần: RESULT chỉ có các khoá tóm tắt, `retries=2`, vẫn `done` |
| `test_trace_goes_to_separate_file` | trace ghi vào file riêng được truyền vào |
| `test_follow_up_question_uses_output_of_same_thread` | hỏi "hoàn bao nhiêu?", "ai chịu trách nhiệm?", "bằng chứng nào?" trả lời đúng từ output, không có lời gọi MCP mới; thread khác không thấy output |
| `test_solver_error_ends_with_run_error` | solver ném `NotImplementedError` → kết thúc bằng `RUN_ERROR` có tên lỗi |
| `test_unknown_case_is_run_error` | case lạ → `RUN_ERROR` |
| `test_apply_patch_add_replace` | JSON Patch `add /timeline/-`, `replace` |
| `test_http_endpoint_streams_sse` | qua ASGI: `POST /agui` trả `text/event-stream`, các frame `data:` tuân thủ thứ tự; trang dùng `ReadableStream`, không dùng `innerHTML` |
| `test_client_disconnect_cancels_the_investigation` | client gửi `http.disconnect` giữa chừng → task chạy `solve_case` bị huỷ (bỏ `task.cancel()` thì test hết giờ và fail) |

### Demo (mock `--fault-rate 0.05`)

`advanced/demo/agui_demo.mjs` (Chromium headless) điều tra lần lượt từng case, mỗi case một tab
mới, đến khi một case có lời gọi MCP bị retry: `L3A_MOCK_003`, `get_shipment` lỗi 503 một lần,
lần 2 thành công (`retry ×1`, `2 attempts`; stats `server_calls 7` cho `requests 6`), case vẫn
`done`. Sau đó hỏi tiếp 3 câu trong cùng thread.

- [06 đang chạy: tool call vừa gửi, step `order-agent` đang mở](screenshots/06-agui-running.png)
- [07 xong, có retry](screenshots/07-agui-done-with-retries.png)
- [08 chat hỏi tiếp](screenshots/08-agui-chat-follow-up.png)

### Câu hỏi thảo luận

1. **Vì sao `TOOL_CALL_RESULT` chỉ mang tóm tắt?** Frontend là vùng kém tin cậy nhất: mọi thứ
   stream ra đều nằm trong DevTools, log proxy, extension trình duyệt. `data` của evidence có dữ
   liệu khách hàng (order, payment, địa chỉ giao hàng...) mà người xem timeline không cần để hiểu
   tiến trình. Tóm tắt `evidence_ref` + `domain` + `found` đủ để biết agent đã lấy gì và để đối
   chiếu với output (`evidence_refs`), còn chi tiết vẫn tra được ở phía server bằng ref. Thêm nữa,
   payload nhỏ thì stream nhanh, và hợp đồng giữa server với UI không bị buộc vào schema dữ liệu
   nội bộ của từng tool.
2. **Khi nào gửi lại `STATE_SNAPSHOT`?** Delta chỉ đúng khi client đang giữ chính xác state mà
   delta dựa vào. Gửi snapshot khi bắt đầu một run (ở đây: mỗi lần điều tra), khi client nối lại
   giữa chừng hoặc mở tab mới, khi phát hiện lệch (patch lỗi, thiếu event, đổi thứ tự), và khi
   tổng các delta đã lớn hơn bản thân state (ví dụ đổi hẳn sang case khác). Trong một run bình
   thường thì chỉ cần delta: rẻ và giữ được thứ tự.
3. **Người dùng đóng tab giữa chừng?** Huỷ lần điều tra. Khi Starlette thấy client ngắt
   (`http.disconnect`, hoặc lần ghi SSE tiếp theo lỗi), generator SSE bị đóng; khối `finally` trong
   `Investigator._investigate` gọi `task.cancel()` cho task đang chạy `solve_case`, để không tốn
   thêm lời gọi MCP cho kết quả không ai xem (có test
   `test_client_disconnect_cancels_the_investigation`). Vì demo không ghi
   `outputs/`, huỷ không để lại output dở. Trace riêng có thể còn các event đến thời điểm huỷ
   (không có `case_finalized`), như vậy nhìn trace là biết lần đó bị bỏ dở. Hướng khác nếu điều tra
   tốn kém: để chạy tiếp ở nền, lưu output theo `threadId`/`runId` và cho client nối lại, nhận
   một `STATE_SNAPSHOT` mới.
