import asyncio
import random
import threading

from .audio import ffmpeg_path, write_audio
from .models import Result, Usage
from .provider import ProviderError, transcript_matches
from .storage import History, classify, new_run_id, output_lock, report


async def run_batch(rows, settings, provider, *, progress=None, cancel=None):
    """Procesa una cola acotada y conserva cada resultado antes de avanzar."""
    cancel = cancel or threading.Event()
    run_id = new_run_id()
    results = {}
    halt = asyncio.Event()
    if settings.format == "mp3":
        ffmpeg_path()

    with output_lock(settings.output), History(settings.output) as history:
        queue = asyncio.Queue()
        for index, row in enumerate(rows):
            queue.put_nowait((index, row))

        def finish(index, result):
            history.log(run_id, result, settings.model)
            results[index] = result
            if progress:
                progress(index, result)

        async def generate(index, row):
            target = row.target(settings)
            filename = target.name
            state, detail, transcript = classify(row, settings, history)
            if state != "pending":
                return Result(row.audio_id, state, filename, detail, transcript)
            usage = Usage()
            for attempt in range(1, settings.retries + 1):
                try:
                    if cancel.is_set() or halt.is_set():
                        return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.", attempts=attempt-1, usage=usage)
                    speech = await provider.synthesize(row, settings)
                    usage.add(speech.usage)
                    if cancel.is_set():
                        return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.", attempts=attempt, usage=usage)
                    matches = transcript_matches(row.text, speech.transcript)
                    result = Result(row.audio_id, "generated" if matches else "review", filename,
                                    "" if matches else "La transcripción difiere del texto; revisa el audio.",
                                    speech.transcript, attempt, usage)
                    # Revalida el destino después de la solicitud, antes de publicar.
                    current, _, _ = classify(row, settings, history)
                    if current != "pending":
                        return Result(row.audio_id, "blocked", filename, "El destino cambió durante la generación.",
                                      attempts=attempt, usage=usage)
                    digest = await write_audio(speech.pcm, target, settings.format, replace=target.exists())
                    history.save_audio(filename, row.fingerprint(settings), digest, result)
                    return result
                except asyncio.CancelledError:
                    usage.uncertain = True
                    return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.", attempts=attempt, usage=usage)
                except ProviderError as exc:
                    usage.add(exc.usage)
                    if exc.fatal:
                        halt.set()
                    if not exc.retryable or exc.fatal or attempt == settings.retries:
                        return Result(row.audio_id, "error", filename, str(exc), attempts=attempt, usage=usage)
                    try:
                        await asyncio.sleep(min(2 ** attempt, 20) + random.random())
                    except asyncio.CancelledError:
                        return Result(row.audio_id, "cancelled", filename, "Procesamiento detenido.", attempts=attempt, usage=usage)
                except Exception as exc:
                    return Result(row.audio_id, "error", filename, str(exc), attempts=attempt, usage=usage)
            return Result(row.audio_id, "error", filename, "No se completó el audio.", usage=usage)

        async def worker():
            while not cancel.is_set() and not halt.is_set():
                try:
                    index, row = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                try:
                    try:
                        result = await generate(index, row)
                    except Exception as exc:
                        result = Result(row.audio_id, "error", row.target(settings).name, str(exc))
                    finish(index, result)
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
