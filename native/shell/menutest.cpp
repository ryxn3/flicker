// menutest.exe - loads FlickerShell.dll directly (no Explorer, no registration) and prints
// the menus (Flicker's, then Shutter's) it would show for the given files. Used by tests
// and for debugging.
//
//   menutest.exe path\to\FlickerShell.dll file1 [file2 ...]          print visible menu
//   menutest.exe path\to\FlickerShell.dll --invoke "Label" file...   run a menu item

#include <windows.h>
#include <shobjidl_core.h>
#include <shlobj_core.h>
#include <wrl/client.h>

#include <cstdio>
#include <string>
#include <vector>

using Microsoft::WRL::ComPtr;

static const CLSID kClsids[] = {
    {0x7150BDDD, 0xEACB, 0x40E5, {0x8C, 0x45, 0x00, 0x21, 0x46, 0xB6, 0xD5, 0x9E}},  // Flicker
    {0xA4F35878, 0xA6EE, 0x416C, {0x97, 0x82, 0x4C, 0x53, 0x0E, 0x41, 0x4C, 0x3D}},  // Shutter
};

static std::wstring g_invoke;
static int g_invoked = 0;

static void Walk(IExplorerCommand* cmd, IShellItemArray* sel, int depth) {
    EXPCMDSTATE state{};
    cmd->GetState(sel, TRUE, &state);
    if (state & ECS_HIDDEN) return;
    LPWSTR title = nullptr;
    cmd->GetTitle(sel, &title);
    EXPCMDFLAGS flags{};
    cmd->GetFlags(&flags);
    std::wstring t = title ? title : L"";
    CoTaskMemFree(title);
    if (g_invoke.empty()) {
        wprintf(L"%*s%s%s%s\n", depth * 2, L"", (flags & ECF_SEPARATORBEFORE) ? L"--- " : L"",
                t.c_str(), (flags & ECF_HASSUBCOMMANDS) ? L" >" : L"");
    } else if (t == g_invoke && !(flags & ECF_HASSUBCOMMANDS)) {
        HRESULT hr = cmd->Invoke(sel, nullptr);
        wprintf(L"invoked %s: 0x%08lx\n", t.c_str(), static_cast<unsigned long>(hr));
        ++g_invoked;
    }
    if (flags & ECF_HASSUBCOMMANDS) {
        ComPtr<IEnumExplorerCommand> e;
        if (SUCCEEDED(cmd->EnumSubCommands(&e))) {
            ComPtr<IExplorerCommand> child;
            ULONG got = 0;
            while (e->Next(1, &child, &got) == S_OK && got == 1) {
                Walk(child.Get(), sel, depth + 1);
                child.Reset();
            }
        }
    }
}

// Print the "Flicker" part of Explorer's classic (registry-driven) context menu.
static void PrintMenu(HMENU menu, IContextMenu3* cm3, int depth, bool inFlicker) {
    int n = GetMenuItemCount(menu);
    for (int i = 0; i < n; ++i) {
        wchar_t text[256] = L"";
        MENUITEMINFOW mii{sizeof(mii)};
        mii.fMask = MIIM_STRING | MIIM_SUBMENU | MIIM_FTYPE;
        mii.dwTypeData = text;
        mii.cch = 255;
        if (!GetMenuItemInfoW(menu, i, TRUE, &mii)) continue;
        bool flicker = inFlicker || wcscmp(text, L"Flicker") == 0 ||
                       wcscmp(text, L"Shutter") == 0;
        if (mii.hSubMenu && cm3) {  // cascades are filled in when the submenu "opens"
            LRESULT r;
            cm3->HandleMenuMsg2(WM_INITMENUPOPUP, reinterpret_cast<WPARAM>(mii.hSubMenu),
                                MAKELPARAM(i, FALSE), &r);
        }
        if (flicker && !(mii.fType & MFT_SEPARATOR))
            wprintf(L"%*s%s%s\n", depth * 2, L"", text, mii.hSubMenu ? L" >" : L"");
        if (mii.hSubMenu && flicker) PrintMenu(mii.hSubMenu, cm3, depth + 1, true);
    }
}

static int Classic(const wchar_t* file) {
    wchar_t full[MAX_PATH];
    GetFullPathNameW(file, MAX_PATH, full, nullptr);
    ComPtr<IShellItem> item;
    ComPtr<IContextMenu> cm;
    if (FAILED(SHCreateItemFromParsingName(full, nullptr, IID_PPV_ARGS(&item))) ||
        FAILED(item->BindToHandler(nullptr, BHID_SFUIObject, IID_PPV_ARGS(&cm)))) {
        fwprintf(stderr, L"cannot get context menu\n");
        return 1;
    }
    HMENU menu = CreatePopupMenu();
    cm->QueryContextMenu(menu, 0, 1, 0x7FFF, CMF_NORMAL);
    ComPtr<IContextMenu3> cm3;
    cm.As(&cm3);
    PrintMenu(menu, cm3.Get(), 0, false);
    DestroyMenu(menu);
    return 0;
}

int wmain(int argc, wchar_t** argv) {
    if (argc == 3 && std::wstring(argv[1]) == L"--classic") {
        CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
        return Classic(argv[2]);
    }
    if (argc < 3) {
        fwprintf(stderr, L"usage: menutest DLL [--invoke LABEL] FILES...\n");
        return 2;
    }
    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    int first = 2;
    if (argc > 4 && std::wstring(argv[2]) == L"--invoke") {
        g_invoke = argv[3];
        first = 4;
    }
    // "--com" instead of a DLL path: create the classes through COM, i.e. the registered
    // Windows 11 menu package's out-of-process surrogate, the way Explorer does.
    bool viaCom = std::wstring(argv[1]) == L"--com";
    std::vector<ComPtr<IExplorerCommand>> roots;
    if (viaCom) {
        for (auto& clsid : kClsids) {
            ComPtr<IExplorerCommand> root;
            HRESULT hr = CoCreateInstance(clsid, nullptr, CLSCTX_LOCAL_SERVER, IID_PPV_ARGS(&root));
            if (FAILED(hr)) {
                fwprintf(stderr, L"cannot create command through COM: 0x%08lx\n",
                         static_cast<unsigned long>(hr));
                return 1;
            }
            roots.push_back(root);
        }
    } else {
        HMODULE dll = LoadLibraryW(argv[1]);
        if (!dll) { fwprintf(stderr, L"cannot load %s\n", argv[1]); return 1; }
        auto getClass = reinterpret_cast<HRESULT(STDAPICALLTYPE*)(REFCLSID, REFIID, void**)>(
            GetProcAddress(dll, "DllGetClassObject"));
        for (auto& clsid : kClsids) {      // Flicker's menu, then Shutter's
            ComPtr<IClassFactory> factory;
            ComPtr<IExplorerCommand> root;
            if (!getClass || FAILED(getClass(clsid, IID_PPV_ARGS(&factory))) ||
                FAILED(factory->CreateInstance(nullptr, IID_PPV_ARGS(&root)))) {
                fwprintf(stderr, L"cannot create command\n");
                return 1;
            }
            roots.push_back(root);
        }
    }
    std::vector<PCIDLIST_ABSOLUTE> pidls;
    for (int i = first; i < argc; ++i) {
        wchar_t full[MAX_PATH];
        GetFullPathNameW(argv[i], MAX_PATH, full, nullptr);
        PIDLIST_ABSOLUTE p = nullptr;
        if (SUCCEEDED(SHParseDisplayName(full, nullptr, &p, 0, nullptr))) pidls.push_back(p);
    }
    IShellItemArray* raw = nullptr;
    if (pidls.empty() ||
        FAILED(SHCreateShellItemArrayFromIDLists(static_cast<UINT>(pidls.size()), pidls.data(),
                                                 &raw))) {
        fwprintf(stderr, L"cannot build selection\n");
        return 1;
    }
    ComPtr<IShellItemArray> sel;
    sel.Attach(raw);
    for (auto& root : roots) Walk(root.Get(), sel.Get(), 0);
    for (auto p : pidls) CoTaskMemFree(const_cast<PIDLIST_ABSOLUTE>(p));
    return g_invoke.empty() || g_invoked ? 0 : 3;
}
