import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from airflow.sdk import Param, dag, task

from automation_platform.projects.chatbot_documents.config import (
    STAGES,
    list_profiles,
)

ROOT = Path(os.environ.get("AUTOMATION_ROOT", Path(__file__).resolve().parents[1]))
GENERAL = ROOT / "config/general.json"


def build_document_dag(profile, settings):
    @dag(
        dag_id=f"chatbot_documents__{profile}",
        start_date=datetime(
            2026, 12, 2, tzinfo=ZoneInfo(settings.get("timezone", "America/Lima"))
        ),
        schedule=settings.get("schedule"),
        catchup=False,
        max_active_runs=1,
        params={
            "stage": Param(
                settings.get("stage", "prepare"),
                enum=list(STAGES),
            )
        },
        tags=["chatbots", "documents", settings["area"]],
    )
    def document_workflow():
        previous = None
        for current_stage in STAGES:

            @task(
                task_id=current_stage,
                retries=2,
                retry_delay=timedelta(minutes=2),
                multiple_outputs=False,
            )
            def execute_stage(stage, previous=None, params=None):
                from airflow.exceptions import AirflowSkipException

                from automation_platform.projects.chatbot_documents.config import (
                    load_project_config,
                )
                from automation_platform.projects.chatbot_documents.pipeline import (
                    run_stage,
                )

                if STAGES.index(stage) > STAGES.index(params["stage"]):
                    raise AirflowSkipException(
                        f"Stage {stage} is beyond the requested {params['stage']} stage."
                    )
                config = load_project_config(profile, GENERAL, ROOT / ".env")
                result = run_stage(config, stage, previous)
                if result["status"] == "failed":
                    raise RuntimeError(
                        f"Document stage failed; inspect run {result['run_id']}."
                    )
                return {
                    "summary_path": result["summary_path"],
                    "run_id": result["run_id"],
                    "status": result["status"],
                }

            previous = execute_stage(current_stage, previous)

    return document_workflow()


for profile_name, profile_settings in list_profiles(GENERAL).items():
    globals()[f"chatbot_documents__{profile_name}"] = build_document_dag(
        profile_name, profile_settings
    )
