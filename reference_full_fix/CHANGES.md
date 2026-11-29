# Các thay đổi trong gói đầy đủ

| Thành phần | Trước | Sau |
| --- | --- | --- |
| `app/v2/api.py` | Readiness chỉ kiểm tra một `gold_view_ref`. | Giữ nhánh cũ cho reference cũ; reference mới có manifest được kiểm tra đủ bảng và condition. Các kiểm tra dataset/hash/câu hỏi/scope/preprocessing/rubric vẫn giữ. |
| `app/v2/analytics.py` | ID condition mới lấy từ số phần tử còn lại sau khi lọc; có thể trùng ID đã có. | Bỏ qua ID đã dùng trước khi cấp ID mới. Nội dung condition và phép tính KPI không đổi. |
| `app/v2/reference_evidence.py` | Chưa có. | Kiểm tra inventory ID và hash của evidence được tính lại; từ chối ID không có, condition trùng, hoặc evidence khác với bản đã chốt. |
| Reference và snapshot | Bản `ref-v1` trong gói chuẩn bị trước. | Version `ref-v1-full-ui-v2` và snapshot mới, có nguồn gốc trỏ về hash cũ. Câu hỏi, giá trị, EF/QL, trọng số, rubric và precision giữ nguyên; chỉ đổi liên kết ID khi sửa trùng condition. |

D10 và hai ứng viên H04/H05 có thay đổi ID condition; dữ liệu và nội dung condition đã được đối chiếu để bảo đảm chỉ thay ID. Các bản cũ được giữ trong `source_records/` để kiểm tra, không ghi đè lịch sử.

`manifest.json` liệt kê đủ D01–D10 và H01–H06. Mỗi reference mới giữ version/hash gốc trong `provenance.reference_handoff`; các bản pending H không được cài vào kho reference hoạt động của BE.

Readiness chỉ xác nhận reference gắn đúng dữ liệu và scope. Nó không chứng minh Auto đã chấm đúng ngữ nghĩa, không thay thế chấm Human và không phải kết quả chạy model.
