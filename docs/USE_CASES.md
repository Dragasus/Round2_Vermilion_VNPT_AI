# Use case và workflow

Hệ thống gồm 4 use case (UC). Mỗi UC có một người thực hiện chính, đầu vào, đầu ra và màn hình riêng.

| UC | Người thực hiện | Bắt đầu khi | Đầu vào | Đầu ra | Màn hình | AI |
|---|---|---|---|---|---|---|
| **UC1. Nộp hồ sơ** | Chủ doanh nghiệp | RM gửi liên kết | Đồng ý dùng dữ liệu, căn cước, ảnh khuôn mặt, đăng ký kinh doanh, hóa đơn, sao kê | Danh tính đã đối chiếu, số liệu trích xuất **chờ RM xác nhận** | `/ho-so/<mã>` | eKYC, SmartReader |
| **UC2. Tính toán nền** | Hệ thống | Mỗi đêm, RM yêu cầu, hoặc một giấy tờ được xác nhận hay gỡ bỏ | Dữ liệu ngân hàng và giấy tờ đã xác nhận | Dự báo 26 tuần, nhu cầu vốn, điều kiện sản phẩm, nhóm ưu tiên | Không có; lịch sử chạy ở `/summary` | Không |
| **UC3. Hỏi và tổng hợp** | RM, quản lý | Có câu hỏi | Mã khách hoặc câu hỏi | Khách A có đủ điều kiện không, ai đủ điều kiện tuần này, kết quả tháng | `/summary`, trợ lý | SmartBot diễn đạt lại |
| **UC4. Phản hồi chủ DN** | RM duyệt, chủ DN đọc và trả lời | Có kết quả của UC2 | Bản nháp tư vấn | Bản tư vấn đã duyệt và câu trả lời của chủ DN | `/case/<id>`, `/khach/<mã>`, `/inbox` | SmartBot soạn nháp, SmartVoice |

```mermaid
flowchart LR
  O([Chủ DN]) --> U1[UC1<br/>Nộp hồ sơ]
  U1 -- số liệu đề xuất --> C{RM xác nhận<br/>từng giấy tờ}
  C -- số liệu đã xác nhận --> U2[UC2<br/>Tính toán nền]
  B[(Dữ liệu ngân hàng)] --> U2
  U2 --> U3[UC3<br/>Hỏi và tổng hợp]
  U2 --> U4[UC4<br/>Phản hồi chủ DN]
  M([RM, quản lý]) --> U3
  U4 -- bản đã duyệt --> O
  O -- trả lời --> M
```

Bước RM xác nhận là điểm bàn giao giữa UC1 và UC2: AI đọc sai cũng không tự làm thay đổi dự báo.

## UC1. Nộp hồ sơ

```mermaid
flowchart TD
  A[RM tạo liên kết, hạn 14 ngày] --> B[Chủ DN mở liên kết trên điện thoại]
  B --> C{Đồng ý đủ 3 mục?}
  C -- Không --> C1[Dừng. Làm việc trực tiếp với RM]
  C -- Có --> D[eKYC: thẻ thật, mặt thật, khớp ảnh<br/>SmartReader: người đại diện trên ĐKKD]
  D --> E{Kết quả}
  E -- Đạt và đúng người đại diện --> F[Đồng ý được ghi nhận khi nộp]
  E -- Không đạt --> D1{Còn lượt? Tối đa 5}
  D1 -- Còn --> D
  D1 -- Hết --> G[RM xác thực trực tiếp]
  E -- Đạt nhưng khác tên --> G
  F --> H[Gửi hóa đơn, sao kê<br/>SmartReader trích xuất]
  G --> H
  H --> I[Nộp. Hồ sơ vào hộp thư của RM]
```

- Bước đồng ý đứng **trước** eKYC vì ảnh khuôn mặt là dữ liệu cá nhân nhạy cảm.
- Hóa đơn thường không in ngày trả tiền, nên chủ DN tự nhập. RM thấy ngày này khi xác nhận.
- Khi eKYC chưa đạt hoặc tên không khớp, hệ thống không tự ghi nhận đồng ý; RM kiểm tra rồi ghi.
- Chủ DN không thấy dự báo hay kết quả trước khi RM duyệt. Ứng dụng không lưu ảnh và tệp.

## UC2. Tính toán nền

```mermaid
flowchart TD
  T1[Mỗi đêm] --> R
  T2[RM bấm Run now] --> R
  T3[Giấy tờ được xác nhận hoặc gỡ] --> R
  R[Đọc dữ liệu mới nhất và giấy tờ đã xác nhận] --> F[Dự báo dòng tiền 26 tuần]
  F --> N[Nhu cầu vốn = mức thiếu lớn nhất + đệm an toàn]
  N --> P[Xếp nhóm ưu tiên]
  P --> S[So với lần chạy trước: ai đổi nhóm]
  N --> E[Kiểm tra điều kiện và chi phí từng sản phẩm<br/>chỉ với khách đã đồng ý, khi mở hồ sơ hoặc UC3 hỏi]
```

**Dự báo có thay đổi không, biến là tĩnh hay động?**

| | Thay đổi khi nào |
|---|---|
| Công thức, ngưỡng, điều kiện sản phẩm | Cố định theo phiên bản. Chỉ đổi khi ngân hàng ban hành phiên bản mới; mỗi lần chạy ghi lại mã phiên bản |
| Số dư, giao dịch, công nợ | Mỗi đêm, theo dữ liệu ngân hàng |
| Hóa đơn, sao kê ngân hàng khác, đơn hàng | Ngay khi RM xác nhận hoặc gỡ |
| Dự báo, nhu cầu, nhóm ưu tiên | Tính lại sau mỗi thay đổi ở trên. Nếu hồ sơ đã duyệt mà giấy tờ đổi, bản duyệt bị rút lại |

Trong bản thử, ngày dữ liệu cố định là 21/12/2026. Vì vậy chạy lại mà không có giấy tờ mới thì kết quả không đổi. Lịch chạy đêm cần được cài trên máy chủ, gọi `backend/scripts/nightly_run.py`.

## UC3. Hỏi và tổng hợp

```mermaid
flowchart TD
  Q[Câu hỏi] --> K{Loại câu hỏi}
  K -- Một khách --> A{Đã đồng ý?}
  A -- Chưa --> A1[Chưa kết luận. Chỉ có sàng lọc sơ bộ]
  A -- Rồi --> A2[Đủ điều kiện nộp / chưa đủ / cần giấy tờ / không cần vốn<br/>kèm lý do và việc tiếp theo]
  K -- Tuần này --> W[Khách đủ điều kiện, xếp theo ngày phải nộp]
  K -- Tháng này --> M[Đếm từ nhật ký: hồ sơ nhận, tư vấn đã duyệt,<br/>khách muốn làm tiếp, thời gian xử lý]
```

- "Đủ điều kiện" nghĩa là **đủ điều kiện nộp hồ sơ thẩm định**, không phải quyết định cho vay.
- Số KPI là số việc đã làm. Hệ thống không đặt chỉ tiêu; chỉ tiêu do ngân hàng cung cấp.
- Câu trả lời lấy từ UC2 và nhật ký. SmartBot chỉ diễn đạt lại và được kiểm tra trước khi hiển thị.

## UC4. Phản hồi chủ doanh nghiệp

```mermaid
flowchart TD
  A[Kết quả UC2] --> B[SmartBot soạn nháp từ số đã tính]
  B --> C{Qua bộ kiểm tra số và từ ngữ?}
  C -- Không --> C1[Không dùng bản nháp]
  C -- Có --> D{RM quyết định}
  D -- Gắn cờ --> D1[Chưa gửi. RM liên hệ khách]
  D -- Duyệt --> E[Chủ DN đọc bản tư vấn]
  E --> F[Làm tiếp / Gọi lại cho tôi / Để sau]
  F --> G[Câu trả lời vào hộp thư của RM]
```

Hai bên nhận hai đầu ra khác nhau: RM có đủ số liệu, lý do và cảnh báo; chủ DN chỉ có bản tư vấn đã duyệt.

## Dữ liệu cho eKYC

**Không sinh căn cước hoặc khuôn mặt giả.** Lý do: eKYC được làm ra để loại thẻ giả và ảnh không phải người thật, nên dữ liệu đó không kiểm tra được trường hợp đạt; và làm giả thẻ căn cước là hành vi bị cấm.

| Mục đích | Dùng gì | Ở đâu |
|---|---|---|
| Demo và test tự động | Ảnh giữ chỗ ghi rõ không phải giấy tờ; chế độ giả lập (`VNPT_MODE=mock`) trả kết quả theo tên tệp | `backend/demo/ekyc/` |
| Đối chiếu người đại diện | Đăng ký kinh doanh giả lập, có dấu "MẪU GIẢ LẬP": một bản đúng tên, một bản khác tên | `backend/demo/ekyc/` |
| Gọi eKYC thật | Bộ ảnh mẫu của BTC, hoặc giấy tờ của chính một thành viên đã đồng ý | Để ngoài repo |

Các trường hợp giả lập: `front_fake.png` (thẻ không thật), `selfie_notlive.png` (không phải người thật), `selfie_nomatch.png` (khác người), `registration_..._other.pdf` (không phải người đại diện).

Khi dùng giấy tờ của thành viên, tạo đăng ký kinh doanh giả lập mang tên người đó:

```
cd backend
python scripts/make_ekyc_samples.py --name "HỌ TÊN" --sme SYN-SME-0540
```

Tệp nằm trong `backend/runtime/ekyc/`, thư mục mà git bỏ qua. Không đưa ảnh giấy tờ thật vào repo, tài liệu hoặc video.

## Mã nguồn

| UC | Backend | Giao diện | Test |
|---|---|---|---|
| UC1 | `wcf/intake.py`, `api/intake_routes.py`, `api/vnpt_routes.py` | `submit.html`, `_intake.html` | `tests/test_use_cases.py` |
| Xác nhận | `wcf/evidence/`, `api/evidence_routes.py` | `_evidence.html` | `tests/test_evidence.py` |
| UC2 | `wcf/pipeline.py`, `wcf/radar.py`, `wcf/runs.py`, `scripts/nightly_run.py` | `summary.html` (lịch sử chạy) | `tests/test_use_cases.py` và các test của engine |
| UC3 | `wcf/summary.py`, `wcf/agent/portfolio.py` | `summary.html` | `tests/test_use_cases.py` |
| UC4 | `wcf/review.py`, `wcf/customer.py`, `api/intake_routes.py` | `case.html`, `customer.html`, `inbox.html` | `tests/test_use_cases.py`, `tests/test_workspace.py` |
