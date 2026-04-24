import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from config import settings
from services.audio import VAD_SAMPLE_RATE, pcm_rms


VadMode = Literal["auto", "silero", "energy"]
VadTransition = Literal["speech_start", "speech_end"] | None

logger = logging.getLogger("uvicorn.error")


@dataclass(slots=True)
class VadResult:
    speech_active: bool
    raw_speech: bool
    probability: float
    rms: int
    speech_ms: float
    silence_ms: float
    frame_ms: float
    transition: VadTransition = None


@lru_cache(maxsize=1)
def _load_silero_model() -> tuple[object, object] | None:
    try:
        import torch

        model, _ = torch.hub.load(
            repo_or_dir="snakers4/silero-vad",
            model="silero_vad",
            trust_repo=True,
            verbose=False,
        )
        model.eval()
        logger.info("Silero VAD loaded")
        return torch, model
    except Exception as exc:
        logger.warning("Silero VAD unavailable, using energy VAD fallback: %s", exc)
        return None


class VoiceActivityDetector:
    def __init__(
        self,
        mode: VadMode = "auto",
        sample_rate: int = VAD_SAMPLE_RATE,
        speech_threshold: float = 0.5,
        energy_threshold: int = 350,
        min_speech_ms: int = 80,
        silence_timeout_ms: int = 600,
    ) -> None:
        self.mode = mode
        self.sample_rate = sample_rate
        self.speech_threshold = speech_threshold
        self.energy_threshold = energy_threshold
        self.min_speech_ms = min_speech_ms
        self.silence_timeout_ms = silence_timeout_ms

        self._speech_active = False
        self._candidate_speech_ms = 0.0
        self._confirmed_speech_ms = 0.0
        self._silence_ms = 0.0
        self._silero_buffer = b""
        self._last_probability = 0.0

        self._silero: tuple[object, object] | None = None
        if mode in {"auto", "silero"}:
            self._silero = _load_silero_model()
            if mode == "silero" and self._silero is None:
                raise RuntimeError("VAD_MODE=silero was requested, but Silero could not be loaded")

    @classmethod
    def from_settings(cls) -> "VoiceActivityDetector":
        return cls(
            mode=settings.vad_mode,
            sample_rate=settings.vad_sample_rate,
            speech_threshold=settings.vad_speech_threshold,
            energy_threshold=settings.vad_energy_threshold,
            min_speech_ms=settings.vad_min_speech_ms,
            silence_timeout_ms=settings.vad_silence_timeout_ms,
        )

    def process(self, pcm_16k: bytes) -> VadResult:
        frame_ms = self._frame_duration_ms(pcm_16k)
        rms = pcm_rms(pcm_16k)
        probability = self._speech_probability(pcm_16k, rms)
        raw_speech = self._raw_speech_decision(probability, rms)

        transition = self._update_state(raw_speech, frame_ms)

        return VadResult(
            speech_active=self._speech_active,
            raw_speech=raw_speech,
            probability=probability,
            rms=rms,
            speech_ms=self._confirmed_speech_ms,
            silence_ms=self._silence_ms,
            frame_ms=frame_ms,
            transition=transition,
        )

    def _speech_probability(self, pcm_16k: bytes, rms: int) -> float:
        if self._silero is None:
            return min(1.0, rms / max(float(self.energy_threshold * 3), 1.0))
        return self._silero_probability(pcm_16k)

    def _silero_probability(self, pcm_16k: bytes) -> float:
        torch, model = self._silero  # type: ignore[misc]
        window_bytes = 512 * 2
        self._silero_buffer += pcm_16k
        probabilities: list[float] = []

        while len(self._silero_buffer) >= window_bytes:
            window = self._silero_buffer[:window_bytes]
            self._silero_buffer = self._silero_buffer[window_bytes:]
            samples = torch.frombuffer(window, dtype=torch.int16).float() / 32768.0
            probability = float(model(samples, self.sample_rate).item())
            probabilities.append(probability)

        if probabilities:
            self._last_probability = max(probabilities)

        return self._last_probability

    def _raw_speech_decision(self, probability: float, rms: int) -> bool:
        if self._silero is None:
            return rms >= self.energy_threshold
        return probability >= self.speech_threshold

    def _update_state(self, raw_speech: bool, frame_ms: float) -> VadTransition:
        transition: VadTransition = None

        if raw_speech:
            self._candidate_speech_ms += frame_ms
            self._silence_ms = 0.0
            if not self._speech_active and self._candidate_speech_ms >= self.min_speech_ms:
                self._speech_active = True
                transition = "speech_start"
            if self._speech_active:
                self._confirmed_speech_ms += frame_ms
            return transition

        self._candidate_speech_ms = 0.0
        if self._speech_active:
            self._silence_ms += frame_ms
            if self._silence_ms >= self.silence_timeout_ms:
                self._speech_active = False
                self._confirmed_speech_ms = 0.0
                transition = "speech_end"

        return transition

    def _frame_duration_ms(self, pcm_16k: bytes) -> float:
        sample_count = len(pcm_16k) / 2
        return (sample_count / self.sample_rate) * 1000
