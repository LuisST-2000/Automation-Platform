# Plataforma de automatizaciones

Base común en Python para distintos proyectos. El primer flujo es
`chatbot_documents`: inventariar carpetas de SharePoint/OneDrive empresarial,
versionar documentos, generar Markdown y DOCX y sincronizar fuentes de Inca/HubAI.

## Estructura

```text
config/
  general.json
  projects.json
src/automation_platform/
  core/                      configuración, almacenamiento y registros
  connectors/                Microsoft Graph e Inca
  documents/                 extracción y transformación
  projects/chatbot_documents/
    config.py                carga de perfiles y opciones del proyecto
    pipeline.py              coordinación para consola y Airflow
    state.py                 estado persistente y versiones en JSON
    stage_results.py         validación de resultados entre tareas
    stages/
      inventory.py           listado de carpetas y archivos
      download.py            descarga de originales y metadata general
      prepare.py             preparación y versionado de Markdown y Word
      plan.py                cálculo de cambios para Inca
      sync.py                publicación y reconciliación en Inca
dags/chatbot_documents.py    programación por perfil
tests/                      pruebas de conectores y proyectos
```

La [guía de chatbot_documents](src/automation_platform/projects/chatbot_documents/README.md)
explica las responsabilidades de cada módulo y el recorrido del flujo. Las funciones
`run_pipeline` y `run_stage` permanecen en `pipeline.py`: los comandos manuales y las
tareas de Airflow mantienen sus nombres y argumentos. Cada archivo en `stages/`
expone su función `run_<etapa>` y contiene los auxiliares de esa misma operación.

Se reutilizaron las credenciales generales y los cuatro perfiles existentes.
La configuración usa JSON como estándar: `general.json` contiene opciones comunes
y `projects.json` agrupa todos los proyectos y sus perfiles, sin archivos por área.
La lectura se centraliza en `core.config.read_json`, usando la biblioteca estándar
de Python. Se mantienen los controles de credenciales, rutas, tipos e identificadores
únicos para proteger las fuentes y los documentos publicados.
La consola se define únicamente en `cli.py`. El procesamiento utiliza el formato
actual de configuración y un único recorrido de carpetas, `GraphClient.iter_items`.

## Instalar y comenzar

Requiere Python 3.10 o superior. Si ya tienes un entorno .venv válido, en Windows puedes usar su ejecutable directamente:

```powershell
.\.venv\Scripts\python.exe -m automation_platform documents --list-profiles
```

Para instalar o actualizar en otro entorno Python:

```powershell
python -m pip install -r requirements.txt
python -m automation_platform documents --list-profiles
python -m automation_platform documents --profile front_desk_inventory --resolve-only
python -m automation_platform documents --profile front_desk_inventory --stage inventory
python -m automation_platform documents --profile front_desk_inventory --stage download
python -m automation_platform documents --profile front_desk_inventory --stage prepare
```

También se instala el comando `automation-platform`, con los mismos argumentos.
Las credenciales Graph continúan en `.env`. Las variables del entorno tienen
prioridad sobre el archivo, sin modificar el entorno del proceso al cargarlo.
Los enlaces reales permanecen en las variables de carpeta que ya utilizabas.
Usa **Compartir > Copiar vínculo**, no una URL de la vista del navegador.

`--config` permite indicar otro `general.json`; su archivo `projects.json` debe
estar en el mismo directorio. `--env-file` permite elegir otro archivo de secretos.
Para una instalación fuera de este checkout, define `AUTOMATION_ROOT` con la ruta
absoluta que contiene `config/`, o proporciona `--config` explícitamente.

## Configurar un área

Los cuatro perfiles conservan sus nombres:
`front_desk_inventory`, `customer_experience_inventory`, `logistics_inventory`
y `ayb_inventory`. Se editan dentro de
`chatbot_documents.profiles` en `config/projects.json`. Ejemplo de estructura:

```json
{
  "chatbot_documents": {
    "profiles": {
      "front_desk_inventory": {
        "area": "front_desk",
        "schedule": null,
        "timezone": "America/Lima",
        "sources": [
          {
            "id": "front_desk_documents",
            "folder_url_env": "GRAPH_FRONT_DESK_FOLDER_URL",
            "drive_id": "",
            "folder_path": ""
          }
        ],
        "targets": []
      }
    }
  }
}
```

Un perfil admite varias fuentes. Cada fuente tiene un `id` estable y usa un enlace
mediante `folder_url_env`, un `folder_url` directo o `drive_id` y `folder_path`.
La ruta es relativa a la unidad; vacía indica la raíz. `recursive` es `true` por defecto.
Los nombres de área, perfil y fuente usan letras minúsculas, números, guiones o
guiones bajos y comienzan con una letra. Si cambias de carpeta o de política de
recorrido, asigna un nuevo ID de fuente: un origen distinto no hereda autorización
para borrar documentos del anterior.

Para otra área, agrega un perfil dentro de `chatbot_documents.profiles` en
`config/projects.json`. Para otro proyecto, agrega una clave al mismo archivo,
por ejemplo `price_monitoring`, con sus propios perfiles. Cada flujo lee únicamente
el bloque de su proyecto. `config/general.json` conserva almacenamiento y opciones
comunes; `.env` conserva las credenciales.
Los proyectos nuevos tendrán sus propios módulos y configuraciones, reutilizando
`core/` y `connectors/`. No se crearon módulos vacíos de scraping.

## Inventario y versiones

`inventory` registra carpetas, archivos, IDs, rutas, tamaños, fechas, eTags y MIME.
Solo se actualiza el catálogo cuando termina la exploración de todas las fuentes.
`download` guarda los originales de cualquier formato excepto audio y video, sin convertirlos
ni publicarlos en Inca. En los comandos manuales, `prepare`, `plan` y `sync`
ejecutan las etapas anteriores una sola vez. Reutilizan los originales guardados
cuando su eTag y hash siguen siendo válidos. En Airflow cada tarea ejecuta solo
su propia etapa y recibe los resultados anteriores mediante una referencia.

### Descargar originales

```powershell
.\.venv\Scripts\python.exe -m automation_platform documents --profile customer_experience_inventory --stage download
```

Esta etapa admite Excel, Word, PDF, presentaciones, imágenes, archivos comprimidos y
archivos sin extensión. El audio y el video se excluyen por extensión conocida, sin
distinguir mayúsculas, o por MIME `audio/*` y `video/*`. También se omiten contenedores
como MP4 que solo tengan audio. Este filtro se aplica tanto a download como a prepare,
incluso si el archivo tiene una extensión de documento pero su MIME indica multimedia.
Los archivos admitidos se guardan, no se ejecutan.
El límite `max_bytes` del perfil se conserva: por defecto 100 MB por archivo; puedes
ajustarlo en `config/projects.json`. Se admiten originales vacíos para conservarlos,
aunque no se pueden transformar en documentos con texto.

Los originales nuevos quedan en
`data/chatbot_documents/<area>/<perfil>/<area>_documents/`.
Todos los originales quedan juntos, por ejemplo `Encuesta.xlsx`, sin subcarpetas
por documento. Un solo `metadata.json` registra los documentos y sus versiones,
con nombre remoto, fuente, ruta local, eTag, SHA-256 y fechas.
Cada entrada incluye `source` con los metadatos del inventario actual; los campos
de versión y hash corresponden a cada versión registrada.
Los nombres originales se conservan exactamente, sin sufijos, sustituciones ni
recortes. Una actualización del mismo documento reemplaza su archivo local después
de completar y verificar la descarga. El catálogo conserva los hashes y fechas
anteriores; las versiones ya preparadas conservan sus artefactos en `processed`.
En el índice, `is_current` identifica la versión actual. Las versiones históricas
usan `local_path: null`, ya que el original local se reemplaza al actualizarlo.
Si dos documentos distintos tienen el mismo nombre, se registra un error sin
sobrescribirlos ni renombrarlos. El nombre `metadata.json` está reservado para el
índice general; una fuente con ese nombre también genera un error. Los nombres
que no pueden guardarse tal cual en Windows se reportan como errores.

La consola devuelve `download_directory`, `download_metadata_path` (índice general)
y `download_manifest_path`. Este último
apunta a `downloads.json`, con nombre, ruta de origen, ruta local, SHA-256 y estado:
`downloaded`, `unchanged` o `skipped_media`. El contador `skipped_media` indica los
archivos multimedia omitidos. Repetir la etapa reutiliza originales válidos y
recupera los archivos locales dañados.

En `prepare`, `plan` y `sync`, `downloaded` cuenta los originales descargados,
`download_reused` los originales reutilizados y `unchanged` los documentos preparados
sin cambios. En `download`, `unchanged` cuenta los originales reutilizados.

El registro `original_downloads` se conserva en el catálogo JSON, sin reiniciar el estado existente. Las descargas no se registran como documentos
preparados para Inca. Si falla una descarga, el original anterior se conserva y el
manifiesto mantiene los archivos completados antes del error.

### Preparar documentos

`prepare` admite TXT y MD en UTF-8, PDF, DOCX, XLSX y PPTX.
PDF y Office se convierten con Docling 2.156.0; TXT/MD se leen directamente.
Las salidas son `content.md` y `document.docx`. El Word contiene el mismo Markdown
como texto literal: mantiene `#` de encabezados, listas y tablas con `|`.
No se genera un Excel de salida, palabras clave ni la estructura artificial
HOTEL/CATEGORIA/CONTEXTO/KEYWORDS/DESCRIPCION. Los datos originales que tengan esos
nombres se conservan como contenido del documento.

Docling mantiene el orden y las tablas que reconoce. En XLSX se añaden encabezados
con los nombres de las hojas que tienen contenido exportable. Se usan los valores
guardados en el libro: no se ejecutan macros ni se recalculan fórmulas. Si faltan
resultados calculados, recalcula y guarda el original con Excel antes de procesarlo.
Los PDF usan detección de tablas y OCR local en español con RapidOCR sobre CPU.
Los modelos no envían los documentos a servicios externos. Su descarga inicial sí
requiere acceso a los repositorios públicos de modelos, salvo que se precarguen.
El OCR configurado se aplica a PDF; no se aplica a imágenes incrustadas en Office.

Solo se aceptan conversiones completas de Docling. Un resultado parcial o sin texto
legible produce un error y no se publica. Los formatos no admitidos, como DOC/XLS/PPT
antiguos, se conservan descargados y quedan `unsupported`; audio y video se omiten.
Un resultado `unsupported` no significa que falló la descarga: consulta
`download_manifest_path` para obtener su ruta local.

Actualiza las dependencias dentro del entorno que ejecuta las tareas:

```powershell
python -m pip install -e ".[documents]"
```

En un entorno Airflow conserva también su versión al instalar, por ejemplo:

```bash
python -m pip install "apache-airflow==3.4.0" -e ".[documents]"
python -m pip check
```

En Linux sin GPU puedes instalar primero PyTorch CPU siguiendo las instrucciones
de Docling. El conversor se carga solo al preparar documentos, se reutiliza dentro
del proceso y no es necesario para las etapas inventory/download. La nueva versión
del transformador regenera los preparados antiguos sin volver a descargar originales
válidos; las versiones y fuentes remotas anteriores se mantienen hasta confirmar
la nueva carga según la lógica existente de sincronización.

Para precargar los modelos de PDF en el worker, usando la misma versión instalada:

```bash
export DOCLING_ARTIFACTS_PATH="$HOME/docling-models"
docling-tools models download layout tableformer rapidocr \
  --rapidocr-backend-lang torch:es \
  --output-dir "$DOCLING_ARTIFACTS_PATH"
```

Exporta `DOCLING_ARTIFACTS_PATH` antes de arrancar Airflow para que los procesos lo
hereden. Es una variable nativa de Docling del entorno del proceso, no una variable
que nuestro cargador copie desde `.env`. Cada worker necesita las dependencias y
acceso a esa carpeta de modelos. Sin esa variable, Docling utiliza su caché habitual
y descarga los modelos necesarios la primera vez.
Documentación: [Docling](https://github.com/docling-project/docling),
[modelos y uso offline](https://docling-project.github.io/docling/usage/advanced_options/).

El estado del proyecto se guarda en `data/chatbot_documents/state/catalog.json`, separado de los futuros proyectos. La ruta se deriva de `storage.root`; `general.json` ya no contiene un catálogo global. No se usa SQLite. Las actualizaciones usan un bloqueo de archivo y escritura atómica; un JSON dañado genera un error y nunca se reemplaza por un estado vacío.
La identidad incluye perfil, fuente, drive_id e item_id. El hash SHA-256 del original,
el nombre y la versión del transformador identifican la versión procesada.
Un cambio únicamente de eTag o fecha no duplica una versión si el contenido es igual.
Un cambio de nombre sí puede regenerar el título de los documentos.

### Organización de archivos y logs

Los datos y los registros de ejecución tienen funciones separadas:

```text
data/chatbot_documents/state/
  catalog.json

data/chatbot_documents/<area>/<perfil>/
  <area>_documents/
    Encuesta.xlsx
    Manual.docx
    metadata.json
  processed/<documento>__<id>/v_<version>/
    source/Manual.docx
    content.md
    document.docx
    metadata.json
  outbox/

output/chatbot_documents/<area>/<perfil>/
  Inventory/
    2026-12-07/153012_download_ab12cd34/
      inventory.json
      items.json
      downloads.json

output/Logs/
  latest.json
  2026-12-07/
    executions.json
    153012_chatbot_documents_customer_experience_customer_experience_inventory_download_ab12cd34/
      summary.json
      execution.log
      events.jsonl
      sync_plan.json
```

`<area>_documents` conserva los originales juntos y su índice general; `processed`
contiene las versiones preparadas para IA. Dentro de `processed`, el sufijo del
documento evita colisiones y `v_` distingue sus versiones. La subcarpeta `source`
separa el original de los metadatos y archivos generados para evitar sobrescrituras.
`outbox` contiene
archivos técnicos de carga con nombres únicos necesarios para reconciliar Inca.
No se eliminan versiones históricas al sincronizar.

Todas las áreas y perfiles guardan sus logs en una sola carpeta: `output/Logs`.
Si cambias `storage.output`, se utiliza `<storage.output>/Logs`.
La separación se hace por fecha y ejecución; el nombre de la ejecución incluye
hora, proyecto, área, perfil, etapa e ID. La fecha y el log legible usan `timezone`
del perfil, por defecto `America/Lima`. Los inventarios permanecen por área/perfil
y se relacionan con los logs mediante las rutas del resumen y el ID de ejecución.
Los logs anteriores no se migran ni se eliminan automáticamente.

- **`Logs/latest.json`**: resumen de la última actualización de cualquier área; puede mostrar una ejecución en curso o terminada.
- **`<fecha>/executions.json`**: índice diario de todas las áreas, con estado, contadores y rutas de cada ejecución. Las actualizaciones concurrentes se protegen con un bloqueo de archivo.
- **`summary.json`**: estado, contadores, inicio, fin, duración y rutas de los resultados.
- **`execution.log`**: registro legible de acciones, archivos, rutas y errores; es el primer archivo que conviene abrir.
- **`events.jsonl`**: los mismos eventos estructurados, una línea JSON por evento, para análisis y monitoreo.
- **`inventory.json`**: carpetas, archivos y metadatos, incluyendo los formatos omitidos.
- **`items.json`**: snapshot interno para pasar el inventario o la preparación a la siguiente tarea, sin recorrer las fuentes otra vez.
- **`downloads.json`**: originales completados y multimedia omitida; aparece en download, prepare, plan y sync, y conserva los completados si ocurre un error.
- **`sync_plan.json`**: operaciones previstas; aparece en plan y sync.

La consola también devuelve `run_directory`, `inventory_directory`, `summary_path`, `latest_path`,
`log_path`, `events_path` y `daily_index_path`. Los logs incluyen nivel INFO/WARNING/ERROR, proyecto,
área, perfil, etapa, ejecución y, cuando corresponde, fuente, nombre y ruta del
archivo. Un fallo identifica el documento y su motivo, con credenciales ocultas.
Los eventos JSON usan UTC y `schema_version: 2`. Separan `context` (proyecto, área, perfil, etapa e ID) de `details` (archivo, rutas y datos de la operación), junto con timestamp, level, event y message. El log de texto usa la zona local y muestra el contexto de la ejecución.

Ejemplo de una línea del log legible:

```text
2026-12-07T15:30:12-05:00 | INFO | chatbot_documents/customer_experience/customer_experience_inventory | download | run=ab12cd34 | Archivo descargado | file_name=Encuesta.xlsx
```

Se usan los manejadores estándar de logging de Python, independientes por ejecución
y cerrados al terminar. Los eventos se escriben progresivamente y los reportes JSON
se publican de forma atómica; el manifiesto de descarga no se reescribe por cada
archivo. La separación por fecha facilita archivar o aplicar retención posteriormente.
No se ha habilitado una eliminación automática del historial.

Las rutas que ya figuran en el catálogo continúan siendo válidas: los archivos y
reportes históricos conservan su ubicación original. Los nombres legibles se aplican
a los artefactos nuevos. Al reutilizar un original de una estructura anterior, se
copia a `<area>_documents` sin descargarlo nuevamente y se actualiza su ruta en el
catálogo. La copia anterior y los documentos preparados históricos se conservan.
El índice general se reconstruye desde el catálogo al finalizar, también cuando
la ejecución falla después de completar algunas descargas.

El catálogo contiene `pipeline_runs`, `source_items`, `item_observations`,
`document_versions`, `original_downloads`, `document_sync` y `sync_events`, como colecciones JSON.
El historial contiene versiones observadas durante los recorridos completos;
no descarga todas las versiones históricas de Microsoft. Esta primera implementación
usa exploraciones completas; no usa aún los cursores delta de Graph.

## Conectar Inca / HubAI

El conector implementa el contrato que compartiste. Completa en `.env`:

```dotenv
HUBAI_BASE_URL=https://api.inside.com.pe/api/hubai-management
HUBAI_SOURCES_TOKEN="tu-token-hsk"
HUBAI_AGENT_ID="identificador-del-agente"
```

Configura la propiedad `targets` del perfil elegido dentro de
`config/projects.json`. Este fragmento muestra las propiedades de ese perfil:

```json
{
  "targets": [
    {
      "id": "primary",
      "agent_id_env": "HUBAI_AGENT_ID",
      "token_env": "HUBAI_SOURCES_TOKEN",
      "delete_missing": false,
      "metadata": {
        "folderName": "Recepciones"
      }
    }
  ]
}
```

Para varios agentes, agrega destinos con IDs distintos y sus respectivos
`agent_id` o `agent_id_env`. Cada destino tiene un estado separado por URL base, agente y destino. Cambiar de entorno no reutiliza IDs remotos del anterior.
No se asignó automáticamente el agente de tu script a todas las áreas.

```powershell
python -m automation_platform documents --profile front_desk_inventory --stage plan
python -m automation_platform documents --profile front_desk_inventory --stage sync
```

`plan` prepara documentos y consulta Inca, pero no carga ni elimina fuentes remotas.
`sync` aplica el plan. La API no aporta un endpoint de actualización: se carga una
nueva fuente con nombre único, se confirma mediante el listado con estado DONE y
entonces se elimina la versión anterior registrada por esta integración.
Puede haber una coexistencia temporal de ambas versiones.

Una carga aceptada devuelve `pending` hasta que otro `sync` confirme el procesamiento.
Las ejecuciones sucesivas reconcilian pendientes antes de enviar de nuevo.
Una carga fallida conserva la versión remota anterior y no bloquea el procesamiento de otros documentos. El resultado global es failed y la consola termina con código 1. Una versión local corregida puede retirar el intento fallido y volver a cargar; también puede autorizarse un reintento con --retry-unconfirmed, conservando la última fuente válida. Si una operación perdió
su respuesta y no aparece en el listado, el proceso se detiene: revisa Inca y usa
`--retry-unconfirmed` únicamente después de confirmar que no se creó la fuente.

`"delete_missing": true` habilita las bajas de documentos retirados de una fuente
que se exploró completamente. No se borran documentos manuales ni fuentes de una
configuración retirada. Las sustituciones de versiones publicadas se gestionan
independientemente de esa opción. Una baja pendiente se cancela si el archivo reaparece o se deshabilita delete_missing. Las versiones sustituidas solo se eliminan mientras exista un reemplazo confirmado; el plan también muestra esa limpieza. Se conserva el historial local.

El comportamiento SANDBOX/PROD descrito en tu script está documentado en
`docs/api/inca.md`. No se han hecho cargas ni eliminaciones contra agentes reales.

## Airflow

Instala el paquete y sus dependencias en scheduler y workers. Airflow 3 se administra
por separado, con las restricciones oficiales de tu despliegue. Define
`AUTOMATION_ROOT` y deja accesibles la configuración, los secretos y el almacenamiento.
Copia `dags/chatbot_documents.py` al directorio de DAGs.

Se crea un DAG por perfil: `chatbot_documents__<perfil>`. La carga del DAG solo lee
configuración local; las llamadas a Graph e Inca ocurren durante la tarea.
Cada perfil comienza sin horario (`"schedule": null`) y con etapa `prepare`.
Para ejecutar cada seis horas, configura `"schedule": "0 */6 * * *"`.
La zona horaria predeterminada es `America/Lima`. Puedes configurar `"stage": "sync"`
en el perfil después de validar sus destinos, o elegir la etapa al lanzarlo manualmente.

El DAG contiene cinco tareas:

```text
inventory -> download -> prepare -> plan -> sync
```

`stage` indica hasta dónde llegar. Con `prepare`, plan y sync quedan omitidas;
con `download`, también se omite prepare. Cada tarea tiene sus propios reintentos.
La tarea inventory recorre las fuentes una vez; download consume su snapshot;
prepare consume los archivos y el manifiesto de download. plan consulta Inca sin
modificarlo y sync reconcilia el estado remoto antes de publicar o eliminar.
Esa revalidación remota es necesaria: sync no aplica ciegamente un plan antiguo.

Cada DAG evita ejecuciones solapadas y las tareas/consola usan un bloqueo por perfil.
El XCom devuelve solamente `summary_path`, `run_id` y `status`. Los snapshots,
archivos y reportes quedan en almacenamiento, con hashes para detectar cambios.
Una configuración distinta, un inventario reemplazado o un archivo modificado
interrumpen la tarea antes de consumir resultados incoherentes. Debe reejecutarse
la etapa productora del resultado afectado. Los resúmenes incluyen
`inventory_run_id`, `executed_stages`, `completed_stages` y `previous_summary_path`
para seguir la cadena de tareas. Las escrituras del estado JSON siguen protegidas
entre perfiles.

Los eventos saneados también se envían al logger estándar `automation_platform.events`
cuando existe un manejador configurado. Airflow los captura en el log de la tarea,
además de la copia en `output/Logs`. Puedes verlos en la interfaz del DAG, dentro de
la ejecución y tarea, pestaña Logs. Los reintentos tienen logs propios de Airflow;
cada intento de una etapa genera además su propio ID y carpeta local.
La captura se verifica mediante logging estándar; la interfaz y el scheduler de
Airflow requieren validación en el despliegue.

El catálogo JSON está pensado para ejecución local en un único host. Cada operación
lee y actualiza el archivo completo, por lo que no sustituye un almacenamiento
transaccional distribuido para grandes volúmenes. Un despliegue con varios hosts
requiere coordinar almacenamiento y bloqueos. Esta implementación no instala ni
inicia Airflow. Los workers deben tener acceso a las mismas rutas de configuración, estado, snapshots y documentos; esta implementación no incorpora almacenamiento remoto.

## Pruebas

```powershell
python -m unittest discover -s tests -v
python -m compileall -q src dags tests
```

Las pruebas usan respuestas HTTP simuladas, estado JSON y artefactos reales. Cubren
versionado, exploraciones incompletas, pérdidas de respuesta, confirmaciones de carga,
aislamiento por agente, bajas de documentos gestionados y arranque concurrente.
El acceso real a Microsoft Graph/Inca y el scheduler de Airflow requieren validación
con las carpetas, tokens y agentes del entorno de pruebas.

## Reutilizar desde Python

Las automatizaciones y Airflow llaman directamente al flujo, sin argumentos de consola:

```python
from automation_platform.projects.chatbot_documents.config import load_project_config
from automation_platform.projects.chatbot_documents.pipeline import run_pipeline

config = load_project_config("front_desk_inventory")
result = run_pipeline(config, stage="prepare")
```

Se conserva el entorno .venv del usuario sin modificarlo.

### Etapas aisladas desde Python

`run_pipeline(config, stage="prepare")` mantiene el comportamiento de consola:
inventario, descarga y preparación en una sola ejecución. `argparse` permanece
únicamente en `cli.py`; el DAG importa `run_stage` directamente.

```python
from automation_platform.projects.chatbot_documents.pipeline import run_stage

inventory = run_stage(config, "inventory")
downloaded = run_stage(config, "download", {"summary_path": inventory["summary_path"]})
prepared = run_stage(config, "prepare", {"summary_path": downloaded["summary_path"]})
```

Reintentar prepare con la misma referencia de download no vuelve a escanear ni a
descargar. Los documentos ya preparados se reconocen por su versión. Si hubo una
carga remota sin respuesta confirmada, el reintento de sync reconcilia el estado
registrado antes de crear otra fuente.

### Agregar otro proyecto

Agrega su módulo en `src/automation_platform/projects/<proyecto>/`, su bloque en
`config/projects.json`, sus pruebas y su DAG. Su configuración debe derivar el
estado de `<storage.root>/<proyecto>/state/`, sin utilizar el catálogo de documentos.
Reutiliza `core` y los conectores cuando corresponda. Agrega un subcomando a cli.py
si ese proyecto necesita ejecución manual. No se crean proyectos vacíos ni una
función central con reglas particulares de todos los proyectos.

Se retiraron las carpetas obsoletas de migraciones y la copia de prueba del paquete.
Los directorios build/dist pueden regenerarse al empaquetar y permanecen excluidos
de Git; no contienen el código que se debe editar.

### Pruebas de conversión con Docling

Las pruebas ordinarias incluyen archivos Office sintéticos y comprueban la igualdad
del Markdown y el texto guardado en Word. Las pruebas de PDF con tablas y OCR
requieren modelos disponibles y reportlab para crear los PDF de prueba:

```powershell
python -m pip install reportlab
$env:DOCLING_PDF_MODELS_READY = "1"
python -m unittest discover -s tests -v
```

En Linux exporta `DOCLING_PDF_MODELS_READY=1` en lugar de la asignación PowerShell.
Sin esa variable se omiten únicamente las dos pruebas de integración PDF. No se
requieren archivos empresariales ni accesos a Graph/Inca para estas pruebas.
