import asyncio
from array import array
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from voxbatch.audio import file_hash, write_audio
from voxbatch.catalog import read_catalog
from voxbatch.cli import main
from voxbatch.engine import RequestLimiter, run_batch
from voxbatch.models import AudioRow, Settings, Usage, Result
from voxbatch.processing import process_pcm, samples_from_pcm
from voxbatch.project import load_project, save_project
from voxbatch.provider import Speech, ProviderError
from voxbatch.storage import History, approve_audio, plan, snapshot, DestinationChanged
from voxbatch.text import pronounce, split_text, transcript_matches

PCM = array("h", [1000, -1000] * 2400).tobytes()


class FakeProvider:
    def __init__(self, *, mismatch=False, error_at=None):
        self.calls = []
        self.mismatch = mismatch
        self.error_at = error_at

    async def synthesize(self, row, settings):
        self.calls.append(row.text)
        if len(self.calls) == self.error_at:
            raise ProviderError("Fallo de segmento")
        return Speech(PCM, "Texto incorrecto" if self.mismatch else row.text,
                      Usage(input_text=5, output_audio=3, known=True))


class TextAndSettingsTests(unittest.TestCase):
    def test_numbers_and_decimal(self):
        self.assertTrue(transcript_matches("Código 150", "Código ciento cincuenta"))
        self.assertTrue(transcript_matches("Medida 10.5", "Medida diez punto cinco"))
        self.assertFalse(transcript_matches("Medida 10.5", "Medida 10 5"))
        self.assertFalse(transcript_matches("Código 150", "Código ciento cincuenta y uno"))
        self.assertFalse(transcript_matches("Escribe punto ahora", "Escribe coma ahora"))

    def test_split_and_pronunciation(self):
        text = "Primera oración. " * 35 + "Última."
        segments = split_text(text, 100)
        self.assertEqual(" ".join(segments), text.strip())
        self.assertTrue(all(0 < len(part) <= 100 for part in segments))
        self.assertEqual(pronounce("VoxBatch y VoxBatcher", (("voxbatch", "Vox batch"),)),
                         "Vox batch y VoxBatcher")

    def test_project_v1_v2(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            original = root / "old.json"
            original.write_text(json.dumps({"version": 1, "catalog": "data.csv",
                                            "settings": {"output": "audio"}}))
            self.assertEqual(load_project(original)[2].sample_rate, 24000)
            settings = Settings(root / "audio", segment_chars=100, sample_rate=48000,
                                pronunciations=(("API", "a pe i"),))
            edited = root / "new.json"
            save_project(edited, root / "data.csv", None, settings,
                         edits={"1": {"text": "Editado", "voice": "cedar", "instructions": ""}})
            _, _, loaded, edits = load_project(edited, include_edits=True)
            self.assertEqual(settings, loaded)
            self.assertEqual(edits["1"]["text"], "Editado")

    def test_corrupt_xlsx_and_long_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "bad.xlsx"
            path.write_text("not a workbook")
            with self.assertRaises(ValueError):
                read_catalog(path)
            self.assertEqual(main([str(path), "--dry-run"]), 1)
            csv = root / "long.csv"
            csv.write_text("Audio_ID,Texto\n1," + "palabra " * 1000)
            self.assertGreater(len(read_catalog(csv)[0].text), 4000)

    def test_pcm_processing(self):
        samples = array("h", [0] * 10000 + [1000, -1000] * 5000 + [0] * 10000)
        settings = Settings(Path("."), trim_silence=True, normalize_dbfs=-18)
        processed = samples_from_pcm(process_pcm(samples.tobytes(), settings))
        self.assertLess(len(processed), len(samples))
        self.assertGreater(max(processed), 1000)
        self.assertLessEqual(max(processed), 32700)


class BatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = Settings(self.root, format="wav", retries=1)
        self.row = AudioRow("id", "Hola mundo", "id")

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_external_change_during_publication(self):
        await run_batch([self.row], self.settings, FakeProvider())
        target = self.row.target(self.settings)
        updated = replace(self.row, text="Nuevo texto")
        def modify(path):
            digest = file_hash(path)
            if path.name.startswith(".voxbatch-"):
                target.write_bytes(b"archivo editado")
            return digest
        with patch("voxbatch.audio.file_hash", side_effect=modify):
            results, _ = await run_batch([updated], self.settings, FakeProvider())
        self.assertEqual(results[0].status, "blocked")
        self.assertEqual(target.read_bytes(), b"archivo editado")

    async def test_authorization_changed_and_regenerate(self):
        fake = FakeProvider()
        results, _ = await run_batch([self.row], self.settings, fake, authorized=set())
        self.assertEqual(results[0].status, "blocked")
        self.assertEqual(fake.calls, [])
        await run_batch([self.row], self.settings, fake)
        await run_batch([self.row], self.settings, fake, authorized={"id.wav"}, regenerate={"id.wav"})
        self.assertEqual(len(fake.calls), 2)

    async def test_long_text_segments_and_partial_failure(self):
        row = replace(self.row, text="Una frase con API. " * 30)
        settings = replace(self.settings, segment_chars=100, pronunciations=(("API", "a pe i"),))
        fake = FakeProvider()
        results, _ = await run_batch([row], settings, fake)
        self.assertGreater(len(fake.calls), 1)
        self.assertTrue(all(len(part) <= 100 and "API" not in part for part in fake.calls))
        self.assertEqual(results[0].status, "generated")
        self.assertEqual(results[0].usage.input_text, 5 * len(fake.calls))
        original = row.target(settings).read_bytes()
        failed = replace(row, text=row.text + "Fin.")
        results, _ = await run_batch([failed], settings, FakeProvider(error_at=2))
        self.assertEqual(results[0].status, "error")
        self.assertEqual(row.target(settings).read_bytes(), original)

    async def test_recover_interrupted_history_and_approve(self):
        target = self.row.target(self.settings)
        digest = await write_audio(PCM, target, "wav", replace=False)
        result = Result(self.row.audio_id, "review", target.name, transcript="Hola")
        with History(self.root) as history:
            history.stage(target.name, self.row.fingerprint(self.settings), digest, result)
        self.assertEqual(plan([self.row], self.settings)[0][1], "review")
        with History(self.root) as history:
            history.recover()
            self.assertIsNotNone(history.lookup(target.name))
            self.assertEqual(history.db.execute("SELECT COUNT(*) FROM publishing").fetchone()[0], 0)
        current = snapshot(target)
        approved = approve_audio(self.row, self.settings, expected=current)
        self.assertEqual(approved.status, "approved")
        self.assertEqual(plan([self.row], self.settings)[0][1], "cached")

    async def test_review_snapshot_changed(self):
        await run_batch([self.row], self.settings, FakeProvider(mismatch=True))
        path = self.row.target(self.settings)
        initial = snapshot(path)
        path.write_bytes(b"external")
        with self.assertRaises((DestinationChanged, ValueError)):
            approve_audio(self.row, self.settings, expected=initial)
        self.assertEqual(path.read_bytes(), b"external")

    async def test_wav_encoding_settings(self):
        settings = replace(self.settings, sample_rate=48000, channels=2)
        results, _ = await run_batch([self.row], settings, FakeProvider())
        self.assertEqual(results[0].status, "generated")
        with wave.open(str(self.row.target(settings)), "rb") as wav:
            self.assertEqual(wav.getframerate(), 48000)
            self.assertEqual(wav.getnchannels(), 2)

    async def test_adaptive_limiter(self):
        limiter = RequestLimiter(4, True)
        await limiter.acquire()
        await limiter.release(limited=True, delay=.01)
        self.assertEqual(limiter.limit, 2)
        for _ in range(6):
            await limiter.acquire()
            await limiter.release(success=True)
        self.assertEqual(limiter.limit, 3)
