import asyncio
from dataclasses import replace
import random
import threading

from .audio import ffmpeg_path, needs_ffmpeg, write_audio
from .catalog import sanitize_filename
from .models import Result, Usage
from .processing import process_pcm
from .provider import ProviderError
from .storage import (DestinationChanged, DirectoryIndex, History, classify, name_key,
                      new_run_id, output_lock, report, snapshot, verify_destination)
from .text import pronounce, split_text, transcript_matches


class RequestLimiter:
    """Reduce temporalmente la concurrencia y comparte la espera de rate limits."""
    def __init__(self, limit, adaptive):
        self.maximum = self.limit = limit
        self.adaptive = adaptive
        self.active = self.successes = 0
        self.until = 0.0
        self.condition = asyncio.Condition()

    async def acquire(self):
        while True:
            async with self.condition:
                delay = self.until - asyncio.get_running_loop().time()
                if self.active < self.limit and delay <= 0:
                    self.active += 1
                    return
                try:
                    await asyncio.wait_for(self.condition.wait(), max(.05, delay) if delay > 0 else 1)
                except asyncio.TimeoutError:
                    pass

    async def release(self, *, success=False, limited=False, delay=0):
        async with self.condition:
            self.active -= 1
            if limited:
                self.until = max(self.until, asyncio.get_running_loop().time() + delay)
                self.successes = 0
                if self.adaptive:
                    self.limit = max(1, self.limit // 2)
            elif success and self.adaptive:
                self.successes += 1
                if self.successes >= self.limit * 3:
                    self.limit = min(self.maximum, self.limit + 1)
                    self.successes = 0
            self.condition.notify_all()


async def run_batch(rows, settings, provider, *, progress=None, cancel=None,
                    authorized=None, regenerate=None):
    """Genera registros autorizados y publica cada audio completo."""
    rows = list(rows)
    names = set()
    for row in rows:
        if sanitize_filename(row.audio_id) != row.filename:
            raise ValueError("Nombre de archivo no válido: " + row.audio_id)
        key = name_key(row.target(settings).name)
        if key in names:
            raise ValueError("Hay nombres de audio duplicados.")
        names.add(key)
    authorized = None if authorized is None else set(authorized)
    regenerate = set(regenerate or ())
    cancel = cancel or threading.Event()
    run_id = new_run_id()
    results = {}
    halt = asyncio.Event()
    limiter = RequestLimiter(settings.concurrency, settings.adaptive)
    if needs_ffmpeg(settings):
        ffmpeg_path()

    with output_lock(settings.output), History(settings.output) as history:
        history.recover()
        directory = DirectoryIndex(settings.output)
        queue = asyncio.Queue()
        for index, row in enumerate(rows):
            queue.put_nowait((index, row))

        def finish(index, result):
            history.log(run_id, result, settings.model)
            results[index] = result
            if progress:
                progress(index, result)

        async def generate(row):
            target = row.target(settings)
            filename = target.name
            usage = Usage()
            attempts = 0
            transcript_parts = []
            pcm_parts = []
            bytes_total = 0
            warnings = []
            try:
                initial = snapshot(target)
                state, detail, transcript = classify(row, settings, history, directory, current=initial)
                if filename in regenerate and state in ("cached", "review"):
                    state = "pending"
                if state != "pending":
                    return Result(row.audio_id, state, filename, detail, transcript)
                if authorized is not None and filename not in authorized:
                    return Result(row.audio_id, "blocked", filename,
                                  "El registro necesita una nueva confirmación de generación.")
                spoken = pronounce(row.text, settings.pronunciations)
                if len(spoken) > 200_000:
                    raise ValueError("El diccionario expandió demasiado el texto.")
                parts = split_text(spoken, settings.segment_chars)
                for number, part in enumerate(parts, 1):
                    part_row = replace(row, text=part)
                    for attempt in range(1, settings.retries + 1):
                        if cancel.is_set() or halt.is_set():
                            return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.",
                                          attempts=attempts, usage=usage)
                        await limiter.acquire()
                        attempts += 1
                        try:
                            if cancel.is_set() or halt.is_set():
                                await limiter.release()
                                return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.",
                                              attempts=attempts - 1, usage=usage)
                            speech = await provider.synthesize(part_row, settings)
                        except ProviderError as exc:
                            usage.add(exc.usage)
                            if exc.fatal:
                                halt.set()
                            delay = min(2 ** attempt, 20) + random.random()
                            await limiter.release(limited=exc.rate_limited, delay=delay)
                            if not exc.retryable or exc.fatal or attempt == settings.retries:
                                return Result(row.audio_id, "error", filename,
                                              f"Segmento {number}/{len(parts)}: {exc}",
                                              attempts=attempts, usage=usage)
                            await asyncio.sleep(delay)
                            continue
                        except BaseException:
                            await limiter.release()
                            raise
                        else:
                            await limiter.release(success=True)
                            usage.add(speech.usage)
                        if cancel.is_set():
                            return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.",
                                          attempts=attempts, usage=usage)
                        if not speech.pcm or len(speech.pcm) % 2:
                            raise ValueError("Audio PCM vacío o incompleto.")
                        bytes_total += len(speech.pcm)
                        if bytes_total > 256 * 1024 * 1024:
                            raise ValueError("El audio acumulado supera 256 MiB; divide el registro.")
                        pcm_parts.append(await asyncio.to_thread(process_pcm, speech.pcm, settings))
                        transcript_parts.append(speech.transcript)
                        if not transcript_matches(part, speech.transcript):
                            warnings.append(f"Segmento {number}: la transcripción difiere del texto.")
                        if speech.warning:
                            warnings.append(f"Segmento {number}: {speech.warning}")
                        break
                result = Result(row.audio_id, "review" if warnings else "generated", filename,
                                " ".join(warnings), " ".join(transcript_parts), attempts, usage)

                def before_publish(digest):
                    if cancel.is_set():
                        raise asyncio.CancelledError
                    verify_destination(target, initial)
                    history.stage(filename, row.fingerprint(settings), digest, result)
                    # Verificación final tras registrar el diario de publicación.
                    verify_destination(target, initial)

                digest = await write_audio(b"".join(pcm_parts), target, settings.format,
                                           replace=initial is not None, settings=settings,
                                           before_publish=before_publish)
                directory.add(filename)
                history.save_audio(filename, row.fingerprint(settings), digest, result)
                return result
            except asyncio.CancelledError:
                usage.uncertain = True
                return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.",
                              attempts=attempts, usage=usage)
            except (DestinationChanged, FileExistsError) as exc:
                return Result(row.audio_id, "blocked", filename, str(exc), attempts=attempts, usage=usage)
            except Exception as exc:
                return Result(row.audio_id, "error", filename, str(exc), attempts=attempts, usage=usage)

        async def worker():
            while not cancel.is_set() and not halt.is_set():
                try:
                    index, row = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                try:
                    finish(index, await generate(row))
                finally:
                    queue.task_done()

        tasks = [asyncio.create_task(worker()) for _ in range(min(settings.concurrency, len(rows)))]
        gather = asyncio.gather(*tasks)
        try:
            while not gather.done():
                if cancel.is_set():
                    for task in tasks:
                        task.cancel()
                    break
                await asyncio.wait({gather}, timeout=.2)
            await gather
        except asyncio.CancelledError:
            cancel.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        finally:
            for index, row in enumerate(rows):
                if index not in results:
                    finish(index, Result(row.audio_id, "cancelled", row.target(settings).name,
                                         "Sin procesar; vuelve a ejecutar para continuar."))
        ordered = [results[i] for i in range(len(rows))]
        path = report(settings.output, run_id, ordered, settings.model)
        return ordered, path
