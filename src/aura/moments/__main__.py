"""Run with python -m aura.moments. Never put private text in process arguments."""

import argparse
import sys

from pydantic import ValidationError

from aura.audit import AuditLog
from aura.config import Settings
from aura.moments.service import Moments
from aura.tools import vault_map
from aura.tools.vault import Vault


def show(item):
    print(f"{item.id}  {item.observed_at.date()}  {item.kind}  {item.validation}")
    print(f"Before  {item.previous_state}\nChange  {item.proposed_change}")


def review(service: Moments, action: str):
    if action in ("list", "delete"):
        records = service.records()
        for item in records:
            show(item)
        if not records:
            print("No saved Moments.")
        if action == "delete" and records:
            key = input("Enter the full ID to delete, or Return to cancel  ").strip()
            for item in records:
                if item.id == key and input("Delete the private record and Vault copy? Type delete  ") == "delete":
                    service.delete(key, item.revision)
                    return "deleted"
        return None

    item = service.create(action, input("What did you think or try before?  "), input("What changed?  "))
    show(item)
    if action == "awe-ha":
        if input("Does this describe a shift in your understanding? Type yes  ") != "yes":
            service.dismiss(item.id, item.revision)
            return None
        item = service.acknowledge(item.id, item.revision)
    else:
        print("This is a user report. It will remain unverified.")
    if input("Save privately and publish a gzip-compressed Markdown copy in the Vault? Type save  ") != "save":
        service.dismiss(item.id, item.revision)
        return None
    service.approve(item.id, item.revision)
    return "approved"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("initialize", "awe-ha", "breakthrough", "list", "delete"))
    args = parser.parse_args()
    if args.action != "initialize" and (not sys.stdin.isatty() or not sys.stdout.isatty()):
        parser.error("Use an interactive local terminal for private review.")
    settings = Settings.from_env()
    if problem := settings.start_problem():  # off the Mac: the wrong disk, or no store for Aura's keys
        parser.error(problem)
    try:
        service = Moments(settings.data_dir, settings.vault_dir)
        if args.action == "initialize":
            service.store.initialize()
            vault_map.refresh(Vault(settings.vault_dir, AuditLog(settings.audit_log)))
            print("Moments library ready.")
            return
        action = review(service, args.action)
        if action:
            print(f"Moment {action}.")
            audit = AuditLog(settings.audit_log)
            audit.record("vault_moment_review", decision=action)
            vault_map.refresh(Vault(settings.vault_dir, audit))
    except (KeyboardInterrupt, EOFError):
        sys.exit("Review interrupted. Use list to check saved records.")
    except ValidationError:
        sys.exit("Invalid record. Use single lines of text up to 1000 characters.")
    except (ValueError, OSError) as error:
        sys.exit(
            f"Review interrupted ({type(error).__name__}). Check Vault files and permissions, then retry list."
        )


if __name__ == "__main__":
    main()
