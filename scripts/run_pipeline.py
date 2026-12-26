"""One pipeline run for a timed job (GitHub Actions). Usage: python -m scripts.run_pipeline

The logs of a public repo are public, so this never prints error details, only their type.
Exits with 1 if a user was skipped, so the job turns red and GitHub emails the repo owner
(for example when Google access has expired and that user must log in again).
"""
import sys

if __name__ == "__main__":
    try:
        from backend.pipeline import run_pipeline
        skipped = run_pipeline()
    except Exception as e:
        print(f"Pipeline crashed: {type(e).__name__}")
        sys.exit(1)
    print(f"Pipeline finished, users skipped: {skipped}")
    sys.exit(1 if skipped else 0)
