import argparse
import json
import sys
from pathlib import Path

from filelock import Timeout

from .projects.chatbot_documents.config import (
    DEFAULT_GENERAL,
    STAGES,
    list_profiles,
    load_project_config,
)


def main():
    parser = argparse.ArgumentParser(description="Shared automation platform")
    commands = parser.add_subparsers(dest="command", required=True)
    documents = commands.add_parser(
        "documents", help="Run the chatbot document workflow"
    )
    documents.add_argument("--profile")
    documents.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_GENERAL,
        help="Path to general.json; reads projects.json from the same directory",
    )
    documents.add_argument("--env-file", type=Path)
    documents.add_argument("--list-profiles", action="store_true")
    documents.add_argument("--stage", choices=STAGES, default="prepare")
    documents.add_argument("--resolve-only", action="store_true")
    documents.add_argument("--retry-unconfirmed", action="store_true")
    args = parser.parse_args()
    try:
        if args.list_profiles:
            print(json.dumps(list(list_profiles(args.config)), indent=2))
            return
        if not args.profile:
            parser.error("documents requires --profile or --list-profiles")
        config = load_project_config(args.profile, args.config, args.env_file)
        if args.resolve_only:
            from .connectors.microsoft_graph import GraphClient

            graph = GraphClient(
                config.tenant_id, config.client_id, config.client_secret
            )
            try:
                result = {
                    source.id: (
                        graph.resolve_folder_url(source.folder_url)
                        if source.folder_url
                        else graph.resolve_folder(source.drive_id, source.folder_path)
                    )
                    for source in config.sources
                }
            finally:
                graph.close()
        else:
            from .projects.chatbot_documents.pipeline import run_pipeline

            result = run_pipeline(
                config, args.stage, retry_unconfirmed=args.retry_unconfirmed
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if isinstance(result, dict) and result.get("status") == "failed":
            raise SystemExit(1)
    except Timeout:
        print("This profile already has an active execution.", file=sys.stderr)
        raise SystemExit(1) from None
    except (OSError, ValueError, KeyError, ImportError) as error:
        print(
            f"Configuration or document error ({type(error).__name__}). Check configuration and run events.",
            file=sys.stderr,
        )
        if isinstance(error, ValueError):
            print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
    except Exception as error:
        print(
            f"Execution failed ({type(error).__name__}). Inspect the run result and reconcile remote operations before retrying.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
