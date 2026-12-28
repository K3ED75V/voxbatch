# VoxBatch

VoxBatch convierte catálogos CSV y Excel en locuciones MP3 o WAV con OpenAI. Permite generar audios por lotes, revisar las transcripciones y reutilizar proyectos, sin volver a generar archivos intactos.

## Requisitos

- Python 3.10 o posterior (se recomienda 3.12).
- Windows, macOS o Linux.
- Una clave de [OpenAI Platform](https://platform.openai.com/) con facturación y acceso a `gpt-realtime-2.1-mini`.
- Conexión a Internet. FFmpeg se instala normalmente mediante `imageio-ffmpeg`.

## Instalación

Desde la carpeta del proyecto, crea el entorno y activa la instalación.

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"
.\.venv\Scripts\python.exe -m voxbatch
```

**macOS / Linux**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[desktop]"
.venv/bin/python -m voxbatch
```

En Ubuntu, si Qt no inicia, instala las bibliotecas del sistema necesarias:

```bash
sudo apt install libegl1 libgl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-xinerama0 libxcb-keysyms1 libxcb-icccm4 libxcb-image0 libxcb-render-util0 libxcb-xkb1 libpulse0 libdbus-1-3
```

Para usar solo la terminal, instala con `python -m pip install -e .` dentro del entorno virtual.

## Uso

1. Abre un catálogo y configura la clave de API, voz, instrucciones y destino.
2. Busca, filtra o selecciona los registros que necesitas. Puedes editar su texto, voz e instrucciones directamente desde **Editar** o con doble clic.
3. En **Procesamiento de audio**, ajusta el bitrate, frecuencia, canales, nivel RMS, recorte de silencios, segmentación y diccionario de pronunciación.
4. Previsualiza un registro o genera todos los audios pendientes. **Generar selección** procesa únicamente los seleccionados; **Regenerar** vuelve a generar también los audios que ya están en el historial.
5. Escucha los resultados y compara las transcripciones en **Revisar audio**. La aprobación manual se conserva en el historial.
6. Guarda el proyecto para reutilizar su configuración y las ediciones de los registros. El catálogo original no se modifica.

La generación utiliza concurrencia adaptativa frente a límites de la API. Si se interrumpe un lote, vuelve a ejecutarlo para continuar con los pendientes.

## Formato del catálogo

Archivos `.xlsx` o `.csv` en UTF-8 (comas, punto y coma o tabulaciones).

| Columna | Descripción |
| --- | --- |
| `Audio_ID` | Identificador único y nombre del archivo. Obligatorio. |
| `Texto` | Texto a locutar. Obligatorio; hasta 100 000 caracteres, divididos automáticamente en segmentos. |
| `Voz` | Voz opcional que sustituye la voz global. |
| `Instrucciones` | Estilo opcional del registro (máximo 2000 caracteres). |

```csv
Audio_ID,Texto,Voz,Instrucciones
bienvenida,Bienvenido a nuestro servicio.,marin,Tono cordial.
despedida,Gracias por utilizar nuestro servicio.,,
```

Consulta [examples/](examples/) para más ejemplos. En Excel conserva los identificadores con ceros iniciales como texto.

El diccionario de pronunciación utiliza una regla por línea, por ejemplo `VoxBatch=Vox batch`. Los términos se sustituyen antes de enviar el texto al modelo.

## Terminal

Configura la variable de entorno `OPENAI_API_KEY` para generar audio.

```bash
# Validar sin consultar la API
python -m voxbatch examples/catalogo.csv --dry-run

# Generar con ajustes de audio
python -m voxbatch examples/catalogo.csv --output audio --format mp3 --bitrate 128 --normalize -18 --trim-silence

# Consultar todos los parámetros
python -m voxbatch --help
```

Usa `--yes` para confirmar el consumo en ejecuciones automatizadas.

## Archivos, costos y privacidad

- Los audios, el historial SQLite y los reportes CSV se guardan en el destino. Los archivos externos o modificados se protegen salvo autorización de sobrescritura.
- Los proyectos anteriores son compatibles. Al guardar, se utiliza el formato actualizado, que conserva las ediciones y los ajustes avanzados. Las claves de API nunca se guardan en los proyectos.
- Para publicar archivos nuevos, usa una carpeta en un sistema de archivos local compatible con enlaces duros (Linux/macOS) o renombrado seguro (Windows). La transcripción automática no garantiza una lectura exacta. Revisa el resultado antes de publicarlo.
- Las previsualizaciones, reintentos y segmentos pueden generar cargos. Consulta las [tarifas de OpenAI](https://openai.com/api/pricing/).
- Los textos se envían a OpenAI. El historial y las transcripciones se conservan localmente. Informa a los destinatarios de que las voces son generadas por IA.
- La clave se mantiene en memoria o se guarda en el llavero seguro del sistema si lo autorizas.

## Versión 0.2.0

- Planificación optimizada, revalidación de archivos y recuperación del historial.
- Procesamiento de audio avanzado, pronunciaciones, segmentación y comparación de transcripciones.
- Interfaz reorganizada, tabla virtualizada, edición y selección de registros, aprobación y reproductor integrado.

## Licencia

[MIT](LICENSE). Consulta las [licencias de terceros](THIRD_PARTY.md).
