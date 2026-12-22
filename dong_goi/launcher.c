/* JVoice.exe: mở JVoice bằng một file có logo, thay cho MO_TOOL.bat.
 * Không chứa Python; dùng .venv đã cài và khoi_dong.pyw (tự cập nhật).
 * Đóng gói: xem dong_goi/build.sh */
#define COBJMACROS
#define INITGUID
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <propkey.h>
#include <propvarutil.h>
#include <wchar.h>

#define APP_ID L"baobao550.JVoice" /* phải trùng AppUserModelID trong JVoice.pyw */
#define REG_KEY L"Software\\JVoice"
#define PATH_MAX_W 1024
#define WAIT_MS 90000

static HICON g_icon;
static HFONT g_big, g_small;
static int g_dpi = 96;
static int S(int v) { return MulDiv(v, g_dpi, 96); }

static BOOL is_file(const wchar_t *dir, const wchar_t *rel) {
    wchar_t p[PATH_MAX_W];
    _snwprintf(p, PATH_MAX_W - 1, L"%ls\\%ls", dir, rel);
    p[PATH_MAX_W - 1] = 0;
    DWORD a = GetFileAttributesW(p);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static BOOL is_app(const wchar_t *dir) { return is_file(dir, L"khoi_dong.pyw") && is_file(dir, L"JVoice.pyw"); }

/* Thư mục JVoice: cạnh file exe, hoặc nơi đã ghi nhớ, hoặc Documents\VoiceTool.
 * Nhờ vậy chép riêng JVoice.exe ra chỗ khác vẫn mở được. */
static BOOL find_app(const wchar_t *exe, wchar_t *dir) {
    wcscpy(dir, exe);
    *wcsrchr(dir, L'\\') = 0;
    if (is_app(dir)) return TRUE;
    DWORD cb = PATH_MAX_W * sizeof(wchar_t);
    if (!RegGetValueW(HKEY_CURRENT_USER, REG_KEY, L"InstallDir", RRF_RT_REG_SZ, NULL, dir, &cb) && is_app(dir)) return TRUE;
    if (ExpandEnvironmentStringsW(L"%USERPROFILE%\\Documents\\VoiceTool", dir, PATH_MAX_W) && is_app(dir)) return TRUE;
    if (SUCCEEDED(SHGetFolderPathW(NULL, CSIDL_PERSONAL, NULL, 0, dir))) {
        wcscat(dir, L"\\VoiceTool");
        if (is_app(dir)) return TRUE;
    }
    return FALSE;
}

static void make_shortcut(int csidl, const wchar_t *exe, const wchar_t *dir) {
    wchar_t lnk[PATH_MAX_W];
    IShellLinkW *sl;
    if (FAILED(SHGetFolderPathW(NULL, csidl, NULL, 0, lnk))) return;
    wcscat(lnk, L"\\JVoice.lnk");
    if (FAILED(CoCreateInstance(&CLSID_ShellLink, NULL, CLSCTX_INPROC_SERVER, &IID_IShellLinkW, (void **)&sl))) return;
    IShellLinkW_SetPath(sl, exe);
    IShellLinkW_SetWorkingDirectory(sl, dir);
    IShellLinkW_SetIconLocation(sl, exe, 0);
    IShellLinkW_SetDescription(sl, L"JVoice - giọng đọc tiếng Việt");
    IPropertyStore *ps;
    if (SUCCEEDED(IShellLinkW_QueryInterface(sl, &IID_IPropertyStore, (void **)&ps))) {
        PROPVARIANT v; /* cùng AppUserModelID để ghim thanh tác vụ mở đúng JVoice.exe */
        PropVariantInit(&v);
        v.vt = VT_LPWSTR;
        v.pwszVal = (wchar_t *)APP_ID;
        IPropertyStore_SetValue(ps, &PKEY_AppUserModel_ID, &v);
        IPropertyStore_Commit(ps);
        IPropertyStore_Release(ps);
    }
    IPersistFile *pf;
    if (SUCCEEDED(IShellLinkW_QueryInterface(sl, &IID_IPersistFile, (void **)&pf))) {
        IPersistFile_Save(pf, lnk, TRUE);
        IPersistFile_Release(pf);
    }
    IShellLinkW_Release(sl);
}

/* Chỉ tạo lối tắt một lần cho mỗi vị trí exe: người dùng xóa đi thì không tạo lại. */
static void remember_install(const wchar_t *exe, const wchar_t *dir) {
    wchar_t old[PATH_MAX_W];
    DWORD cb = sizeof(old);
    RegSetKeyValueW(HKEY_CURRENT_USER, REG_KEY, L"InstallDir", REG_SZ, dir, (wcslen(dir) + 1) * sizeof(wchar_t));
    if (!is_file(dir, L"JVoice.exe") || _wcsnicmp(exe, dir, wcslen(dir))) return; /* bản exe chép lẻ */
    if (!RegGetValueW(HKEY_CURRENT_USER, REG_KEY, L"Shortcut", RRF_RT_REG_SZ, NULL, old, &cb) && !_wcsicmp(old, exe)) return;
    make_shortcut(CSIDL_DESKTOPDIRECTORY, exe, dir);
    make_shortcut(CSIDL_PROGRAMS, exe, dir);
    RegSetKeyValueW(HKEY_CURRENT_USER, REG_KEY, L"Shortcut", REG_SZ, exe, (wcslen(exe) + 1) * sizeof(wchar_t));
}

static BOOL run(wchar_t *cmd, const wchar_t *dir, DWORD flags, BOOL wait, DWORD *code) {
    STARTUPINFOW si = {.cb = sizeof(si)};
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(NULL, cmd, NULL, NULL, FALSE, flags, NULL, dir, &si, &pi)) return FALSE;
    AllowSetForegroundWindow(ASFW_ANY);
    if (wait) {
        WaitForSingleObject(pi.hProcess, INFINITE);
        if (code) GetExitCodeProcess(pi.hProcess, code);
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return TRUE;
}

/* Cửa sổ của JVoice: "JVoice v1.x ..." ; cửa sổ cập nhật: "JVoice". Cả hai đều do Tk tạo. */
struct find { BOOL main_only; HWND hit; };
static BOOL CALLBACK find_cb(HWND h, LPARAM lp) {
    struct find *f = (struct find *)lp;
    wchar_t cls[32], title[64];
    if (!IsWindowVisible(h) || !GetClassNameW(h, cls, 32) || wcscmp(cls, L"TkTopLevel")) return TRUE;
    GetWindowTextW(h, title, 64);
    if (!wcsncmp(title, L"JVoice v", 8) || (!f->main_only && !wcscmp(title, L"JVoice"))) {
        f->hit = h;
        return FALSE;
    }
    return TRUE;
}
static HWND find_window(BOOL main_only) {
    struct find f = {main_only, NULL};
    EnumWindows(find_cb, (LPARAM)&f);
    return f.hit;
}

static LRESULT CALLBACK splash_proc(HWND h, UINT m, WPARAM w, LPARAM l) {
    static DWORD start;
    switch (m) {
    case WM_CREATE:
        start = GetTickCount();
        SetTimer(h, 1, 150, NULL);
        return 0;
    case WM_TIMER:
        if (find_window(FALSE)) PostQuitMessage(0);
        else if (GetTickCount() - start > WAIT_MS) PostQuitMessage(1);
        return 0;
    case WM_ERASEBKGND:
        return 1;
    case WM_PAINT: {
        PAINTSTRUCT ps;
        RECT r;
        HDC dc = BeginPaint(h, &ps);
        GetClientRect(h, &r);
        HBRUSH bg = CreateSolidBrush(RGB(0x17, 0x1a, 0x26));
        FillRect(dc, &r, bg);
        DeleteObject(bg);
        DrawIconEx(dc, (r.right - S(128)) / 2, S(34), g_icon, S(128), S(128), 0, NULL, DI_NORMAL);
        SetBkMode(dc, TRANSPARENT);
        SetTextColor(dc, RGB(255, 255, 255));
        SelectObject(dc, g_big);
        RECT t = {0, S(172), r.right, S(216)};
        DrawTextW(dc, L"JVoice", -1, &t, DT_CENTER | DT_SINGLELINE | DT_VCENTER);
        SetTextColor(dc, RGB(0x9a, 0xa3, 0xb8));
        SelectObject(dc, g_small);
        t.top = S(218);
        t.bottom = S(244);
        DrawTextW(dc, L"Đang mở…", -1, &t, DT_CENTER | DT_SINGLELINE | DT_VCENTER);
        EndPaint(h, &ps);
        return 0;
    }
    }
    return DefWindowProcW(h, m, w, l);
}

/* Trả về FALSE nếu chờ mãi không thấy cửa sổ JVoice. */
static BOOL splash(HINSTANCE inst) {
    HDC dc = GetDC(NULL);
    g_dpi = GetDeviceCaps(dc, LOGPIXELSY);
    ReleaseDC(NULL, dc);
    g_icon = LoadImageW(inst, MAKEINTRESOURCEW(1), IMAGE_ICON, 256, 256, 0);
    g_big = CreateFontW(-S(28), 0, 0, 0, FW_BOLD, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    g_small = CreateFontW(-S(14), 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    WNDCLASSW wc = {.lpfnWndProc = splash_proc, .hInstance = inst, .lpszClassName = L"JVoiceSplash",
                    .hIcon = LoadIconW(inst, MAKEINTRESOURCEW(1)), .hCursor = LoadCursorW(NULL, (LPCWSTR)IDC_APPSTARTING)};
    RegisterClassW(&wc);
    int w = S(320), h = S(270);
    HWND win = CreateWindowExW(WS_EX_TOOLWINDOW, wc.lpszClassName, L"JVoice", WS_POPUP,
                               (GetSystemMetrics(SM_CXSCREEN) - w) / 2, (GetSystemMetrics(SM_CYSCREEN) - h) / 2, w, h,
                               NULL, NULL, inst, NULL);
    SetWindowRgn(win, CreateRoundRectRgn(0, 0, w + 1, h + 1, S(28), S(28)), FALSE);
    ShowWindow(win, SW_SHOWNORMAL);
    UpdateWindow(win);
    MSG msg;
    while (GetMessageW(&msg, NULL, 0, 0) > 0) DispatchMessageW(&msg);
    HWND app = find_window(FALSE);
    if (app) SetForegroundWindow(app);
    DestroyWindow(win);
    return msg.wParam == 0;
}

int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prev, PWSTR args, int show) {
    wchar_t exe[PATH_MAX_W], dir[PATH_MAX_W], cmd[PATH_MAX_W * 2 + 64];
    (void)prev; (void)args; (void)show;
    HWND open = find_window(TRUE);
    if (open) { /* đang mở sẵn: đưa cửa sổ lên trước */
        if (IsIconic(open)) ShowWindow(open, SW_RESTORE);
        SetForegroundWindow(open);
        return 0;
    }
    CreateMutexW(NULL, FALSE, L"JVoiceLauncher"); /* bấm đúp nhiều lần chỉ mở một lần */
    if (GetLastError() == ERROR_ALREADY_EXISTS) return 0;

    DWORD n = GetModuleFileNameW(NULL, exe, PATH_MAX_W);
    if (!n || n >= PATH_MAX_W) return 1;
    if (!find_app(exe, dir)) {
        MessageBoxW(NULL, L"Không tìm thấy thư mục JVoice.\n\nHãy để JVoice.exe trong thư mục có các file JVoice "
                          L"(ví dụ Documents\\VoiceTool), rồi mở lại.", L"JVoice", MB_ICONWARNING);
        return 1;
    }
    if (!is_file(dir, L".venv\\Scripts\\pythonw.exe")) {
        if (MessageBoxW(NULL, L"JVoice cần cài thư viện cho lần đầu (cần mạng, mất vài phút).\n\nCài ngay bây giờ?",
                        L"JVoice", MB_YESNO | MB_ICONQUESTION) != IDYES) return 0;
        DWORD code = 1;
        wcscpy(cmd, L"cmd.exe /c CAI_DAT.bat");
        if (!run(cmd, dir, CREATE_NEW_CONSOLE, TRUE, &code) || code || !is_file(dir, L".venv\\Scripts\\pythonw.exe")) {
            MessageBoxW(NULL, L"Cài đặt chưa xong. Hãy mở lại JVoice.exe để thử lại.", L"JVoice", MB_ICONWARNING);
            return 1;
        }
    }
    CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    remember_install(exe, dir);

    _snwprintf(cmd, sizeof(cmd) / sizeof(*cmd), L"\"%ls\\.venv\\Scripts\\pythonw.exe\" \"%ls\\khoi_dong.pyw\"", dir, dir);
    if (!run(cmd, dir, 0, FALSE, NULL)) {
        MessageBoxW(NULL, L"Không chạy được Python của JVoice. Hãy chạy lại CAI_DAT.bat.", L"JVoice", MB_ICONERROR);
        return 1;
    }
    if (!splash(inst)) {
        MessageBoxW(NULL, L"JVoice mở lâu hơn bình thường. Nếu không thấy cửa sổ JVoice, hãy xem file log tại\n"
                          L"%APPDATA%\\MyVoiceTool\\log.txt", L"JVoice", MB_ICONWARNING);
        return 1;
    }
    return 0;
}
