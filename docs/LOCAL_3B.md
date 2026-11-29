# Chạy bộ 16 case bằng Ministral 3 3B

Chốt model mới cho cả B1/B2/B3, planner B3 và hai bước Auto.
Pilot 14B cũ giữ riêng; không dùng notebook/gói 14B cũ để chạy đợt 3B này.
Model nhỏ hơn có thể cho câu trả lời và nhãn khác: phải kiểm tra luồng và
đối chiếu Auto với Human trên DEV trước khi đánh giá held-out.

## Cập nhật và chạy từ Git

Mở terminal tại thư mục repo `KLTN`, pull nhánh chính rồi chuẩn bị runtime/model:

```fish
git pull --ff-only origin main
bash colab/setup_local_3b.sh
```

Nếu Git báo thay đổi cục bộ xung đột, giữ các thay đổi đó và xử lý trước;
không dùng reset/clean để bỏ qua. Setup dùng `backend/venv` hoặc `backend/.venv`,
cài runtime đã pin, tải đúng model (~2,15 GB) nếu thiếu và kiểm checksum.
Setup không load weights hay chạy generation/Auto.

Nhánh vận hành là `main`. Nhánh backend cũ `backend/gpu-runner` được cập nhật
cùng phiên bản; không cần đổi sang nhánh `backend/ministral-3b-casebook16`.
Phần đọc reference nhiều bảng/quality-condition đã có trong source Git,
không cần chép file code reference riêng. Dataset và các record reference
vẫn lấy từ bộ input đã cung cấp, không được tạo lại nhãn từ output model.

Sau khi setup đạt, nếu dùng script share của repo, bật lại bằng:

```fish
bash share/stop.sh
bash share/start.sh --local-3b
```

Lệnh này giữ cách proxy FE/BE và tunnel hiện có, nhưng chọn đúng profile 3B.
Script kiểm tra cổng trước khi mở server, chỉ dùng binary Cloudflare đã tải
xong và dọn các tiến trình vừa mở nếu startup thất bại. Lần tải đầu cũng được test.
Quick tunnel khởi động lại có thể có URL mới. Model được load khi bấm Generate
lần đầu và dùng chung một instance cho mọi tác vụ. `share/stop.sh` dừng được
chính tiến trình BE. Lần bật lại tiếp theo dùng `bash share/start.sh --local-3b`.

Nếu BE/FE đang được chạy thủ công, chỉ dừng BE cũ và bật BE 3B bằng Python
của venv: `backend/venv/bin/python colab/run_local_3b.py` (hoặc `.venv`).
FE/tunnel thủ công tiếp tục dùng cổng BE cũ. Không cần file cập nhật riêng.

## Mã truy cập phần chấm

Lúc bật share, script tạo `EVALUATOR_API_KEY` ngẫu nhiên trong `backend/.env`
nếu chưa có, giữ nguyên mã đã cấu hình và in mã chấm tại terminal máy host.
Nhập mã đó vào ô Evaluator key ở Page 4; Annotator ID dùng ID người chấm cố định.
Mã không được đưa vào Git hoặc frontend. Khi cần xem lại tại máy host:

```fish
backend/venv/bin/python colab/configure_evaluator.py --show
```

Nếu web trả `EVALUATOR_NOT_CONFIGURED`, BE đang chạy chưa có mã. Sau khi pull
code mới, restart share để nạp mã; nhập một mã bất kỳ vào FE không cấu hình
được BE đang chạy. Lệnh `run_local_3b.py --check` vẫn chỉ kiểm tra và không tạo mã.

## Kiểm tra một lượt trước khi chạy nhiều case

1. Mở D01 trên FE. Reference phải ở trạng thái ready. Code mới lưu CSV theo
   CRLF cố định để cùng input không đổi hash chỉ vì chuyển Windows/Linux.
   Nếu snapshot cũ đã dùng bản lưu LF, upload lại cùng CSV gốc và Prepare lại;
   không sửa file/hash của snapshot đã frozen. Reference đầu vào vẫn cần
   được cài đúng; bản đổi model không nới kiểm tra hash hay sửa reference.
2. Generate B1, B2, B3 lần lượt. Ghi thời gian và giữ log nếu lỗi.
3. Kiểm tra run/request audit ghi model `mistralai/Ministral-3-3B-Instruct-2512-GGUF`,
   SHA `9ed150d4367e68df0ac8e1540f6ddc65b42d0ee26378329d1ecbca60f93fc5f8`,
   profile `casebook16-ministral3b-q4km-v1`.
4. Human đánh giá độc lập trước khi xem Auto. Sau đó chạy/hiện Auto, kiểm tra
   cả extraction và judgment cùng model 3B. Kiểm tra nhãn, không chỉ xem có điểm.
5. Khi luồng và nhãn đã kiểm tra, chốt cấu hình cho đợt chính. Chạy D01–D10;
   H01–H06 vẫn chờ đóng băng protocol/reference. Không mở khóa held-out bằng patch này.

## Cấu hình được chốt trong code/launcher

| Thành phần | Cấu hình |
|---|---|
| Model | Ministral 3 3B Instruct 2512, GGUF Q4_K_M chính thức |
| Revision | `fc774f009f0c62a186f48e870fd6295b36f63779` |
| Runtime | `llama-cpp-python==0.3.36`, CUDA 13 wheel có checksum |
| GPU | Đưa các layer lên một NVIDIA GPU; không tự chuyển provider/model khi lỗi |
| Context / seed | 8192 / 0 |
| Prompt batches | `n_batch=128`, `n_ubatch=64` |
| Temperature | 0 cho writer, planner và Auto |
| Output caps | Writer 1600; planner 512; mỗi bước Auto 2400 |
| Prompt/KPI/scorer | Giữ nguyên phiên bản hiện có |

Đây là cấu hình cần chạy thử trên RTX 3050 Ti 4 GB; file weights vừa bộ nhớ
không bảo đảm toàn bộ runtime/context vừa VRAM. Nếu hết VRAM, giữ log và điều
chỉnh cấu hình DEV trước khi chốt; không giảm context hay đổi model giữa đợt chính.

Nguồn artifact: https://huggingface.co/mistralai/Ministral-3-3B-Instruct-2512-GGUF/commit/fc774f009f0c62a186f48e870fd6295b36f63779

## Test offline trước khi chạy model

Dùng Python của venv backend đã cài `backend/requirements.txt` và `Jinja2==3.1.6`.
Trên Windows, từ thư mục repo:

```powershell
& '.\backend\.venv\Scripts\python.exe' '.\colab\check_local_3b.py'
```

Trên máy Linux đang dùng `backend/venv`:

```fish
backend/venv/bin/python colab/check_local_3b.py
```

Lệnh chạy kiểm tra adapter, schema/trace generation, Auto, review workspace,
catalogue 10 DEV/6 held-out và việc lưu CSV. Không tải model hoặc chạy inference.
Hai kiểm tra artifact draft S01–S05 lịch sử được ghi rõ SKIPPED khi thiếu bộ
file nghiên cứu riêng; nếu có đủ file, chúng vẫn chạy các assertion ban đầu.
Không sửa scorer/rubric để làm test đạt. Test shell dành cho Linux và bỏ qua
trên Windows hoặc máy không có Bash.
