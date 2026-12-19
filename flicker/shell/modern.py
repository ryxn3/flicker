"""Windows 11 modern context menu: builds the "sparse" MSIX package for FlickerShell.dll.

Why a package? Windows 11's new menu only shows IExplorerCommand handlers declared by
an app with *package identity*. A sparse package is a tiny signed MSIX that contains only
a manifest; with ``-ExternalLocation`` it points at Flicker's normal install folder, so
the app itself is not repackaged or sandboxed.

Installing it requires the package to be signed by a certificate the machine trusts
(the release installer uses Flicker's code-signing certificate; for development see
scripts/register_modern_menu.ps1). Removing it needs no admin rights.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from xml.sax.saxutils import quoteattr

from flicker import __version__
from flicker.paths import app_root
from flicker.shell.menu import KIND_EXTS, helper_command
from flicker.tools.formats import IMAGE_EXTS

PACKAGE_NAME = "Flicker.ShellExtension"
PUBLISHER = "CN=Flicker Dev"
CLSID = "7150BDDD-EACB-40E5-8C45-002146B6D59E"          # must match FlickerShell.cpp
SHUTTER_CLSID = "A4F35878-A6EE-416C-9782-4C530E414C3D"  # Shutter's photo menu, same DLL


def _rel(path: Path, root: Path) -> str:
    return os.path.relpath(path, root)


def locate_dll(root: Path) -> Path:
    for p in (root / "FlickerShell.dll", root / "build" / "shell" / "FlickerShell.dll"):
        if p.is_file():
            return p
    raise FileNotFoundError("FlickerShell.dll not found; run native\\shell\\build.cmd first.")


def manifest(root: Path, exe: Path | None = None, dll: Path | None = None) -> str:
    """Manifest for a package whose external location is ``root``. ``exe``/``dll``
    default to this checkout's helper and built DLL (release builds pass their own)."""
    exe = exe or Path(helper_command()[0])
    dll = dll or locate_dll(root)
    version = ".".join((__version__.split(".") + ["0"] * 4)[:4])
    # Videos/audio get the "Flicker" entry, photos the "Shutter" entry.
    verbs = {e: ("Flicker", CLSID) for es in KIND_EXTS.values() for e in es}
    verbs.update({e: ("Shutter", SHUTTER_CLSID) for e in IMAGE_EXTS})
    item_types = "\n".join(
        f'            <desktop5:ItemType Type="{ext}">'
        f'<desktop5:Verb Id="{verb}" Clsid="{clsid}"/></desktop5:ItemType>'
        for ext, (verb, clsid) in sorted(verbs.items()))
    return f"""<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:uap10="http://schemas.microsoft.com/appx/manifest/uap/windows10/10"
         xmlns:desktop4="http://schemas.microsoft.com/appx/manifest/desktop/windows10/4"
         xmlns:desktop5="http://schemas.microsoft.com/appx/manifest/desktop/windows10/5"
         xmlns:com="http://schemas.microsoft.com/appx/manifest/com/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap uap10 desktop4 desktop5 com rescap">
  <Identity Name="{PACKAGE_NAME}" Publisher="{PUBLISHER}" Version="{version}"
            ProcessorArchitecture="x64"/>
  <Properties>
    <DisplayName>Flicker</DisplayName>
    <PublisherDisplayName>Flicker</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
    <uap10:AllowExternalContent>true</uap10:AllowExternalContent>
  </Properties>
  <Resources><Resource Language="en-us"/></Resources>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.19041.0"
                        MaxVersionTested="10.0.26100.0"/>
  </Dependencies>
  <Capabilities>
    <rescap:Capability Name="runFullTrust"/>
    <rescap:Capability Name="unvirtualizedResources"/>
  </Capabilities>
  <Applications>
    <Application Id="FlickerTools" Executable={quoteattr(_rel(exe, root))}
                 uap10:TrustLevel="mediumIL" uap10:RuntimeBehavior="win32App">
      <uap:VisualElements AppListEntry="none" DisplayName="Flicker and Shutter"
                          Description="Flicker and Shutter right-click tools" BackgroundColor="transparent"
                          Square150x150Logo="Assets\\Logo150.png"
                          Square44x44Logo="Assets\\Logo44.png"/>
      <Extensions>
        <desktop4:Extension Category="windows.fileExplorerContextMenus">
          <desktop4:FileExplorerContextMenus>
{item_types}
          </desktop4:FileExplorerContextMenus>
        </desktop4:Extension>
        <com:Extension Category="windows.comServer">
          <com:ComServer>
            <com:SurrogateServer DisplayName="Flicker context menu">
              <com:Class Id="{CLSID}" Path={quoteattr(_rel(dll, root))} ThreadingModel="STA"/>
              <com:Class Id="{SHUTTER_CLSID}" Path={quoteattr(_rel(dll, root))} ThreadingModel="STA"/>
            </com:SurrogateServer>
          </com:ComServer>
        </com:Extension>
      </Extensions>
    </Application>
  </Applications>
</Package>
"""


def _assets(folder: Path) -> None:
    """Package logos (never shown, since AppListEntry is none, but required)."""
    from PIL import Image, ImageDraw
    folder.mkdir(parents=True, exist_ok=True)
    logo = app_root() / "assets" / "logo" / "flicker-512.png"
    for name, size in (("StoreLogo.png", 50), ("Logo150.png", 150), ("Logo44.png", 44)):
        if logo.is_file():
            img = Image.open(logo).resize((size, size), Image.Resampling.LANCZOS)
        else:  # placeholder until the real logo lands
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            s = size
            ImageDraw.Draw(img).polygon([(s * .25, s * .15), (s * .85, s * .5), (s * .25, s * .85)],
                                        fill=(245, 166, 35, 255))
        img.save(folder / name)


def _sdk_tool(name: str) -> str:
    kits = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / \
        "Windows Kits" / "10" / "bin"
    found = sorted(kits.glob(f"10.*/x64/{name}"))
    if not found:
        raise FileNotFoundError(f"{name} not found; install the Windows SDK.")
    return str(found[-1])


def build_package(out_dir: Path | None = None, root: Path | None = None,
                  exe: Path | None = None, dll: Path | None = None) -> Path:
    """Write the manifest + assets and pack an (unsigned) MSIX. Returns its path.
    ``root`` is the folder the package will point at (default: this checkout)."""
    root = root or app_root()
    out_dir = out_dir or app_root() / "build" / "sparse"
    layout = out_dir / "layout"
    layout.mkdir(parents=True, exist_ok=True)
    (layout / "AppxManifest.xml").write_text(manifest(root, exe, dll), "utf-8")
    _assets(layout / "Assets")
    msix = out_dir / "Flicker-ContextMenu.msix"
    subprocess.run([_sdk_tool("makeappx.exe"), "pack", "/o", "/nv", "/d", str(layout),
                    "/p", str(msix)], check=True, stdin=subprocess.DEVNULL, capture_output=True)
    return msix


def is_registered() -> bool:
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-AppxPackage -Name {PACKAGE_NAME}) -ne $null"],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    return r.stdout.strip() == "True"


def unregister() -> None:
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Get-AppxPackage -Name {PACKAGE_NAME} | Remove-AppxPackage"],
                   stdin=subprocess.DEVNULL, capture_output=True)


def write_menu_files() -> None:
    """Both menus the DLL reads: Flicker's (videos/audio) and Shutter's (photos)."""
    from flicker.shell.menu import write_menu_file
    write_menu_file()
    try:
        from shutter.menu import write_menu_file as write_shutter_menu
        write_shutter_menu()
    except ImportError:      # a build without Shutter: Flicker's menu still works
        pass


def register() -> tuple[bool, str]:
    """Put Flicker and Shutter on the first page of Windows 11's right-click menu.

    Installed builds re-register the signed package that ships next to Flicker.exe.
    A development checkout runs scripts/register_modern_menu.ps1, which builds and signs
    the package with a local certificate (Windows asks for admin approval once, to trust
    that certificate). Returns (ok, message)."""
    write_menu_files()
    root = app_root()
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    shipped = root / "Flicker-ContextMenu.msix"
    if shipped.is_file():
        cmd = (f"Get-AppxPackage -Name {PACKAGE_NAME} | Remove-AppxPackage; "
               f"Add-AppxPackage -Path '{shipped}' -ExternalLocation '{root}'")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
                           stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, creationflags=flags)
    else:
        script = root / "scripts" / "register_modern_menu.ps1"
        if not script.is_file():
            return False, "The Windows 11 menu package isn't part of this build."
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(script)], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, creationflags=flags)
    if r.returncode == 0 and is_registered():
        return True, "Added. Right-click a video or a photo: Flicker / Shutter is on the first page."
    detail = (r.stderr or r.stdout).strip().splitlines()
    return False, "Couldn't add the Windows 11 menu." + (f"\n\n{detail[-1]}" if detail else "")
