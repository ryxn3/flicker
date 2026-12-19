"""Reel: timeline model, edit operations, undo/redo and project files."""
import pytest

from reel import ops
from reel.model import Clip, Media, Project, Title, Transition


def media(mid="m1", duration=10.0, video=True, audio=True, still=False) -> Media:
    return Media(id=mid, path=f"C:/media/{mid}.mp4", duration=duration, width=1920,
                 height=1080, fps=30.0, has_video=video, has_audio=audio, still=still)


@pytest.fixture
def proj():
    p = Project.new(fps=30.0)
    p.add_media(media("a", 10.0))
    p.add_media(media("b", 8.0))
    p.add_media(media("music", 60.0, video=False))
    return p


def put(p, mid, start, src_in=0.0, length=None, mode="overwrite"):
    clips = ops.make_clips(p, p.media_by_id(mid), start, src_in, length)
    ops.place(p, clips, {"video": p.video_tracks[0], "audio": p.audio_tracks[0]}, mode)
    return clips


def spans(track):
    return [(c.start, c.end) for c in track.clips]


def assert_no_overlap(p):
    for t in p.tracks():
        for x, y in zip(t.clips, t.clips[1:]):
            assert x.end <= y.start, (p.track_name(t), spans(t))


# --------------------------------------------------------------------------- basics
def test_new_project_has_two_tracks_of_each_kind():
    p = Project.new()
    assert [p.track_name(t) for t in p.tracks()] == ["V1", "V2", "A1", "A2"]
    assert p.duration() == 0


def test_media_frames_and_kinds():
    assert media(duration=2.5).frames(30) == 75
    assert media(still=True, audio=False).frames(25) == 125       # 5 s default
    assert media(video=False).kind == "audio"
    assert media(still=True).kind == "image"


def test_make_clips_links_video_and_audio(proj):
    v, a = ops.make_clips(proj, proj.media_by_id("a"), 30)
    assert (v.kind, a.kind) == ("video", "audio")
    assert v.link == a.link != 0
    assert v.length == a.length == 300
    (only,) = ops.make_clips(proj, proj.media_by_id("music"), 0)
    assert only.kind == "audio" and only.link == 0


def test_make_clips_from_src_in_uses_what_is_left(proj):
    v, _a = ops.make_clips(proj, proj.media_by_id("a"), 0, src_in=4.0)
    assert v.length == 180


def test_timecode(proj):
    assert proj.timecode(30 * 3661 + 7) == "01:01:01:07"


# --------------------------------------------------------------------------- placing
def test_overwrite_trims_what_is_underneath(proj):
    put(proj, "a", 0)                          # 0-300
    put(proj, "b", 100, length=50)             # overwrites 100-150
    assert spans(proj.video_tracks[0]) == [(0, 100), (100, 150), (150, 300)]
    right = proj.video_tracks[0].clips[2]
    assert right.src_in == pytest.approx(5.0)  # 150 frames into the source
    assert_no_overlap(proj)


def test_insert_pushes_everything_later(proj):
    put(proj, "a", 0)
    put(proj, "b", 100, length=50, mode="insert")
    assert spans(proj.video_tracks[0]) == [(0, 100), (100, 150), (150, 350)]
    assert spans(proj.audio_tracks[0]) == [(0, 100), (100, 150), (150, 350)]
    assert proj.video_tracks[0].clips[2].src_in == pytest.approx(100 / 30)


def test_split_keeps_source_continuous_and_links(proj):
    v, a = put(proj, "a", 0, src_in=1.0)
    right = ops.split_at(proj, 90)
    assert len(right) == 2
    assert spans(proj.video_tracks[0]) == [(0, 90), (90, 270)]
    rv = proj.video_tracks[0].clips[1]
    assert rv.src_in == pytest.approx(4.0)
    ra = proj.audio_tracks[0].clips[1]
    assert rv.link == ra.link and rv.link not in (0, v.link)
    assert ops.split_at(proj, 90) == []         # already a cut there


def test_split_respects_locked_tracks(proj):
    put(proj, "a", 0)
    proj.audio_tracks[0].lock = True
    ops.split_at(proj, 50)
    assert len(proj.video_tracks[0].clips) == 2
    assert len(proj.audio_tracks[0].clips) == 1


# --------------------------------------------------------------------------- moving
def test_move_overwrites_and_changes_track(proj):
    a = put(proj, "a", 0)
    b = put(proj, "b", 300)
    assert ops.move_clips(proj, b, -100)       # onto the end of "a"
    assert spans(proj.video_tracks[0]) == [(0, 200), (200, 440)]
    assert ops.move_clips(proj, [b[0]], 0, {"video": 1})
    assert proj.track_of(b[0]) is proj.video_tracks[1]
    assert proj.track_of(b[1]) is proj.audio_tracks[0]
    assert_no_overlap(proj)


def test_move_refuses_impossible_moves(proj):
    a = put(proj, "a", 10)
    assert not ops.move_clips(proj, a, -20)            # before 0
    assert not ops.move_clips(proj, a, 0, 5)           # no such track
    proj.video_tracks[1].lock = True
    assert not ops.move_clips(proj, [a[0]], 0, 1)      # locked
    assert spans(proj.video_tracks[0]) == [(10, 310)]


# --------------------------------------------------------------------------- trimming
def test_trim_is_limited_by_source_and_neighbours(proj):
    a = put(proj, "a", 0, src_in=2.0, length=150)      # source 2..7 s of 10
    b = put(proj, "b", 200)
    v = a[0]
    # end: 3 s of source left = 90 frames, but "b" starts 50 frames later
    assert ops.trim(proj, [v], "end", 500) == 50
    # start: 2 s of handle = 60 frames, but can't go before 0 (clip is at 0)
    assert ops.trim(proj, [v], "start", -10) == 0
    assert ops.trim(proj, [v], "start", 30) == 30
    assert (v.start, v.length) == (30, 170) and v.src_in == pytest.approx(3.0)
    assert ops.trim(proj, [v], "start", -1000) == -30
    assert v.src_in == pytest.approx(2.0)
    assert_no_overlap(proj)


def test_ripple_trim_moves_later_clips(proj):
    a = put(proj, "a", 0, length=100)
    b = put(proj, "b", 100)
    assert ops.trim(proj, [a[0], a[1]], "end", -40, ripple=True) == -40
    assert spans(proj.video_tracks[0]) == [(0, 60), (60, 300)]
    assert spans(proj.audio_tracks[0]) == [(0, 60), (60, 300)]
    assert ops.trim(proj, [b[0]], "start", 30, ripple=True) == 30
    assert spans(proj.video_tracks[0]) == [(0, 60), (60, 270)]
    assert b[0].src_in == pytest.approx(1.0)


def test_slip_changes_source_only(proj):
    (v, _a) = put(proj, "a", 50, src_in=1.0, length=60)
    assert ops.slip(proj, [v], 30) == 30
    assert (v.start, v.length) == (50, 60) and v.src_in == pytest.approx(2.0)
    assert ops.slip(proj, [v], -1000) == -60
    assert v.src_in == 0.0


def test_speed_changes_length_and_pushes(proj):
    a = put(proj, "a", 0, length=120)
    b = put(proj, "b", 120)
    ops.set_speed(proj, a[0], 2.0)
    assert a[0].length == a[1].length == 60
    assert proj.video_tracks[0].clips[1].start == 60
    assert a[0].src_seconds(30) == pytest.approx(4.0)


# --------------------------------------------------------------------------- deleting
def test_ripple_delete_closes_gap_and_lift_leaves_one(proj):
    a = put(proj, "a", 0, length=100)
    b = put(proj, "b", 100, length=100)
    c = put(proj, "a", 200, length=50)
    ops.ripple_delete(proj, b)
    assert spans(proj.video_tracks[0]) == [(0, 100), (100, 150)]
    ops.lift(proj, a)
    assert spans(proj.video_tracks[0]) == [(100, 150)]
    assert ops.gap_at(proj.video_tracks[0], 40) == (0, 100)
    assert ops.close_gap(proj, proj.video_tracks[0], 40)
    assert spans(proj.video_tracks[0]) == [(0, 50)]


# --------------------------------------------------------------------------- transitions
def test_transition_needs_a_touching_clip_and_is_dropped_when_moved_apart(proj):
    a = put(proj, "a", 0, length=100)
    b = put(proj, "b", 100, length=100)
    assert ops.add_transition(proj, b[0], "dissolve", 20)
    assert b[0].transition == Transition("dissolve", 20)
    assert ops.add_transition(proj, b[1], "wipe_left")
    assert b[1].transition.kind == "dissolve"           # audio only crossfades
    assert not ops.add_transition(proj, a[0])           # nothing before the first clip
    ops.move_clips(proj, b, 10)
    assert b[0].transition is None and b[1].transition is None


def test_transition_length_is_clamped(proj):
    put(proj, "a", 0, length=10)
    b = put(proj, "b", 10, length=100)
    ops.add_transition(proj, b[0], "dip", 60)
    assert b[0].transition.frames == 10
    assert ops.cut_near(proj, proj.video_tracks[0], 3) is b[0]


def test_titles(proj):
    t = ops.add_title(proj, proj.video_tracks[1], 30, 2.0, "Hello")
    assert (t.kind, t.start, t.length, t.title.text) == ("title", 30, 60, "Hello")


# --------------------------------------------------------------------------- snapping, nav
def test_snap_and_edit_points(proj):
    put(proj, "a", 0, length=100)
    proj.playhead = 250
    assert ops.snap(proj, 97, 5) == 100
    assert ops.snap(proj, 246, 5) == 250
    assert ops.snap(proj, 170, 5) is None
    assert ops.edit_points(proj) == [0, 100]


def test_change_fps_keeps_times(proj):
    a = put(proj, "a", 30, length=60)
    proj.mark_in = 60
    ops.change_fps(proj, 60.0)
    assert (a[0].start, a[0].length, proj.mark_in) == (60, 120, 120)


# --------------------------------------------------------------------------- undo
def test_history_undo_redo(proj):
    h = ops.History(proj)
    put(proj, "a", 0)
    h.commit(proj, "Add")
    ops.split_at(proj, 100)
    h.commit(proj, "Split")
    assert h.undo_label() == "Split" and h.dirty()
    p1 = h.undo()
    assert len(p1.video_tracks[0].clips) == 1
    p0 = h.undo()
    assert p0.duration() == 0 and h.undo() is None
    p2 = h.redo()
    assert p2.duration() == 300
    h.commit(p2, "")                   # unchanged: not recorded
    assert h.can_redo()
    ops.lift(p2, p2.clips())
    h.commit(p2, "Delete")
    assert not h.can_redo()


# --------------------------------------------------------------------------- files
def test_save_load_round_trip(proj, tmp_path):
    a = put(proj, "a", 0, length=100)
    b = put(proj, "b", 100)
    ops.add_transition(proj, b[0], "slide_left", 12)
    t = ops.add_title(proj, proj.video_tracks[1], 10, 3.0, "Caption")
    t.title.box = True
    a[0].color.saturation = 1.4
    a[0].transform.zoom = 1.5
    a[1].volume_db = -6
    proj.mark_in, proj.mark_out = 5, 80
    path = tmp_path / "edit.reel"
    proj.save(path)
    q = Project.load(path)
    assert q.to_dict() == proj.to_dict()
    assert q.path == str(path)
    assert q.clip(t.id).title == t.title
    # ids keep growing after loading
    assert q.new_id() > max(c.id for c in q.clips())


def test_load_finds_moved_media_by_relative_path(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "clip.mp4").write_bytes(b"x")
    p = Project.new()
    p.add_media(Media(id="x", path=str(tmp_path / "proj" / "clip.mp4"), duration=1,
                      has_video=True))
    p.save(tmp_path / "proj" / "e.reel")
    moved = tmp_path / "moved"
    (tmp_path / "proj").rename(moved)
    q = Project.load(moved / "e.reel")
    assert q.media[0].path == str((moved / "clip.mp4").resolve())
    assert not q.missing_media()


def test_load_rejects_other_json(tmp_path):
    f = tmp_path / "x.reel"
    f.write_text('{"format": "something-else"}')
    with pytest.raises(ValueError):
        Project.load(f)
    f.write_text("not json")
    with pytest.raises(ValueError):
        Project.load(f)


def test_unknown_keys_are_ignored():
    d = Project.new().to_dict()
    d["future"] = 1
    d["video_tracks"][0]["clips"] = [dict(Clip(id=50, kind="title", title=Title()).to_dict(),
                                          sparkle=True)]
    p = Project.from_dict(d)
    assert p.clip(50).title.text == "Title"


def test_launcher_roles_route_to_reel(capsys):
    from flicker.main import main
    assert main(["C:/Program Files/Flicker/Reel.exe", "--version"]) == 0
    assert main(["flicker", "--reel", "--version"]) == 0
    out = capsys.readouterr().out
    assert out.count("Reel ") == 2
