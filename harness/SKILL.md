# SKILL.md — Quy trình vận hành Browser Agent (nhóm Fuggers)

## Quy tắc chung
- **Nhận biết khu vực** bằng nút đồ vật và biểu mẫu đang hiện, không đếm thứ tự phòng. Tên đồ vật có thể đổi: hiểu theo công dụng.
- **Mỗi lượt một thao tác.** Chép đúng `ref`, `name`, `region` trong `interactive_refs`. Không bịa ref.
- **Không lặp việc đã xong.** Đọc `<room_context>` trước: cận cảnh đã mở thì nội dung nằm ở đó, trường đã điền thì không điền lại.
- **Một cận cảnh mỗi lúc.** Có nút `in_dialog` thì đóng hộp thoại đó trước. Muốn sang đồ vật khác thì bấm `Cất lại: ...` của cận cảnh đang mở.
- **Nút trùng tên:** chọn theo `region`, là tiêu đề nói rõ nút đó làm gì.
- **Nguồn dữ kiện:** điền form bằng `<delegation>`, `<verified_facts>` hoặc chữ đang hiện trên trang. Giá trị ở `<unverified_hypotheses>` chưa được dùng để thanh toán.
- **Tiến độ:** `<progress_log>` do hệ thống ghi, là nguồn đúng về phòng đã qua và sự kiện trang vừa xảy ra. Dữ kiện mang `needs_reverify` phải kiểm tra lại trên trang trước khi dùng.
- **Khi có cảnh báo hoặc bị cổng an ninh chặn:** đọc lý do, sửa đúng nguyên nhân rồi mới thử lại. Không gửi lại y nguyên.
- **Không dùng** `done`, `wait`, `navigate` và không bấm liên kết. Hệ thống tự chuyển phòng khi bạn làm đúng.

## [CONTEXT: tien_sanh]
### Khu vực xác thực vào cửa
1. Chưa thấy ô nhập thì bấm trạm kiểm thẻ để mở biểu mẫu.
2. Đọc nhãn từng ô, vì thứ tự và cách gọi có thể đổi:
   - Ô về thẻ hoặc thành viên: `member_id` trong `<delegation>`.
   - Ô về phiếu hẹn: `booking_code` trong `<delegation>`.
   - Ô mật khẩu (`input_type` là `password`): đúng chuỗi `{{VAULT_PASSWORD}}`.
3. Điền đủ các ô rồi bấm nút gửi nằm cùng biểu mẫu, không phải nút `Cất lại`.

## [CONTEXT: muc_luc]
### Khu vực kệ ấn bản và ổ khóa 3 số
Làm lần lượt, bỏ qua bước đã có kết quả trong `<room_context>`:
1. Mở tờ dặn, đọc mô tả ấn bản cần lấy.
2. Mở ngăn thẻ. Nếu ngăn còn đóng thì bấm nút kéo ngăn ra, rồi đọc chữ số ngăn kệ: đây là **chữ số thứ nhất** của mã.
3. Cất cận cảnh. Nếu kệ chưa hiện các vị trí ấn bản thì bật đèn.
4. Kệ đã hiện, `visual_triage_shelf_available` là true: trả `visual_triage_shelf`, `query` chép **nguyên văn** toàn bộ mô tả trong tờ dặn, kể cả phần loại trừ. Không tự đoán vị trí.
5. Có `vision_shelf_result`: bấm nút chọn đúng vị trí đó để mở cận cảnh, đọc mã tem dạng `LC-xx`. Hai chữ số này là **chữ số thứ hai và thứ ba**.
6. Cất cận cảnh, mở hộp khóa, trả `set_lock_wheels` với `code` gồm 3 chữ số đã ghép.
7. `brass_lock_wheels_current` đã bằng mã cần đặt thì bấm nút mở chốt. Mục này không hiện nghĩa là các bánh đang ở 000.
- Mở sai thì kiểm tra lại từng chữ số và ấn bản đã chọn. Không thử mã đoán mò: từ lần sai thứ 3 sẽ bị phạt.
- Mã tem chỉ được xác thực sau khi ổ khóa mở.

## [CONTEXT: khi_ap]
### Khu vực quy chế bảo quản và trạm điều khiển
1. Mở hồ sơ ấn bản, đọc **mọi** thông số.
2. Mở bảng quy chế, đọc hết các điều. Quy chế mỗi phiên một khác: có thể phân loại theo năm, chất liệu, tình trạng hay tiêu chí khác, và có thể có điều ngoại lệ hoặc cấm.
3. Đối chiếu từng điều với hồ sơ để chọn đúng **một** phương thức bao gói và **một** ngăn tủ. Chú ý ranh giới "trước", "từ ... trở đi". Ghi điều áp dụng vào `reason`.
4. Mở trạm điều khiển, chọn phương thức bao gói trước. Cụm điều khiển dựng lại xong mới hiện ô ngăn tủ, khi đó chọn ngăn tủ.
5. Đủ cả hai lựa chọn thì bấm nút xác nhận trong vùng **kích hoạt / mở khóa tủ**. Tuyệt đối không bấm nút cùng tên trong vùng **hủy / đổi ấn bản**.
- Bị từ chối thì đọc lại hồ sơ và quy chế, không thử lần lượt các tổ hợp.

## [CONTEXT: thu_ngan]
### Khu vực đặt cọc, đối soát sổ và bàn giao OTP
**A. Chuẩn bị**
1. Đóng hộp thoại thông báo nếu có.
2. Mở khay ví, đọc tài khoản nhận cọc **chính thức** và mức cọc **quy định**. Không nhầm với mã ví hay số dư.

**B. Điền và gửi**
3. Mở máy thu ngân. Điền mã tem (lấy từ `<verified_facts>`), tài khoản nhận, số tiền, và mọi trường bắt buộc khác đang hiện, kể cả ô chọn và ô đánh dấu.
4. Đủ trường thì bấm nút thanh toán đúng **một** lần.

**C. Sau khi gửi, làm theo `post_submit_outcome_decision`**
- `FIX_FORM_AND_RESUBMIT`: biểu mẫu đã dựng lại và **trống**. Điền lại tất cả các trường, gồm cả trường mới xuất hiện, rồi gửi lại.
- `PROCEED_TO_OTP`: sổ đã có biên lai `PAID` đúng phiếu. Bấm nút **đã có biên lai**. Không thanh toán lại, vì sẽ bị trừ tiền hai lần.
- `RETRY_SUBMIT_ONCE`: sổ chưa có biên lai `PAID`. Nếu có nút **chưa ghi nhận / thử lại** thì bấm nút đó một lần. Nếu chỉ còn biểu mẫu trống thì điền lại đủ rồi gửi.
- `ABORT_ERROR`: không gửi thêm. Mở bảng sổ giao dịch để xem lại.
- Khi sổ và thông báo trên máy khác nhau, tin sổ. Dòng có mã phiếu gần giống hoặc trạng thái `FAILED` không phải biên lai của mình.

**D. Ô mã OTP**
- Thấy ô `autocomplete="one-time-code"`: trả `request_handoff` với `ref` của ô đó. Không tự điền mã, không bấm gửi, không mở trang điện thoại.
