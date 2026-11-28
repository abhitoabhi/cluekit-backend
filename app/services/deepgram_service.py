import asyncio
import json
import time
from typing import Callable, Awaitable, Optional
import websockets
from app.core.config import settings


class DeepgramStreamService:
    def __init__(self, on_transcript_callback: Callable[[str, bool], Awaitable[None]]):
        self.on_transcript = on_transcript_callback
        self.ws = None
        self._receive_task: Optional[asyncio.Task] = None
        self._keepalive_task: Optional[asyncio.Task] = None
        self._is_running: bool = False
        self._last_audio_at: float = 0.0

    async def start(self) -> bool:
        """
        Connects to Deepgram Live Transcription WebSocket API.
        """
        api_key = settings.DEEPGRAM_API_KEY
        if not api_key:
            print("[Deepgram] DEEPGRAM_API_KEY not set — streaming will operate in mock/pass-through mode.")
            self._is_running = True
            return True

        url = (
            "wss://api.deepgram.com/v1/listen?"
            "model=nova-2&punctuate=true&interim_results=true&"
            "smart_format=true&encoding=linear16&sample_rate=16000&channels=1"
        )
        headers = {"Authorization": f"Token {api_key}"}

        try:
            # websockets >= 14 uses additional_headers, older uses extra_headers
            try:
                self.ws = await websockets.connect(url, additional_headers=headers, ping_interval=20, ping_timeout=20)
            except TypeError:
                self.ws = await websockets.connect(url, extra_headers=headers, ping_interval=20, ping_timeout=20)
                
            self._is_running = True
            self._last_audio_at = time.monotonic()
            self._receive_task = asyncio.create_task(self._listen_loop())
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())
            print("[Deepgram] Connected to live streaming STT.")
            return True
        except Exception as e:
            print(f"[Deepgram] Connection error: {e}")
            self._is_running = False
            return False

    async def send_audio(self, chunk: bytes):
        """
        Forwards raw audio chunk (linear16, 16kHz, 1-channel) to Deepgram WebSocket.
        """
        if self.ws and self._is_running:
            try:
                self._last_audio_at = time.monotonic()
                await self.ws.send(chunk)
            except Exception as e:
                print(f"[Deepgram] Error sending audio chunk: {e}")

    async def _keepalive_loop(self):
        """
        Sends KeepAlive frames every 5s when idle so Deepgram does not close
        the connection before the user enables audio or while paused.
        """
        try:
            while self._is_running and self.ws:
                await asyncio.sleep(5)
                if not self._is_running or not self.ws:
                    break
                if time.monotonic() - self._last_audio_at >= 4.5:
                    await self.ws.send(json.dumps({"type": "KeepAlive"}))
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[Deepgram] KeepAlive error: {e}")

    async def _listen_loop(self):
        """
        Continuously receives transcription events from Deepgram.
        CRITICAL: Only invokes transcript callback — never calls LLM!
        """
        try:
            while self._is_running and self.ws:
                msg = await self.ws.recv()
                if isinstance(msg, bytes):
                    msg = msg.decode("utf-8")

                data = json.loads(msg)
                # Deepgram payload structure
                channel = data.get("channel", {})
                alternatives = channel.get("alternatives", [])
                if not alternatives:
                    continue

                transcript_text = alternatives[0].get("transcript", "").strip()
                is_final = data.get("is_final", False)

                if transcript_text:
                    await self.on_transcript(transcript_text, is_final)
        except websockets.ConnectionClosed:
            print("[Deepgram] WebSocket connection closed.")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[Deepgram] Listen loop exception: {e}")
        finally:
            self._is_running = False

    async def stop(self):
        """
        Gracefully closes Deepgram streaming connection.
        """
        self._is_running = False
        if self._keepalive_task and not self._keepalive_task.done():
            self._keepalive_task.cancel()
        if self._receive_task and not self._receive_task.done():
            self._receive_task.cancel()

        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None
        print("[Deepgram] Streaming stopped.")
