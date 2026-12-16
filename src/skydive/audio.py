# -*- coding: utf-8 -*-
r"""
Skydive for Windows — QtMultimedia Full-Duplex Audio Engine (16kHz Mic In / 24kHz TTS Out)
PACKAGE: skydive.audio
"""

from __future__ import annotations

import collections
import threading
from typing import Callable, Deque, List, Optional

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal, Slot
from PySide6.QtMultimedia import QAudioDevice, QAudioFormat, QAudioSink, QAudioSource, QMediaDevices


def make_pcm16_format(sample_rate: int) -> QAudioFormat:
    fmt = QAudioFormat()
    fmt.setSampleRate(sample_rate)
    fmt.setChannelCount(1)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    return fmt


def list_audio_inputs() -> List[str]:
    return [d.description() for d in QMediaDevices.audioInputs()]


def list_audio_outputs() -> List[str]:
    return [d.description() for d in QMediaDevices.audioOutputs()]


class SkydiveAudioEngine(QObject):
    """
    Full-duplex PCM16 audio engine powered by PySide6 QtMultimedia:
    - Captures 16kHz mono PCM chunks from the selected microphone and emits callbacks.
    - Plays 24kHz mono PCM chunks to speakers via a bounded buffer with instant barge-in flush.
    """

    mic_level_changed = Signal(float)  # 0.0 .. 1.0
    enqueue_pcm_sig = Signal(bytes)
    clear_playback_sig = Signal()

    def __init__(
        self,
        on_mic_chunk: Optional[Callable[[bytes], None]] = None,
        input_rate: int = 16000,
        output_rate: int = 24000,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.on_mic_chunk = on_mic_chunk
        self.input_rate = input_rate
        self.output_rate = output_rate

        self._in_device_name: str = ""
        self._out_device_name: str = ""

        self._audio_source: Optional[QAudioSource] = None
        self._in_io = None
        self._mic_active = False
        self._mic_buf = bytearray()
        self._chunk_bytes = int(input_rate * 2 * 0.04)  # 40ms = 1280 bytes

        self._audio_sink: Optional[QAudioSink] = None
        self._out_io = None
        self._out_queue: Deque[bytes] = collections.deque()
        self._out_lock = threading.Lock()
        self._out_active = False

        self.enqueue_pcm_sig.connect(self._on_enqueue_pcm)
        self.clear_playback_sig.connect(self._on_clear_playback)

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(12)
        self._drain_timer.timeout.connect(self._drain_output_queue)

    def _find_input_device(self) -> QAudioDevice:
        devices = QMediaDevices.audioInputs()
        if self._in_device_name:
            for d in devices:
                if d.description() == self._in_device_name:
                    return d
        return QMediaDevices.defaultAudioInput()

    def _find_output_device(self) -> QAudioDevice:
        devices = QMediaDevices.audioOutputs()
        if self._out_device_name:
            for d in devices:
                if d.description() == self._out_device_name:
                    return d
        return QMediaDevices.defaultAudioOutput()

    def set_devices(self, input_name: str = "", output_name: str = "") -> None:
        was_mic = self._mic_active
        was_out = self._out_active
        if was_mic:
            self.stop_mic()
        if was_out:
            self.stop_speaker()
        self._in_device_name = input_name
        self._out_device_name = output_name
        if was_out:
            self.start_speaker()
        if was_mic:
            self.start_mic()

    def start_speaker(self) -> bool:
        if self._out_active:
            return True
        dev = self._find_output_device()
        if dev.isNull():
            return False
        fmt = make_pcm16_format(self.output_rate)
        if not dev.isFormatSupported(fmt):
            fmt = dev.preferredFormat()
        self._audio_sink = QAudioSink(dev, fmt, self)
        self._audio_sink.setBufferSize(32768)
        self._out_io = self._audio_sink.start()
        self._out_active = self._out_io is not None
        if self._out_active:
            self._drain_timer.start()
        return self._out_active

    def stop_speaker(self) -> None:
        self._drain_timer.stop()
        with self._out_lock:
            self._out_queue.clear()
        if self._audio_sink:
            self._audio_sink.stop()
            self._audio_sink.deleteLater()
            self._audio_sink = None
        self._out_io = None
        self._out_active = False

    def start_mic(self) -> bool:
        if self._mic_active:
            return True
        dev = self._find_input_device()
        if dev.isNull():
            return False
        fmt = make_pcm16_format(self.input_rate)
        self._audio_source = QAudioSource(dev, fmt, self)
        self._audio_source.setBufferSize(16384)
        self._in_io = self._audio_source.start()
        if self._in_io is None:
            return False
        self._mic_buf.clear()
        self._in_io.readyRead.connect(self._on_mic_ready_read)
        self._mic_active = True
        return True

    def stop_mic(self) -> None:
        self._mic_active = False
        self._mic_buf.clear()
        if self._audio_source:
            self._audio_source.stop()
            self._audio_source.deleteLater()
            self._audio_source = None
        self._in_io = None
        self.mic_level_changed.emit(0.0)

    def is_mic_active(self) -> bool:
        return self._mic_active

    # Thread-safe public playback methods
    def play_pcm(self, pcm_bytes: bytes) -> None:
        if pcm_bytes:
            self.enqueue_pcm_sig.emit(pcm_bytes)

    def clear_playback(self) -> None:
        self.clear_playback_sig.emit()

    @Slot(bytes)
    def _on_enqueue_pcm(self, pcm_bytes: bytes) -> None:
        if not self._out_active:
            if not self.start_speaker():
                return
        with self._out_lock:
            self._out_queue.append(pcm_bytes)
        self._drain_output_queue()

    @Slot()
    def _on_clear_playback(self) -> None:
        with self._out_lock:
            self._out_queue.clear()
        if self._audio_sink and self._out_active:
            self._audio_sink.reset()
            self._out_io = self._audio_sink.start()

    @Slot()
    def _drain_output_queue(self) -> None:
        if not self._out_active or not self._audio_sink or not self._out_io:
            return
        with self._out_lock:
            while self._out_queue:
                free = self._audio_sink.bytesFree()
                if free <= 0:
                    break
                chunk = self._out_queue[0]
                if len(chunk) <= free:
                    self._out_io.write(chunk)
                    self._out_queue.popleft()
                else:
                    self._out_io.write(chunk[:free])
                    self._out_queue[0] = chunk[free:]
                    break

    @Slot()
    def _on_mic_ready_read(self) -> None:
        if not self._mic_active or not self._in_io:
            return
        raw = bytes(self._in_io.readAll())
        if not raw:
            return
        self._mic_buf.extend(raw)

        # Compute RMS level for orb visualization
        if len(raw) >= 4:
            samples = np.frombuffer(raw[: len(raw) - (len(raw) % 2)], dtype=np.int16)
            if samples.size > 0:
                rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0
                level = min(1.0, rms * 6.5)
                self.mic_level_changed.emit(level)

        while len(self._mic_buf) >= self._chunk_bytes:
            out_chunk = bytes(self._mic_buf[: self._chunk_bytes])
            del self._mic_buf[: self._chunk_bytes]
            if self.on_mic_chunk:
                self.on_mic_chunk(out_chunk)

    def shutdown(self) -> None:
        self.stop_mic()
        self.stop_speaker()
