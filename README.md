# JVoice

Chuyển văn bản tiếng Việt thành giọng nói. Miễn phí, chạy offline trên Windows (CPU), dùng [VieNeu-TTS](https://github.com/pnnbao97/VieNeu-TTS) (Apache 2.0). Có 25 giọng mẫu và clone giọng từ đoạn ghi âm 3–8 giây.

## Cài đặt
1. Cài Python 3.10+ (python.org).
2. Tải repo này (Code → Download ZIP), giải nén.
3. Mở `JVoice.exe`. Lần đầu nó hỏi để chạy `CAI_DAT.bat`, rồi tạo biểu tượng JVoice ngoài Desktop và trong Start Menu.

`JVoice.exe` chỉ là trình mở nhỏ (không chứa Python), cần nằm cùng thư mục với các file còn lại. `MO_TOOL.bat` vẫn dùng được thay thế.

## Thẻ biểu cảm
- Có âm thật: `[cười]` (cả `[cười nhẹ]`, `[cười lớn]`...), `[thở dài]`, `[hắng giọng]`. Engine chỉ có một kiểu cho mỗi âm nên các biến thể nghe như nhau.
- Khoảng lặng thật: `[ngừng một nhịp]`, `[nghỉ ngắn]`, `[nghỉ dài]`, `[dừng 2 giây]`, `[hít sâu]`...
- `[cười khẽ]`: cố ý không tạo tiếng cười và không đọc lên.
- Thẻ `[...]` khác (vd `[thì thầm]`) không được đọc lên; JVoice báo tên các thẻ đã bỏ qua.

## Cập nhật
Khi chạy, JVoice so `VERSION` trên máy với `VERSION` ở nhánh `main` (lúc mở và mỗi 3 giờ). Có bản mới thì hiện nút **Cập nhật lên vX** ở cột trái. Bấm nút: tải bản mới, chép đè các file đã đổi (không đụng `.venv`), rồi mở lại qua `khoi_dong.pyw --sau-cap-nhat`. Nếu `requirements.txt` đổi, `khoi_dong.pyw` cài lại thư viện trước khi mở JVoice (lúc JVoice đã đóng, để không bị khóa file).

**Phát hành bản mới:** sửa code, tăng số trong `VERSION` (vd `1.0.0` → `1.0.1`), push lên `main`.

**Đóng gói lại `JVoice.exe`:** chỉ cần khi sửa `dong_goi/` hoặc logo. Chạy `sh dong_goi/build.sh` trên Linux có `gcc-mingw-w64-x86-64` và Pillow.

Repo riêng tư: dán token chỉ-đọc (fine-grained, quyền Contents: Read) vào `%APPDATA%\MyVoiceTool\github_token.txt`.
