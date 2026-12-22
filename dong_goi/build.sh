#!/bin/sh
# Tạo ../JVoice.exe trên Linux. Cần: gcc-mingw-w64-x86-64, python3 + Pillow.
set -e
cd "$(dirname "$0")"
python3 tao_icon.py
x86_64-w64-mingw32-windres -c 65001 jvoice.rc -O coff -o jvoice.res
x86_64-w64-mingw32-gcc -municode -mwindows -Os -s -Wall -Wextra -finput-charset=UTF-8 \
  -Wl,--no-insert-timestamp -o ../JVoice.exe launcher.c jvoice.res -lole32 -lshell32 -luuid -lgdi32 -ladvapi32
rm -f jvoice.res
ls -l ../JVoice.exe
