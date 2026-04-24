from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Voice Support"
    base_url: str = "http://localhost:8000"
    port: int = 8000
    debug: bool = True

    # Twilio
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""
    twilio_whatsapp_number: str = "whatsapp:+14155238886"
    agent_phone_number: str = ""
    twilio_greeting_enabled: bool = True
    twilio_greeting_language: str = "hi-IN"
    twilio_greeting_voice: str | None = None
    # If false, do not send payment link SMS via Twilio; rely on Razorpay notify.sms on the payment link.
    twilio_payment_link_sms_enabled: bool = False

    # LLM
    groq_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"

    # Sarvam AI
    sarvam_api_key: str = ""
    sarvam_stt_model: str = "saaras:v3"
    sarvam_stt_mode: Literal["transcribe", "translate", "verbatim", "translit", "codemix"] = "transcribe"
    sarvam_stt_sample_rate: int = 16_000
    sarvam_stt_input_audio_codec: Literal["wav", "pcm_s16le", "pcm_l16", "pcm_raw"] = "pcm_s16le"
    sarvam_stt_message_encoding: Literal["audio/wav"] = "audio/wav"
    sarvam_stt_high_vad_sensitivity: bool = True
    sarvam_stt_vad_signals: bool = True
    sarvam_stt_flush_signal: bool = True
    sarvam_tts_model: Literal["bulbul:v2", "bulbul:v3"] = "bulbul:v3"
    sarvam_tts_voice: str = "shubh"
    sarvam_tts_sample_rate: int = 8_000
    sarvam_tts_output_audio_codec: str = "mp3"
    sarvam_tts_output_audio_bitrate: str = "128k"
    sarvam_tts_pace: float = 1.0
    sarvam_tts_enable_preprocessing: bool = True
    sarvam_tts_send_completion_event: bool = True
    sarvam_language: str = "hi-IN"

    # Razorpay
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    appointment_fee_inr: int = 300

    # Redis
    redis_url: str = "redis://localhost:6379"

    # ChromaDB
    chroma_persist_dir: str = "./knowledge_base/chroma_store"
    chroma_collection_name: str = "support_docs"
    bookings_csv_path: str = "./data/bookings.csv"

    # Voice activity detection
    vad_mode: Literal["auto", "silero", "energy"] = "auto"
    vad_sample_rate: int = 16_000
    vad_speech_threshold: float = 0.5
    vad_energy_threshold: int = 350
    vad_min_speech_ms: int = 80
    vad_silence_timeout_ms: int = 700
    vad_log_every_n_frames: int = 50
    hold_tone_enabled: bool = False
    hold_tone_duration_ms: int = 900
    hold_tone_frequency_hz: int = 440
    hold_tone_delay_ms: int = 650
    interaction_log_path: str = "./logs/interactions.jsonl"

    media_stream_path: str = "/media-stream"
    greeting: str = Field(
        default=(
            "Hello, main clinic ka assistant bol raha hoon. "
            "Main aapki kaise madad kar sakta hoon?"
        )
    )

    @computed_field
    @property
    def media_stream_url(self) -> str:
        base = self.base_url.rstrip("/")
        if base.startswith("https://"):
            ws_base = "wss://" + base.removeprefix("https://")
        elif base.startswith("http://"):
            ws_base = "ws://" + base.removeprefix("http://")
        else:
            ws_base = base
        return f"{ws_base}{self.media_stream_path}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
