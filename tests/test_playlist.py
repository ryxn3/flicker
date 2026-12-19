"""Playlist logic (order, shuffle, loop, move) and M3U/PLS/XSPF round trips."""
from pathlib import Path

import pytest

from flicker import playlist as pl


def make(n=5, **kw):
    p = pl.Playlist(**kw)
    p.add([f"C:/m/{i}.mp4" for i in range(n)])
    return p


def test_next_prev_and_end():
    p = make(3)
    p.current = 0
    assert p.next_index() == 1
    p.current = 2
    assert p.next_index() is None                       # end of playlist, no loop
    assert p.prev_index() == 1
    p.current = 0
    assert p.prev_index() == 0


def test_loop_modes():
    p = make(3, loop=pl.Loop.PLAYLIST)
    p.current = 2
    assert p.next_index() == 0
    p.loop = pl.Loop.FILE
    assert p.next_index() == 2                          # automatic advance repeats
    assert p.next_index(manual=True) == 0               # Next button still moves on
    p.loop = pl.Loop.OFF
    p.current = 0
    assert p.prev_index() == 0


def test_shuffle_visits_everything_once():
    p = make(20)
    p.current = 7
    p.set_shuffle(True)
    seen = [p.current]
    while (n := p.next_index()) is not None:
        p.current = n
        seen.append(n)
    assert sorted(seen) == list(range(20))


def test_shuffle_loop_starts_new_round_without_repeat():
    p = make(4, loop=pl.Loop.PLAYLIST)
    p.current = 0
    p.set_shuffle(True)
    last = None
    for _ in range(4):
        last = p.next_index()
        p.current = last
    nxt = p.next_index()
    assert nxt is not None and nxt != last


def test_move_keeps_current_item():
    p = make(5)
    p.current = 3
    playing = p.items[3]
    new = p.move([0, 1], 4)
    assert [Path(i.path).stem for i in p.items] == ["2", "3", "0", "1", "4"]
    assert new == [2, 3]
    assert p.items[p.current] is playing


def test_remove_and_insert_adjust_current():
    p = make(5)
    p.current = 3
    p.remove([0, 1])
    assert p.current == 1 and Path(p.items[1].path).stem == "3"
    p.add(["C:/x.mp4"], at=0)
    assert p.current == 2
    p.remove([2])
    assert p.current == -1


def test_filter_and_sort():
    p = pl.Playlist()
    p.add(["C:/a/ep10.mkv", "C:/a/ep2.mkv", "C:/a/Other.mkv"])
    p.sort()
    assert [i.display for i in p.items] == ["ep2.mkv", "ep10.mkv", "Other.mkv"]
    assert p.filter("EP") == [0, 1]
    assert p.filter("") == [0, 1, 2]


def test_expand_folder_natural_order(tmp_path):
    for name in ("10.mp3", "2.mp3", "1.mp3", "notes.txt"):
        (tmp_path / name).write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.mp4").write_bytes(b"x")
    files = [Path(f).relative_to(tmp_path).as_posix() for f in pl.expand_paths([str(tmp_path)])]
    assert files == ["1.mp3", "2.mp3", "10.mp3", "sub/a.mp4"]
    assert pl.expand_paths(["https://example.com/live.m3u8"]) == ["https://example.com/live.m3u8"]


def test_is_url():
    assert pl.is_url("rtsp://cam/stream") and pl.is_url("https://x.y/z")
    assert not pl.is_url("C:/videos/a.mp4") and not pl.is_url("C:\\a.mp4")


@pytest.mark.parametrize("ext", [".m3u", ".m3u8", ".pls", ".xspf"])
def test_round_trip(tmp_path, ext):
    (tmp_path / "Mädchen song.mp3").write_bytes(b"x")
    items = [pl.Item(str(tmp_path / "Mädchen song.mp3"), "Ünïcode title", 125.0),
             pl.Item("https://example.com/live.m3u8", "Live", 0)]
    path = tmp_path / f"list{ext}"
    pl.save(str(path), items)
    loaded = pl.load(str(path))
    assert [Path(i.path).name if not pl.is_url(i.path) else i.path for i in loaded] == \
        ["Mädchen song.mp3", "https://example.com/live.m3u8"]
    assert loaded[0].title == "Ünïcode title" and loaded[0].duration == 125


def test_relative_paths_and_extinf(tmp_path):
    (tmp_path / "music").mkdir()
    (tmp_path / "list.m3u").write_text(
        "#EXTM3U\n#EXTINF:61,Artist - Song\nmusic/a.mp3\n\n# comment\nmusic/b.mp3\n", "utf-8")
    items = pl.load(str(tmp_path / "list.m3u"))
    assert Path(items[0].path) == (tmp_path / "music" / "a.mp3")
    assert items[0].title == "Artist - Song" and items[0].duration == 61
    assert items[1].title == ""


def test_pls_parsing(tmp_path):
    (tmp_path / "r.pls").write_text("[playlist]\nFile2=http://b\nFile1=http://a\nTitle1=A\n"
                                    "Length1=-1\nNumberOfEntries=2\n", "utf-8")
    items = pl.load(str(tmp_path / "r.pls"))
    assert [i.path for i in items] == ["http://a", "http://b"] and items[0].title == "A"


def test_expand_reads_playlists(tmp_path):
    (tmp_path / "a.mp3").write_bytes(b"x")
    (tmp_path / "l.m3u8").write_text("a.mp3\n", "utf-8")
    assert pl.expand_paths([str(tmp_path / "l.m3u8")]) == [str(tmp_path / "a.mp3")]
