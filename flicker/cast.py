"""Cast to a TV: DLNA/UPnP renderers (most smart TVs) and Chromecast.

Flicker serves the file itself from a small HTTP server on this PC (only while casting,
only that one file, with Range support so the TV can seek), and tells the TV to play the
URL. Nothing goes through the internet. The TV must support the file's format; MP4
(H.264/AAC) works almost everywhere.
"""
from __future__ import annotations

import html
import logging
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger(__name__)

SSDP_ADDR = ("239.255.255.250", 1900)
AVT = "urn:schemas-upnp-org:service:AVTransport:1"


@dataclass
class Device:
    name: str
    kind: str                     # "dlna" | "chromecast"
    address: str
    control_url: str = ""         # DLNA AVTransport control URL
    extra: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.name}  ({'Chromecast' if self.kind == 'chromecast' else 'DLNA TV'})"


# ----------------------------------------------------------------------------- serving
def local_ip(towards: str = "8.8.8.8") -> str:
    """The LAN address the TV can reach us on (no packet is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((towards, 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def content_type(path: str) -> str:
    ext = Path(path).suffix.lower()
    return {".mkv": "video/x-matroska", ".webm": "video/webm", ".mp4": "video/mp4",
            ".m4v": "video/mp4", ".mov": "video/quicktime", ".ts": "video/mp2t",
            ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".flac": "audio/flac",
            ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg"}.get(
        ext, mimetypes.guess_type(path)[0] or "application/octet-stream")


class FileServer:
    """Serves one file at http://<lan-ip>:<port>/<token>/<name> until stopped."""

    def __init__(self, path: str, host: str | None = None) -> None:
        self.path = str(path)
        self.size = os.path.getsize(self.path)
        self.mime = content_type(self.path)
        token = secrets.token_urlsafe(12)          # unguessable: only the TV gets the URL
        name = urllib.parse.quote(Path(self.path).name)
        self.route = f"/{token}/{name}"
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a) -> None:
                pass

            def _headers(self, code: int, start: int, end: int) -> None:
                self.send_response(code)
                self.send_header("Content-Type", server.mime)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                if code == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{server.size}")
                self.send_header("transferMode.dlna.org", "Streaming")
                self.send_header("contentFeatures.dlna.org",
                                 "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000")
                self.end_headers()

            def _range(self) -> tuple[int, int, int]:
                start, end, code = 0, server.size - 1, 200
                m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
                if m and (m.group(1) or m.group(2)):
                    if m.group(1):
                        start = int(m.group(1))
                        if m.group(2):
                            end = min(int(m.group(2)), server.size - 1)
                    else:                                   # "bytes=-500": the last 500
                        start = max(0, server.size - int(m.group(2)))
                    code = 206
                return start, end, code

            def do_HEAD(self) -> None:
                if self.path != server.route:
                    self.send_error(404)
                    return
                start, end, code = self._range()
                self._headers(code, start, end)

            def do_GET(self) -> None:
                if self.path != server.route:
                    self.send_error(404)
                    return
                start, end, code = self._range()
                if start >= server.size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{server.size}")
                    self.end_headers()
                    return
                self._headers(code, start, end)
                try:
                    with open(server.path, "rb") as f:
                        f.seek(start)
                        left = end - start + 1
                        while left > 0:
                            chunk = f.read(min(1 << 20, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                except (ConnectionError, OSError):
                    pass                                  # the TV closed or seeked

        self.httpd = ThreadingHTTPServer((host or "0.0.0.0", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, name="cast-http",
                                        daemon=True)
        self._thread.start()

    def url(self, ip: str) -> str:
        return f"http://{ip}:{self.port}{self.route}"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


# ----------------------------------------------------------------------------- discovery
def _ssdp_locations(timeout: float) -> set[str]:
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
           f"MX: 2\r\nST: {AVT}\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    s.settimeout(0.3)
    found: set[str] = set()
    try:
        for _ in range(2):
            s.sendto(msg, SSDP_ADDR)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, _ = s.recvfrom(65507)
            except socket.timeout:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m:
                found.add(m.group(1).decode(errors="replace"))
    except OSError as e:
        log.info("SSDP search failed: %s", e)
    finally:
        s.close()
    return found


def _strip_ns(root: ET.Element) -> None:
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]


def parse_description(xml: bytes, location: str) -> Device | None:
    root = ET.fromstring(xml)
    _strip_ns(root)
    base = root.findtext("URLBase") or location
    name = root.findtext(".//device/friendlyName") or urllib.parse.urlparse(location).hostname
    for svc in root.iter("service"):
        if (svc.findtext("serviceType") or "").startswith("urn:schemas-upnp-org:service:AVTransport"):
            ctrl = urllib.parse.urljoin(base, svc.findtext("controlURL") or "")
            return Device(name=name or "TV", kind="dlna",
                          address=urllib.parse.urlparse(location).hostname or "",
                          control_url=ctrl, extra={"service": svc.findtext("serviceType")})
    return None


def discover_dlna(timeout: float = 3.0) -> list[Device]:
    out = []
    for loc in _ssdp_locations(timeout):
        try:
            with urllib.request.urlopen(loc, timeout=3) as r:
                d = parse_description(r.read(), loc)
            if d:
                out.append(d)
        except (OSError, ET.ParseError) as e:
            log.info("ignoring renderer %s: %s", loc, e)
    return out


def discover_chromecasts(timeout: float = 4.0) -> list[Device]:
    try:
        import pychromecast
    except ImportError:
        return []
    try:
        casts, browser = pychromecast.get_chromecasts(timeout=timeout)
    except Exception as e:                                    # noqa: BLE001 - network
        log.info("Chromecast discovery failed: %s", e)
        return []
    try:
        browser.stop_discovery()
    except Exception:                                         # noqa: BLE001
        pass
    return [Device(name=c.cast_info.friendly_name, kind="chromecast",
                   address=str(c.cast_info.host), extra={"cast": c}) for c in casts]


def discover(timeout: float = 4.0) -> list[Device]:
    found: list[Device] = []
    threads = [threading.Thread(target=lambda: found.extend(discover_dlna(timeout))),
               threading.Thread(target=lambda: found.extend(discover_chromecasts(timeout)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(found, key=lambda d: d.name.lower())


# ----------------------------------------------------------------------------- control
def _soap(device: Device, action: str, args: str = "") -> str:
    service = device.extra.get("service") or AVT
    body = (f'<?xml version="1.0" encoding="utf-8"?>'
            f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            f's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service}"><InstanceID>0</InstanceID>{args}'
            f'</u:{action}></s:Body></s:Envelope>').encode("utf-8")
    req = urllib.request.Request(device.control_url, data=body, headers={
        "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#{action}"'})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.read().decode("utf-8", errors="replace")


def _hms(t: float) -> str:
    t = int(max(0, t))
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}"


def didl(title: str, url: str, mime: str) -> str:
    kind = "audioItem.musicTrack" if mime.startswith("audio") else "videoItem"
    return ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
            f'<item id="0" parentID="-1" restricted="1"><dc:title>{html.escape(title)}</dc:title>'
            f'<upnp:class>object.item.{kind}</upnp:class>'
            f'<res protocolInfo="http-get:*:{mime}:*">{html.escape(url)}</res></item></DIDL-Lite>')


class CastSession:
    """One file playing on one device."""

    def __init__(self, device: Device, path: str) -> None:
        self.device, self.path = device, path
        self.server = FileServer(path)
        self.url = self.server.url(local_ip(device.address or "8.8.8.8"))
        self._mc = None

    def start(self, position: float = 0.0) -> None:
        mime = self.server.mime
        if self.device.kind == "chromecast":
            cast = self.device.extra["cast"]
            cast.wait(timeout=10)
            self._mc = cast.media_controller
            self._mc.play_media(self.url, mime, title=Path(self.path).stem,
                                current_time=position or None)
            self._mc.block_until_active(timeout=10)
            return
        meta = html.escape(didl(Path(self.path).stem, self.url, mime))
        _soap(self.device, "SetAVTransportURI",
              f"<CurrentURI>{html.escape(self.url)}</CurrentURI>"
              f"<CurrentURIMetaData>{meta}</CurrentURIMetaData>")
        _soap(self.device, "Play", "<Speed>1</Speed>")
        if position > 1:
            time.sleep(1.5)                       # many TVs ignore a seek before playing
            self.seek(position)

    def play(self) -> None:
        if self._mc:
            self._mc.play()
        else:
            _soap(self.device, "Play", "<Speed>1</Speed>")

    def pause(self) -> None:
        if self._mc:
            self._mc.pause()
        else:
            _soap(self.device, "Pause")

    def seek(self, seconds: float) -> None:
        if self._mc:
            self._mc.seek(seconds)
        else:
            _soap(self.device, "Seek", f"<Unit>REL_TIME</Unit><Target>{_hms(seconds)}</Target>")

    def position(self) -> float:
        try:
            if self._mc:
                self._mc.update_status()
                return float(self._mc.status.adjusted_current_time or 0)
            xml = _soap(self.device, "GetPositionInfo")
            m = re.search(r"<RelTime>(\d+):(\d+):(\d+)", xml)
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else 0.0
        except Exception:                                  # noqa: BLE001 - network
            return 0.0

    def stop(self) -> None:
        try:
            if self._mc:
                self._mc.stop()
            else:
                _soap(self.device, "Stop")
        except Exception as e:                             # noqa: BLE001 - network
            log.info("stop failed: %s", e)
        finally:
            self.server.stop()
