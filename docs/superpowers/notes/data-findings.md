# Data findings (Task 1 probe via MCP, 2026-12-10)

Nguồn: `python dev/probe_mcp.py <out.json>` gọi 5 tool theo đơn + 5 policy cho 100 case qua MCP.
Không chép dữ liệu Olist vào repo; chỉ ghi tên field và quy luật.

## Field thật của từng tool

| Tool | Field dùng |
|---|---|
| `get_order` | `order_status` (`delivered` / `canceled` / `unavailable`), `order_delivered_carrier_date`, `order_delivered_customer_date`, `order_estimated_delivery_date`, `customer_id`. Đơn có thật **không có** key `found`; đơn không tồn tại trả `{"order_id", "found": false}` |
| `get_order_items` | `found`, `items[]`: `item_id`, `seller_id`, `product_id`, `shipping_limit_date`, `price`, `freight_value`. Đơn `unavailable` trả `items: []` |
| `get_payments` | `found`, `payments[]`: `payment_reference`, `authorization_id`, `payment_sequential`, `payment_value`, `status` (chỉ thấy `captured`) |
| `get_shipment` | `shipment_id`, `carrier_id`, `carrier_name`, `handed_to_carrier_at`, `shipping_limit_date`, `estimated_delivery_date`, `delivered_at`, `status`, `tracking[]`; không có shipment → `found: false` |
| `get_refunds` | `found`, `refunds[]`: `refund_id`, `payment_reference`, `amount`, `requested_at`, `expected_by`, `status` (`pending` / `failed`), `failure_reason` |

Định dạng thời gian evidence: `YYYY-MM-DD HH:MM:SS` (không múi giờ). `received_at` của input: ISO có `Z`.

## Policy (nguyên văn)

- `refund`: canceled_or_unavailable_after_payment = "Refund the full amount captured for the order."; refund_line_entity = "order_id".
- `late_delivery`: definition = "Late when the delivery date (calendar day) is after order_estimated_delivery_date."; compensation = "Refund the total freight_value of the order."; responsibility = "Seller when the order was handed to the carrier after the latest shipping_limit_date of its items; otherwise the logistics provider."
- `refund_sla`: processing_days = 15; pending_within_sla = "No new refund; inform the customer of the expected date."; failed_refund = "Re-issue the full refund amount; the payment provider failed it."
- `payments`: split_payment = "Several captures are valid when their sum equals items price plus freight."; duplicate_capture = "Two captures with the same authorization_id and amount: refund the duplicate capture."; overcharge = "Captured total above items price plus freight: refund the difference."
- `data_sources`: delivery_date = "Carrier tracking (shipment) is authoritative over the order record."

## Quy luật quan sát (100 case)

- 9 case đơn không tồn tại → `insufficient_evidence`.
- 18 case có refund: pending (8, đều còn trong hạn ở `received_at`) / failed (10).
- 6 case xung đột `delivered_at` giữa order và shipment (lệch 1–2 ngày); kết luận trễ không đổi theo nguồn, nhưng phải ghi `data_conflicts` và dùng shipment.
- Trùng tiền: cùng `authorization_id` + cùng `payment_value`. Thu thừa: một/many capture, tổng > tiền hàng + ship. Trả nhiều phần: nhiều capture, tổng = tiền hàng + ship.
- Khách kêu trễ/không nhận hàng nhưng giao đúng hạn → `unsupported_claim`.

## Bảng quyết định → output

| `primary_issue` | `case_status` | Tiền hoàn (policy) | `reason_code` / `entity_id` | Bên chịu trách nhiệm | Domain trích | Policy |
|---|---|---|---|---|---|---|
| `canceled_order_paid` | action_required | tổng capture | `REFUND_CANCELED_ORDER` / order_id | platform | order, payment | refund |
| `unavailable_order_paid` | action_required | tổng capture | `REFUND_UNAVAILABLE_ORDER` / order_id | platform (seller nếu có item) | order, item, payment | refund |
| `late_delivery_seller` | action_required | tổng freight_value | `LATE_DELIVERY_FREIGHT` / order_id | seller (seller trễ hạn) | order, item, shipment | late_delivery (+data_sources) |
| `late_delivery_logistics` | action_required | tổng freight_value | `LATE_DELIVERY_FREIGHT` / order_id | logistics_provider (carrier_id) | order, item, shipment | late_delivery (+data_sources) |
| `valid_split_payment` | no_action | 0 | — | — | order, item, payment | payments |
| `payment_mismatch` | action_required | tổng capture − (giá + ship) | `OVERCHARGE_DIFFERENCE` / payment_reference (1 capture) hoặc order_id | payment_provider | order, item, payment | payments |
| `duplicate_charge` | action_required | số tiền capture trùng | `DUPLICATE_CAPTURE` / payment_reference của capture trùng | payment_provider | order, payment | payments |
| `refund_pending` | no_action | 0 | — | — | order, refund | refund_sla |
| `refund_failed` | action_required | `refund.amount` | `REISSUE_FAILED_REFUND` / refund_id | payment_provider | order, refund | refund_sla |
| `unsupported_claim` | no_action | 0 | — | — | order, shipment (+item khi kêu trễ) | late_delivery |
| `insufficient_evidence` | needs_investigation | 0 | — | unknown | order (`found=false`) | — |
