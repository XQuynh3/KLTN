# Bổ sung đầy đủ reference cho bộ 16 case

Nhờ bạn cài giúp gói đầy đủ này một lần, rồi gửi mình file kết quả là được. Gói này thay cho gói sửa riêng D01 trước đó.

| Phần | Có trong gói | Cách dùng |
| --- | ---: | --- |
| D01–D10 | 10 reference FROZEN, snapshot và dữ liệu nguồn | Cài vào kho DEV của BE. |
| H01–H06 | 6 reference PENDING cùng snapshot | Giữ trong `heldout_pending/`, chưa đăng ký vào kho chấm hay mở để chạy. |
| Bổ sung code | 3 file backend | Kiểm tra bằng chứng từ nhiều bảng/quality conditions và tránh ID condition bị trùng; có sao lưu trước khi thay. |

Các reference được tạo version mới cho phần liên kết bằng chứng. Câu hỏi, đáp án, EF/QL, trọng số, rubric và precision giữ nguyên. Các record cũ và `.env` được giữ lại; gói không chạy model hay gọi API.

## Bạn giúp mình hai bước

1. Giải nén vào thư mục `KLTN`, để có `KLTN/reference_full_fix/install.sh` cạnh `backend/` và `frontend/`.
2. Mở terminal tại `KLTN`, chạy:

```bash
bash reference_full_fix/install.sh
```

Gói tự kiểm tra checksum, code hiện tại và reference trong thư mục tạm trước khi cài. Nếu code đã được sửa khác bản bàn giao, nó sẽ dừng thay vì ghi đè.

**Xong khi thấy** `"status": "installed"`, `"active_dev_references": 10`, `"heldout_pending_not_registered": 6` và `"d01_preflight": "ready"`. Gửi mình file `reference_full_fix/install_result.json`; gặp lỗi thì gửi luôn file đó, không cần tự sửa thêm.

FE có thể giữ nguyên. BE đang dùng `uvicorn --reload` sẽ tự nạp code mới; nếu BE không dùng `--reload`, khởi động lại BE một lần bằng lệnh đang dùng. Nếu terminal mới không có cùng `DATA_DIR` với BE, bộ cài sẽ báo không tìm thấy snapshot D01; cần dùng đúng kho đang chạy.

## Quỳnh làm tiếp trên web

Vào **Experiment Setup → D01 → Prepare Experiment**. Sang **Baseline Results**, cần thấy **Reference readiness: ready**. Sau D01 mới kiểm tra các DEV còn lại; giữ các H case ở trạng thái pending.

Gói chỉ hoàn thiện phần reference và liên kết trên web. Runtime/weights của model, chạy B1/B2/B3 thật, Auto và chấm Human vẫn là các bước riêng của nhóm mình.
