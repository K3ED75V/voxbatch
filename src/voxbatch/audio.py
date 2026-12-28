import asyncio
import hashlib
import os
from pathlib import Path
import shutil
import tempfile
import wave

from .models import RATE


def ffmpeg_path():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError, OSError):
        exe = shutil.which("ffmpeg")
        if exe:
            return exe
        raise RuntimeError("No se encontró FFmpeg. Instala imageio-ffmpeg o añade FFmpeg al PATH.") from None


def file_hash(path):
    with path.open("rb") as stream:
        if hasattr(hashlib, "file_digest"):
            return hashlib.file_digest(stream, "sha256").hexdigest()
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
        return digest.hexdigest()


def needs_ffmpeg(settings):
    return settings.format == "mp3" or settings.sample_rate != RATE or settings.channels != 1


def sync_directory(path):
    if os.name != "nt":
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass


async def write_audio(pcm, target, fmt, *, replace, settings=None, before_publish=None):
    """Codifica, sincroniza y revalida el destino antes de publicarlo."""
    if not pcm or len(pcm) % 2:
        raise ValueError("Audio PCM vacío o incompleto.")
    if fmt not in ("wav", "mp3"):
        raise ValueError("Formato no válido.")
    rate = settings.sample_rate if settings else RATE
    channels = settings.channels if settings else 1
    bitrate = settings.bitrate if settings else 96
    fd, temporary = tempfile.mkstemp(prefix=".voxbatch-", suffix="." + fmt, dir=target.parent)
    os.close(fd)
    temporary = Path(temporary)
    try:
        if fmt == "wav" and rate == RATE and channels == 1:
            with wave.open(str(temporary), "wb") as output:
                output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                output.writeframes(pcm)
        else:
            options = {"creationflags": 0x08000000} if os.name == "nt" else {}
            codec = ["-codec:a", "libmp3lame", "-b:a", f"{bitrate}k"] if fmt == "mp3" else ["-codec:a", "pcm_s16le"]
            process = await asyncio.create_subprocess_exec(
                ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0",
                "-ar", str(rate), "-ac", str(channels), *codec, str(temporary),
                stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options)
            try:
                _, stderr = await asyncio.wait_for(process.communicate(pcm), timeout=120)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                if process.returncode is None:
                    process.kill()
                await process.wait()
                raise
            if process.returncode:
                raise RuntimeError("No se pudo codificar el audio: " + stderr.decode(errors="replace").strip())
        if not temporary.stat().st_size:
            raise RuntimeError("El archivo está vacío.")
        with temporary.open("r+b") as stream:
            os.fsync(stream.fileno())
        digest = file_hash(temporary)
        if before_publish:
            before_publish(digest)
        if replace:
            temporary.replace(target)
        elif os.name == "nt":
            temporary.rename(target)
        else:
            # Si el sistema no admite enlaces duros, se falla sin tocar el destino.
            os.link(temporary, target)
        sync_directory(target.parent)
        return digest
    finally:
        temporary.unlink(missing_ok=True)
