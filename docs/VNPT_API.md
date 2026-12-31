# VNPT AI trong VERMILION: bảng tích hợp API

Tổng hợp từ bộ tài liệu và Postman BTC phát cho Track 1 (eKYC, SmartReader, SmartVoice, SmartBot), đọc ngày 30/12/2026.
Code tương ứng nằm trong `backend/vnpt_ai/` (client) và `backend/api/vnpt_routes.py` (gắn vào app). File này không chứa key nào.

## 1. Khác gì so với cách gọi DeepSeek

| | DeepSeek (kiểu OpenAI) | VNPT AI |
|---|---|---|
| Xác thực | 1 header `Authorization: Bearer sk-…` | 3 header: `Authorization: Bearer <access_token>`, `Token-id`, `Token-key`. eKYC thêm `mac-address` (chuỗi bất kỳ khi gọi API) |
| Access token | Key cố định | Có thể hết hạn. Lấy từ `POST /auth/oauth/token` (username, password, `client_id`, `grant_type=password`, `client_secret`) nếu BTC không cấp sẵn |
| Gửi file | Đưa thẳng nội dung vào request | 2 bước: `POST /file-service/v1/addFile` trả về `hash`, rồi gửi `hash` cho API AI |
| Thành công | HTTP 200 | Phải đọc `message` trong body: `IDG-00000000` (SmartBot có thể trả `IDG-00000200`). Có lỗi trả HTTP 200 kèm mã lỗi |
| Trường phụ | Không có | Mỗi request có `token` (chuỗi bất kỳ để BTC tra log) và `client_session` |
| Chatbot | Gửi cả mảng `messages` mỗi lần, prompt do mình viết | SmartBot là một bot dựng trên console: gửi 1 câu `text` + `session_id`, bot tự giữ lịch sử. Prompt hệ thống đi qua `settings.system_prompt`, chỉ có tác dụng khi bật "tri thức nâng cao" |
| Kết quả chatbot | `choices[0].message.content` | Danh sách thẻ `card_data` trả theo luồng SSE; `card_data_info.status`: 0 là bản cuối không stream, 1 là còn tiếp, 2 là bản cuối sau khi stream |

## 2. Bước nào trong VERMILION dùng API nào

| Bước VERMILION | Dịch vụ | Endpoint | Gửi | Lấy dùng | Hàm |
|---|---|---|---|---|---|
| Đồng ý + định danh chủ DN | eKYC | `/ai/v1/ocr/id` | hash mặt trước, mặt sau | `name`, `id`, `birth_day`, `valid_date`, `card_type`, cảnh báo | `EKYC.verify_owner()` |
| | eKYC | `/ai/v1/card/liveness` | hash mặt trước | `liveness` = success/failure | |
| | eKYC | `/ai/v1/face/liveness` | hash ảnh chân dung | `liveness`, `liveness_prob` | |
| | eKYC | `/ai/v1/face/compare` | hash mặt trước + chân dung | `msg` = MATCH/NOMATCH, `prob` | |
| Nạp hóa đơn bán/mua | SmartReader | `/rpa-service/aidigdoc/v1/ocr/hoa-don-gtgt` | hash, `file_type`, `details` | số, ký hiệu, ngày, MST bán/mua, tổng trước thuế, thuế, tổng sau thuế, dòng hàng | `SmartReader.vat_invoice()` + `invoice_to_record()` |
| Nạp sao kê, sổ sách có bảng | SmartReader | `/rpa-service/aidigdoc/v1/ocr/scan-table` | hash, `details=true` | bảng theo `rows`/`columns`/`html` | `scan_table()` |
| Sao kê dài nhiều trang | SmartReader | `…/v1/integration/ocr/scan-table` → `…/result` (hỏi lại đến khi có `link`) → `…/cancel` nếu quá giờ | hash, `exporter` = json/xlsx/xlsx_nsheet/docx | `link` tải kết quả (link ký sẵn, không cần key) | `scan_table_async()`, `fetch_export()` |
| Hồ sơ doanh nghiệp | SmartReader | `/rpa-service/aidigdoc/v1/ocr/dang-ky-kinh-doanh` | 1 file, hoặc nhiều ảnh qua `page_hashes` với `file_type="images"` | `MA_SO_DOANH_NGHIEP`, `TEN_CONG_TY_TIENG_VIET`, `VON_DIEU_LE`, người đại diện… | `business_registration()` |
| Hồ sơ hộ kinh doanh | SmartReader | `/rpa-service/aidigdoc/v1/ocr/dang-ky-ho-kinh-doanh` | hash | `ten_ho_kinh_doanh`, `ten_nguoi_dai_dien`, `so_giay_phep_kinh_doanh`, `nganh_nghe`, `dia_diem_kinh_doanh` | `household_registration()` |
| Mẫu sao kê riêng của mình | SmartReader | `/rpa-service/aidigdoc/template/ocr` | hash + `template_id` dựng trên console-smartreader.vnpt.vn | các trường tự cấu hình | `template()` |
| Ghi chú giọng nói của RM | SmartVoice | `/stt-service/v1/grpc/standard` (form: `audioFile`, `clientSession`) | file wav | `results[].alternatives[0].transcript` | `SmartVoice.transcribe()` |
| Tóm tắt cuộc gọi | SmartVoice | `/eval-emotion-service/v1/conversation/summary` | `text`, `languageCode` | `summary` | `summarize()` |
| Giải thích cho RM và chủ DN | SmartBot | `https://assistant-stream.vnpt.vn/v1/conversation` | `bot_id`, `sender_id`, `text`, `session_id`, `input_channel`, `metadata.button_variables`, `settings` | văn bản trong `card_data`; thẻ `chuyen_gdv` = chuyển người | `SmartBot.ask()` |

eKYC và SmartReader chạy ở hai nơi: trang nộp hồ sơ của chủ DN (`/ho-so/<mã>`, UC1) và trang hồ sơ của RM. Cả hai gọi chung `check_owner()` và `read_paper()` trong `backend/api/vnpt_routes.py`. Dữ liệu dùng để thử eKYC: xem [USE_CASES.md](USE_CASES.md#dữ-liệu-cho-ekyc).

Tất cả endpoint IDG dùng domain `https://api.idg.vnpt.vn`.

## 3. SmartReader → bảng dữ liệu của mình

Giá trị trả về đều là chuỗi kiểu Việt Nam: `"66.336.289 VND"`, `"28/07/2022"`. `invoice_to_record()` đổi sang số và ngày ISO.

| Trường SmartReader | Cột VERMILION (receivables / payables) | Ghi chú |
|---|---|---|
| `invoice_number`, `serial` | mã chứng từ nguồn | |
| `issued_date` | `issue_date` | |
| `grand_total_after_tax` | `amount_vnd` | Tổng thanh toán |
| `total_tax_amount`, `general_tax_rates` | thuế GTGT, thuế suất | Thuế suất trả dạng "8" → 0.08 |
| `seller_tax_code` / `buyer_tax_code` | tra ra `supplier_id` / `buyer_id` | Hóa đơn của khách là phải thu, hóa đơn đầu vào là phải trả |
| `details.Description/Quantity/Unit_price/amount` | dòng hàng | Kiểm tổng dòng = tổng trước thuế, lệch thì đưa RM xem |
| (không có) | `due_date` | Hóa đơn GTGT không ghi hạn thanh toán: lấy từ hợp đồng, hoặc từ kỳ hạn quen thuộc của người mua trong lịch sử, và cho RM xác nhận |

Trường nào thiếu hoặc có `confidence_score` dưới 0,8 (khi `details=true`) sẽ nằm trong `needs_review` để RM xác nhận.

## 4. SmartBot: việc cần làm trên console (BA-03)

1. Vào console-smartbot.vnpt.vn, tạo bot theo mẫu "Trợ lý GenAI", rồi lấy `bot_id` đưa vào `.env`.
2. Cài đặt, tab "Tri thức nâng cao": bật **"Tính năng truyền Prompt trong API"** (không bật thì `settings.system_prompt` bị bỏ qua), tắt nguồn tham khảo.
   Kịch bản "Trả lời mặc định": thay thẻ Tri thức bằng thẻ **LLM Action** (model Nâng cao, prompt chỉ chuyển tiếp `{query}`) và thẻ Văn bản `{{llm_action_text}}`, rồi bấm **Cập nhật**. Để nguyên thẻ Tri thức với kho trống thì bot luôn trả "Xin lỗi tôi chưa có đủ thông tin". Đội đã tạo sẵn bot **VERMILION** theo cách này.
3. Ngân hàng dữ liệu → tạo nhóm tri thức → upload tài liệu chính sách sản phẩm giả lập (PDF, DOCX, Excel, JSON, txt) → huấn luyện.
4. Tạo biến trùng tên với các biến mình gửi trong `metadata.button_variables`, ví dụ `shortfall_vnd`, `first_short_week`, `recommended_option`. Giá trị luôn là chuỗi.
5. Thêm "Thẻ tri thức" ở bước trả lời để LLM tổng hợp câu trả lời từ tri thức và biến.

Có thể dùng thêm:
- **Thẻ API**: bot gọi ngược backend của mình qua cổng 80 hoặc 443. Bot nhận biến từ khóa `set_variables` trong phản hồi.
- **Thẻ LLM Action**: trích ý định và thực thể vào biến. Dùng được để tách ràng buộc từ ghi chú giọng nói.

Nguyên tắc của mình: con số do engine luật tính rồi đưa vào biến; bot chỉ diễn giải. `ask()` gom hết luồng, guard kiểm tra xong mới hiển thị. Không stream thẳng ra màn hình.

## 5. Mã lỗi hay gặp (theo tài liệu eKYC, các dịch vụ IDG dùng chung)

| Mã | HTTP | Nghĩa | Client xử lý |
|---|---|---|---|
| IDG-00000000 | 200 | Thành công | |
| IDG-00000401 | 401 | Hết lượt gọi, token bị khóa, access token sai, không có quyền, token hết hạn gói | Không thử lại. Nếu có username/password thì đăng nhập lại một lần |
| IDG-00000404 | 404 | Sai thông tin token | Kiểm tra `.env` |
| IDG-00010004 | 408 | Hệ thống bận (phản hồi quá 60 giây) | Thử lại tối đa 2 lần |
| IDG-00000500 | 500 | Lỗi hệ thống | Thử lại |
| IDG-00010451 / 00010452 | 400 | Thiếu dữ liệu / sai định dạng | Sửa request |
| IDG-00010003 | 400 | Ảnh không đạt, hai mặt không cùng loại, không thấy khuôn mặt | Báo người dùng chụp lại |
| IDG-00010448 / 00010449 | 400 | Mặt trước / mặt sau không hợp lệ | Báo chụp lại đúng mặt |
| IDG-00000415 | 415 | Sai Content-Type | |

## 6. Giới hạn đáng nhớ

- **SmartVoice STT:** tốt nhất với wav PCM 16-bit mono, 3–10 giây, file tối đa 10 MB. Bản bất đồng bộ nhận đến 250 MB hoặc 2 giờ, kết quả giữ 10 phút. Tốc độ khoảng 10 giây cho 1 phút audio.
- **SmartVoice TTS:** tối đa 5.000 ký tự mỗi lần. Chưa nằm trong phạm vi MVP.
- **SmartReader:** nhận PDF và ảnh (JPG, PNG, HEIC). `file_type` lấy từ `fileType` mà upload trả về. `exporter` chỉ chạy khi `details=true`.
- **eKYC:** ngưỡng mặc định là ảnh dán đè 0,6, giấy tờ giả 0,55, người thật dưới 0,5. Có thể chỉnh ngưỡng.
- **Dữ liệu cá nhân:** ảnh CCCD và kết quả eKYC là dữ liệu cá nhân. Không ghi log, xóa ảnh sau khi xử lý (`OwnerCheck` không in tên hay số giấy tờ).

## 7. Chưa chắc, cần thử bằng key thật (`backend/scripts/smoke_vnpt.py`)

1. BTC cấp sẵn access token hay phải đăng nhập lấy; token sống bao lâu.
2. Mỗi dịch vụ có bộ Token-id/Token-key riêng hay dùng chung (client hỗ trợ cả hai).
3. SmartBot trả từng phần mới hay cả đoạn tích lũy trong mỗi sự kiện SSE (`ask()` xử lý được cả hai).
4. `metadata` của SmartBot nhận object (theo Postman) hay chuỗi JSON (theo một ví dụ trong tài liệu). Client đang gửi object.
5. Ảnh gửi SmartReader dùng `file_type` là "png"/"jpg" (theo upload) hay "image".
6. Bảng sao kê từ `scan-table` trả về theo bố cục nào. `wcf/evidence/statement.py` đang nhận `rows` dạng danh sách hoặc ô có `text`; bố cục khác sẽ báo lỗi rõ chứ không đoán.
7. Tên trường người đại diện trong `dang-ky-kinh-doanh` (app tìm trường có `dai_dien` và `ten`/`name`).
8. Hóa đơn giả lập của SynthSME (khổ và bố cục tự vẽ) có được mô hình hóa đơn GTGT đọc tốt không. QA-02 đo việc này.

## 8. Chạy

```bash
pip install -r requirements-dev.txt
cp .env.example backend/.env   # điền key, không commit
python -m pytest tests/test_vnpt_ai.py tests/test_vnpt_features.py tests/test_evidence.py   # 61 test, không cần mạng hay key
# Đặt file mẫu của BTC vào samples/ rồi gọi thật từng dịch vụ:
python backend/scripts/smoke_vnpt.py reader-invoice samples/hoa-don-gtgt_sample.pdf
python backend/scripts/smoke_vnpt.py voice samples/eLabs-1.wav
python backend/scripts/smoke_vnpt.py bot "Xin chào"
python backend/scripts/smoke_vnpt.py ekyc front.jpg back.jpg selfie.jpg   # giấy tờ của người đã đồng ý
# Đo độ chính xác và thời gian trên bộ giấy tờ mẫu (số liệu cho tiêu chí 1.2 và 3.3), ghi ra backend/reports/vnpt_live.json:
python backend/scripts/check_vnpt_live.py --invoices 2                    # thử ít trước cho đỡ tốn lượt
python backend/scripts/check_vnpt_live.py --voice ghi-chu.wav             # đủ 10 hóa đơn, sao kê, ĐKKD, SmartBot, giọng nói (kèm ghi-chu.txt là lời đúng)
```

**Đã gọi thật ngày 31/12/2026** bằng khóa của đội, trên giấy tờ giả lập có bố cục do đội tự vẽ:

| Dịch vụ | Kết quả |
|---|---|
| SmartReader, 10 hóa đơn | 70/70 trường đúng (số, ngày, hai mã số thuế, tiền hàng, thuế, tổng), 1,4 đến 3,3 giây mỗi tờ |
| SmartReader, sao kê | 27 dòng tiền vào, tổng khớp 3.841.688.000đ, 2,0 giây |
| SmartReader, đăng ký doanh nghiệp | Đọc đúng người đại diện, 2,1 giây |
| eKYC | Khóa được chấp nhận; ảnh giữ chỗ bị từ chối đúng. Chưa thử với căn cước thật |
| SmartVoice | 2 đoạn ghi âm giọng máy tiếng Việt: nghe đúng cả hai, "mười lăm ngày" thành "15 ngày", 0,2 đến 1,7 giây. Chưa thử giọng người thật |
| SmartBot (`llm-large-v5.1`) | 22/22 câu qua bộ kiểm tra số, trong đó 2 câu phải viết lại một lần; 5 đến 24 giây, thường khoảng 10 giây |

Khác với tài liệu mẫu của VNPT, đã xử lý trong code:

- Cổng thi cấp token-id và token-key **riêng cho từng dịch vụ**; SmartVoice có hai bộ, app dùng bộ **Speech to Text**. Access token dùng chung và đổi mỗi lần đăng nhập cổng.
- `hoa-don-gtgt` có thể dính dòng bên dưới vào ô tiền, nên chỉ lấy số đầu tiên. Dòng hàng nằm trong `details.rows[].cells[]`.
- `hoa-don-gtgt` để trống số hóa đơn và tiền thuế trên mẫu này: `read_invoice()` đọc thêm `ocr/scan` để bù, tốn **thêm một trang**.
- `scan-table` trả bảng dạng `html`.
- SmartBot trả lời khoảng 10 giây khi đầu vào dưới 12.000 ký tự, nhưng quá 75 giây ở 20.000 ký tự, nên `for_model()` chỉ gửi phần mỗi nhiệm vụ cần. Bộ kiểm tra số vẫn so với dữ liệu đầy đủ.
- SmartVoice không trả dấu chấm câu, và `confidence` có thể là số âm (điểm log), nên app tự tách ý và không hiển thị số đó.

Khi VNPT hoặc khóa bị lỗi (`VNPTError.is_outage`), chủ DN không mất lượt xác thực và vẫn gửi được giấy tờ; RM xác thực trực tiếp rồi mới ghi nhận đồng ý.

## Đã gắn vào app ở đâu

| Màn hình | Đường dẫn backend | Dịch vụ | Giữ lại gì |
|---|---|---|---|
| Trang đồng ý, mục "1. Check the owner's identity" | `POST /case/{id}/ekyc` (front, back, selfie, registration tùy chọn) | eKYC: OCR CCCD, thẻ thật, người thật, so khớp mặt; SmartReader đọc đăng ký kinh doanh để so tên người đại diện | Chỉ bản tóm tắt đã che: tên che giữa, số CCCD che giữa, 3 cờ đạt/không. Ảnh không ghi xuống đĩa |
| Tab Overview, mục "Papers and notes" | `POST /case/{id}/document` (kind, file) | SmartReader hóa đơn GTGT (`details=true`) hoặc `scan-table` cho sao kê ngân hàng khác | Số hóa đơn, ngày, tổng tiền, bên bán/mua (đã che), kết quả đối chiếu sổ công nợ, trường cần RM xác nhận. Chứng từ chưa có trong sổ thành **đề xuất**; RM xác nhận thì dự báo mới đổi |
| Tab Overview, ô ghi âm của RM | `POST /case/{id}/voice` (audio), `POST /case/{id}/note` (gõ tay) | SmartVoice STT, rồi SmartBot (hoặc bộ quy tắc) tách ngày trả tiền và mong muốn | Văn bản đã che và các đề xuất chờ RM xác nhận |
| Nút Confirm / Reject / Remove | `POST /case/{id}/evidence` | | Dữ kiện đã xác nhận nằm trong kịch bản của ca; tính lại, rút phê duyệt cũ |
| Trợ lý AI ở góc màn hình | `POST /api/cases/{id}/agent/{task}` | SmartBot (`WCF_LLM_PROVIDER=smartbot`) | Câu trả lời qua guard; lỗi hoặc thiếu key thì dùng narrator mẫu |
| Trạng thái | `GET /api/vnpt/status` | | Tên dịch vụ nào đã cấu hình, không bao giờ trả key |

`VNPT_MODE=mock` trả kết quả mẫu (ghi MOCK trên màn hình) để tập demo khi hết quota; không dùng cho khách thật.
