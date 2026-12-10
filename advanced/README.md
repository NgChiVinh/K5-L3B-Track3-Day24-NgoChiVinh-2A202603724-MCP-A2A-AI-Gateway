# Bonus 1 · MCP Apps: `case-review`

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
pytest advanced/tests -q                       # 16 test, client in-process `mcp.Client`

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
