# VoxBatch

VoxBatch convierte catálogos de Excel y CSV en archivos de audio MP3 y WAV con OpenAI. Permite generar voces por lotes, previsualizar registros y reutilizar configuraciones de locución.

## Requisitos

- Python 3.10 o posterior (se recomienda Python 3.12), con pip y venv.
- Windows, macOS o Linux con soporte para las dependencias de Python.
- Conexión a Internet.
- Una clave de API de [OpenAI Platform](https://platform.openai.com/) con facturación activa y acceso al modelo de voz configurado. El modelo predeterminado es `gpt-realtime-2.1-mini`.

## Instalación

Abre una terminal en la carpeta raíz de VoxBatch y sigue las instrucciones para tu sistema operativo.

### Windows

En PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[desktop]"
```

Si no tienes el lanzador `py`, utiliza `python -m venv .venv` con una versión compatible de Python.

### macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[desktop]"
```

### Linux

En Ubuntu y distribuciones derivadas, instala las bibliotecas necesarias para Python y Qt:

```bash
sudo apt update
sudo apt install python3 python3-venv libegl1 libgl1 libxkbcommon-x11-0 \
  libxcb-cursor0 libxcb-xinerama0 libxcb-keysyms1 libxcb-icccm4 \
  libxcb-image0 libxcb-render-util0 libxcb-xkb1 libpulse0 libdbus-1-3 \
  libwayland-client0 libwayland-cursor0 libwayland-egl1
```

En otras distribuciones, utiliza los paquetes equivalentes. Después, crea el entorno virtual e instala las dependencias:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[desktop]"
```

## Ejecutar VoxBatch

Con el entorno virtual activado, ejecuta:

```bash
python -m voxbatch
```

Cuando abras una nueva terminal, activa nuevamente el entorno virtual antes de ejecutar VoxBatch. No es necesario reinstalar las dependencias.

También puedes ejecutar el programa sin activar el entorno:

- Windows: `.\.venv\Scripts\python.exe -m voxbatch`
- macOS y Linux: `.venv/bin/python -m voxbatch`

Si PowerShell impide la activación del entorno, instala las dependencias con `.\.venv\Scripts\python.exe -m pip install -e ".[desktop]"` y utiliza el comando directo de Windows.

## Uso

1. Introduce tu clave en el campo **API key**.
2. Pulsa **Seleccionar catálogo** y abre un archivo XLSX o CSV. En Excel, selecciona la hoja correspondiente.
3. Configura la voz, las instrucciones de locución, el formato y la carpeta de destino.
4. Si deseas escuchar una muestra, selecciona un registro y pulsa **Previsualizar voz**.
5. Revisa la estimación de consumo, pulsa **Generar audios** y confirma la generación.
6. Consulta los resultados con **Abrir carpeta** y **Abrir reporte**.

Utiliza **Guardar proyecto** y **Abrir proyecto** para reutilizar un catálogo y su configuración. La clave de API no se incluye en los proyectos.

La previsualización y la generación utilizan la API de OpenAI y pueden generar cargos.

## Uso desde la terminal

Puedes utilizar el programa sin interfaz gráfica. Si solo necesitas el modo de terminal, instala las dependencias con `python -m pip install -e .` dentro del entorno virtual.

Para validar un catálogo y estimar el consumo sin consultar la API:

```bash
python -m voxbatch examples/catalogo.csv --dry-run
```

Para generar audio, configura la variable de entorno `OPENAI_API_KEY` y ejecuta:

```bash
python -m voxbatch examples/catalogo.csv --output audio --format mp3
```

Consulta las opciones disponibles con:

```bash
python -m voxbatch --help
```

## Formato del catálogo

Se admiten archivos `.xlsx` y `.csv`. En CSV, utiliza codificación UTF-8 y separa las columnas con comas, punto y coma o tabulaciones.

| Columna | Descripción |
| --- | --- |
| `Audio_ID` | Identificador único para nombrar el archivo de audio. Obligatorio. |
| `Texto` | Texto que se desea locutar. Obligatorio; máximo 4000 caracteres. |
| `Voz` | Voz opcional que reemplaza la configuración general. |
| `Instrucciones` | Instrucciones opcionales de locución; máximo 2000 caracteres. |

Ejemplo de catálogo CSV:

```csv
Audio_ID,Texto,Voz,Instrucciones
bienvenida,Bienvenido a nuestro servicio.,marin,Tono cordial.
despedida,Gracias por utilizar nuestro servicio.,,
```

Encontrarás catálogos de ejemplo en [examples/](examples/). Utiliza identificadores únicos y guárdalos como texto en Excel para conservar los ceros iniciales.

## Archivos, consumo y privacidad

- Los audios se guardan en la carpeta de destino junto con su historial local y los reportes CSV.
- VoxBatch reutiliza los audios intactos cuya configuración no ha cambiado y regenera los que necesitan actualizarse. Los archivos externos o modificados se protegen salvo que actives **Permitir sobrescribir archivos**.
- El formato MP3 requiere FFmpeg. La dependencia `imageio-ffmpeg` normalmente proporciona el ejecutable necesario; si no está disponible, instala FFmpeg y añádelo al PATH. Para generar WAV no se requiere FFmpeg.
- Las estimaciones son orientativas. Consulta tu facturación de OpenAI y sus [tarifas](https://openai.com/api/pricing/) para conocer el costo definitivo.
- Los textos se envían a OpenAI para generar las voces. El historial y las transcripciones se conservan localmente. Revisa los audios antes de utilizarlos e informa a los destinatarios de que las voces se generan mediante inteligencia artificial.

La clave de API se mantiene en memoria. Si pulsas **Guardar clave**, se almacena en el llavero seguro del sistema, cuando está disponible. Puedes eliminarla mediante **Olvidar clave**. También es posible utilizar la variable de entorno `OPENAI_API_KEY`.

## Licencia

VoxBatch se distribuye bajo la licencia [MIT](LICENSE). Consulta las [licencias de componentes externos](THIRD_PARTY.md).
