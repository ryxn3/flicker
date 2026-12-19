// FlickerShell.dll - Windows 11 modern context menu for Explorer: the "Flicker" submenu
// (videos, audio) and the "Shutter" submenu (photos, shuttermenu.txt), one class each.
//
// How it works:
//  * Explorer only shows IExplorerCommand handlers in the new Windows 11 menu if they are
//    declared by a *packaged* app. Flicker is a normal desktop app, so it registers a tiny
//    "sparse" MSIX package (see packaging/sparse) that gives it package identity and points
//    Explorer at this DLL via a windows.fileExplorerContextMenus extension.
//  * The menu itself is not hard-coded: Flicker writes %APPDATA%\Flicker\shellmenu.txt and
//    this DLL re-reads it whenever it changes, so presets and plugins can add items.
//  * Clicking an item launches flicker-tools.exe once with *all* selected files
//    (long selections go through a temporary list file).
//
// This code runs inside explorer.exe, so it must never crash or block: no exceptions
// escape, no network or slow I/O, and every failure just hides the menu.

#include <windows.h>
#include <shlobj_core.h>
#include <shobjidl_core.h>
#include <shlwapi.h>
#include <wrl/client.h>
#include <wrl/implements.h>
#include <wrl/module.h>

#include <memory>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

using Microsoft::WRL::ClassicCom;
using Microsoft::WRL::ComPtr;
using Microsoft::WRL::Make;
using Microsoft::WRL::RuntimeClass;
using Microsoft::WRL::RuntimeClassFlags;

namespace {

struct Node {
    std::wstring label, args, kinds;  // kinds: subset of "vai" (video/audio/image)
    bool separator = false;
    // Explorer's Windows 11 menu tells items apart by this name: each needs its own, or a
    // click runs the wrong item and nested submenus come up empty.
    GUID id{};
    std::vector<std::shared_ptr<Node>> children;
};

struct Menu {
    std::wstring exe, icon;
    std::unordered_map<std::wstring, wchar_t> extKind;  // ".mp4" -> 'v'
    std::shared_ptr<Node> root;
};

std::wstring MenuFilePath(const wchar_t* fileName) {
    PWSTR appdata = nullptr;
    std::wstring path;
    if (SUCCEEDED(SHGetKnownFolderPath(FOLDERID_RoamingAppData, 0, nullptr, &appdata))) {
        path = std::wstring(appdata) + L"\\Flicker\\" + fileName;
    }
    CoTaskMemFree(appdata);
    return path;
}

// Diagnostics: only when %APPDATA%\Flicker\shelldebug.flag exists, append one line per
// Explorer call to %APPDATA%\Flicker\shelldebug.log.
void Log(const std::wstring& line) {
    std::wstring flag = MenuFilePath(L"shelldebug.flag");
    if (flag.empty() || GetFileAttributesW(flag.c_str()) == INVALID_FILE_ATTRIBUTES) return;
    std::wstring path = MenuFilePath(L"shelldebug.log");
    HANDLE h = CreateFileW(path.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return;
    std::wstring text = std::to_wstring(GetCurrentProcessId()) + L" " + line + L"\r\n";
    int n = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
                                nullptr, 0, nullptr, nullptr);
    std::string utf8(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), utf8.data(), n,
                        nullptr, nullptr);
    DWORD written = 0;
    WriteFile(h, utf8.data(), static_cast<DWORD>(utf8.size()), &written, nullptr);
    CloseHandle(h);
}

std::vector<std::wstring> Split(const std::wstring& s, wchar_t sep) {
    std::vector<std::wstring> out;
    size_t start = 0;
    for (;;) {
        size_t pos = s.find(sep, start);
        out.push_back(s.substr(start, pos - start));
        if (pos == std::wstring::npos) return out;
        start = pos + 1;
    }
}

std::wstring Lower(std::wstring s) {
    CharLowerBuffW(s.data(), static_cast<DWORD>(s.size()));
    return s;
}

// Stable GUID from a string (two FNV-1a 64-bit hashes), so the same item keeps its id.
GUID HashGuid(const std::wstring& s) {
    unsigned long long a = 0xcbf29ce484222325ULL, b = 0x84222325cbf29ce4ULL;
    for (wchar_t c : s) {
        a = (a ^ static_cast<unsigned long long>(c)) * 0x100000001b3ULL;
        b = (b ^ static_cast<unsigned long long>(c) ^ 0x5bd1e995ULL) * 0x100000001b3ULL;
    }
    GUID g;
    g.Data1 = static_cast<unsigned long>(a >> 32);
    g.Data2 = static_cast<unsigned short>(a >> 16);
    g.Data3 = static_cast<unsigned short>((a & 0x0FFF) | 0x4000);       // version 4 layout
    for (int i = 0; i < 8; ++i) g.Data4[i] = static_cast<unsigned char>(b >> (56 - 8 * i));
    g.Data4[0] = static_cast<unsigned char>((g.Data4[0] & 0x3F) | 0x80);  // variant bits
    return g;
}

std::shared_ptr<Menu> Parse(const std::string& utf8) {
    int n = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), nullptr, 0);
    std::wstring text(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), text.data(), n);

    auto menu = std::make_shared<Menu>();
    std::vector<std::shared_ptr<Node>> stack;  // stack[depth] = last node at that depth
    for (auto& rawLine : Split(text, L'\n')) {
        std::wstring line = rawLine;
        if (!line.empty() && line.back() == L'\r') line.pop_back();
        auto f = Split(line, L'\t');
        if (f.size() >= 2 && f[0] == L"exe") {
            menu->exe = f[1];
        } else if (f.size() >= 2 && f[0] == L"icon") {
            menu->icon = f[1];
        } else if (f.size() >= 3 && f[0] == L"ext" && !f[1].empty()) {
            for (auto& e : Split(f[2], L' '))
                if (!e.empty()) menu->extKind[Lower(e)] = f[1][0];
        } else if (f.size() >= 6 && f[0] == L"item") {
            size_t depth = static_cast<size_t>(_wtoi(f[1].c_str()));
            auto node = std::make_shared<Node>();
            node->kinds = f[2];
            node->separator = (f[3] == L"s");
            node->label = f[4];
            node->args = f[5];
            if (depth == 0) {
                menu->root = node;
                stack.assign(1, node);
            } else if (depth <= stack.size()) {
                stack.resize(depth);
                stack.back()->children.push_back(node);
                stack.push_back(node);
            } else {
                continue;
            }
            // Path of labels from the root plus the position among siblings: unique and
            // stable while the menu file stays the same.
            std::wstring key = menu->exe;
            for (auto& s : stack) key += L"\x1f" + s->label;
            if (stack.size() > 1)
                key += L"\x1e" + std::to_wstring(stack[stack.size() - 2]->children.size());
            node->id = HashGuid(key);
        }
    }
    return (menu->root && !menu->exe.empty()) ? menu : nullptr;
}

// Cached menu per file, re-read only when the file's timestamp changes.
struct MenuCache {
    const wchar_t* fileName;
    std::mutex lock;
    std::shared_ptr<Menu> menu;
    FILETIME stamp{};
};
MenuCache g_flicker{L"shellmenu.txt"};    // videos and audio
MenuCache g_shutter{L"shuttermenu.txt"};  // photos (written by Shutter)

std::shared_ptr<Menu> LoadMenu(MenuCache& cache) {
    std::wstring path = MenuFilePath(cache.fileName);
    WIN32_FILE_ATTRIBUTE_DATA attr{};
    if (path.empty() || !GetFileAttributesExW(path.c_str(), GetFileExInfoStandard, &attr))
        return nullptr;
    std::lock_guard<std::mutex> guard(cache.lock);
    auto& g_menu = cache.menu;
    auto& g_stamp = cache.stamp;
    if (g_menu && CompareFileTime(&g_stamp, &attr.ftLastWriteTime) == 0) return g_menu;

    HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,
                           nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return g_menu;
    std::string data;
    LARGE_INTEGER size{};
    if (GetFileSizeEx(h, &size) && size.QuadPart > 0 && size.QuadPart < (1 << 20)) {
        data.resize(static_cast<size_t>(size.QuadPart));
        DWORD read = 0;
        if (!ReadFile(h, data.data(), static_cast<DWORD>(data.size()), &read, nullptr))
            data.clear();
        data.resize(read);
    }
    CloseHandle(h);
    if (auto parsed = Parse(data)) {
        g_menu = parsed;
        g_stamp = attr.ftLastWriteTime;
    }
    return g_menu;
}

// File-system paths of the selection.
std::vector<std::wstring> Paths(IShellItemArray* items) {
    std::vector<std::wstring> out;
    DWORD count = 0;
    if (!items || FAILED(items->GetCount(&count))) return out;
    for (DWORD i = 0; i < count; ++i) {
        ComPtr<IShellItem> item;
        PWSTR p = nullptr;
        if (SUCCEEDED(items->GetItemAt(i, &item)) &&
            SUCCEEDED(item->GetDisplayName(SIGDN_FILESYSPATH, &p))) {
            out.emplace_back(p);
            CoTaskMemFree(p);
        }
    }
    return out;
}

// Kind letters of the selection ('?' for anything that isn't a known media file).
std::wstring SelectionKinds(const Menu& menu, IShellItemArray* items) {
    std::wstring kinds;
    auto paths = Paths(items);
    if (paths.empty()) return L"?";
    for (auto& p : paths) {
        const wchar_t* ext = PathFindExtensionW(p.c_str());
        auto it = menu.extKind.find(Lower(ext ? ext : L""));
        wchar_t k = (it == menu.extKind.end() || PathIsDirectoryW(p.c_str())) ? L'?' : it->second;
        if (kinds.find(k) == std::wstring::npos) kinds.push_back(k);
    }
    return kinds;
}

bool Visible(const Node& node, const std::wstring& selection) {
    for (wchar_t k : selection)
        if (node.kinds.find(k) == std::wstring::npos) return false;
    if (node.children.empty()) return true;
    for (auto& c : node.children)
        if (Visible(*c, selection)) return true;
    return false;  // a submenu with nothing applicable is hidden
}

std::wstring Quote(const std::wstring& s) { return L"\"" + s + L"\""; }

HRESULT Launch(const Menu& menu, const Node& node, IShellItemArray* items) {
    auto paths = Paths(items);
    if (paths.empty()) return S_OK;
    std::wstring cmd = menu.exe + L" " + node.args;
    std::wstring files;
    for (auto& p : paths) files += L" " + Quote(p);
    if (cmd.size() + files.size() > 30000) {
        // Too long for a command line: pass the selection through a temp file instead.
        wchar_t dir[MAX_PATH], name[MAX_PATH];
        if (!GetTempPathW(MAX_PATH, dir) || !GetTempFileNameW(dir, L"flk", 0, name))
            return E_FAIL;
        std::wstring body;
        for (auto& p : paths) body += p + L"\n";
        int n = WideCharToMultiByte(CP_UTF8, 0, body.data(), static_cast<int>(body.size()),
                                    nullptr, 0, nullptr, nullptr);
        std::string utf8(n, '\0');
        WideCharToMultiByte(CP_UTF8, 0, body.data(), static_cast<int>(body.size()),
                            utf8.data(), n, nullptr, nullptr);
        HANDLE h = CreateFileW(name, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                               FILE_ATTRIBUTE_TEMPORARY, nullptr);
        if (h == INVALID_HANDLE_VALUE) return E_FAIL;
        DWORD written = 0;
        WriteFile(h, utf8.data(), static_cast<DWORD>(utf8.size()), &written, nullptr);
        CloseHandle(h);
        files = L" " + Quote(std::wstring(L"@") + name);
    }
    cmd += files;
    STARTUPINFOW si{sizeof(si)};
    PROCESS_INFORMATION pi{};
    Log(L"launch " + cmd);
    if (!CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE,
                        CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT, nullptr, nullptr, &si, &pi)) {
        DWORD err = GetLastError();
        Log(L"launch failed " + std::to_wstring(err));
        return HRESULT_FROM_WIN32(err);
    }
    Log(L"launched pid " + std::to_wstring(pi.dwProcessId));
    AllowSetForegroundWindow(pi.dwProcessId);  // let the helper's dialog come to the front
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return S_OK;
}

HRESULT Dup(const std::wstring& s, LPWSTR* out) { return SHStrDupW(s.c_str(), out); }

}  // namespace

class Command : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IExplorerCommand> {
public:
    // Not RuntimeClassInitialize: WRL's class factory would then require it for the root.
    void Init(std::shared_ptr<Menu> menu, std::shared_ptr<Node> node) {
        menu_ = std::move(menu);
        node_ = std::move(node);
    }

    IFACEMETHODIMP GetTitle(IShellItemArray*, LPWSTR* name) override {
        *name = nullptr;
        return node_ ? Dup(node_->label, name) : E_FAIL;
    }
    IFACEMETHODIMP GetIcon(IShellItemArray*, LPWSTR* icon) override {
        *icon = nullptr;
        if (menu_ && node_ == menu_->root && !menu_->icon.empty()) return Dup(menu_->icon, icon);
        return E_NOTIMPL;
    }
    IFACEMETHODIMP GetToolTip(IShellItemArray*, LPWSTR* tip) override {
        *tip = nullptr;
        return E_NOTIMPL;
    }
    IFACEMETHODIMP GetCanonicalName(GUID* guid) override {
        *guid = node_ ? node_->id : GUID_NULL;
        return node_ ? S_OK : E_NOTIMPL;
    }
    IFACEMETHODIMP GetState(IShellItemArray* items, BOOL, EXPCMDSTATE* state) override {
        *state = ECS_HIDDEN;
        std::wstring kinds = menu_ ? SelectionKinds(*menu_, items) : L"-";
        if (menu_ && node_ && Visible(*node_, kinds)) *state = ECS_ENABLED;
        Log(L"state " + (node_ ? node_->label : L"?") + L" items=" + (items ? L"yes" : L"null") +
            L" kinds=" + kinds + L" -> " + (*state == ECS_ENABLED ? L"shown" : L"hidden"));
        return S_OK;
    }
    IFACEMETHODIMP Invoke(IShellItemArray* items, IBindCtx*) override {
        Log(L"invoke " + (node_ ? node_->label : L"?") + L" items=" + (items ? L"yes" : L"null") +
            L" paths=" + std::to_wstring(Paths(items).size()));
        if (!menu_ || !node_ || !node_->children.empty()) return S_OK;
        return Launch(*menu_, *node_, items);
    }
    IFACEMETHODIMP GetFlags(EXPCMDFLAGS* flags) override {
        *flags = ECF_DEFAULT;
        if (node_ && !node_->children.empty()) *flags |= ECF_HASSUBCOMMANDS;
        if (node_ && node_->separator) *flags |= ECF_SEPARATORBEFORE;
        return S_OK;
    }
    IFACEMETHODIMP EnumSubCommands(IEnumExplorerCommand** out) override;

protected:
    std::shared_ptr<Menu> menu_;
    std::shared_ptr<Node> node_;
};

class EnumCommands : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IEnumExplorerCommand> {
public:
    HRESULT RuntimeClassInitialize(const std::shared_ptr<Menu>& menu, const Node& parent) {
        for (auto& child : parent.children) {
            ComPtr<Command> cmd = Make<Command>();
            if (!cmd) return E_OUTOFMEMORY;
            cmd->Init(menu, child);
            items_.push_back(cmd);
        }
        return S_OK;
    }
    IFACEMETHODIMP Next(ULONG count, IExplorerCommand** out, ULONG* fetched) override {
        ULONG n = 0;
        while (n < count && pos_ < items_.size()) {
            items_[pos_++].CopyTo(&out[n]);
            ++n;
        }
        if (fetched) *fetched = n;
        return n == count ? S_OK : S_FALSE;
    }
    IFACEMETHODIMP Skip(ULONG count) override {
        pos_ = (std::min)(pos_ + count, items_.size());
        return pos_ < items_.size() ? S_OK : S_FALSE;
    }
    IFACEMETHODIMP Reset() override {
        pos_ = 0;
        return S_OK;
    }
    IFACEMETHODIMP Clone(IEnumExplorerCommand** out) override {
        *out = nullptr;
        return E_NOTIMPL;
    }

private:
    std::vector<ComPtr<IExplorerCommand>> items_;
    size_t pos_ = 0;
};

IFACEMETHODIMP Command::EnumSubCommands(IEnumExplorerCommand** out) {
    *out = nullptr;
    Log(L"enum " + (node_ ? node_->label : L"?"));
    if (!menu_ || !node_ || node_->children.empty()) return E_NOTIMPL;
    ComPtr<EnumCommands> e;
    HRESULT hr = Microsoft::WRL::MakeAndInitialize<EnumCommands>(&e, menu_, *node_);
    return SUCCEEDED(hr) ? e.CopyTo(out) : hr;
}

// The classes Explorer creates (CLSIDs are referenced by the sparse package manifest).
class __declspec(uuid("7150BDDD-EACB-40E5-8C45-002146B6D59E")) FlickerRootCommand final
    : public Command {
public:
    FlickerRootCommand() {
        menu_ = LoadMenu(g_flicker);
        if (menu_) node_ = menu_->root;
    }
};

class __declspec(uuid("A4F35878-A6EE-416C-9782-4C530E414C3D")) ShutterRootCommand final
    : public Command {
public:
    ShutterRootCommand() {
        menu_ = LoadMenu(g_shutter);
        if (menu_) node_ = menu_->root;
    }
};

CoCreatableClass(FlickerRootCommand)
CoCreatableClass(ShutterRootCommand)

STDAPI DllGetClassObject(REFCLSID clsid, REFIID iid, void** out) {
    return Microsoft::WRL::Module<Microsoft::WRL::InProc>::GetModule().GetClassObject(clsid, iid, out);
}

STDAPI DllCanUnloadNow() {
    return Microsoft::WRL::Module<Microsoft::WRL::InProc>::GetModule().GetObjectCount() == 0
               ? S_OK : S_FALSE;
}

BOOL APIENTRY DllMain(HMODULE module, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) DisableThreadLibraryCalls(module);
    return TRUE;
}
