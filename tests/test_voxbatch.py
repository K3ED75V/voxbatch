import asyncio
import base64
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave

from voxbatch.audio import ffmpeg_path, write_audio
from voxbatch.catalog import read_catalog, sanitize_filename
from voxbatch.engine import run_batch
from voxbatch.models import AudioRow, Settings, Usage
from voxbatch.provider import OpenAIRealtime, ProviderError, Speech, transcript_matches
from voxbatch.storage import plan
from voxbatch.project import save_project, load_project

PCM = bytes(4800)


class FakeProvider:
    def __init__(self, *, fail=False, transcript=None, fatal=False):
        self.calls = []
        self.fail = fail
        self.transcript = transcript
        self.fatal = fatal

    async def synthesize(self, row, settings):
        self.calls.append(row.audio_id)
        if self.fail:
            raise ProviderError("Error simulado", fatal=self.fatal, usage=Usage(uncertain=True))
        return Speech(PCM, row.text if self.transcript is None else self.transcript,
                      Usage(input_text=10, output_audio=2, known=True))


class CatalogTests(unittest.TestCase):
    def test_example_xlsx(self):
        root = Path(__file__).resolve().parents[1]
        rows = read_catalog(root / "examples" / "catalogo.xlsx")
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0].audio_id, "bienvenida")

    def test_csv_and_optional_fields(self):
        root = Path(__file__).resolve().parents[1]
        rows = read_catalog(root / "examples" / "catalogo.csv")
        self.assertEqual(rows[0].voice, "marin")
        self.assertEqual(len(rows), 5)

    def test_collisions_and_reserved_names(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.csv"
            path.write_text("Audio_ID;Texto\nA/B;Hola\na_b;Adiós", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "conflicto"):
                read_catalog(path)
        for value in ["nul", "CON.txt", "COM1", ".."]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                sanitize_filename(value)

    def test_invalid_rows_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "catalog.csv"
            path.write_text("Audio_ID,Texto,Voz\nuno,,marin\ndos,Hola,no-disponible", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Fila 2"):
                read_catalog(path)

    def test_relative_project_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = root / "catalog.csv"
            project = root / "project.json"
            settings = Settings(root / "audio", voice="cedar", overwrite=True)
            save_project(project, catalog, None, settings)
            data = json.loads(project.read_text())
            self.assertEqual(data["catalog"], "catalog.csv")
            self.assertEqual(data["settings"]["output"], "audio")
            self.assertFalse(data["settings"]["overwrite"])
            self.assertNotIn("key", data["settings"])
            selected, sheet, actual = load_project(project)
            self.assertEqual(selected, catalog)
            self.assertEqual(actual.voice, "cedar")
            self.assertEqual(actual.output, settings.output)
            self.assertIsNone(sheet)

    def test_transcript(self):
        self.assertTrue(transcript_matches("¡Hola, mundo!", "hola mundo"))
        self.assertFalse(transcript_matches("Hola mundo", "Hola"))
        self.assertFalse(transcript_matches("Hola", ""))


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.output = Path(self.temp.name) / "audio"
        self.settings = Settings(self.output, format="wav", concurrency=1, retries=1)
        self.row = AudioRow("uno", "Hola mundo", "uno")

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_incremental_generation(self):
        fake = FakeProvider()
        results, report = await run_batch([self.row], self.settings, fake)
        self.assertEqual(results[0].status, "generated")
        self.assertTrue(report.is_file())
        with wave.open(str(self.output / "uno.wav"), "rb") as audio:
            self.assertEqual(audio.getframerate(), 24000)
            self.assertEqual(audio.readframes(audio.getnframes()), PCM)
        self.assertEqual(plan([self.row], self.settings)[0][1], "cached")
        await run_batch([self.row], self.settings, fake)
        self.assertEqual(fake.calls, ["uno"])
        changed = replace(self.row, text="Nuevo texto")
        self.assertEqual(plan([changed], self.settings)[0][1], "pending")
        await run_batch([changed], self.settings, fake)
        self.assertEqual(fake.calls, ["uno", "uno"])

    async def test_external_file_protected_and_overwrite(self):
        self.output.mkdir()
        path = self.output / "uno.wav"
        path.write_bytes(b"archivo externo")
        fake = FakeProvider()
        results, _ = await run_batch([self.row], self.settings, fake)
        self.assertEqual(results[0].status, "blocked")
        self.assertEqual(path.read_bytes(), b"archivo externo")
        self.assertEqual(fake.calls, [])
        results, _ = await run_batch([self.row], replace(self.settings, overwrite=True), fake)
        self.assertEqual(results[0].status, "generated")

    async def test_failure_does_not_destroy_previous_file(self):
        await run_batch([self.row], self.settings, FakeProvider())
        path = self.output / "uno.wav"
        original = path.read_bytes()
        changed = replace(self.row, text="Texto nuevo")
        results, _ = await run_batch([changed], self.settings, FakeProvider(fail=True))
        self.assertEqual(results[0].status, "error")
        self.assertEqual(original, path.read_bytes())
        self.assertEqual(plan([changed], self.settings)[0][1], "pending")

    async def test_review_is_persisted(self):
        fake = FakeProvider(transcript="Texto diferente")
        results, _ = await run_batch([self.row], self.settings, fake)
        self.assertEqual(results[0].status, "review")
        results, _ = await run_batch([self.row], self.settings, fake)
        self.assertEqual(results[0].status, "review")
        self.assertEqual(fake.calls, ["uno"])

    async def test_cancel_and_resume(self):
        class SlowProvider(FakeProvider):
            async def synthesize(self, row, settings):
                await asyncio.sleep(20)
        event = threading.Event()
        asyncio.get_running_loop().call_later(.02, event.set)
        results, _ = await run_batch([self.row], self.settings, SlowProvider(), cancel=event)
        self.assertEqual(results[0].status, "cancelled")
        self.assertFalse((self.output / "uno.wav").exists())
        results, _ = await run_batch([self.row], self.settings, FakeProvider())
        self.assertEqual(results[0].status, "generated")

    async def test_fatal_error_stops_queue(self):
        fake = FakeProvider(fail=True, fatal=True)
        rows = [self.row, AudioRow("dos", "Adiós", "dos")]
        results, _ = await run_batch(rows, self.settings, fake)
        self.assertEqual([r.status for r in results], ["error", "cancelled"])
        self.assertEqual(fake.calls, ["uno"])

    async def test_concurrency_limit(self):
        class ConcurrentProvider(FakeProvider):
            active = 0
            peak = 0
            async def synthesize(self, row, settings):
                self.active += 1
                self.peak = max(self.peak, self.active)
                await asyncio.sleep(.02)
                self.active -= 1
                return await super().synthesize(row, settings)
        fake = ConcurrentProvider()
        rows = [AudioRow(str(i), "Hola", str(i)) for i in range(6)]
        results, _ = await run_batch(rows, replace(self.settings, concurrency=2), fake)
        self.assertEqual(fake.peak, 2)
        self.assertTrue(all(r.status == "generated" for r in results))

    async def test_format_mp3(self):
        try:
            ffmpeg_path()
        except RuntimeError:
            self.skipTest("FFmpeg no disponible")
        self.output.mkdir()
        path = self.output / "silencio.mp3"
        await write_audio(PCM, path, "mp3", replace=False)
        self.assertGreater(path.stat().st_size, 0)


class RealtimeProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_speech_protocol(self):
        data = base64.b64encode(PCM).decode()
        events = iter([
            {"type": "session.created"},
            {"type": "session.updated"},
            {"type": "response.output_audio.delta", "delta": data},
            {"type": "response.output_audio_transcript.done", "transcript": "Hola"},
            {"type": "response.done", "response": {"status": "completed",
             "usage": {"input_token_details": {"text_tokens": 3, "audio_tokens": 0},
                       "output_token_details": {"text_tokens": 2, "audio_tokens": 4}}}},
        ])
        sent = []

        class Socket:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): return False
            async def send(self, raw): sent.append(json.loads(raw))
            async def recv(self): return json.dumps(next(events))
            def __aiter__(self): return self
            async def __anext__(self):
                try:
                    event = next(events)
                except StopIteration:
                    raise StopAsyncIteration
                return json.dumps(event)

        socket = Socket()
        provider = OpenAIRealtime("local-test-key")
        result = await provider._request(lambda *a, **kw: socket, "", AudioRow("a", "Hola", "a"),
                                         Settings(Path("."), format="wav"))
        self.assertEqual(result.pcm, PCM)
        self.assertEqual(result.transcript, "Hola")
        self.assertEqual(result.usage.output_audio, 4)
        self.assertEqual(sent[0]["session"]["audio"]["output"]["format"]["rate"], 24000)
        self.assertEqual([event["type"] for event in sent],
                         ["session.update", "conversation.item.create", "response.create"])


if __name__ == "__main__":
    unittest.main()
