# Giới hạn của kiểm tra hiện tại

Đường Prepare Experiment của cả D01–D10 đã được chạy với backend thật và dữ liệu retail trong kho tạm, trả `ready`; sáu H vẫn bị chặn. Bảy test nhỏ cho manifest bằng chứng cũng qua, gồm các trường hợp bảng bị sửa, sai condition, ID không có, ID trùng và thiếu anchor. Đây là kiểm tra reference/phần mềm, không phải kết quả model hay độ đúng của chấm ngữ nghĩa.

Bộ 254 test được xuất cùng repo hiện **chưa xanh toàn bộ** trong môi trường kiểm tra này: bản trước và sau bản sửa đều có 229 test qua, 25 test lỗi; không có test lỗi mới do ba file của bản sửa. Các lỗi có sẵn gồm assert version/catalogue cũ, fixture snapshot thiếu trường `generation_scenario`, và các reference draft không có trong bản xuất GitHub. Môi trường kiểm tra đã có Jinja2 3.1.6.

Vì vậy không báo rằng toàn bộ regression suite đã pass. Các fixture/assert cũ cần được nhóm cập nhật riêng trước khi dùng bộ test đó làm mốc cho toàn hệ thống; không nhờ người hỗ trợ tự sửa các lỗi này trong lần cài reference.

Máy host của người hỗ trợ và inference thật chưa được kiểm chứng từ workspace này. Bộ cài tự thử D01 trong kho tạm trên máy host trước khi ghi thay đổi; sai source/scope/code thì dừng và xuất `install_result.json`.
