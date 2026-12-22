# JVoice

Chuyển văn bản tiếng Việt thành giọng nói. Miễn phí, chạy offline trên Windows (CPU), dùng [VieNeu-TTS](https://github.com/pnnbao97/VieNeu-TTS) (Apache 2.0). Có 25 giọng mẫu và clone giọng từ đoạn ghi âm 3–8 giây.

## Cài đặt
1. Cài Python 3.10+ (python.org).
2. Tải repo này (Code → Download ZIP), giải nén.
3. Mở `JVoice.exe`. Lần đầu nó hỏi để chạy `CAI_DAT.bat`, rồi tạo biểu tượng JVoice ngoài Desktop và trong Start Menu.

`JVoice.exe` chỉ là trình mở nhỏ (không chứa Python), cần nằm cùng thư mục với các file còn lại. `MO_TOOL.bat` vẫn dùng được thay thế.

## Tự cập nhật
`JVoice.exe` chạy `khoi_dong.pyw`: so `VERSION` trên máy với `VERSION` ở nhánh `main`. Có bản mới thì tải về, chép đè các file đã đổi (không đụng `.venv`), cài lại thư viện nếu `requirements.txt` đổi, rồi mở `JVoice.pyw`.

**Phát hành bản mới:** sửa code, tăng số trong `VERSION` (vd `1.0.0` → `1.0.1`), push lên `main`.

**Đóng gói lại `JVoice.exe`:** chỉ cần khi sửa `dong_goi/` hoặc logo. Chạy `sh dong_goi/build.sh` trên Linux có `gcc-mingw-w64-x86-64` và Pillow.

Repo riêng tư: dán token chỉ-đọc (fine-grained, quyền Contents: Read) vào `%APPDATA%\MyVoiceTool\github_token.txt`.
