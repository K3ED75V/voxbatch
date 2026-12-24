import asyncio
import errno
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
        return hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else _hash(stream)


def _hash(stream):
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(65536), b""):
        digest.update(chunk)
    return digest.hexdigest()


async def write_audio(pcm, target, fmt, *, replace):
    """Publica un archivo completo únicamente después de codificarlo."""
    if not pcm or len(pcm) % 2:
        raise ValueError("Audio PCM vacío o incompleto.")
    fd, temporary = tempfile.mkstemp(prefix=".voxbatch-", suffix="." + fmt, dir=target.parent)
    os.close(fd)
    temporary = Path(temporary)
    try:
        if fmt == "wav":
            with wave.open(str(temporary), "wb") as output:
                output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                output.writeframes(pcm)
        else:
            options = {"creationflags": 0x08000000} if os.name == "nt" else {}
            process = await asyncio.create_subprocess_exec(
                ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y",
                "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "pipe:0",
                "-codec:a", "libmp3lame", "-b:a", "96k", str(temporary),
                stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, **options)
            try:
                _, stderr = await asyncio.wait_for(process.communicate(pcm), timeout=60)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                if process.returncode is None:
                    process.kill()
                await process.wait()
                raise
            if process.returncode:
                raise RuntimeError("No se pudo codificar el MP3: " + stderr.decode(errors="replace").strip())
        if not temporary.stat().st_size:
            raise RuntimeError("El archivo está vacío.")
        digest = file_hash(temporary)
        if replace:
            temporary.replace(target)
        else:
            # No reemplaza destinos creados durante la generación.
            if os.name == "nt":
                temporary.rename(target)
            else:
                try:
                    os.link(temporary, target)
                except OSError as exc:
                    if exc.errno not in (errno.EPERM, errno.ENOTSUP, errno.ENOSYS, errno.EXDEV):
                        raise
                    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    os.close(fd)
                    try:
                        temporary.replace(target)
                    except OSError:
                        target.unlink(missing_ok=True)
                        raise
        return digest
    finally:
        temporary.unlink(missing_ok=True)
