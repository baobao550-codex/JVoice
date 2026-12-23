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

## Hiệu ứng âm thanh
99 âm thu sẵn, chèn qua **Chèn thẻ → Hiệu ứng âm thanh** hoặc tự gõ. Âm phát tại chỗ đặt thẻ, xen giữa lời đọc (không phát chồng lên giọng).

- **Con vật:** `[hổ gầm]`, `[sư tử gầm]`, `[chó sủa]`, `[chó gầm gừ]`, `[sói hú]`, `[mèo kêu]`, `[gà gáy]`, `[gà cục tác]`, `[bò kêu]`, `[heo kêu]`, `[dê kêu]`, `[ngựa hí]`, `[ngựa phi]`, `[voi rống]`, `[khỉ kêu]`, `[chim hót]`, `[quạ kêu]`, `[cú kêu]`, `[ếch kêu]`, `[dế kêu]`, `[ong vo ve]`, `[muỗi vo ve]`, `[rắn rít]`
- **Thiên nhiên:** `[mưa rơi]`, `[mưa to]`, `[sấm sét]`, `[gió thổi]`, `[gió hú]`, `[sóng biển]`, `[suối chảy]`, `[lửa cháy]`, `[nước nhỏ giọt]`, `[rơi xuống nước]`, `[bong bóng nước]`
- **Con người, đám đông:** `[đoàn người reo hò]`, `[vỗ tay]`, `[đám đông ồn ào]`, `[đám đông la ó]`, `[khán giả cười]`, `[em bé khóc]`, `[em bé cười]`, `[trẻ con chơi đùa]`, `[tiếng la hét]`, `[tiếng bước chân]`, `[chạy bộ]`, `[nhịp tim]`, `[tiếng ngáy]`, `[huýt sáo]`, `[ợ hơi]`, `[đánh rắm]`, `[búng tay]`, `[nhai rột rột]`
- **Trong nhà:** `[gõ cửa]`, `[chuông cửa]`, `[đóng sầm cửa]`, `[cửa cọt kẹt]`, `[chùm chìa khóa]`, `[đồng hồ tích tắc]`, `[chuông báo thức]`, `[điện thoại reo]`, `[tin nhắn đến]`, `[gõ bàn phím]`, `[nhấp chuột]`, `[chụp ảnh]`, `[kính vỡ]`, `[rót nước]`, `[xả bồn cầu]`, `[chiên xào]`, `[xé giấy]`, `[lật sách]`, `[tiền xu rơi]`, `[máy tính tiền]`
- **Xe cộ, máy móc:** `[còi xe]`, `[nổ máy xe]`, `[xe chạy qua]`, `[phanh gấp]`, `[đâm xe]`, `[xe máy]`, `[còi cảnh sát]`, `[xe cứu thương]`, `[trực thăng]`, `[máy bay]`, `[tàu hỏa]`, `[máy khoan]`, `[cưa máy]`, `[búa đóng đinh]`
- **Hành động, hiệu ứng phim:** `[tiếng súng]`, `[nổ lớn]`, `[pháo hoa]`, `[cú đấm]`, `[cú tát]`, `[kiếm va chạm]`, `[vèo]`, `[ting đúng rồi]`, `[tè sai rồi]`, `[trống dồn]`, `[kèn thất bại]`, `[chuông chùa]`, `[phép thuật]`

Chỉnh độ dài và số lần (dùng được cho cả âm thu sẵn như `[ho]`, `[cười lớn]`):

| Gõ | Kết quả |
|---|---|
| `[hổ gầm]` | nguyên bản |
| `[hổ gầm - 2 giây]` | đúng 2 giây: dài quá thì cắt, ngắn quá thì lặp cho đủ |
| `[hổ gầm - 2 lần]` | phát 2 lần, cách nhau 0,2 giây |
| `[hổ gầm - 2 giây - 3 lần]` | 3 lần, mỗi lần 2 giây |
| `[khoảng lặng - 5 giây]` | im lặng 5 giây |

Tối đa 60 giây và 20 lần mỗi thẻ. Âm nằm trong `am_thanh/` (CC0, xem `am_thanh/NGUON.md`); thêm âm mới bằng file `.ogg` đơn kênh 48 kHz và một dòng trong `am_thanh/danh_sach.json` (`noi: true` nếu là tiếng kéo dài, để nối liền khi cần dài hơn bản gốc).

## Cập nhật
Khi chạy, JVoice so `VERSION` trên máy với `VERSION` ở nhánh `main` (lúc mở và mỗi 3 giờ). Có bản mới thì hiện nút **Cập nhật lên vX** ở cột trái. Bấm nút: tải bản mới, chép đè các file đã đổi (không đụng `.venv`), rồi mở lại qua `khoi_dong.pyw --sau-cap-nhat`. Nếu `requirements.txt` đổi, `khoi_dong.pyw` cài lại thư viện trước khi mở JVoice (lúc JVoice đã đóng, để không bị khóa file).

**Phát hành bản mới:** sửa code, tăng số trong `VERSION` (vd `1.0.0` → `1.0.1`), push lên `main`.

**Đóng gói lại `JVoice.exe`:** chỉ cần khi sửa `dong_goi/` hoặc logo. Chạy `sh dong_goi/build.sh` trên Linux có `gcc-mingw-w64-x86-64` và Pillow.

Repo riêng tư: dán token chỉ-đọc (fine-grained, quyền Contents: Read) vào `%APPDATA%\MyVoiceTool\github_token.txt`.
