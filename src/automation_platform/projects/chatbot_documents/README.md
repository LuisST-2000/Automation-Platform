# Documentos para chatbots

Este proyecto obtiene documentos de SharePoint y OneDrive empresarial, conserva
sus versiones, prepara Markdown dentro de Word y sincroniza las fuentes de Inca.

## Por dónde empezar

Lee `pipeline.py` para ver el orden de ejecución y después el archivo de la etapa
que necesitas modificar. Las funciones principales están al inicio de cada módulo;
sus auxiliares permanecen en ese mismo archivo.

```text
chatbot_documents/
  config.py
  pipeline.py
  state.py
  stage_results.py
  stages/
    __init__.py
    inventory.py
    download.py
    prepare.py
    plan.py
    sync.py
```

| Archivo | Responsabilidad | Función o clase principal |
| --- | --- | --- |
| `config.py` | Lee el perfil de `config/projects.json`, las opciones generales y los secretos del entorno o `.env`. | `load_project_config` |
| `pipeline.py` | Coordina etapas, bloqueos, conexiones, resúmenes, logs y cierre de recursos. | `run_pipeline`, `run_stage` |
| `state.py` | Guarda inventario, observaciones, versiones, descargas y estado de publicación mediante escritura atómica y bloqueo. | `StateStore` |
| `stage_results.py` | Verifica la configuración, el resultado anterior, su generación de inventario y los checksums de los archivos intermedios. | `load_previous_result`, `load_artifact` |
| `stages/__init__.py` | Define los datos que comparten las etapas durante una ejecución, sin persistir conexiones en los resultados. | `StageContext` |
| `stages/inventory.py` | Recorre las fuentes y registra el inventario cuando todas terminan correctamente. | `run_inventory` |
| `stages/download.py` | Descarga originales con su nombre exacto, omite audio/video y genera el metadata general. | `run_download` |
| `stages/prepare.py` | Valida las descargas, transforma los formatos admitidos y conserva las versiones de los documentos preparados. | `run_prepare` |
| `stages/plan.py` | Compara el estado local con Inca y calcula altas, actualizaciones y bajas sin modificar fuentes remotas. | `run_plan` |
| `stages/sync.py` | Publica, reconcilia operaciones pendientes y confirma el reemplazo antes de eliminar versiones anteriores. | `run_sync` |

## Recorrido del flujo

```text
inventory -> download -> prepare -> plan -> sync
```

`pipeline.py` relaciona cada nombre de etapa con su función. `argparse` permanece
en `automation_platform/cli.py`, donde solo interpreta los argumentos y llama a
`run_pipeline`.

En una ejecución manual, `run_pipeline(config, stage="prepare")` ejecuta
`inventory`, `download` y `prepare` una vez. Reutiliza las descargas y versiones
válidas. Las funciones de etapa reciben un `StageContext` con la configuración,
el estado, los documentos, los contadores y el contexto de errores de la ejecución.

En Airflow, `run_stage(config, stage, previous)` ejecuta únicamente la etapa
solicitada. La primera tarea es `inventory`; cada tarea siguiente recibe la
referencia `summary_path` de la anterior. Los documentos y manifiestos quedan en
disco, fuera de XCom. Una configuración diferente, un inventario reemplazado o
un archivo intermedio alterado impiden continuar con resultados incorrectos.

Las tareas conservan los IDs `inventory`, `download`, `prepare`, `plan` y `sync`.
No invoques las funciones de `stages/` directamente desde el DAG: `run_stage`
mantiene los bloqueos, las validaciones, el manejo de conexiones y los logs.

## Ejecución manual

Desde la raíz del repositorio, con el entorno virtual activado:

```powershell
python -m automation_platform documents --list-profiles
python -m automation_platform documents --profile customer_experience_inventory --stage inventory
python -m automation_platform documents --profile customer_experience_inventory --stage download
python -m automation_platform documents --profile customer_experience_inventory --stage prepare
```

Cada comando inicia una ejecución completa hasta la etapa indicada. Para
inspeccionar los cambios propuestos en Inca, usa `--stage plan`; para aplicarlos,
`--stage sync`. Ambas etapas requieren destinos y tokens configurados.

## Código compartido y archivos generados

La extracción con Docling y la generación de Markdown y Word permanecen en
`automation_platform/documents/`, disponibles para otros proyectos. Las llamadas
HTTP a Microsoft Graph e Inca permanecen en `automation_platform/connectors/`.
Las utilidades de configuración, almacenamiento y logs permanecen en `core/`.

La reorganización de módulos no cambia las rutas ni el formato de los datos:

- Estado: `data/chatbot_documents/state/catalog.json`.
- Originales: `data/chatbot_documents/<area>/<perfil>/<area>_documents/`, con un
  `metadata.json` general y nombres originales sin sufijos.
- Preparados: versiones dentro de `processed/` del área y perfil, con el original,
  `content.md`, `document.docx` y sus metadatos.
- Inventarios: `output/chatbot_documents/<area>/<perfil>/Inventory/`.
- Logs de todas las áreas: `output/Logs/AAAA-MM-DD/`.

Las rutas se derivan del almacenamiento configurado. No se migran documentos,
versiones ni logs para reorganizar el código.

## Pruebas

```powershell
python -m unittest discover -s tests -v
```

`tests/projects/test_chatbot_documents.py` verifica el flujo, sus reintentos, el
versionado y la sincronización con conectores simulados. `test_state.py` verifica
el estado JSON y su concurrencia. `test_airflow_definition.py` verifica los DAGs,
las tareas y el traspaso de resultados sin requerir un scheduler en ejecución.
`tests/documents/` comprueba la extracción y la transformación de documentos.

La guía principal del repositorio documenta las dependencias y la activación de
las pruebas opcionales de PDF/OCR con modelos locales.
