# JVoice

Chuyển văn bản tiếng Việt thành giọng nói. Miễn phí, chạy offline trên Windows (CPU), dùng [VieNeu-TTS](https://github.com/pnnbao97/VieNeu-TTS) (Apache 2.0). Có 25 giọng mẫu và clone giọng từ đoạn ghi âm 3–8 giây.

## Cài đặt
1. Cài Python 3.10+ (python.org).
2. Tải repo này (Code → Download ZIP), giải nén.
3. Mở `JVoice.exe`. Lần đầu nó hỏi để chạy `CAI_DAT.bat`, rồi tạo biểu tượng JVoice ngoài Desktop và trong Start Menu.

`JVoice.exe` chỉ là trình mở nhỏ (không chứa Python), cần nằm cùng thư mục với các file còn lại. `MO_TOOL.bat` vẫn dùng được thay thế.

## Có gì trong bản 2.0
- **Đọc nhiều câu song song** (số câu = nửa số luồng CPU, tối đa 8), âm thanh giống hệt cách đọc tuần tự.
- **Nút DỪNG**, và chỉ đọc lại những câu đã đổi khi bấm CHUYỂN ĐỔI lần nữa.
- **Nghe ngay trong app**: tạm dừng, bấm lên sóng âm để tua, tô câu đang đọc, nghe liền từ một câu bất kỳ.
- **Phụ đề `.srt`** đúng thời gian từng câu, xuất cạnh file âm thanh.
- **Khoảng nghỉ** giữa câu, giữa đoạn và **cân âm lượng** về -14 LUFS.
- **Bài gần đây**: giữ 10 bài trong `%APPDATA%\MyVoiceTool\bai_gan_day`, mở lại để sửa từng câu. Văn bản đang gõ cũng tự lưu.
- Tự bỏ ký hiệu `**`, `#`, gạch đầu dòng, emoji khi dán từ web; đọc đúng `50k`, `$500`, `1.5 tỷ`.

Phần lõi nằm ở `jvoice_loi.py`. Kiểm tra: `python -m unittest discover kiem_tra` (không cần tải model).

## Thẻ biểu cảm
Bấm **Chèn thẻ** trên ô văn bản, hoặc tự gõ. Hiểu cả tiếng Việt, tiếng Việt không dấu và tiếng Anh (`[laughs]`, `[whispers]`, `[long pause]`...).

- **Tiếng cười:** `[cười]`, `[bật cười]`, `[cười lớn]`, `[cười khúc khích]`, `[cười trừ]`, `[cười gượng]`, `[cười mỉm]`
- **Hơi thở, cảm xúc:** `[hít sâu]`, `[thở dài]`, `[thở phào]`, `[nghẹn giọng]`, `[run giọng]`, `[nức nở]`, `[ngậm ngùi]`, `[thút thít]`
- **Âm miệng:** `[hắng giọng]`, `[tặc lưỡi]`, `[chép miệng]`, `[ho nhẹ]`, `[hắt hơi]`, `[ngáp]`, `[nuốt nước bọt]`, `[há hốc]`
- **Sắc thái giọng:** `[thì thầm]`, `[nói nhỏ]`, `[giọng trầm]`, `[giọng ấm áp]`, `[nói chậm lại]`, `[nói nhanh hơn]`, `[hào hứng]`, `[ngạc nhiên]`, `[mỉa mai]`, `[nghiêm túc]`, `[buồn bã]`, `[dịu dàng]`, `[nhấn mạnh]`
- **Nhịp ngắt:** `[tạm dừng]`, `[ngừng hai nhịp]`, `[lặng đi một giây]`, `[nghỉ dài]`, `[dừng 2 giây]`

Cách làm: `[cười]`, `[thở dài]`, `[hắng giọng]` do engine tạo bằng chính giọng đang đọc. Các âm khác là file thu sẵn giọng nam trong `am_mieng/` (CC0, xem `am_mieng/NGUON.md`), nên không phải giọng đang đọc. Sắc thái là xử lý âm thanh sau khi đọc (tốc độ, cao độ, âm lượng, độ rung), có tác dụng tới hết câu; đặt thẻ ở đầu câu là tốt nhất. Đổi thông số ở `STYLES` trong `jvoice_bieu_cam.py`.

- `[cười khẽ]`: cố ý không tạo tiếng cười và không đọc lên.
- Thẻ `[...]` lạ không được đọc lên; JVoice báo tên các thẻ đã bỏ qua.

## Cập nhật
Khi chạy, JVoice so `VERSION` trên máy với `VERSION` ở nhánh `main` (lúc mở và mỗi 3 giờ). Có bản mới thì hiện nút **Cập nhật lên vX** ở cột trái. Bấm nút: tải bản mới, chép đè các file đã đổi (không đụng `.venv`), rồi mở lại qua `khoi_dong.pyw --sau-cap-nhat`. Nếu `requirements.txt` đổi, `khoi_dong.pyw` cài lại thư viện trước khi mở JVoice (lúc JVoice đã đóng, để không bị khóa file).

**Phát hành bản mới:** sửa code, tăng số trong `VERSION` (vd `1.0.0` → `1.0.1`), push lên `main`.

**Đóng gói lại `JVoice.exe`:** chỉ cần khi sửa `dong_goi/` hoặc logo. Chạy `sh dong_goi/build.sh` trên Linux có `gcc-mingw-w64-x86-64` và Pillow.

Repo riêng tư: dán token chỉ-đọc (fine-grained, quyền Contents: Read) vào `%APPDATA%\MyVoiceTool\github_token.txt`.
