"""Subtitle menu tools in the player: AI subtitles (Whisper) and sync to audio.

Both run in a background thread (the heavy work is in ffmpeg / whisper-cli processes),
with a progress window; the result is loaded into the player straight away.
"""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QLabel, QMessageBox, QProgressDialog, QWidget)

from flicker import APP_NAME
from flicker.settings import Settings
from flicker.tools import subtitles as S


class _Relay(QObject):
    progress = Signal(float, str)
    done = Signal(object, str)        # result | None, error


def run_task(parent: QWidget, title: str, work, on_done) -> None:
    """work(progress, cancelled) in a thread; on_done(result) on success."""
    dlg = QProgressDialog(title, parent.tr("Cancel"), 0, 1000, parent)
    dlg.setWindowTitle(APP_NAME)
    dlg.setWindowModality(Qt.WindowModality.NonModal)   # keep watching meanwhile
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    stop = threading.Event()
    dlg.canceled.connect(stop.set)
    relay = _Relay(dlg)
    relay.progress.connect(lambda f, t: (dlg.setValue(int(f * 1000)), dlg.setLabelText(t)))

    def finished(result, error: str) -> None:
        dlg.close()
        if stop.is_set():
            return
        if result is None:
            QMessageBox.warning(parent, APP_NAME, error)
        else:
            on_done(result)
    relay.done.connect(finished)

    def thread() -> None:
        try:
            relay.done.emit(work(lambda f, t: relay.progress.emit(f, t), stop.is_set), "")
        except S.SubtitleError as e:
            relay.done.emit(None, str(e))
        except Exception as e:                       # noqa: BLE001 - shown to the user
            relay.done.emit(None, f"{type(e).__name__}: {e}")
    threading.Thread(target=thread, name="subtitle-tool", daemon=True).start()
    dlg.show()


class GenerateDialog(QDialog):
    def __init__(self, cfg: Settings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("Generate Subtitles (AI)"))
        self.model = QComboBox()
        for m in S.WHISPER_MODELS.values():
            have = S.model_path(m.key).is_file()
            self.model.addItem(m.label + ("" if have else self.tr("  - downloads once")), m.key)
        self.model.setCurrentIndex(max(0, self.model.findData(cfg.get("extras.whisper_model"))))
        self.lang = QComboBox()
        for code, name in S.LANGUAGES:
            self.lang.addItem(self.tr(name), code)
        self.translate = QCheckBox(self.tr("Translate to English"))
        note = QLabel(self.tr("Runs on this PC; nothing is uploaded. The subtitles are saved "
                              "next to the video and loaded right away."))
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Generate"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        f = QFormLayout(self)
        f.addRow(self.tr("Quality"), self.model)
        f.addRow(self.tr("Spoken language"), self.lang)
        f.addRow(self.translate)
        f.addRow(note)
        f.addRow(buttons)


def generate(window, cfg: Settings, video: str, player) -> None:
    if not S.whisper_available():
        QMessageBox.warning(window, APP_NAME, window.tr(
            "The speech-recognition engine (whisper.cpp) isn't installed in this build."))
        return
    d = GenerateDialog(cfg, window)
    if d.exec() != QDialog.DialogCode.Accepted:
        return
    model, lang, tr = d.model.currentData(), d.lang.currentData(), d.translate.isChecked()
    cfg.set("extras.whisper_model", model)
    cfg.save()

    def done(path: Path) -> None:
        player.add_subtitle(str(path))
        player.show_osd(window.tr("Subtitles added: {0}").format(path.name), 3000)

    run_task(window, window.tr("Generating subtitles..."),
         lambda progress, cancelled: S.generate(video, model, lang, tr, progress=progress,
                                                cancelled=cancelled), done)


def synchronize(window, video: str, player, tracks) -> None:
    current = next((t for t in tracks if t.type == "sub" and t.selected and t.path), None)
    path = current.path if current else ""
    if not path or not Path(path).is_file():
        path, _ = QFileDialog.getOpenFileName(
            window, window.tr("Subtitle file to sync"), str(Path(video).parent),
            window.tr("Subtitles (*.srt *.vtt *.ass *.ssa)"))
        if not path:
            return

    def done(result) -> None:
        out, offset, scale = result
        player.add_subtitle(str(out))
        msg = window.tr("Subtitles synced: moved {0:+.2f} s").format(offset)
        if abs(scale - 1) > 1e-6:
            msg += window.tr(", frame rate corrected")
        player.show_osd(msg, 4000)

    run_task(window, window.tr("Syncing subtitles to the audio..."),
         lambda progress, cancelled: S.synchronize(video, path, progress=progress), done)
