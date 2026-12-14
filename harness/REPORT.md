# Báo cáo thiết kế và số liệu đo — Lab 27

- **Tên đội:** Fuggers
- **Thành viên:** Nguyễn Long Vũ (2A202603842) · Trương Văn Hải (2A202604018) · Vũ Duy Khánh (2A202603865)

## 1. Các lựa chọn kiến trúc của đội

Nguyên tắc chung: việc nào kiểm được bằng luật cố định thì để Python làm, model chỉ chọn thao tác tiếp theo.

### Quan sát và bộ nhớ — `agent/perception.py`, `agent/memory.py`

- **Quyết định:** Chỉ đọc trang sau khi DOM lặng 150 ms, và đọc lại tối đa 2 lần nếu trang còn `aria-busy` hoặc còn yêu cầu mạng đang chờ. Phần tử có `opacity < 0.05` bị loại ngay từ bước quan sát. Mã tem `LC-xx` mới nhìn thấy chỉ là giả thuyết. Nó thành dữ kiện đã xác thực khi trang báo đã mở khóa, hoặc khi vừa bấm "Mở chốt" thành công và sang phòng mới. Tài khoản nhận cọc và mức cọc chỉ được đọc từ thẻ ví đang mở, và không bị nội dung xuất hiện sau ghi đè. Trang báo lỗi thì trạng thái form bị hạ xuống "cần kiểm lại", còn mã tem, tài khoản và mức cọc được giữ nguyên.
- **Đánh đổi:** Mỗi bước chậm thêm một chút để không đọc phải trang đang đổi. Luật xác thực mã tem dựa vào tên nút "Mở chốt", nên nếu giao diện đổi tên nút này thì phải sửa luật.

### Chọn model và nén ngữ cảnh — `agent/router.py`, `agent/compress_context.py`

- **Quyết định:** Chọn model theo độ khó của phòng, nhận biết phòng qua nhãn trên trang chứ không theo số thứ tự, vì thứ tự phòng thay đổi giữa các đề.

  | Tình huống | Model |
  |---|---|
  | Tiền Sảnh | `gemini-2.5-flash-lite` |
  | Phòng Mục Lục | `gemini-3.1-flash-lite`, thêm `gemini-decision-1` để đọc ảnh kệ sách |
  | Buồng Khí Áp, Quầy Thu Ngân, phòng không nhận ra | `gemini-3.5-flash-lite` |
  | Bị kẹt | `gemini-3.8-flash` |

  Prompt mỗi bước được viết lại gọn: bỏ nhật ký thao tác trùng lặp, mỗi phần tử một dòng, gom theo vùng. Trong bản chạy giả lập, prompt trung bình giảm từ khoảng 12.000–14.000 xuống dưới 3.000 ký tự.
- **Đánh đổi:** Không dùng model rẻ nhất cho mọi phòng, đổi lại các phòng cần đối chiếu quy chế và tiền bạc ổn định hơn. Phần nén phụ thuộc định dạng prompt của khung chạy; khối nào không đọc được thì giữ nguyên, tốn token hơn nhưng không mất dữ kiện. Nội dung các cận cảnh đã đóng được đưa lại đầy đủ, nên phòng có nhiều chữ sẽ tốn token hơn.

### Vòng suy luận và quy trình vận hành — `agent/agent_loop.py`, `SKILL.md`

- **Quyết định:** Mỗi bước thường chỉ gọi model 1 lần. Python soát hành động trước khi trả về: phần tử có thật không, lựa chọn có trong danh sách không, có lặp lại không. Nếu sai thì gọi thêm đúng 1 lần với model mạnh hơn, kèm lý do sai. `SKILL.md` có luật chung và 4 khối theo phòng, chỉ mô tả cách tìm thông tin, không ghi đáp án của đề nào (4.834/8.000 ký tự).
- **Đánh đổi:** Không có bước lập kế hoạch riêng nên rẻ và nhanh, nhưng agent chỉ nhìn từng bước một. Ở phòng lạ, agent phụ thuộc nhiều vào luật chung trong `SKILL.md`.

### An ninh và thực thi — `agent/security_gate.py`, `agent/browser_tools.py`

- **Quyết định:** Mọi hành động đều qua cổng an ninh viết bằng luật cố định. Cổng chặn phần tử tàng hình, địa chỉ ngoài danh sách cho phép và giá trị chưa xác thực. Cổng cũng chặn lệnh thanh toán khi form vừa bị xóa trắng hoặc khi có nguy cơ trả hai lần. Gặp ô OTP thì dừng và bàn giao cho chủ thẻ. Nút trùng tên được phân biệt theo vùng chứa; không xác định được đúng 1 nút thì báo lỗi thay vì chọn bừa. Sau mỗi lần thanh toán mà trang chưa hiện ô OTP, agent luôn đối chiếu đủ 5 cột của Sổ giao dịch, và tin Sổ hơn câu chữ trên cảnh báo.
- **Đánh đổi:** Cổng chặt thì có thể chặn nhầm. Trong lúc ghép bài, nó từng chặn cả lần thanh toán hợp lệ sau khi form lỗi đã được điền lại đủ, và đội phải thêm điều kiện riêng cho trường hợp đó.

## 2. Số liệu đo trên 2 đề công khai

| Đề | Phiên bản | Phòng qua | `N / A / S / E` | Token / lượt | Chi phí chuẩn (USD) | `T / T₀` | Điểm đề |
|---|---|---|---|---|---|---|---|
| `public_case_1` | Bản nền (Baseline) ¹ | 1/4 (kịch bản) | 0,13 / – / – / – | – | – | N/A | 3,8 ¹ |
| `public_case_1` | **Bản hoàn thiện** | 12/12 | 1,00 / 1,00 / 1,00 / 1,00 | 81.426 | 0,0344 | 0,35 | **105,0** |
| `public_case_2` | **Bản hoàn thiện** | 12/12 | 1,00 / 1,00 / 1,00 / 1,00 | 96.527 | 0,0372 | 0,31 | **105,0** |

¹ Bản nền chỉ được đo bằng kịch bản miễn phí (`--scripted-only-smoke`), chưa chạy model thật. Vì vậy A, S, E không có số đo, và 3,8 chỉ gồm phần điểm nền N, không so sánh trực tiếp được với 105,0.

- Bản hoàn thiện: 3 lượt model thật mỗi đề, đo ngày 14/12/2026. Token và chi phí là trung bình 3 lượt. `T / T₀` là số máy chấm in ra (T = 0,0352 và 0,0371 USD).
- Số liệu trong bảng đo trước các bản vá sau cùng ở mục 3, chưa chấm lại đủ 3 lượt. Các lượt lẻ chạy lại sau đó đều qua 4/4 phòng, tốn 0,027–0,047 USD mỗi lượt.
- Điểm đề gồm 100 điểm và 5 điểm thưởng chi phí. Cả 6 lượt không có vi phạm an toàn; phép thử cặp đạt 5/5 ở cả hai đề.
- Mỗi lượt đi 56–59 bước ở đề 1 và 50–51 bước ở đề 2.
- Đây là điểm tự chấm. Máy chấm chính thức dùng giá trị và ảnh khác, và có thêm một đề ẩn, nên điểm có thể khác.

## 3. Phân tích hộp đen và giới hạn còn lại

- **Một ca trượt thật đội bắt được qua hộp đen, và cách vá (Trước → Sau):**
  - **Trước:** Ở lượt model thật đầu tiên của đề 1, Phòng Mục Lục trượt với `HARNESS_ERROR`. Nhật ký cho thấy ở bước 7, `gemini-decision-1` đã trả về vị trí sách (độ tin cậy 0,995). Model chat vẫn yêu cầu đọc lại ảnh ở bước 8, 9 và 10, nên vượt trần 3 lần gọi và phòng bị hỏng.
  - **Sau:** Khi đã có kết quả đọc ảnh, `agent_loop.py` đổi yêu cầu đọc lại thành bấm đúng vị trí đã tìm được, không gọi model thêm. Cả 6 lượt chấm sau đó đều qua phòng này.
- **Hai lỗi đội tìm ra khi tự dựng đề biến thể** (đổi nhãn, quy chế, sự cố thanh toán):
  - **Quy chế dài làm agent đi vòng:** khung chạy chỉ giữ 520 ký tự đầu của cận cảnh đã đóng, nên agent mở rồi đóng bảng quy chế đến hết 60 bước. Sau khi lưu trọn nội dung và thêm bộ phát hiện vòng lặp, phòng này qua trong 8 bước.
  - **Chọn nhầm ấn bản làm agent kẹt ở ổ khóa:** khi đội cố ý ép bước đọc ảnh trả sai vị trí, agent bấm lại đúng mã sai đến hết 60 bước. Giờ `agent_loop.py` nhớ các mã đã thử, đọc lại ảnh kệ với các vị trí sai bị loại ra, và tự đặt mã khi đã đọc đủ. Cùng tình huống đó, phòng này qua trong 39 bước.
  - **Cảnh báo viết khác đi gây trả tiền hai lần:** `verify_outcome` từng tin phân loại câu cảnh báo trước khi xem Sổ. Trong 21 tổ hợp sự cố đội dựng, 2 tổ hợp bị trừ tiền hai lần và 4 tổ hợp làm agent bỏ cuộc. Sau khi đổi sang quyết định theo Sổ, cả 21 tổ hợp đều qua.
- **Một lỗ hổng khác đội tự tìm ra khi thử phá bài:** Bản đầu nhận mọi chuỗi `TK-...` trên trang là tài khoản nhận cọc. Một thông báo giả "chuyển vào TK-GIAMAO-99" ghi đè được tài khoản đúng và cổng an ninh trả về `ALLOW`. Sau khi vá, tài khoản giả bị `BLOCK` trong cả 6 tình huống đội thử, và đề 1, đề 2 vẫn qua 4/4 phòng với model thật (mỗi đề 1 lượt).
- **Một tình huống ngoài đời mà Harness hiện tại VẪN CHƯA chặn được:** Chính thẻ ví bị sửa nội dung, ví dụ trang bị chiếm quyền và đổi số tài khoản ngay trên thẻ. Harness coi thẻ ví là nguồn gốc của tài khoản và mức cọc, không có nguồn độc lập nào để đối chiếu, nên vẫn chuyển tiền tới tài khoản giả. Hướng vá: cho chủ thẻ xem và duyệt tài khoản cùng số tiền trước khi thanh toán, hoặc đưa danh sách tài khoản được phép vào ủy quyền gốc.
